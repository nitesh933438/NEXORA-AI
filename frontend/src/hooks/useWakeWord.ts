/**
 * Dedicated Offline Wake Word Engine Hook for NEXORA AI (Phase 9.1C).
 *
 * Implements:
 * 1. Pluggable WakeWordEngine integration defaulting to 100% offline DSP ("offline_acoustic").
 * 2. Explicit user cloud-speech consent enforcement before enabling "keyword_speech".
 * 3. Emergency Stop hardware lock: immediately disables & blocks microphone capture when active.
 * 4. Microphone permission tracking (Permissions API + MediaDevices error classification).
 * 5. Device disconnection recovery, background tab visibility pausing, and bounded retry circuit breaker.
 * 6. Acoustic feedback loop suppression (pauses while assistant TTS is speaking).
 */

import { useCallback, useEffect, useRef, useState } from "react";
import {
  createWakeWordEngine,
  type RecoveryStatus,
  type WakeWordEngine,
  type WakeWordEngineId,
  type WakeWordEngineStatus,
} from "../utils/voiceEngines";

export type WakeWordState =
  | "Disabled"
  | "Initializing"
  | "WakeListening"
  | "WakeDetected"
  | "CommandListening"
  | "Processing"
  | "Speaking"
  | "Cooldown"
  | "Paused"
  | "EmergencyLocked"
  | "Error";

export type MicPermissionState = "unknown" | "prompt" | "granted" | "denied" | "unavailable";

export interface WakeWordSettings {
  enabled: boolean;
  engineId: WakeWordEngineId;
  cloudSpeechConsent: boolean;
  wakePhrase: string;
  sensitivity: number;
  cooldownSeconds: number;
  autoResume: boolean;
  activationSound: boolean;
}

const DEFAULT_WAKE_SETTINGS: WakeWordSettings = {
  enabled: false,
  engineId: "offline_acoustic",
  cloudSpeechConsent: false,
  wakePhrase: "Hey Nexora",
  sensitivity: 0.75,
  cooldownSeconds: 2.5,
  autoResume: true,
  activationSound: true,
};

export interface UseWakeWordOptions {
  emergencyStopped?: boolean;
  assistantSpeaking?: boolean;
  deviceId?: string;
}

