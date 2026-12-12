/**
 * Advanced Voice Intelligence Hook for NEXORA AI (Phase 9.1B).
 *
 * Implements:
 * 1. Robust finite-state machine (FSM) lifecycle:
 *    idle | requesting_permission | listening | recognizing | processing | speaking | interrupted | paused | error
 * 2. Incremental streaming TTS with sentence-aware queue and code-fence protection.
 * 3. Instant barge-in / interruption (clears TTS queue, halts synthesizer, isolates audio ownership).
 * 4. Push-to-Talk (PTT) mode for deterministic, error-free microphone activation.
 * 5. Normalization and deduplication of recognized transcripts.
 * 6. Background tab visibility and device disconnection safety.
 * 7. Memory and resource cleanup (zero leaks on unmount).
 */

import { useCallback, useEffect, useRef, useState } from "react";
import { StreamingSpeechQueue, extractReadySentences } from "../utils/streamingTts";
import {
  AudioFocusCoordinator,
  SpeechOnsetBargeInDetector,
  classifySpeechErrorForRecovery,
  resolveLocaleForUtteranceSegment,
  sanitizeRecognizedTranscript,
  type AudioFocusOwner,
} from "../utils/voicePipeline";

export type VoiceLifecycleState =
  | "idle"
  | "requesting_permission"
  | "listening"
  | "recognizing"
  | "processing"
  | "speaking"
  | "interrupted"
  | "paused"
  | "emergency_locked"
  | "error";

export type MicPermissionState = "unknown" | "prompt" | "granted" | "denied" | "unavailable";

type SpeechRecognitionLike = {
  lang: string;
  continuous: boolean;
  interimResults: boolean;
  onresult: ((event: any) => void) | null;
  onerror: ((event: any) => void) | null;
  onend: (() => void) | null;
  onstart?: (() => void) | null;
  start: () => void;
  stop: () => void;
  abort?: () => void;
};

declare global {
  interface Window {
    SpeechRecognition?: new () => SpeechRecognitionLike;
    webkitSpeechRecognition?: new () => SpeechRecognitionLike;
  }
}

export interface VoiceSettings {
  language: string;
  voiceName: string;
  rate: number;
  pitch: number;
  volume: number;
  autoSpeak: boolean;
  autoSend: boolean;
  handsFree: boolean;
  silenceTimeoutMs?: number;
  pushToTalk?: boolean;
  streamingTts?: boolean;
  deviceId?: string;
  voiceBargeIn?: boolean;
  vadSensitivity?: number;
}

const DEFAULT_VOICE_SETTINGS: VoiceSettings = {
  language: "hi-IN",
  voiceName: "",
  rate: 1.0,
  pitch: 1.0,
  volume: 1.0,
  autoSpeak: false,
  autoSend: false,
  handsFree: false,
  silenceTimeoutMs: 1800,
  pushToTalk: false,
  streamingTts: true,
  deviceId: "",
  voiceBargeIn: true,
  vadSensitivity: 0.7,
};

export function cleanTextForSpeech(text: string): string {
  if (!text) return "";
  let cleaned = text
    // Remove code blocks
    .replace(/```[\s\S]*?```/g, " code block omitted ")
    // Remove markdown headers
    .replace(/#{1,6}\s+/g, "")
    // Remove bold/italic markers
    .replace(/\*\*|\*|__|_/g, "")
    // Remove links [text](url) -> text
    .replace(/\[([^\]]+)\]\([^)]+\)/g, "$1")
    // Remove HTML tags
    .replace(/<[^>]*>/g, "")
    // Remove JSON brackets or tool tags
    .replace(/\{[\s\S]*?\}/g, "")
    .trim();
  return cleaned;
}

export function chunkTextIntoSentences(text: string): string[] {
  const cleaned = cleanTextForSpeech(text);
  if (!cleaned) return [];
  // Split by sentence terminators (. ! ? \n)
  const rawSentences = cleaned.split(/(?<=[.!?\n])\s+/);
  return rawSentences.map(s => s.trim()).filter(Boolean);
}

/**
 * Normalizes speech recognition output: trims whitespace, collapses double spaces,
 * and capitalizes the first letter.
 */
export function normalizeTranscript(text: string): string {
  const cleaned = (text || "").replace(/\s+/g, " ").trim();
  if (!cleaned) return "";
  return cleaned.charAt(0).toUpperCase() + cleaned.slice(1);
}

export interface VoiceTranscriptMeta {
  turnId?: string;
  isWakeTriggered?: boolean;
  isPtt?: boolean;
  reason?: string;
}

export interface StartListeningSessionOptions {
  turnId?: string;
  isWakeTriggered?: boolean;
  isPtt?: boolean;
  silenceTimeoutMs?: number;
}

export interface UseBrowserVoiceOptions {
  emergencyStopped?: boolean;
  onTtsStarted?: (sessionId: string) => void;
  onTtsSessionComplete?: (sessionId: string) => void;
  onTtsSessionInterrupted?: (sessionId: string) => void;
  onCommandEndedEmpty?: (reason: string, turnId?: string) => void;
  onBargeInDetected?: () => void;
  canRestartCommand?: (turnId: string) => boolean;
}

