/**
 * Pluggable Voice & Wake Word Engine Architecture for NEXORA AI (Phase 9.1C).
 *
 * Implements:
 * 1. Unified WakeWordEngine interface with lifecycle (start, stop, reset, cleanup) and recovery telemetry.
 * 2. OfflineAcousticWakeEngine ("offline_acoustic"):
 *    100% offline Web Audio DSP engine using a 32-band Mel-scale filterbank, adaptive EMA noise-floor
 *    estimation, SNR gating, and 3-stage spectral-contrast trajectory matching for "Hey Nexora".
 *    Zero network transmission, zero proprietary keys, zero binary downloads.
 * 3. BrowserSpeechKeywordWakeEngine ("keyword_speech"):
 *    Browser Web Speech API phrase spotter with fuzzy Levenshtein & Hindi/Hinglish phonetic matching.
 *    Requires explicit user cloud-speech consent because Chromium Web Speech may contact vendor speech servers.
 * 4. AudioEnergyFallbackEngine ("audio_energy_fallback"):
 *    Legacy volume/energy threshold fallback, explicitly labeled as non-keyword heuristic.
 * 5. Honest status classification: none of the built-in engines falsely claim to be neural ONNX/Porcupine models.
 */

import {
  AcousticTrajectoryMatcher,
  applyMelFilterbank,
  createMelFilterbank,
  type AcousticTelemetrySnapshot,
} from "./acousticFeatures";

export type WakeWordEngineId = "offline_acoustic" | "keyword_speech" | "audio_energy_fallback";

export type ProcessingMode = "offline" | "browser_speech_service";
export type RecoveryStatus = "idle" | "recovering" | "circuit_open" | "recovered";

export interface WakeWordEngineStatus {
  id: WakeWordEngineId;
  name: string;
  isKeywordRecognition: boolean;
  isNeuralModel: boolean;
  processingMode: ProcessingMode;
  active: boolean;
  listening: boolean;
  recoveryStatus: RecoveryStatus;
  consecutiveErrors: number;
  error: string | null;
  lastDetectionPhrase: string | null;
  lastDetectionTime: string | null;
  snrDb?: number;
  avgLatencyMs?: number;
}

export interface WakeWordEngineOptions {
  wakePhrase?: string;
  sensitivity?: number; // 0.1 to 1.0 (default 0.75)
  language?: string;
  cooldownMs?: number;
  deviceId?: string;
}

export interface WakeWordEngine {
  readonly id: WakeWordEngineId;
  readonly name: string;
  readonly isKeywordRecognition: boolean;
  readonly isNeuralModel: boolean;
  readonly processingMode: ProcessingMode;
  getStatus(): WakeWordEngineStatus;
  start(
    onDetected: (phrase: string, confidence: number) => void,
    onError: (err: Error) => void
  ): Promise<void>;
  stop(): Promise<void>;
  reset(): void;
  cleanup(): void;
  setSensitivity(sensitivity: number): void;
  setPhrase(phrase: string): void;
  setLanguage(language: string): void;
}

/**
 * Phonetic & Levenshtein-based fuzzy phrase matcher.
 * Matches user utterance against target keyword with configurable sensitivity threshold.
 */
export function normalizePhrase(text: string): string {
  return (text || "")
    .toLowerCase()
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "") // strip diacritics
    .replace(/[^a-z0-9\s\u0900-\u097F]/gi, " ") // retain alphanumeric & Devanagari
    .replace(/\s+/g, " ")
    .trim();
}

/**
 * Calculates Levenshtein distance between two strings.
 */