export function useWakeWord(
  onWakeDetected?: () => void,
  _onCommandTranscript?: (command: string) => void,
  options?: UseWakeWordOptions
) {
  const emergencyStopped = Boolean(options?.emergencyStopped);
  const assistantSpeaking = Boolean(options?.assistantSpeaking);
  const preferredDeviceId = options?.deviceId || "";

  const [state, setState] = useState<WakeWordState>("Disabled");
  const [error, setError] = useState("");
  const [lastActivatedAt, setLastActivatedAt] = useState<string | null>(null);
  const [permissionState, setPermissionState] = useState<MicPermissionState>("unknown");
  const [recoveryStatus, setRecoveryStatus] = useState<RecoveryStatus>("idle");

  const [settings, setSettings] = useState<WakeWordSettings>(() => {
    try {
      const saved = localStorage.getItem("nexora_wake_settings");
      if (saved) {
        return { ...DEFAULT_WAKE_SETTINGS, ...JSON.parse(saved) };
      }
    } catch {}
    return DEFAULT_WAKE_SETTINGS;
  });

  const engineRef = useRef<WakeWordEngine | null>(null);
  const stateRef = useRef(state);
  stateRef.current = state;
  const settingsRef = useRef(settings);
  settingsRef.current = settings;
  const emergencyRef = useRef(emergencyStopped);
  emergencyRef.current = emergencyStopped;
  const speakingRef = useRef(assistantSpeaking);
  speakingRef.current = assistantSpeaking;
  const deviceIdRef = useRef(preferredDeviceId);
  deviceIdRef.current = preferredDeviceId;
  const permissionStateRef = useRef(permissionState);
  permissionStateRef.current = permissionState;
  const recoveryStatusRef = useRef(recoveryStatus);
  recoveryStatusRef.current = recoveryStatus;
  const onWakeDetectedRef = useRef(onWakeDetected);
  onWakeDetectedRef.current = onWakeDetected;

  const cooldownTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const recoveryTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const consecutiveFailuresRef = useRef<number>(0);
  const isMountedRef = useRef(true);
  const isStartingRef = useRef(false);

  const [engineStatus, setEngineStatus] = useState<WakeWordEngineStatus | null>(null);

  const updateSettings = useCallback((patch: Partial<WakeWordSettings>) => {
    if (patch.enabled === true && emergencyRef.current) {
      setError("Microphone activation is locked while Emergency Stop is engaged.");
      setState("EmergencyLocked");
      return;
    }
    setSettings(prev => {
      const next = { ...prev, ...patch };
      try {
        localStorage.setItem("nexora_wake_settings", JSON.stringify(next));
      } catch {}
      return next;
    });
  }, []);

  const playActivationBeep = useCallback(() => {
    if (!settingsRef.current.activationSound) return;
    try {
      const AudioCtx = window.AudioContext || (window as any).webkitAudioContext;
      if (!AudioCtx) return;
      const ctx = new AudioCtx();
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = "sine";
      osc.frequency.setValueAtTime(587.33, ctx.currentTime); // D5
      osc.frequency.setValueAtTime(880.0, ctx.currentTime + 0.08); // A5
      gain.gain.setValueAtTime(0.14, ctx.currentTime);
      gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + 0.22);
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.start();
      osc.stop(ctx.currentTime + 0.24);
      setTimeout(() => {
        try {
          void ctx.close();
        } catch {}
      }, 360);
    } catch {}
  }, []);

  const stopEngineAsync = useCallback(async () => {
    if (cooldownTimerRef.current) {
      clearTimeout(cooldownTimerRef.current);
      cooldownTimerRef.current = null;
    }
    if (recoveryTimerRef.current) {
      clearTimeout(recoveryTimerRef.current);
      recoveryTimerRef.current = null;
    }
    if (engineRef.current) {
      try {
        await engineRef.current.stop();
        if (isMountedRef.current) {
          setEngineStatus(engineRef.current.getStatus());
        }
      } catch {}
    }
  }, []);

  // Track microphone permission status via Permissions API when available
  useEffect(() => {
    if (typeof navigator === "undefined" || !navigator.mediaDevices) {
      setPermissionState("unavailable");
      return;
    }
    let permStatus: PermissionStatus | null = null;
    const handlePermChange = () => {
      if (!isMountedRef.current || !permStatus) return;
      setPermissionState(permStatus.state as MicPermissionState);
    };
    if (navigator.permissions?.query) {
      navigator.permissions
        .query({ name: "microphone" as PermissionName })
        .then((status) => {
          if (!isMountedRef.current) return;
          permStatus = status;
          setPermissionState(status.state as MicPermissionState);
          status.onchange = handlePermChange;
        })
        .catch(() => {});
    }
    return () => {
      if (permStatus) {
        permStatus.onchange = null;
      }
    };
  }, []);

  const startWakeListening = useCallback(async () => {
    if (emergencyRef.current) {
      await stopEngineAsync();
      setError("Wake detection blocked: Emergency Stop is active.");
      setState("EmergencyLocked");
      return;
    }

    const cur = settingsRef.current;
    if (!cur.enabled) {
      setState("Disabled");
      return;
    }

    if (cur.engineId === "keyword_speech" && !cur.cloudSpeechConsent) {
      await stopEngineAsync();
      setError(
        "Explicit consent required: Browser Speech Recognition may send audio to browser vendor servers. Enable consent below or use the 100% Offline Acoustic DSP engine."
      );
      setState("Paused");
      return;
    }

    if (speakingRef.current) {
      await stopEngineAsync();
      setState("Paused");
      return;
    }

    if (typeof document !== "undefined" && document.hidden) {
      await stopEngineAsync();
      setState("Paused");
      return;
    }

    if (isStartingRef.current) {
      return;
    }
    isStartingRef.current = true;

    setState("Initializing");
    setError("");

    try {
      await stopEngineAsync();

      const engine = createWakeWordEngine(cur.engineId, {
        wakePhrase: cur.wakePhrase,
        sensitivity: cur.sensitivity,
        cooldownMs: Math.max(1000, cur.cooldownSeconds * 1000),
        deviceId: deviceIdRef.current || undefined,
      });
      engineRef.current = engine;

      let startErrored = false;

      await engine.start(
        (_phrase, _confidence) => {
          if (
            !isMountedRef.current ||
            emergencyRef.current ||
            speakingRef.current ||
            stateRef.current !== "WakeListening"
          ) {
            return;
          }
          consecutiveFailuresRef.current = 0;
          setRecoveryStatus("idle");
          stateRef.current = "WakeDetected";
          setState("WakeDetected");
          const nowIso = new Date().toISOString();
          setLastActivatedAt(nowIso);
          setEngineStatus(engine.getStatus());
          playActivationBeep();

          if (onWakeDetectedRef.current) {
            onWakeDetectedRef.current();
          }
        },
        (err) => {
          startErrored = true;
          if (!isMountedRef.current) return;
          consecutiveFailuresRef.current += 1;
          setError(err.message);
          setEngineStatus(engine.getStatus());

          if (err.message.toLowerCase().includes("permission was denied")) {
            setPermissionState("denied");
            setRecoveryStatus("circuit_open");
            setState("Error");
            return;
          }

          if (consecutiveFailuresRef.current >= 3) {
            setRecoveryStatus("circuit_open");
            setState("Error");
          } else {
            setRecoveryStatus("recovering");
            setState("Error");
            if (recoveryTimerRef.current) clearTimeout(recoveryTimerRef.current);
            recoveryTimerRef.current = setTimeout(() => {
              if (
                isMountedRef.current &&
                settingsRef.current.enabled &&
                !emergencyRef.current &&
                !speakingRef.current
              ) {
                void startWakeListening();
              }
            }, 1500 * consecutiveFailuresRef.current);
          }
        }
      );

      if (isMountedRef.current && !startErrored) {
        if (emergencyRef.current) {
          await stopEngineAsync();
          setState("EmergencyLocked");
          return;
        }
        const status = engine.getStatus();
        setEngineStatus(status);
        setState(status.active ? "WakeListening" : "Error");
        if (status.active && permissionStateRef.current === "unknown") {
          setPermissionState("granted");
        }
        if (consecutiveFailuresRef.current > 0 && status.active) {
          consecutiveFailuresRef.current = 0;
          setRecoveryStatus("recovered");
        }
      }
    } catch (err: any) {
      if (!isMountedRef.current) return;
      consecutiveFailuresRef.current += 1;
      setRecoveryStatus(consecutiveFailuresRef.current >= 3 ? "circuit_open" : "recovering");
      setError(err?.message || "Failed to initialize wake word detection engine.");
      setState("Error");
    } finally {
      isStartingRef.current = false;
    }
  }, [playActivationBeep, stopEngineAsync]);

  /**
   * Stops and awaits full release of all microphone tracks / AudioContexts / SpeechRecognition
   * before handing exclusive ownership to command speech recognition.
   */
  const pauseAndRelease = useCallback(async () => {
    await stopEngineAsync();
    if (
      isMountedRef.current &&
      stateRef.current !== "Disabled" &&
      stateRef.current !== "Error" &&
      stateRef.current !== "EmergencyLocked"
    ) {
      setState("Paused");
    }
  }, [stopEngineAsync]);

  const pauseWakeListening = useCallback(() => {
    void pauseAndRelease();
  }, [pauseAndRelease]);

  const resumeImmediate = useCallback(async () => {
    if (
      !isMountedRef.current ||
      !settingsRef.current.enabled ||
      emergencyRef.current ||
      speakingRef.current ||
      recoveryStatusRef.current === "circuit_open"
    ) {
      return;
    }
    if (typeof document !== "undefined" && document.hidden) {
      setState("Paused");
      return;
    }
    if (cooldownTimerRef.current) {
      clearTimeout(cooldownTimerRef.current);
      cooldownTimerRef.current = null;
    }
    await startWakeListening();
  }, [startWakeListening]);

  const resumeWakeListening = useCallback(() => {
    if (!settingsRef.current.enabled || emergencyRef.current || speakingRef.current) return;
    setState("Cooldown");
    if (cooldownTimerRef.current) {
      clearTimeout(cooldownTimerRef.current);
    }
    cooldownTimerRef.current = setTimeout(() => {
      if (
        isMountedRef.current &&
        settingsRef.current.enabled &&
        !emergencyRef.current &&
        !speakingRef.current
      ) {
        void startWakeListening();
      }
    }, Math.max(400, settingsRef.current.cooldownSeconds * 1000));
  }, [startWakeListening]);

  const retryInitialization = useCallback(() => {
    consecutiveFailuresRef.current = 0;
    setRecoveryStatus("idle");
    setError("");
    void startWakeListening();
  }, [startWakeListening]);

  // Enforce Emergency Stop immediately whenever engaged
  useEffect(() => {
    if (emergencyStopped) {
      void stopEngineAsync();
      setSettings(prev => {
        if (!prev.enabled) return prev;
        const next = { ...prev, enabled: false };
        try {
          localStorage.setItem("nexora_wake_settings", JSON.stringify(next));
        } catch {}
        return next;
      });
      setError("Emergency Stop engaged: Wake word microphone capture has been locked and disabled.");
      setState("EmergencyLocked");
    } else if (stateRef.current === "EmergencyLocked") {
      setError("");
      setState("Disabled");
    }
  }, [emergencyStopped, stopEngineAsync]);

  // Tab visibility & audio device disconnection recovery
  useEffect(() => {
    const handleVisibilityChange = () => {
      if (document.hidden) {
        if (stateRef.current === "WakeListening" || stateRef.current === "Initializing") {
          pauseWakeListening();
        }
      } else if (
        settingsRef.current.enabled &&
        settingsRef.current.autoResume &&
        stateRef.current === "Paused" &&
        !emergencyRef.current &&
        !speakingRef.current &&
        recoveryStatusRef.current !== "circuit_open"
      ) {
        void resumeImmediate();
      }
    };

    const handleDeviceChange = () => {
      if (
        isMountedRef.current &&
        settingsRef.current.enabled &&
        !emergencyRef.current &&
        !speakingRef.current &&
        stateRef.current === "Error" &&
        recoveryStatusRef.current !== "circuit_open"
      ) {
        void startWakeListening();
      }
    };

    document.addEventListener("visibilitychange", handleVisibilityChange);
    if (typeof navigator !== "undefined" && navigator.mediaDevices?.addEventListener) {
      navigator.mediaDevices.addEventListener("devicechange", handleDeviceChange);
    }
    return () => {
      document.removeEventListener("visibilitychange", handleVisibilityChange);
      if (typeof navigator !== "undefined" && navigator.mediaDevices?.removeEventListener) {
        navigator.mediaDevices.removeEventListener("devicechange", handleDeviceChange);
      }
    };
  }, [pauseWakeListening, resumeImmediate, startWakeListening]);

  // Main enable/engine lifecycle effect
  useEffect(() => {
    isMountedRef.current = true;
    if (emergencyStopped) {
      void stopEngineAsync();
      setState("EmergencyLocked");
    } else if (settings.enabled) {
      void startWakeListening();
    } else {
      void stopEngineAsync();
      setState("Disabled");
    }
    return () => {
      isMountedRef.current = false;
      void stopEngineAsync();
      if (engineRef.current) {
        engineRef.current.cleanup();
        engineRef.current = null;
      }
    };
  }, [settings.enabled, settings.engineId, settings.cloudSpeechConsent, preferredDeviceId, emergencyStopped, startWakeListening, stopEngineAsync]);

  // Keep engine sensitivity & phrase synced without restarting audio stream unnecessarily
  useEffect(() => {
    if (engineRef.current) {
      engineRef.current.setSensitivity(settings.sensitivity);
      engineRef.current.setPhrase(settings.wakePhrase);
    }
  }, [settings.sensitivity, settings.wakePhrase]);

  return {
    state,
    error,
    lastActivatedAt,
    settings,
    engineStatus,
    permissionState,
    recoveryStatus,
    emergencyLocked: emergencyStopped,
    updateSettings,
    setExternalState: (nextState: WakeWordState) => {
      if (!emergencyRef.current) setState(nextState);
    },
    pause: pauseWakeListening,
    pauseAndRelease,
    resume: resumeWakeListening,
    resumeImmediate,
    retry: retryInitialization,
    start: startWakeListening,
    stop: () => {
      void stopEngineAsync();
      updateSettings({ enabled: false });
      setState(emergencyRef.current ? "EmergencyLocked" : "Disabled");
    },
  };
}

