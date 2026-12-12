/**
 * Phase 26: Core Multilingual Voice Pipeline, Audio Focus, VAD Barge-In,
 * Noise/Empty Transcript Filtering & Safe Diagnostics.
 *
 * Strictly zero raw audio persistence and zero sensitive transcript logging.
 */

export type VoiceLangCode = "hi" | "hinglish" | "en";

export type AudioFocusOwner =
  | "none"
  | "wake_standby"
  | "command_capture"
  | "tts_playback"
  | "barge_in_monitor";

export interface TranscriptCleanResult {
  accepted: boolean;
  cleanedText: string;
  reason?: "empty" | "noise_or_filler" | "low_confidence" | "duplicate_echo";
  detectedLanguage: VoiceLangCode;
  preferredLocale: "hi-IN" | "en-IN" | "en-US";
}

export interface SpeechOnsetVadConfig {
  /** Minimum RMS amplitude required to consider audio frame active speech (0..1). */
  rmsThreshold: number;
  /** Minimum dB above adaptive ambient noise floor. */
  snrMarginDb: number;
  /** Number of consecutive speech frames (~40ms each) before confirming user barge-in. */
  consecutiveFramesRequired: number;
  /** Guard window immediately after TTS starts to ignore initial speaker transient (ms). */
  postTtsStartGuardMs: number;
}

export const DEFAULT_BARGE_IN_VAD_CONFIG: SpeechOnsetVadConfig = {
  rmsThreshold: 0.045,
  snrMarginDb: 9.0,
  consecutiveFramesRequired: 3,
  postTtsStartGuardMs: 450,
};

const DEVANAGARI_REGEX = /[\u0900-\u097F]/;

const HINGLISH_MARKERS = new Set([
  "aaj",
  "abhi",
  "apna",
  "apne",
  "arey",
  "aur",
  "baat",
  "band",
  "banao",
  "bata",
  "batao",
  "bhai",
  "bol",
  "bolo",
  "chal",
  "chalo",
  "chalu",
  "dhanyawad",
  "ek",
  "hai",
  "hain",
  "han",
  "haan",
  "hum",
  "iska",
  "iski",
  "itna",
  "jaan",
  "jankari",
  "kal",
  "kam",
  "kaam",
  "kar",
  "kara",
  "karna",
  "karo",
  "karta",
  "kaise",
  "kaisa",
  "kaisi",
  "khatam",
  "khol",
  "kholo",
  "ki",
  "ke",
  "ko",
  "kuch",
  "kya",
  "kyu",
  "kyunki",
  "likh",
  "likho",
  "lo",
  "madad",
  "main",
  "mein",
  "mera",
  "meri",
  "mere",
  "mujhe",
  "nahi",
  "naya",
  "nayi",
  "namaste",
  "namaskar",
  "padh",
  "par",
  "phir",
  "rakh",
  "rakhna",
  "ruk",
  "ruko",
  "samajh",
  "samjhao",
  "se",
  "shukriya",
  "shuru",
  "suno",
  "sunao",
  "theek",
  "thik",
  "tum",
  "woh",
  "yaad",
  "yahan",
  "zaroori",
  "zaruri",
]);

const NOISE_OR_FILLER_TOKENS = new Set([
  "uh",
  "uhh",
  "um",
  "umm",
  "hmm",
  "hmmm",
  "hm",
  "mhm",
  "ah",
  "ahh",
  "eh",
  "oh",
  "er",
  "erm",
  "haan",
  "hmm...",
  "...",
  "अं",
  "हम्म",
  "उम्",
]);

/**
 * Detect whether spoken or generated text is primarily Hindi (Devanagari),
 * Hinglish (code-mixed Hindi + English), or English.
 */
export function detectSpeechLanguage(text: string): VoiceLangCode {
  const clean = (text || "").trim();
  if (!clean) return "en";

  const hasDevanagari = DEVANAGARI_REGEX.test(clean);
  const latinWords = clean.toLowerCase().match(/[a-z]+/g) || [];

  if (hasDevanagari) {
    // Mixed Devanagari + >=2 English technical/conversational words -> hinglish/mixed
    if (latinWords.length >= 2) {
      return "hinglish";
    }
    return "hi";
  }

  let hinglishHits = 0;
  for (const w of latinWords) {
    if (HINGLISH_MARKERS.has(w)) {
      hinglishHits += 1;
    }
  }

  if (hinglishHits >= 2 || (hinglishHits >= 1 && latinWords.length <= 5)) {
    return "hinglish";
  }
  return "en";
}

/**
 * Resolve the most natural TTS locale tag for a text segment while respecting
 * the user's preferred dialect when no strong script override is present.
 */