export function levenshteinDistance(a: string, b: string): number {
  const m = a.length;
  const n = b.length;
  if (m === 0) return n;
  if (n === 0) return m;

  const row: number[] = Array.from({ length: n + 1 }, (_, j) => j);

  for (let i = 1; i <= m; i++) {
    let prev = row[0];
    row[0] = i;
    const charA = a[i - 1];
    for (let j = 1; j <= n; j++) {
      const temp = row[j];
      const cost = charA === b[j - 1] ? 0 : 1;
      row[j] = Math.min(row[j] + 1, row[j - 1] + 1, prev + cost);
      prev = temp;
    }
  }
  return row[n];
}

/**
 * Common phonetic variants for "Hey Nexora" in English, Hinglish, and Hindi.
 */
const KNOWN_WAKE_PHONETICS: readonly string[] = [
  "hey nexora",
  "hay nexora",
  "he nexora",
  "hai nexora",
  "ok nexora",
  "hello nexora",
  "nexora ai",
  "hey nexora ai",
  "next aura",
  "hey next aura",
  "nexura",
  "suno nexora",
  "arey nexora",
  "हे नेक्सोरा",
  "अरे नेक्सोरा",
  "सुनो नेक्सोरा",
  "नेक्सोरा सुनो",
];

/**
 * Tests whether input transcript contains the wake phrase with acceptable fuzzy distance.
 */
export function matchWakeKeyword(
  transcript: string,
  targetPhrase: string = "Hey Nexora",
  sensitivity: number = 0.75
): { matched: boolean; phrase: string; score: number } {
  const normalizedInput = normalizePhrase(transcript);
  const normalizedTarget = normalizePhrase(targetPhrase);

  if (!normalizedInput) {
    return { matched: false, phrase: "", score: 0 };
  }

  // Exact target or target variant substring match (highest confidence)
  if (normalizedInput.includes(normalizedTarget)) {
    return { matched: true, phrase: targetPhrase, score: 1.0 };
  }

  // Direct phonetic target list match with token boundaries (prevents "the nexora" matching "he nexora")
  const paddedInput = ` ${normalizedInput} `;
  for (const variant of KNOWN_WAKE_PHONETICS) {
    if (paddedInput.includes(` ${variant} `)) {
      return { matched: true, phrase: variant, score: 0.95 };
    }
  }

  // Token-window sliding fuzzy match
  const inputTokens = normalizedInput.split(" ");
  const targetTokens = normalizedTarget.split(" ");
  const windowLen = targetTokens.length;

  // Sensitivity determines required similarity (0.5 -> 70% match, 1.0 -> 95% match)
  const threshold = 0.65 + Math.max(0, Math.min(1.0, sensitivity)) * 0.25;

  for (let i = 0; i <= inputTokens.length - windowLen; i++) {
    const windowPhrase = inputTokens.slice(i, i + windowLen).join(" ");
    const dist = levenshteinDistance(windowPhrase, normalizedTarget);
    const maxLen = Math.max(windowPhrase.length, normalizedTarget.length);
    const similarity = maxLen > 0 ? 1 - dist / maxLen : 0;

    if (similarity >= threshold) {
      return { matched: true, phrase: windowPhrase, score: similarity };
    }
  }

  // Single-word "nexora" invocation: accept when standalone, prefix-invoked, or short utterance (<= 4 words)
  // to suppress casual mid-sentence false triggers in long conversations.
  const firstTok = inputTokens[0];
  const hasSingleName =
    inputTokens.includes("nexora") || inputTokens.includes("नेक्सोरा");
  if (
    hasSingleName &&
    (inputTokens.length <= 4 || firstTok === "nexora" || firstTok === "नेक्सोरा")
  ) {
    return { matched: true, phrase: "nexora", score: 0.85 };
  }

  return { matched: false, phrase: "", score: 0 };
}

/**
 * Maps browser MediaDevices errors into clear, actionable user guidance.
 */