interface ActiveRecognitionSession {
  turnId: string;
  isWakeTriggered: boolean;
  isPtt: boolean;
  silenceTimeoutMs: number;
  lang: string;
  finalText: string;
  interimText: string;
  confidence: number;
  finalized: boolean;
  cancelled: boolean;
  restartCount: number;
  networkRetries: number;
  startedAt: number;
}

export function useBrowserVoice(
  onFinalTranscript?: (transcript: string, meta?: VoiceTranscriptMeta) => void,
  options?: UseBrowserVoiceOptions
) {
  const emergencyStopped = Boolean(options?.emergencyStopped);
  const [lifecycleState, setLifecycleState] = useState<VoiceLifecycleState>(
    emergencyStopped ? "emergency_locked" : "idle"
  );
  const [supported, setSupported] = useState(false);
  const [ttsSupported, setTtsSupported] = useState(false);
  const [listening, setListening] = useState(false);
  const [speaking, setSpeaking] = useState(false);
  const [transcript, setTranscript] = useState("");
  const [interimTranscript, setInterimTranscript] = useState("");
  const [error, setError] = useState("");
  const [voices, setVoices] = useState<SpeechSynthesisVoice[]>([]);
  const [audioInputDevices, setAudioInputDevices] = useState<MediaDeviceInfo[]>([]);
  const [audioFocusOwner, setAudioFocusOwner] = useState<AudioFocusOwner>("none");
  const [bargeInActive, setBargeInActive] = useState(false);
  const [isPttActive, setIsPttActive] = useState(false);
  const [permissionState, setPermissionState] = useState<MicPermissionState>("unknown");

  const [settings, setSettings] = useState<VoiceSettings>(() => {
    try {
      const saved = localStorage.getItem("nexora_voice_settings");
      if (saved) {
        return { ...DEFAULT_VOICE_SETTINGS, ...JSON.parse(saved) };
      }
    } catch {}
    return DEFAULT_VOICE_SETTINGS;
  });

  const recognitionRef = useRef<SpeechRecognitionLike | null>(null);
  const speechQueueRef = useRef<StreamingSpeechQueue | null>(null);
  const activeSessionRef = useRef<ActiveRecognitionSession | null>(null);
  const submittedTurnsRef = useRef<Set<string>>(new Set());
  const lastFinalTranscriptRef = useRef<{ text: string; time: number }>({ text: "", time: 0 });
  const silenceTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const noSpeechTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const streamingIndexRef = useRef<number>(0);
  const currentSessionIdRef = useRef<string>("");
  const isMountedRef = useRef(true);

  const settingsRef = useRef(settings);
  settingsRef.current = settings;
  const emergencyRef = useRef(emergencyStopped);
  emergencyRef.current = emergencyStopped;
  const listeningRef = useRef(listening);
  listeningRef.current = listening;
  const speakingRef = useRef(speaking);
  speakingRef.current = speaking;
  const voicesRef = useRef(voices);
  voicesRef.current = voices;

  const audioFocusRef = useRef<AudioFocusCoordinator>(new AudioFocusCoordinator());
  const bargeInDetectorRef = useRef<SpeechOnsetBargeInDetector | null>(null);
  const bargeInStreamRef = useRef<MediaStream | null>(null);
  const bargeInAudioCtxRef = useRef<AudioContext | null>(null);
  const bargeInSourceRef = useRef<MediaStreamAudioSourceNode | null>(null);
  const bargeInIntervalRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const lastSpokenTextRef = useRef<string>("");
  const networkRetryTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  // Stable callback refs to avoid stale closures inside SpeechRecognition & TTS listeners
  const onFinalTranscriptRef = useRef(onFinalTranscript);
  onFinalTranscriptRef.current = onFinalTranscript;
  const onTtsStartedRef = useRef(options?.onTtsStarted);
  onTtsStartedRef.current = options?.onTtsStarted;
  const onTtsCompleteRef = useRef(options?.onTtsSessionComplete);
  onTtsCompleteRef.current = options?.onTtsSessionComplete;
  const onTtsInterruptedRef = useRef(options?.onTtsSessionInterrupted);
  onTtsInterruptedRef.current = options?.onTtsSessionInterrupted;
  const onCommandEndedEmptyRef = useRef(options?.onCommandEndedEmpty);
  onCommandEndedEmptyRef.current = options?.onCommandEndedEmpty;
  const onBargeInDetectedRef = useRef(options?.onBargeInDetected);
  onBargeInDetectedRef.current = options?.onBargeInDetected;
  const canRestartCommandRef = useRef(options?.canRestartCommand);
  canRestartCommandRef.current = options?.canRestartCommand;

  const stopBargeInMonitor = useCallback(() => {
    if (bargeInIntervalRef.current !== null) {
      clearInterval(bargeInIntervalRef.current);
      bargeInIntervalRef.current = null;
    }
    if (bargeInSourceRef.current) {
      try {
        bargeInSourceRef.current.disconnect();
      } catch {}
      bargeInSourceRef.current = null;
    }
    if (bargeInStreamRef.current) {
      try {
        bargeInStreamRef.current.getTracks().forEach(track => {
          track.onended = null;
          track.stop();
        });
      } catch {}
      bargeInStreamRef.current = null;
    }
    if (bargeInAudioCtxRef.current) {
      try {
        if (bargeInAudioCtxRef.current.state !== "closed") {
          void bargeInAudioCtxRef.current.close();
        }
      } catch {}
      bargeInAudioCtxRef.current = null;
    }
    bargeInDetectorRef.current?.reset();
    if (isMountedRef.current) {
      setBargeInActive(false);
    }
  }, []);

  const clearRecognitionTimers = useCallback(() => {
    if (silenceTimerRef.current) {
      clearTimeout(silenceTimerRef.current);
      silenceTimerRef.current = null;
    }
    if (noSpeechTimerRef.current) {
      clearTimeout(noSpeechTimerRef.current);
      noSpeechTimerRef.current = null;
    }
    if (networkRetryTimerRef.current) {
      clearTimeout(networkRetryTimerRef.current);
      networkRetryTimerRef.current = null;
    }
  }, []);

  const detachAndAbortRecognition = useCallback(() => {
    const rec = recognitionRef.current;
    recognitionRef.current = null;
    if (!rec) return;
    try {
      rec.onstart = null;
      rec.onresult = null;
      rec.onerror = null;
      rec.onend = null;
      if (rec.abort) {
        rec.abort();
      } else {
        rec.stop();
      }
    } catch {}
  }, []);

  const refreshAudioDevices = useCallback(async () => {
    if (typeof navigator === "undefined" || !navigator.mediaDevices?.enumerateDevices) {
      return [];
    }
    try {
      const devices = await navigator.mediaDevices.enumerateDevices();
      const inputs = devices.filter(d => d.kind === "audioinput");
      if (isMountedRef.current) {
        setAudioInputDevices(inputs);
        const curDeviceId = settingsRef.current.deviceId;
        if (curDeviceId && inputs.length > 0 && !inputs.some(d => d.deviceId === curDeviceId)) {
          // Selected mic was unplugged — gracefully clear selection back to system default
          setSettings(prev => {
            const next = { ...prev, deviceId: "" };
            try {
              localStorage.setItem("nexora_voice_settings", JSON.stringify(next));
            } catch {}
            return next;
          });
        }
      }
      return inputs;
    } catch {
      return [];
    }
  }, []);

  // Initialize SpeechSynthesis and SpeechQueue, permissions API, audio devices, audio focus, visibility, and devicechange listeners
  useEffect(() => {
    isMountedRef.current = true;
    const hasRec = Boolean(window.SpeechRecognition || window.webkitSpeechRecognition);
    const hasTts = typeof window !== "undefined" && "speechSynthesis" in window;

    setSupported(hasRec);
    setTtsSupported(hasTts);

    const unsubscribeFocus = audioFocusRef.current.subscribe((owner) => {
      if (isMountedRef.current) {
        setAudioFocusOwner(owner);
      }
    });

    let permStatus: PermissionStatus | null = null;
    const handlePermChange = () => {
      if (!isMountedRef.current || !permStatus) return;
      setPermissionState(permStatus.state as MicPermissionState);
    };

    if (typeof navigator === "undefined" || !navigator.mediaDevices) {
      setPermissionState("unavailable");
    } else {
      void refreshAudioDevices();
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
    }

    if (hasTts) {
      speechQueueRef.current = new StreamingSpeechQueue({
        onSpeakingChange: (isSpeaking) => {
          if (!isMountedRef.current) return;
          setSpeaking(isSpeaking);
          if (isSpeaking) {
            audioFocusRef.current.acquire("tts_playback");
            setLifecycleState("speaking");
            if (currentSessionIdRef.current) {
              onTtsStartedRef.current?.(currentSessionIdRef.current);
            }
          } else {
            audioFocusRef.current.release("tts_playback");
            stopBargeInMonitor();
            setLifecycleState(prev => (prev === "speaking" ? "idle" : prev));
          }
        },
        onSessionComplete: (sessionId) => {
          if (!isMountedRef.current) return;
          audioFocusRef.current.release("tts_playback");
          stopBargeInMonitor();
          setSpeaking(false);
          setLifecycleState(prev => (prev === "speaking" ? "idle" : prev));
          onTtsCompleteRef.current?.(sessionId);
        },
        onSessionInterrupted: (sessionId) => {
          if (!isMountedRef.current) return;
          audioFocusRef.current.release("tts_playback");
          stopBargeInMonitor();
          onTtsInterruptedRef.current?.(sessionId);
        },
        onError: (err) => {
          if (!isMountedRef.current) return;
          setError(err.message);
        },
      });

      const loadVoices = () => {
        if (!isMountedRef.current) return;
        const vList = window.speechSynthesis.getVoices() || [];
        setVoices(vList);
      };
      loadVoices();
      window.speechSynthesis.onvoiceschanged = loadVoices;
    }

    // Tab visibility handling: pause recognition and barge-in monitoring safely if hidden
    const handleVisibilityChange = () => {
      if (document.hidden) {
        stopBargeInMonitor();
        if (activeSessionRef.current && !activeSessionRef.current.finalized) {
          const sess = activeSessionRef.current;
          sess.cancelled = true;
          sess.finalized = true;
          clearRecognitionTimers();
          detachAndAbortRecognition();
          audioFocusRef.current.release("command_capture");
          if (isMountedRef.current) {
            setListening(false);
            setIsPttActive(false);
            setInterimTranscript("");
            setLifecycleState("paused");
            onCommandEndedEmptyRef.current?.("tab_hidden", sess.turnId);
          }
        }
      }
    };

    // Device disconnection handling & device list sync
    const handleDeviceChange = async () => {
      if (!isMountedRef.current || !navigator.mediaDevices?.enumerateDevices) return;
      try {
        const inputs = await refreshAudioDevices();
        const hasMic = inputs.length > 0;
        if (!hasMic) {
          stopBargeInMonitor();
        }
        if (!hasMic && listeningRef.current && activeSessionRef.current) {
          const sess = activeSessionRef.current;
          sess.cancelled = true;
          sess.finalized = true;
          clearRecognitionTimers();
          detachAndAbortRecognition();
          audioFocusRef.current.release("command_capture");
          if (isMountedRef.current) {
            setListening(false);
            setIsPttActive(false);
            setInterimTranscript("");
            setError("Microphone device disconnected.");
            setLifecycleState("error");
            onCommandEndedEmptyRef.current?.("device_disconnected", sess.turnId);
          }
        }
      } catch {}
    };

    document.addEventListener("visibilitychange", handleVisibilityChange);
    if (typeof navigator !== "undefined" && navigator.mediaDevices?.addEventListener) {
      navigator.mediaDevices.addEventListener("devicechange", handleDeviceChange);
    }

    return () => {
      isMountedRef.current = false;
      unsubscribeFocus();
      if (permStatus) {
        permStatus.onchange = null;
      }
      document.removeEventListener("visibilitychange", handleVisibilityChange);
      if (typeof navigator !== "undefined" && navigator.mediaDevices?.removeEventListener) {
        navigator.mediaDevices.removeEventListener("devicechange", handleDeviceChange);
      }
      clearRecognitionTimers();
      stopBargeInMonitor();
      if (activeSessionRef.current) {
        activeSessionRef.current.finalized = true;
        activeSessionRef.current.cancelled = true;
      }
      detachAndAbortRecognition();
      if (speechQueueRef.current) {
        speechQueueRef.current.clear();
      }
      audioFocusRef.current.release();
    };
  }, [clearRecognitionTimers, detachAndAbortRecognition, refreshAudioDevices, stopBargeInMonitor]);

  // Enforce Emergency Stop immediately whenever engaged
  useEffect(() => {
    audioFocusRef.current.setEmergencyLocked(emergencyStopped);
    if (emergencyStopped) {
      clearRecognitionTimers();
      stopBargeInMonitor();
      if (activeSessionRef.current) {
        activeSessionRef.current.finalized = true;
        activeSessionRef.current.cancelled = true;
        activeSessionRef.current = null;
      }
      detachAndAbortRecognition();
      if (speechQueueRef.current) {
        speechQueueRef.current.interrupt();
      }
      setListening(false);
      setSpeaking(false);
      setIsPttActive(false);
      setInterimTranscript("");
      setError("Emergency Stop engaged: Microphone capture and voice output are locked.");
      setLifecycleState("emergency_locked");
    } else {
      setLifecycleState(prev => {
        if (prev === "emergency_locked") {
          setError("");
          return "idle";
        }
        return prev;
      });
    }
  }, [emergencyStopped, clearRecognitionTimers, detachAndAbortRecognition, stopBargeInMonitor]);

  const updateSettings = useCallback((patch: Partial<VoiceSettings>) => {
    setSettings(prev => {
      const next = { ...prev, ...patch };
      try {
        localStorage.setItem("nexora_voice_settings", JSON.stringify(next));
      } catch {}
      return next;
    });
  }, []);

  const finalizeSession = useCallback(
    (sess: ActiveRecognitionSession, reason: string) => {
      if (sess.finalized) return;
      sess.finalized = true;
      clearRecognitionTimers();
      detachAndAbortRecognition();
      audioFocusRef.current.release("command_capture");

      if (!isMountedRef.current) return;

      setListening(false);
      setIsPttActive(false);
      setInterimTranscript("");

      if (sess.cancelled || emergencyRef.current) {
        setLifecycleState(emergencyRef.current ? "emergency_locked" : "idle");
        onCommandEndedEmptyRef.current?.(reason, sess.turnId);
        return;
      }

      const rawCombined = [sess.finalText, sess.interimText]
        .map(s => s.trim())
        .filter(Boolean)
        .join(" ");

      const cleanedResult = sanitizeRecognizedTranscript(rawCombined, {
        confidence: sess.confidence,
        lastAssistantSpokenText: lastSpokenTextRef.current,
        isSpeakerActiveOrRecent: speakingRef.current,
      });

      if (!cleanedResult.accepted) {
        setLifecycleState("idle");
        onCommandEndedEmptyRef.current?.(cleanedResult.reason || reason, sess.turnId);
        return;
      }

      const normalized = normalizeTranscript(cleanedResult.cleanedText);
      if (!normalized) {
        setLifecycleState("idle");
        onCommandEndedEmptyRef.current?.(reason, sess.turnId);
        return;
      }

      // Exact-once submission guard by turnId + duplicate rapid window
      const now = Date.now();
      const duplicateByTurn = submittedTurnsRef.current.has(sess.turnId);
      const duplicateByText =
        !sess.isWakeTriggered &&
        lastFinalTranscriptRef.current.text === normalized &&
        now - lastFinalTranscriptRef.current.time < 1200;

      if (duplicateByTurn || duplicateByText) {
        setLifecycleState("idle");
        onCommandEndedEmptyRef.current?.("duplicate_suppressed", sess.turnId);
        return;
      }

      submittedTurnsRef.current.add(sess.turnId);
      if (submittedTurnsRef.current.size > 100) {
        const oldest = submittedTurnsRef.current.values().next().value;
        if (oldest) submittedTurnsRef.current.delete(oldest);
      }
      lastFinalTranscriptRef.current = { text: normalized, time: now };

      setTranscript(normalized);
      setLifecycleState("processing");
      onFinalTranscriptRef.current?.(normalized, {
        turnId: sess.turnId,
        isWakeTriggered: sess.isWakeTriggered,
        isPtt: sess.isPtt,
        reason,
      });
    },
    [clearRecognitionTimers, detachAndAbortRecognition]
  );

  const stopListening = useCallback(() => {
    const sess = activeSessionRef.current;
    clearRecognitionTimers();
    audioFocusRef.current.release("command_capture");
    if (sess && !sess.finalized) {
      sess.cancelled = true;
      sess.finalized = true;
      detachAndAbortRecognition();
      setListening(false);
      setIsPttActive(false);
      setInterimTranscript("");
      setLifecycleState(prev => (prev === "speaking" ? "speaking" : "idle"));
      onCommandEndedEmptyRef.current?.("manual_stop", sess.turnId);
      return;
    }
    detachAndAbortRecognition();
    setListening(false);
    setIsPttActive(false);
    setInterimTranscript("");
    setLifecycleState(prev => (prev === "speaking" ? "speaking" : "idle"));
  }, [clearRecognitionTimers, detachAndAbortRecognition]);

  /**
   * Barge-in interruption: immediately stops active TTS speech, clears queue,
   * halts barge-in VAD monitor, and marks lifecycle state as interrupted.
   */
  const interrupt = useCallback(() => {
    stopBargeInMonitor();
    audioFocusRef.current.release("tts_playback");
    if (speechQueueRef.current) {
      speechQueueRef.current.interrupt();
    }
    setSpeaking(false);
    setLifecycleState(emergencyRef.current ? "emergency_locked" : "interrupted");
    setTimeout(() => {
      if (isMountedRef.current) {
        setLifecycleState(prev => (prev === "interrupted" ? "idle" : prev));
      }
    }, 300);
  }, [stopBargeInMonitor]);

  const stopSpeaking = useCallback(() => {
    interrupt();
  }, [interrupt]);

  // Run echo-guarded Speech-Onset VAD monitor ONLY while TTS is actively speaking and barge-in is enabled.
  useEffect(() => {
    const cur = settings;
    const canMonitorBargeIn =
      speaking &&
      Boolean(cur.voiceBargeIn ?? true) &&
      !emergencyStopped &&
      !(typeof document !== "undefined" && document.hidden) &&
      typeof navigator !== "undefined" &&
      Boolean(navigator.mediaDevices?.getUserMedia);

    if (!canMonitorBargeIn) {
      stopBargeInMonitor();
      return;
    }

    // Only activate ambient barge-in microphone if user has granted/used mic or hands-free/wake mode is active
    // to honor zero unexpected mic prompts when simply clicking "Listen" manually.
    const userExpectsHandsFreeVoice =
      Boolean(cur.handsFree) || permissionState === "granted";
    if (!userExpectsHandsFreeVoice) {
      return;
    }

    let cancelled = false;
    const vadSens = Math.max(0.2, Math.min(1.0, cur.vadSensitivity ?? 0.7));
    const rmsThreshold = 0.07 - vadSens * 0.032; // range ~0.038..0.064
    const detector = new SpeechOnsetBargeInDetector({
      rmsThreshold,
      snrMarginDb: 11.0 - vadSens * 3.0,
      consecutiveFramesRequired: 3,
      postTtsStartGuardMs: 450,
    });
    detector.markTtsPlaybackStarted(Date.now());
    bargeInDetectorRef.current = detector;

    const startMonitor = async () => {
      try {
        const audioConstraints: MediaTrackConstraints = {
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
        };
        if (cur.deviceId) {
          audioConstraints.deviceId = { ideal: cur.deviceId };
        }
        const stream = await navigator.mediaDevices.getUserMedia({
          audio: audioConstraints,
          video: false,
        });
        if (cancelled || !isMountedRef.current || !speakingRef.current || emergencyRef.current) {
          stream.getTracks().forEach(t => t.stop());
          return;
        }
        bargeInStreamRef.current = stream;

        const AudioCtx = window.AudioContext || (window as any).webkitAudioContext;
        if (!AudioCtx) return;
        const ctx = new AudioCtx();
        if (ctx.state === "suspended") {
          await ctx.resume();
        }
        if (cancelled || !isMountedRef.current || !speakingRef.current || emergencyRef.current) {
          void ctx.close();
          return;
        }
        bargeInAudioCtxRef.current = ctx;

        const src = ctx.createMediaStreamSource(stream);
        bargeInSourceRef.current = src;
        const analyser = ctx.createAnalyser();
        analyser.fftSize = 512;
        src.connect(analyser);

        const timeData = new Float32Array(analyser.fftSize);
        setBargeInActive(true);

        bargeInIntervalRef.current = setInterval(() => {
          if (cancelled || !speakingRef.current || emergencyRef.current) return;
          analyser.getFloatTimeDomainData(timeData);
          let sumSq = 0;
          for (let i = 0; i < timeData.length; i++) {
            sumSq += timeData[i] * timeData[i];
          }
          const rms = Math.sqrt(sumSq / Math.max(1, timeData.length));
          const evalRes = detector.evaluateFrame(rms, Date.now(), {
            emergencyLocked: emergencyRef.current,
            isSpeaking: speakingRef.current,
          });
          if (evalRes.shouldInterrupt) {
            stopBargeInMonitor();
            audioFocusRef.current.preemptForBargeIn();
            interrupt();
            onBargeInDetectedRef.current?.();
          }
        }, 40);
      } catch {
        // Silent degradation: manual button barge-in remains available without disrupting TTS
      }
    };

    void startMonitor();

    return () => {
      cancelled = true;
      stopBargeInMonitor();
    };
  }, [
    speaking,
    settings.voiceBargeIn,
    settings.vadSensitivity,
    settings.handsFree,
    settings.deviceId,
    permissionState,
    emergencyStopped,
    interrupt,
    stopBargeInMonitor,
  ]);

  /**
   * Classical non-streaming speak method (retained for backward compatibility).
   */
  const speak = useCallback(
    (text: string, customLang?: string) => {
      if (emergencyRef.current || !speechQueueRef.current || !text) return false;
      interrupt();

      const cleaned = cleanTextForSpeech(text);
      if (!cleaned) return false;

      lastSpokenTextRef.current = cleaned.slice(-400);
      const sessionId = `speak_${Date.now()}`;
      currentSessionIdRef.current = sessionId;
      speechQueueRef.current.setSession(sessionId);

      const cur = settingsRef.current;
      const vList = voicesRef.current;
      const resolvedLang = resolveLocaleForUtteranceSegment(
        cleaned,
        customLang,
        cur.language || "hi-IN"
      );

      speechQueueRef.current.enqueue({
        id: `utt_${Date.now()}`,
        sessionId,
        text: cleaned,
        language: resolvedLang,
        rate: cur.rate,
        pitch: cur.pitch,
        volume: cur.volume,
        preferredVoiceName: cur.voiceName,
        voicesList: vList,
        autoLocaleSwitch: !customLang,
      });
      return speechQueueRef.current.markStreamComplete(sessionId);
    },
    [interrupt]
  );

  /**
   * Incremental Streaming TTS Feed:
   * Called as SSE tokens arrive from chat stream. Extracts and queues complete sentences
   * as soon as they are ready without waiting for the full response to finish.
   * Accepts optional per-turn `turnLocale` (`hi-IN` | `en-IN` | `en-US`) for Hindi/Hinglish/English.
   */
  const feedStreamingText = useCallback(
    (
      accumulatedReply: string,
      isDone: boolean = false,
      sessionId?: string,
      turnLocale?: string
    ): boolean => {
      const cur = settingsRef.current;
      if (emergencyRef.current || !cur.autoSpeak || !speechQueueRef.current) {
        return false;
      }

      const activeSession = sessionId || currentSessionIdRef.current || `stream_${Date.now()}`;
      if (currentSessionIdRef.current !== activeSession) {
        currentSessionIdRef.current = activeSession;
        speechQueueRef.current.setSession(activeSession);
        streamingIndexRef.current = 0;
      }

      const { sentences, newIndex } = extractReadySentences(
        accumulatedReply,
        streamingIndexRef.current
      );
      streamingIndexRef.current = newIndex;

      const vList = voicesRef.current;
      const sessionLanguage = turnLocale || cur.language || "hi-IN";

      for (const sentence of sentences) {
        lastSpokenTextRef.current = `${lastSpokenTextRef.current} ${sentence}`.trim().slice(-400);
        speechQueueRef.current.enqueue({
          id: `chunk_${Date.now()}_${Math.random()}`,
          sessionId: activeSession,
          text: sentence,
          language: resolveLocaleForUtteranceSegment(sentence, turnLocale, sessionLanguage),
          rate: cur.rate,
          pitch: cur.pitch,
          volume: cur.volume,
          preferredVoiceName: cur.voiceName,
          voicesList: vList,
          autoLocaleSwitch: true,
        });
      }

      if (isDone) {
        if (streamingIndexRef.current < accumulatedReply.length) {
          const tail = accumulatedReply.slice(streamingIndexRef.current).trim();
          const cleanedTail = cleanTextForSpeech(tail);
          if (cleanedTail) {
            lastSpokenTextRef.current = `${lastSpokenTextRef.current} ${cleanedTail}`
              .trim()
              .slice(-400);
            speechQueueRef.current.enqueue({
              id: `tail_${Date.now()}`,
              sessionId: activeSession,
              text: cleanedTail,
              language: resolveLocaleForUtteranceSegment(
                cleanedTail,
                turnLocale,
                sessionLanguage
              ),
              rate: cur.rate,
              pitch: cur.pitch,
              volume: cur.volume,
              preferredVoiceName: cur.voiceName,
              voicesList: vList,
              autoLocaleSwitch: true,
            });
          }
          streamingIndexRef.current = accumulatedReply.length;
        }
        return speechQueueRef.current.markStreamComplete(activeSession);
      }

      return speechQueueRef.current.hasPendingForSession(activeSession);
    },
    []
  );

  const hasPendingTts = useCallback((sessionId: string): boolean => {
    return speechQueueRef.current?.hasPendingForSession(sessionId) ?? false;
  }, []);

  const spawnRecognitionInstance = useCallback(
    (sess: ActiveRecognitionSession) => {
      const Constructor = window.SpeechRecognition || window.webkitSpeechRecognition;
      if (!Constructor) {
        setError(
          "Speech recognition is not supported in this browser. Please use Google Chrome or Microsoft Edge."
        );
        setLifecycleState("error");
        sess.finalized = true;
        onCommandEndedEmptyRef.current?.("unsupported", sess.turnId);
        return;
      }

      detachAndAbortRecognition();

      const instance = new Constructor();
      instance.lang = sess.lang;
      // Use continuous mode for wake-triggered, PTT, and hands-free turns so Chrome doesn't drop mid-pause;
      // deterministic silence timeout decides end-of-utterance.
      instance.continuous = Boolean(
        sess.isWakeTriggered || sess.isPtt || settingsRef.current.handsFree
      );
      instance.interimResults = true;

      instance.onstart = () => {
        if (!isMountedRef.current || activeSessionRef.current !== sess || sess.finalized) return;
        setListening(true);
        setPermissionState(prev => (prev === "unknown" || prev === "prompt" ? "granted" : prev));
        setLifecycleState("listening");
      };

      instance.onresult = (event: any) => {
        if (
          !isMountedRef.current ||
          activeSessionRef.current !== sess ||
          sess.finalized ||
          emergencyRef.current
        ) {
          return;
        }
        setLifecycleState("recognizing");
        sess.networkRetries = 0;

        let finalChunk = "";
        let interim = "";
        let latestConf = sess.confidence;
        for (let i = event.resultIndex; i < event.results.length; i++) {
          const res = event.results[i];
          const textPiece = String(res?.[0]?.transcript || "");
          if (typeof res?.[0]?.confidence === "number" && res[0].confidence > 0) {
            latestConf = res[0].confidence;
          }
          if (res.isFinal) {
            finalChunk += (finalChunk ? " " : "") + textPiece;
          } else {
            interim += textPiece;
          }
        }
        sess.confidence = latestConf;

        if (finalChunk.trim()) {
          sess.finalText = [sess.finalText, finalChunk.trim()].filter(Boolean).join(" ");
          setTranscript(normalizeTranscript(sess.finalText));
        }

        sess.interimText = interim;
        setInterimTranscript(interim);

        // User spoke: clear initial no-speech timeout
        if (noSpeechTimerRef.current) {
          clearTimeout(noSpeechTimerRef.current);
          noSpeechTimerRef.current = null;
        }

        // Reset deterministic end-of-utterance silence timer on ANY speech activity (except active PTT hold)
        if (!sess.isPtt && (finalChunk.trim() || interim.trim())) {
          if (silenceTimerRef.current) {
            clearTimeout(silenceTimerRef.current);
          }
          silenceTimerRef.current = setTimeout(() => {
            if (isMountedRef.current && activeSessionRef.current === sess && !sess.finalized) {
              finalizeSession(sess, "silence_timeout");
            }
          }, sess.silenceTimeoutMs);
        }
      };

      instance.onerror = (event: any) => {
        if (!isMountedRef.current || activeSessionRef.current !== sess || sess.finalized) return;
        const errType = event?.error || "recognition_error";

        if (errType === "no-speech") {
          if (!sess.isWakeTriggered && !settingsRef.current.handsFree && !sess.finalText && !sess.interimText) {
            setError("No speech was detected. Please try speaking again.");
          }
          return;
        }

        if (errType === "aborted") {
          return;
        }

        const recovery = classifySpeechErrorForRecovery(errType, sess.networkRetries, 2);
        if (recovery.fatalForPermission) {
          setPermissionState("denied");
        }
        if (recovery.shouldRetry) {
          sess.networkRetries += 1;
          setError(recovery.userMessage);
          if (networkRetryTimerRef.current) {
            clearTimeout(networkRetryTimerRef.current);
          }
          networkRetryTimerRef.current = setTimeout(() => {
            if (
              isMountedRef.current &&
              activeSessionRef.current === sess &&
              !sess.finalized &&
              !emergencyRef.current
            ) {
              spawnRecognitionInstance(sess);
            }
          }, recovery.delayMs);
          return;
        }

        setError(recovery.userMessage || `Speech recognition error: ${errType}`);
        sess.cancelled = true;
        sess.finalized = true;
        clearRecognitionTimers();
        detachAndAbortRecognition();
        audioFocusRef.current.release("command_capture");
        setListening(false);
        setIsPttActive(false);
        setLifecycleState(emergencyRef.current ? "emergency_locked" : "error");
        onCommandEndedEmptyRef.current?.(
          recovery.fatalForPermission ? "permission_denied" : errType === "audio-capture" ? "audio_capture" : `recognition_error:${errType}`,
          sess.turnId
        );
      };

      instance.onend = () => {
        if (!isMountedRef.current || activeSessionRef.current !== sess || sess.finalized) return;

        // If a bounded network retry timer is pending, do not finalize prematurely
        if (networkRetryTimerRef.current) {
          return;
        }

        // If we already captured spoken words, finalize and submit exactly once
        if (sess.finalText.trim() || sess.interimText.trim()) {
          finalizeSession(sess, "recognition_end");
          return;
        }

        // Unexpected onend with empty speech: allow bounded safe restart in wake/hands-free window
        const withinWindow = Date.now() - sess.startedAt < 7500;
        const canRestart =
          (sess.isWakeTriggered || settingsRef.current.handsFree) &&
          !sess.isPtt &&
          withinWindow &&
          !emergencyRef.current &&
          !(typeof document !== "undefined" && document.hidden) &&
          (canRestartCommandRef.current
            ? canRestartCommandRef.current(sess.turnId)
            : sess.restartCount < 2);

        if (canRestart) {
          sess.restartCount += 1;
          spawnRecognitionInstance(sess);
          return;
        }

        finalizeSession(sess, "no_speech_end");
      };

      recognitionRef.current = instance;
      try {
        instance.start();
      } catch (e: any) {
        setError(e?.message || "Failed to start speech recognition.");
        sess.cancelled = true;
        sess.finalized = true;
        clearRecognitionTimers();
        detachAndAbortRecognition();
        audioFocusRef.current.release("command_capture");
        setListening(false);
        setIsPttActive(false);
        setLifecycleState("error");
        onCommandEndedEmptyRef.current?.("start_failed", sess.turnId);
      }
    },
    [clearRecognitionTimers, detachAndAbortRecognition, finalizeSession]
  );

  const startListening = useCallback(
    (customLang?: string, sessionOpts?: StartListeningSessionOptions) => {
      if (emergencyRef.current) {
        setError("Voice input is locked while Emergency Stop is engaged.");
        setLifecycleState("emergency_locked");
        return false;
      }

      if (typeof document !== "undefined" && document.hidden) {
        setLifecycleState("paused");
        return false;
      }

      const Constructor = window.SpeechRecognition || window.webkitSpeechRecognition;
      if (!Constructor) {
        setError(
          "Speech recognition is not supported in this browser. Please use Google Chrome or Microsoft Edge."
        );
        setLifecycleState("error");
        if (sessionOpts?.turnId) {
          onCommandEndedEmptyRef.current?.("unsupported", sessionOpts.turnId);
        }
        return false;
      }

      // If assistant was speaking, interrupt immediately (barge-in)
      if (speakingRef.current) {
        interrupt();
      }

      audioFocusRef.current.acquire("command_capture");

      // Cancel any stale active recognition session cleanly before starting new one
      if (activeSessionRef.current && !activeSessionRef.current.finalized) {
        activeSessionRef.current.cancelled = true;
        activeSessionRef.current.finalized = true;
      }
      clearRecognitionTimers();
      detachAndAbortRecognition();

      setError("");
      setTranscript("");
      setInterimTranscript("");
      setLifecycleState("requesting_permission");
      void refreshAudioDevices();

      const configuredSilence =
        sessionOpts?.silenceTimeoutMs ?? settingsRef.current.silenceTimeoutMs ?? 1800;

      const newSession: ActiveRecognitionSession = {
        turnId:
          sessionOpts?.turnId ||
          `turn_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`,
        isWakeTriggered: Boolean(sessionOpts?.isWakeTriggered),
        isPtt: Boolean(sessionOpts?.isPtt),
        silenceTimeoutMs: Math.max(800, Math.min(6000, configuredSilence)),
        lang: customLang || settingsRef.current.language || "hi-IN",
        finalText: "",
        interimText: "",
        confidence: 1.0,
        finalized: false,
        cancelled: false,
        restartCount: 0,
        networkRetries: 0,
        startedAt: Date.now(),
      };
      activeSessionRef.current = newSession;

      // Bounded overall no-speech safety timeout for wake-triggered command capture
      if (newSession.isWakeTriggered) {
        noSpeechTimerRef.current = setTimeout(() => {
          if (
            isMountedRef.current &&
            activeSessionRef.current === newSession &&
            !newSession.finalized &&
            !newSession.finalText.trim() &&
            !newSession.interimText.trim()
          ) {
            finalizeSession(newSession, "no_speech_timeout");
          }
        }, 8500);
      }

      spawnRecognitionInstance(newSession);
      return true;
    },
    [
      clearRecognitionTimers,
      detachAndAbortRecognition,
      finalizeSession,
      interrupt,
      refreshAudioDevices,
      spawnRecognitionInstance,
    ]
  );

  // Push-To-Talk handlers: capture while held, submit cleanly on release
  const startPtt = useCallback((turnId?: string) => {
    if (emergencyRef.current) {
      setError("Push-to-Talk is locked while Emergency Stop is engaged.");
      setLifecycleState("emergency_locked");
      return;
    }
    setIsPttActive(true);
    startListening(undefined, { isPtt: true, turnId });
  }, [startListening]);

  const stopPtt = useCallback(() => {
    setIsPttActive(false);
    const sess = activeSessionRef.current;
    if (sess && !sess.finalized) {
      finalizeSession(sess, "ptt_release");
    } else {
      stopListening();
    }
  }, [finalizeSession, stopListening]);

  return {
    lifecycleState,
    supported,
    ttsSupported,
    listening,
    speaking,
    transcript,
    interimTranscript,
    error,
    voices,
    audioInputDevices,
    audioFocusOwner,
    bargeInActive,
    settings,
    isPttActive,
    permissionState,
    emergencyLocked: emergencyStopped,
    updateSettings,
    refreshAudioDevices,
    start: startListening,
    stop: stopListening,
    startPtt,
    stopPtt,
    speak,
    stopSpeaking,
    interrupt,
    feedStreamingText,
    hasPendingTts,
  };
}