export function resolveLocaleForUtteranceSegment(
  segmentText: string,
  sessionOrTurnLocale?: string,
  userPreferredLocale: string = "en-IN"
): "hi-IN" | "en-IN" | "en-US" {
  const clean = (segmentText || "").trim();
  if (clean && DEVANAGARI_REGEX.test(clean)) {
    return "hi-IN";
  }

  const lang = detectSpeechLanguage(clean);
  if (lang === "hinglish") {
    if (sessionOrTurnLocale === "hi-IN" || userPreferredLocale === "hi-IN") {
      return "en-IN";
    }
    return "en-IN";
  }

  if (sessionOrTurnLocale === "hi-IN" || sessionOrTurnLocale === "en-IN" || sessionOrTurnLocale === "en-US") {
    // If segment is pure Latin English while session locale was hi-IN, prefer en-IN so English words are pronounced naturally.
    if (sessionOrTurnLocale === "hi-IN" && clean && !DEVANAGARI_REGEX.test(clean)) {
      return "en-IN";
    }
    return sessionOrTurnLocale;
  }

  if (userPreferredLocale === "hi-IN" || userPreferredLocale === "en-IN" || userPreferredLocale === "en-US") {
    if (userPreferredLocale === "hi-IN" && clean && !DEVANAGARI_REGEX.test(clean)) {
      return "en-IN";
    }
    return userPreferredLocale;
  }

  return "en-IN";
}

/**
 * Filter empty captures, non-speech ambient fillers, low-confidence noise bursts,
 * and assistant speaker self-echo before sending to AI or intent routing.
 */
export function sanitizeRecognizedTranscript(
  rawTranscript: string,
  options: {
    confidence?: number;
    minConfidence?: number;
    lastAssistantSpokenText?: string;
    isSpeakerActiveOrRecent?: boolean;
  } = {}
): TranscriptCleanResult {
  const collapsed = (rawTranscript || "").replace(/\s+/g, " ").trim();
  const lang = detectSpeechLanguage(collapsed);
  const preferredLocale: "hi-IN" | "en-IN" | "en-US" =
    lang === "hi" ? "hi-IN" : lang === "hinglish" ? "en-IN" : "en-US";

  if (!collapsed) {
    return {
      accepted: false,
      cleanedText: "",
      reason: "empty",
      detectedLanguage: lang,
      preferredLocale,
    };
  }

  // Strip pure punctuation / symbol noise
  const alphaNumStripped = collapsed.replace(/[\p{P}\p{S}\s]+/gu, "");
  if (!alphaNumStripped || alphaNumStripped.length < 2) {
    return {
      accepted: false,
      cleanedText: "",
      reason: "noise_or_filler",
      detectedLanguage: lang,
      preferredLocale,
    };
  }

  // Reject single-token hesitation fillers
  const tokens = collapsed.toLowerCase().split(/\s+/).filter(Boolean);
  if (tokens.length === 1 && NOISE_OR_FILLER_TOKENS.has(tokens[0])) {
    return {
      accepted: false,
      cleanedText: "",
      reason: "noise_or_filler",
      detectedLanguage: lang,
      preferredLocale,
    };
  }

  // Reject all-filler transcripts
  if (tokens.every((t) => NOISE_OR_FILLER_TOKENS.has(t))) {
    return {
      accepted: false,
      cleanedText: "",
      reason: "noise_or_filler",
      detectedLanguage: lang,
      preferredLocale,
    };
  }

  const minConf = options.minConfidence ?? 0.28;
  if (
    typeof options.confidence === "number" &&
    Number.isFinite(options.confidence) &&
    options.confidence > 0 &&
    options.confidence < minConf &&
    tokens.length <= 3
  ) {
    return {
      accepted: false,
      cleanedText: "",
      reason: "low_confidence",
      detectedLanguage: lang,
      preferredLocale,
    };
  }

  // Guard against direct TTS acoustic bleed/echo while speaker was recently active
  if (options.isSpeakerActiveOrRecent && options.lastAssistantSpokenText) {
    const assistantNorm = options.lastAssistantSpokenText
      .toLowerCase()
      .replace(/[\p{P}\p{S}\s]+/gu, " ")
      .trim();
    const userNorm = collapsed
      .toLowerCase()
      .replace(/[\p{P}\p{S}\s]+/gu, " ")
      .trim();
    if (
      assistantNorm.length >= 12 &&
      userNorm.length >= 8 &&
      (assistantNorm.includes(userNorm) || userNorm === assistantNorm)
    ) {
      return {
        accepted: false,
        cleanedText: "",
        reason: "duplicate_echo",
        detectedLanguage: lang,
        preferredLocale,
      };
    }
  }

  return {
    accepted: true,
    cleanedText: collapsed,
    detectedLanguage: lang,
    preferredLocale,
  };
}