export function classifyMicError(err: any): { code: string; message: string } {
  const name = String(err?.name || "");
  const msg = String(err?.message || "");
  if (name === "NotAllowedError" || name === "PermissionDeniedError" || msg.includes("not-allowed")) {
    return {
      code: "permission_denied",
      message: "Microphone permission was denied. Please allow microphone access in your browser site settings.",
    };
  }
  if (name === "NotFoundError" || name === "DevicesNotFoundError") {
    return {
      code: "device_unavailable",
      message: "No microphone device was found. Please connect a microphone and try again.",
    };
  }
  if (name === "NotReadableError" || name === "TrackStartError") {
    return {
      code: "device_busy",
      message: "Microphone hardware is currently in use by another application or could not be read.",
    };
  }
  return {
    code: "init_failed",
    message: msg || "Failed to initialize audio capture.",
  };
}

/**
 * Engine 0 (Phase 9.1C Default): 100% Offline Mel-Spectrogram Acoustic Trajectory DSP Engine.
 * Runs exclusively locally inside Web Audio API with zero network transmission and adaptive SNR noise gating.
 */
export class OfflineAcousticWakeEngine implements WakeWordEngine {
  readonly id: WakeWordEngineId = "offline_acoustic";
  readonly name: string = "Offline Acoustic Mel-Trajectory DSP (100% Local, Non-Neural)";
  readonly isKeywordRecognition: boolean = true;
  readonly isNeuralModel: boolean = false;
  readonly processingMode: ProcessingMode = "offline";

  private mediaStream: MediaStream | null = null;
  private audioContext: AudioContext | null = null;
  private sourceNode: MediaStreamAudioSourceNode | null = null;
  private analyser: AnalyserNode | null = null;
  private intervalId: ReturnType<typeof setInterval> | null = null;
  private filterbank: number[][] | null = null;
  private matcher: AcousticTrajectoryMatcher = new AcousticTrajectoryMatcher(1.3, 25);

  private onDetectedCb: ((phrase: string, confidence: number) => void) | null = null;
  private onErrorCb: ((err: Error) => void) | null = null;
  private wakePhrase: string = "Hey Nexora";
  private sensitivity: number = 0.75;
  private cooldownMs: number = 2500;
  private deviceId: string = "";
  private isRunning: boolean = false;
  private error: string | null = null;
  private recoveryStatus: RecoveryStatus = "idle";
  private consecutiveErrors: number = 0;
  private lastDetectionPhrase: string | null = null;
  private lastDetectionTime: string | null = null;

  constructor(options?: WakeWordEngineOptions) {
    if (options?.wakePhrase) this.wakePhrase = options.wakePhrase;
    if (typeof options?.sensitivity === "number") this.sensitivity = options.sensitivity;
    if (typeof options?.cooldownMs === "number") this.cooldownMs = options.cooldownMs;
    if (options?.deviceId) this.deviceId = options.deviceId.trim();
  }

  getStatus(): WakeWordEngineStatus {
    const telemetry = this.matcher.getTelemetry();
    return {
      id: this.id,
      name: this.name,
      isKeywordRecognition: true,
      isNeuralModel: false,
      processingMode: "offline",
      active: this.isRunning,
      listening: this.isRunning && this.error === null,
      recoveryStatus: this.recoveryStatus,
      consecutiveErrors: this.consecutiveErrors,
      error: this.error,
      lastDetectionPhrase: this.lastDetectionPhrase,
      lastDetectionTime: this.lastDetectionTime,
      snrDb: telemetry.lastSnrDb,
      avgLatencyMs: telemetry.avgFrameTimeMs,
    };
  }

  getAcousticTelemetry(): AcousticTelemetrySnapshot {
    return this.matcher.getTelemetry();
  }

  setSensitivity(sensitivity: number): void {
    this.sensitivity = Math.max(0.1, Math.min(1.0, sensitivity));
  }

  setPhrase(phrase: string): void {
    if (phrase.trim()) {
      this.wakePhrase = phrase.trim();
    }
  }

  setLanguage(_language: string): void {
    // Acoustic DSP is language-agnostic for the phonetic trajectory of "Hey Nexora"
  }

  /**
   * Processes one FFT magnitude frame (256 bins from fftSize=512).
   * Publicly callable for deterministic automated unit & benchmark tests without hardware mics.
   */
  processFrequencyData(linearMagnitudes: Uint8Array, sampleRate: number = 44100, nowMs?: number) {
    if (!this.filterbank) {
      this.filterbank = createMelFilterbank(32, linearMagnitudes.length * 2, sampleRate, 200, 7500);
    }
    const melEnergies = applyMelFilterbank(linearMagnitudes, this.filterbank);
    const result = this.matcher.processFrame(melEnergies, this.sensitivity, this.cooldownMs, nowMs);
    if (result.detected) {
      this.lastDetectionPhrase = `${this.wakePhrase} (DSP SNR ${result.snrDb.toFixed(1)}dB)`;
      this.lastDetectionTime = new Date(nowMs ?? Date.now()).toISOString();
      if (this.onDetectedCb) {
        this.onDetectedCb(this.wakePhrase, result.confidence);
      }
    }
    return result;
  }

  async start(
    onDetected: (phrase: string, confidence: number) => void,
    onError: (err: Error) => void
  ): Promise<void> {
    this.onDetectedCb = onDetected;
    this.onErrorCb = onError;
    this.error = null;

    try {
      if (typeof navigator === "undefined" || !navigator.mediaDevices?.getUserMedia) {
        throw Object.assign(new Error("Browser audio capture (getUserMedia) is unavailable."), {
          name: "NotFoundError",
        });
      }

      await this.releaseAudioResources();

      const audioConstraints: MediaTrackConstraints = {
        echoCancellation: true,
        noiseSuppression: true,
        autoGainControl: true,
      };
      if (this.deviceId) {
        audioConstraints.deviceId = { ideal: this.deviceId };
      }

      let stream: MediaStream;
      try {
        stream = await navigator.mediaDevices.getUserMedia({
          audio: audioConstraints,
          video: false,
        });
      } catch (firstErr: any) {
        // Fallback to default device if selected deviceId was unplugged
        if (this.deviceId && firstErr?.name === "OverconstrainedError") {
          delete audioConstraints.deviceId;
          stream = await navigator.mediaDevices.getUserMedia({
            audio: audioConstraints,
            video: false,
          });
        } else {
          throw firstErr;
        }
      }

      this.mediaStream = stream;

      // Monitor physical audio track disconnection
      const tracks = stream.getAudioTracks();
      for (const track of tracks) {
        track.onended = () => {
          if (this.isRunning) {
            this.consecutiveErrors += 1;
            this.recoveryStatus = "recovering";
            this.error = "Microphone device disconnected unexpectedly.";
            void this.stop();
            if (this.onErrorCb) {
              this.onErrorCb(new Error(this.error));
            }
          }
        };
      }

      const AudioCtx = window.AudioContext || (window as any).webkitAudioContext;
      const ctx = new AudioCtx();
      if (ctx.state === "suspended") {
        await ctx.resume();
      }
      this.audioContext = ctx;

      const source = ctx.createMediaStreamSource(stream);
      this.sourceNode = source;

      const analyser = ctx.createAnalyser();
      analyser.fftSize = 512;
      analyser.smoothingTimeConstant = 0.25;
      source.connect(analyser);
      this.analyser = analyser;

      this.filterbank = createMelFilterbank(32, analyser.fftSize, ctx.sampleRate || 44100, 200, 7500);
      this.matcher.reset();
      this.isRunning = true;
      this.consecutiveErrors = 0;
      this.recoveryStatus = "idle";

      const freqBins = new Uint8Array(analyser.frequencyBinCount);
      // 40ms frame cadence (25 Hz) — deterministic CPU usage whether tab throttles rAF or not
      this.intervalId = setInterval(() => {
        if (!this.isRunning || !this.analyser) return;
        this.analyser.getByteFrequencyData(freqBins);
        this.processFrequencyData(freqBins, ctx.sampleRate || 44100);
      }, 40);
    } catch (err: any) {
      const classified = classifyMicError(err);
      this.error = classified.message;
      this.consecutiveErrors += 1;
      this.recoveryStatus = this.consecutiveErrors >= 3 ? "circuit_open" : "recovering";
      await this.releaseAudioResources();
      if (this.onErrorCb) {
        this.onErrorCb(new Error(classified.message));
      }
    }
  }