/**
 * Check whether recognized speech during TTS playback is an explicit barge-in stop phrase
 * or substantive user speech that warrants interrupting TTS playback.
 */
export function isExplicitInterruptPhrase(text: string): boolean {
  const norm = (text || "")
    .toLowerCase()
    .replace(/[^\p{L}\p{M}\p{N}\s]/gu, " ")
    .replace(/\s+/g, " ")
    .trim();
  if (!norm) return false;
  return (
    /^(stop|wait|pause|quiet|shut up|cancel|be quiet|nevermind|never mind)$/i.test(norm) ||
    /^(ruko|ruk jao|band karo|chup|bas|sunno|suno|hey nexora|nexora|ok nexora)$/i.test(norm) ||
    /^(रुको|रुक जाओ|बंद करो|बस|सुनो|हे नेक्सोरा|नेक्सोरा)$/u.test(norm)
  );
}

/**
 * Tracks speech-onset RMS frames during assistant TTS playback so genuine user speech
 * interrupts TTS quickly without false triggers from speaker startup clicks or steady fan noise.
 */
export class SpeechOnsetBargeInDetector {
  private ambientRmsFloor: number;
  private consecutiveSpeechFrames = 0;
  private ttsStartedAtMs = 0;

  constructor(
    private readonly config: SpeechOnsetVadConfig = DEFAULT_BARGE_IN_VAD_CONFIG,
    initialFloor = 0.012
  ) {
    this.ambientRmsFloor = Math.max(0.004, Math.min(0.15, initialFloor));
  }

  markTtsPlaybackStarted(nowMs: number = Date.now()): void {
    this.ttsStartedAtMs = nowMs;
    this.consecutiveSpeechFrames = 0;
  }

  reset(): void {
    this.consecutiveSpeechFrames = 0;
  }

  getAmbientFloor(): number {
    return this.ambientRmsFloor;
  }

  evaluateFrame(
    rms: number,
    nowMs: number = Date.now(),
    options: { emergencyLocked?: boolean; isSpeaking?: boolean } = {}
  ): {
    shouldInterrupt: boolean;
    snrDb: number;
    consecutiveFrames: number;
  } {
    if (options.emergencyLocked || !options.isSpeaking) {
      this.consecutiveSpeechFrames = 0;
      return { shouldInterrupt: false, snrDb: 0, consecutiveFrames: 0 };
    }

    const safeRms = Number.isFinite(rms) && rms >= 0 ? rms : 0;
    const snrDb =
      20 * Math.log10(Math.max(safeRms, 1e-5) / Math.max(this.ambientRmsFloor, 1e-5));

    // Guard window right after TTS utterance begins to avoid acoustic onset transient bleed
    if (
      this.ttsStartedAtMs > 0 &&
      nowMs - this.ttsStartedAtMs < this.config.postTtsStartGuardMs
    ) {
      this.consecutiveSpeechFrames = 0;
      return { shouldInterrupt: false, snrDb, consecutiveFrames: 0 };
    }

    const isSpeechLike =
      safeRms >= this.config.rmsThreshold && snrDb >= this.config.snrMarginDb;

    if (isSpeechLike) {
      this.consecutiveSpeechFrames += 1;
      if (this.consecutiveSpeechFrames >= this.config.consecutiveFramesRequired) {
        this.consecutiveSpeechFrames = 0;
        return {
          shouldInterrupt: true,
          snrDb,
          consecutiveFrames: this.config.consecutiveFramesRequired,
        };
      }
      return {
        shouldInterrupt: false,
        snrDb,
        consecutiveFrames: this.consecutiveSpeechFrames,
      };
    }

    // Slow EMA noise floor adaptation only during non-speech frames
    this.consecutiveSpeechFrames = Math.max(0, this.consecutiveSpeechFrames - 1);
    if (safeRms < this.ambientRmsFloor * 2.2) {
      this.ambientRmsFloor = Math.max(
        0.004,
        Math.min(0.15, this.ambientRmsFloor * 0.92 + safeRms * 0.08)
      );
    }

    return {
      shouldInterrupt: false,
      snrDb,
      consecutiveFrames: this.consecutiveSpeechFrames,
    };
  }
}

/**
 * Coordinates exclusive audio focus across wake capture, command dictation,
 * assistant TTS playback, and optional barge-in monitoring.
 */
export class AudioFocusCoordinator {
  private owner: AudioFocusOwner = "none";
  private emergencyLocked = false;
  private listeners = new Set<(owner: AudioFocusOwner) => void>();

  getOwner(): AudioFocusOwner {
    return this.owner;
  }

  isEmergencyLocked(): boolean {
    return this.emergencyLocked;
  }

  subscribe(listener: (owner: AudioFocusOwner) => void): () => void {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  }

  private setOwner(next: AudioFocusOwner): void {
    if (this.owner === next) return;
    this.owner = next;
    for (const cb of this.listeners) {
      try {
        cb(next);
      } catch {
        // Ignore subscriber errors
      }
    }
  }

  acquire(requested: Exclude<AudioFocusOwner, "none">): {
    granted: boolean;
    owner: AudioFocusOwner;
    preemptedOwner: AudioFocusOwner | null;
  } {
    if (this.emergencyLocked) {
      this.setOwner("none");
      return { granted: false, owner: "none", preemptedOwner: null };
    }

    const prev = this.owner;
    if (requested === "wake_standby") {
      if (prev === "command_capture" || prev === "tts_playback") {
        return { granted: false, owner: prev, preemptedOwner: null };
      }
      this.setOwner("wake_standby");
      return { granted: true, owner: "wake_standby", preemptedOwner: prev !== "none" ? prev : null };
    }

    if (requested === "tts_playback") {
      // Never cut off an active command dictation unless explicitly interrupted; preemption applies to wake standby
      if (prev === "command_capture") {
        return { granted: false, owner: prev, preemptedOwner: null };
      }
      this.setOwner("tts_playback");
      return { granted: true, owner: "tts_playback", preemptedOwner: prev !== "none" ? prev : null };
    }

    // command_capture or barge_in_monitor take priority cleanly
    this.setOwner(requested);
    return {
      granted: true,
      owner: requested,
      preemptedOwner: prev !== "none" && prev !== requested ? prev : null,
    };
  }

  release(expectedOwner?: AudioFocusOwner): AudioFocusOwner {
    if (!expectedOwner || this.owner === expectedOwner) {
      this.setOwner("none");
    }
    return this.owner;
  }

  preemptForBargeIn(): {
    preemptedTts: boolean;
    owner: AudioFocusOwner;
  } {
    const preemptedTts = this.owner === "tts_playback" || this.owner === "barge_in_monitor";
    if (this.emergencyLocked) {
      this.setOwner("none");
      return { preemptedTts: false, owner: "none" };
    }
    this.setOwner("command_capture");
    return { preemptedTts, owner: "command_capture" };
  }

  setEmergencyLocked(locked: boolean): void {
    this.emergencyLocked = locked;
    if (locked) {
      this.setOwner("none");
    }
  }
}

export interface SpeechRecognitionRecoveryDecision {
  shouldRetry: boolean;
  delayMs: number;
  userMessage: string;
  fatalForPermission: boolean;
}

/**
 * Classify Web Speech API / audio capture errors into honest UX messaging
 * and bounded network retry decisions (with zero infinite loops).
 */
export function classifySpeechErrorForRecovery(
  errorCode: string,
  consecutiveNetworkFailures: number,
  maxNetworkRetries = 2
): SpeechRecognitionRecoveryDecision {
  const code = (errorCode || "").trim().toLowerCase();
  if (code === "not-allowed" || code === "service-not-allowed") {
    return {
      shouldRetry: false,
      delayMs: 0,
      fatalForPermission: true,
      userMessage:
        "Microphone permission was denied. Enable microphone access in browser/OS settings and retry.",
    };
  }
  if (code === "audio-capture") {
    return {
      shouldRetry: false,
      delayMs: 0,
      fatalForPermission: false,
      userMessage:
        "No active microphone detected or microphone was disconnected. Check your audio input device and try again.",
    };
  }
  if (code === "network") {
    const canRetry = consecutiveNetworkFailures < maxNetworkRetries;
    return {
      shouldRetry: canRetry,
      delayMs: canRetry ? Math.min(4000, 1000 * 2 ** consecutiveNetworkFailures) : 0,
      fatalForPermission: false,
      userMessage: canRetry
        ? "Speech recognition lost network connectivity. Reconnecting briefly..."
        : "Speech recognition unavailable offline or network unreachable. Please check internet connection or type your message.",
    };
  }
  if (code === "language-not-supported") {
    return {
      shouldRetry: false,
      delayMs: 0,
      fatalForPermission: false,
      userMessage:
        "Selected speech recognition language is not supported by this browser. Try en-IN, en-US, or hi-IN.",
    };
  }
  if (code === "no-speech" || code === "aborted") {
    return {
      shouldRetry: false,
      delayMs: 0,
      fatalForPermission: false,
      userMessage: "",
    };
  }
  return {
    shouldRetry: false,
    delayMs: 0,
    fatalForPermission: false,
    userMessage: `Voice recognition encountered an error (${code || "unknown"}).`,
  };
}