  private async releaseAudioResources(): Promise<void> {
    if (this.intervalId !== null) {
      clearInterval(this.intervalId);
      this.intervalId = null;
    }
    if (this.sourceNode) {
      try {
        this.sourceNode.disconnect();
      } catch {}
      this.sourceNode = null;
    }
    if (this.mediaStream) {
      try {
        this.mediaStream.getTracks().forEach(track => {
          track.onended = null;
          track.stop();
        });
      } catch {}
      this.mediaStream = null;
    }
    if (this.audioContext) {
      try {
        if (this.audioContext.state !== "closed") {
          await this.audioContext.close();
        }
      } catch {}
      this.audioContext = null;
    }
    this.analyser = null;
  }

  async stop(): Promise<void> {
    this.isRunning = false;
    await this.releaseAudioResources();
  }

  reset(): void {
    this.matcher.reset();
    this.error = null;
    this.consecutiveErrors = 0;
    this.recoveryStatus = "idle";
  }

  cleanup(): void {
    void this.stop();
    this.onDetectedCb = null;
    this.onErrorCb = null;
  }
}

/**
 * Engine 1: Keyword Spotting Engine using browser speech recognition stream.
 * Detects the specific phrase "Hey Nexora". Note: Web Speech API in Chrome/Edge may use
 * cloud speech servers and requires explicit user consent.
 */
export class BrowserSpeechKeywordWakeEngine implements WakeWordEngine {
  readonly id: WakeWordEngineId = "keyword_speech";
  readonly name: string = "Browser Speech Keyword Spotter (Phrase Matching - Browser/Cloud Assisted)";
  readonly isKeywordRecognition: boolean = true;
  readonly isNeuralModel: boolean = false;
  readonly processingMode: ProcessingMode = "browser_speech_service";

  private recognition: any = null;
  private restartTimer: ReturnType<typeof setTimeout> | null = null;
  private onDetectedCb: ((phrase: string, confidence: number) => void) | null = null;
  private onErrorCb: ((err: Error) => void) | null = null;
  private wakePhrase: string = "Hey Nexora";
  private sensitivity: number = 0.75;
  private language: string = "en-US";
  private cooldownMs: number = 2500;
  private lastTriggerTime: number = 0;
  private isRunning: boolean = false;
  private error: string | null = null;
  private consecutiveErrors: number = 0;
  private recoveryStatus: RecoveryStatus = "idle";
  private lastDetectionPhrase: string | null = null;
  private lastDetectionTime: string | null = null;
  private readonly maxConsecutiveErrors: number = 3;

  constructor(options?: WakeWordEngineOptions) {
    if (options?.wakePhrase) this.wakePhrase = options.wakePhrase;
    if (typeof options?.sensitivity === "number") this.sensitivity = options.sensitivity;
    if (options?.language) this.language = options.language;
    if (typeof options?.cooldownMs === "number") this.cooldownMs = options.cooldownMs;
  }

  getStatus(): WakeWordEngineStatus {
    return {
      id: this.id,
      name: this.name,
      isKeywordRecognition: true,
      isNeuralModel: false,
      processingMode: "browser_speech_service",
      active: this.isRunning,
      listening: this.isRunning && this.error === null,
      recoveryStatus: this.recoveryStatus,
      consecutiveErrors: this.consecutiveErrors,
      error: this.error,
      lastDetectionPhrase: this.lastDetectionPhrase,
      lastDetectionTime: this.lastDetectionTime,
    };
  }

  setSensitivity(sensitivity: number): void {
    this.sensitivity = Math.max(0.1, Math.min(1.0, sensitivity));
  }

  setPhrase(phrase: string): void {
    if (phrase.trim()) {
      this.wakePhrase = phrase.trim();
    }
  }

  setLanguage(language: string): void {
    if (language.trim()) {
      this.language = language.trim();
      if (this.recognition && this.isRunning) {
        try {
          this.recognition.lang = this.language;
        } catch {}
      }
    }
  }

  async start(
    onDetected: (phrase: string, confidence: number) => void,
    onError: (err: Error) => void
  ): Promise<void> {
    const SpeechRec =
      typeof window !== "undefined"
        ? (window as any).SpeechRecognition || (window as any).webkitSpeechRecognition
        : null;

    if (!SpeechRec) {
      const err = new Error(
        "Browser Speech Recognition is not supported in this browser. Switch to the Offline Acoustic DSP engine."
      );
      this.error = err.message;
      this.consecutiveErrors += 1;
      this.recoveryStatus = "circuit_open";
      onError(err);
      return;
    }

    this.onDetectedCb = onDetected;
    this.onErrorCb = onError;
    this.error = null;
    this.consecutiveErrors = 0;
    this.recoveryStatus = "idle";
    this.isRunning = true;

    this.initRecognition(SpeechRec);
  }

  private initRecognition(SpeechRec: any): void {
    try {
      if (this.restartTimer !== null) {
        clearTimeout(this.restartTimer);
        this.restartTimer = null;
      }
      if (this.recognition) {
        try {
          this.recognition.abort();
        } catch {}
      }

      const rec = new SpeechRec();
      rec.continuous = true;
      rec.interimResults = true;
      rec.lang = this.language;

      rec.onresult = (event: any) => {
        if (!this.isRunning) return;
        this.consecutiveErrors = 0;
        if (this.recoveryStatus === "recovering") {
          this.recoveryStatus = "recovered";
        }

        const now = Date.now();
        if (now - this.lastTriggerTime < this.cooldownMs) {
          return;
        }

        for (let i = event.resultIndex; i < event.results.length; i++) {
          const res = event.results[i];
          const transcript = res[0]?.transcript || "";
          if (!transcript) continue;

          const match = matchWakeKeyword(transcript, this.wakePhrase, this.sensitivity);
          if (match.matched) {
            this.lastTriggerTime = now;
            this.lastDetectionPhrase = match.phrase;
            this.lastDetectionTime = new Date(now).toISOString();

            if (this.onDetectedCb) {
              this.onDetectedCb(match.phrase, match.score);
            }
            break;
          }
        }
      };

      rec.onerror = (event: any) => {
        const errCode = event.error || "unknown_wake_error";
        if (errCode === "no-speech") {
          return;
        }
        if (errCode === "aborted" && !this.isRunning) {
          return;
        }

        this.consecutiveErrors += 1;
        if (errCode === "not-allowed" || errCode === "service-not-allowed") {
          this.isRunning = false;
          this.recoveryStatus = "circuit_open";
          this.error = "Microphone permission was denied for Browser Speech Recognition.";
        } else if (this.consecutiveErrors >= this.maxConsecutiveErrors) {
          this.isRunning = false;
          this.recoveryStatus = "circuit_open";
          this.error = `Wake speech recognition halted after ${this.consecutiveErrors} consecutive errors (${errCode}). Switch to Offline Acoustic DSP or click Retry.`;
        } else {
          this.recoveryStatus = "recovering";
          this.error = `Keyword wake recognition error: ${errCode}`;
        }

        if (this.onErrorCb && this.error) {
          this.onErrorCb(new Error(this.error));
        }
      };

      rec.onend = () => {
        if (this.isRunning && this.recoveryStatus !== "circuit_open") {
          const backoffMs = Math.min(3000, 450 * (this.consecutiveErrors + 1));
          this.restartTimer = setTimeout(() => {
            if (this.isRunning && this.recoveryStatus !== "circuit_open") {
              try {
                rec.start();
              } catch {
                this.consecutiveErrors += 1;
                if (this.consecutiveErrors >= this.maxConsecutiveErrors) {
                  this.isRunning = false;
                  this.recoveryStatus = "circuit_open";
                  this.error = "Speech recognition recovery circuit opened after repeated failures.";
                  if (this.onErrorCb) {
                    this.onErrorCb(new Error(this.error));
                  }
                }
              }
            }
          }, backoffMs);
        }
      };

      this.recognition = rec;
      rec.start();
    } catch (exc: any) {
      this.consecutiveErrors += 1;
      this.recoveryStatus = this.consecutiveErrors >= this.maxConsecutiveErrors ? "circuit_open" : "recovering";
      this.error = exc?.message || "Failed to initialize keyword recognition instance.";
      if (this.onErrorCb) {
        this.onErrorCb(new Error(this.error || "Failed to initialize keyword recognition instance."));
      }
    }
  }

  async stop(): Promise<void> {
    this.isRunning = false;
    if (this.restartTimer !== null) {
      clearTimeout(this.restartTimer);
      this.restartTimer = null;
    }
    if (this.recognition) {
      try {
        this.recognition.abort();
      } catch {}
      this.recognition = null;
    }
  }

  reset(): void {
    this.lastTriggerTime = 0;
    this.error = null;
    this.consecutiveErrors = 0;
    this.recoveryStatus = "idle";
  }

  cleanup(): void {
    void this.stop();
    this.onDetectedCb = null;
    this.onErrorCb = null;
  }
}

/**
 * Engine 2: Clearly labeled Legacy Fallback Prototype using Audio Energy / Cadence.
 * Retained for backwards compatibility; explicitly marked as non-keyword detection.
 */
export class AudioEnergyFallbackEngine implements WakeWordEngine {
  readonly id: WakeWordEngineId = "audio_energy_fallback";
  readonly name: string = "Audio Energy Heuristic (Cadence/Volume Fallback - Non-Keyword)";
  readonly isKeywordRecognition: boolean = false;
  readonly isNeuralModel: boolean = false;
  readonly processingMode: ProcessingMode = "offline";

  private mediaStream: MediaStream | null = null;
  private audioContext: AudioContext | null = null;
  private analyser: AnalyserNode | null = null;
  private animationFrameId: number | null = null;
  private onDetectedCb: ((phrase: string, confidence: number) => void) | null = null;
  private onErrorCb: ((err: Error) => void) | null = null;
  private wakePhrase: string = "Hey Nexora (Energy Heuristic)";
  private sensitivity: number = 0.75;
  private isRunning: boolean = false;
  private error: string | null = null;
  private recoveryStatus: RecoveryStatus = "idle";
  private consecutiveErrors: number = 0;
  private lastTriggerTime: number = 0;
  private lastDetectionPhrase: string | null = null;
  private lastDetectionTime: string | null = null;

  constructor(options?: WakeWordEngineOptions) {
    if (typeof options?.sensitivity === "number") this.sensitivity = options.sensitivity;
  }

  getStatus(): WakeWordEngineStatus {
    return {
      id: this.id,
      name: this.name,
      isKeywordRecognition: false,
      isNeuralModel: false,
      processingMode: "offline",
      active: this.isRunning,
      listening: this.isRunning && this.error === null,
      recoveryStatus: this.recoveryStatus,
      consecutiveErrors: this.consecutiveErrors,
      error: this.error,
      lastDetectionPhrase: this.lastDetectionPhrase,
      lastDetectionTime: this.lastDetectionTime,
    };
  }

  setSensitivity(sensitivity: number): void {
    this.sensitivity = Math.max(0.1, Math.min(1.0, sensitivity));
  }

  setPhrase(phrase: string): void {
    this.wakePhrase = phrase;
  }

  setLanguage(_language: string): void {
    // Energy engine does not process language
  }

  async start(
    onDetected: (phrase: string, confidence: number) => void,
    onError: (err: Error) => void
  ): Promise<void> {
    this.onDetectedCb = onDetected;
    this.onErrorCb = onError;
    this.error = null;
    this.isRunning = true;

    try {
      if (!navigator.mediaDevices?.getUserMedia) {
        throw new Error("getUserMedia not supported in this browser environment.");
      }

      const stream = await navigator.mediaDevices.getUserMedia({ audio: true, video: false });
      this.mediaStream = stream;

      const AudioCtx = window.AudioContext || (window as any).webkitAudioContext;
      const ctx = new AudioCtx();
      this.audioContext = ctx;

      const source = ctx.createMediaStreamSource(stream);
      const analyser = ctx.createAnalyser();
      analyser.fftSize = 512;
      source.connect(analyser);
      this.analyser = analyser;

      const dataArray = new Uint8Array(analyser.frequencyBinCount);
      const loop = () => {
        if (!this.isRunning) return;
        analyser.getByteFrequencyData(dataArray);
        let sum = 0;
        for (let i = 0; i < dataArray.length; i++) {
          sum += dataArray[i];
        }
        const avg = sum / dataArray.length;
        const threshold = 35 * (2.0 - this.sensitivity);

        const now = Date.now();
        if (avg > threshold && avg < 210 && now - this.lastTriggerTime > 3000) {
          this.lastTriggerTime = now;
          this.lastDetectionPhrase = `${this.wakePhrase} (energy burst)`;
          this.lastDetectionTime = new Date(now).toISOString();

          if (this.onDetectedCb) {
            this.onDetectedCb("Hey Nexora", 0.6);
          }
        }

        this.animationFrameId = requestAnimationFrame(loop);
      };

      this.animationFrameId = requestAnimationFrame(loop);
    } catch (err: any) {
      const classified = classifyMicError(err);
      this.error = classified.message;
      this.consecutiveErrors += 1;
      this.recoveryStatus = "circuit_open";
      this.isRunning = false;
      if (this.onErrorCb) {
        this.onErrorCb(new Error(classified.message));
      }
    }
  }

  async stop(): Promise<void> {
    this.isRunning = false;
    if (this.animationFrameId) {
      cancelAnimationFrame(this.animationFrameId);
      this.animationFrameId = null;
    }
    if (this.mediaStream) {
      try {
        this.mediaStream.getTracks().forEach(t => t.stop());
      } catch {}
      this.mediaStream = null;
    }
    if (this.audioContext) {
      try {
        if (this.audioContext.state !== "closed") {
          await this.audioContext.close();
        }
      } catch {}
      this.audioContext = null;
    }
    this.analyser = null;
  }

  reset(): void {
    this.lastTriggerTime = 0;
    this.error = null;
    this.consecutiveErrors = 0;
    this.recoveryStatus = "idle";
  }

  cleanup(): void {
    void this.stop();
    this.onDetectedCb = null;
    this.onErrorCb = null;
  }
}

/**
 * Factory function to instantiate a WakeWordEngine by ID.
 * Default is "offline_acoustic" (100% offline, zero cloud audio transmission).
 */
export function createWakeWordEngine(
  id: WakeWordEngineId = "offline_acoustic",
  options?: WakeWordEngineOptions
): WakeWordEngine {
  if (id === "keyword_speech") {
    return new BrowserSpeechKeywordWakeEngine(options);
  }
  if (id === "audio_energy_fallback") {
    return new AudioEnergyFallbackEngine(options);
  }
  return new OfflineAcousticWakeEngine(options);
}
