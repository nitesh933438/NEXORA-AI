/**
 * Explicit Voice Conversation Session State Machine for NEXORA AI (Phase 9.1D).
 *
 * Guarantees:
 * 1. Exclusive microphone ownership ("wake" vs "command" vs "ptt" vs "none") — never simultaneous.
 * 2. Deterministic state transitions across the full hands-free loop:
 *    wake_standby -> wake_detected -> command_listening -> command_processing
 *    -> assistant_speaking -> returning_to_standby -> wake_standby.
 * 3. Rapid wake-detection debouncing & single-submission turn tracking.
 * 4. Bounded error/recovery transitions preventing infinite microphone restart loops.
 * 5. Immediate Emergency Stop override blocking all new capture, recognition, and TTS.
 */

export type VoiceConversationPhase =
  | "idle"
  | "wake_standby"
  | "wake_detected"
  | "command_listening"
  | "command_processing"
  | "assistant_speaking"
  | "returning_to_standby"
  | "paused"
  | "emergency_locked"
  | "error_recovery";

export type MicOwner = "none" | "wake" | "command" | "ptt";

export interface VoiceConversationSnapshot {
  phase: VoiceConversationPhase;
  micOwner: MicOwner;
  activeTurnId: string | null;
  activeTtsSessionId: string | null;
  submittedTurnIds: string[];
  wakeEnabled: boolean;
  emergencyLocked: boolean;
  tabHidden: boolean;
  consecutiveRestarts: number;
  lastError: string | null;
}

export interface VoiceConversationTransitionResult {
  accepted: boolean;
  reason?: string;
  snapshot: VoiceConversationSnapshot;
}

export class VoiceConversationController {
  private phase: VoiceConversationPhase = "idle";
  private micOwner: MicOwner = "none";
  private activeTurnId: string | null = null;
  private activeTtsSessionId: string | null = null;
  private submittedTurnIds: Set<string> = new Set();
  private wakeEnabled: boolean = false;
  private emergencyLocked: boolean = false;
  private tabHidden: boolean = false;
  private consecutiveRestarts: number = 0;
  private readonly maxConsecutiveRestarts: number = 2;
  private lastError: string | null = null;
  private turnCounter: number = 0;

  getSnapshot(): VoiceConversationSnapshot {
    return {
      phase: this.phase,
      micOwner: this.micOwner,
      activeTurnId: this.activeTurnId,
      activeTtsSessionId: this.activeTtsSessionId,
      submittedTurnIds: Array.from(this.submittedTurnIds),
      wakeEnabled: this.wakeEnabled,
      emergencyLocked: this.emergencyLocked,
      tabHidden: this.tabHidden,
      consecutiveRestarts: this.consecutiveRestarts,
      lastError: this.lastError,
    };
  }

  private nextTurnId(): string {
    this.turnCounter += 1;
    return `vturn_${Date.now()}_${this.turnCounter}`;
  }

  private reject(reason: string): VoiceConversationTransitionResult {
    return {
      accepted: false,
      reason,
      snapshot: this.getSnapshot(),
    };
  }

  private accept(): VoiceConversationTransitionResult {
    return {
      accepted: true,
      snapshot: this.getSnapshot(),
    };
  }

  setEmergencyLocked(locked: boolean): VoiceConversationTransitionResult {
    this.emergencyLocked = locked;
    if (locked) {
      this.phase = "emergency_locked";
      this.micOwner = "none";
      this.activeTurnId = null;
      this.activeTtsSessionId = null;
      this.consecutiveRestarts = 0;
      this.lastError = "Emergency Stop engaged: all voice capture and playback are locked.";
      return this.accept();
    }
    if (this.phase === "emergency_locked") {
      this.lastError = null;
      this.phase = this.wakeEnabled && !this.tabHidden ? "wake_standby" : this.tabHidden ? "paused" : "idle";
      this.micOwner = this.phase === "wake_standby" ? "wake" : "none";
    }
    return this.accept();
  }

  setTabHidden(hidden: boolean): VoiceConversationTransitionResult {
    this.tabHidden = hidden;
    if (this.emergencyLocked) {
      return this.reject("emergency_locked");
    }
    if (hidden) {
      if (this.phase === "wake_standby" || this.phase === "wake_detected" || this.phase === "command_listening") {
        this.phase = "paused";
        this.micOwner = "none";
        this.activeTurnId = null;
      }
      return this.accept();
    }
    // Tab became visible again
    if (this.phase === "paused") {
      if (this.wakeEnabled) {
        this.phase = "wake_standby";
        this.micOwner = "wake";
      } else {
        this.phase = "idle";
        this.micOwner = "none";
      }
    }
    return this.accept();
  }

  setWakeEnabled(enabled: boolean): VoiceConversationTransitionResult {
    this.wakeEnabled = enabled;
    if (this.emergencyLocked) {
      return this.reject("emergency_locked");
    }
    if (!enabled) {
      if (this.phase === "wake_standby" || this.phase === "wake_detected" || this.phase === "returning_to_standby") {
        this.phase = "idle";
        this.micOwner = "none";
        this.activeTurnId = null;
      } else if (this.micOwner === "wake") {
        this.micOwner = "none";
      }
      return this.accept();
    }
    if (this.tabHidden) {
      if (this.phase === "idle") {
        this.phase = "paused";
      }
      return this.accept();
    }
    if (this.phase === "idle" || this.phase === "paused" || this.phase === "error_recovery") {
      this.phase = "wake_standby";
      this.micOwner = "wake";
      this.consecutiveRestarts = 0;
      this.lastError = null;
    }
    return this.accept();
  }

  /**
   * Handles wake phrase detection. Rejects rapid duplicate wake triggers unless
   * the session is genuinely in wake_standby.
   */
  onWakeDetected(): VoiceConversationTransitionResult {
    if (this.emergencyLocked) {
      return this.reject("emergency_locked");
    }
    if (!this.wakeEnabled || this.tabHidden) {
      return this.reject("wake_not_active");
    }
    if (this.phase !== "wake_standby") {
      return this.reject(`wake_ignored_in_phase:${this.phase}`);
    }
    this.phase = "wake_detected";
    this.micOwner = "none"; // Release wake mic before opening command mic
    this.activeTurnId = this.nextTurnId();
    this.activeTtsSessionId = null;
    this.consecutiveRestarts = 0;
    this.lastError = null;
    return this.accept();
  }

  /**
   * Transitions from wake_detected (after wake audio stream has been stopped & released)
   * or manual trigger into exclusive command listening.
   */
  beginCommandListening(options?: {
    turnId?: string;
    isPtt?: boolean;
  }): VoiceConversationTransitionResult {
    if (this.emergencyLocked) {
      return this.reject("emergency_locked");
    }
    if (this.tabHidden) {
      return this.reject("tab_hidden");
    }
    const isPtt = Boolean(options?.isPtt);
    const requestedTurn = options?.turnId || this.activeTurnId || this.nextTurnId();

    if (this.phase === "wake_detected") {
      if (options?.turnId && options.turnId !== this.activeTurnId) {
        return this.reject("stale_wake_turn");
      }
    } else if (
      this.phase !== "idle" &&
      this.phase !== "wake_standby" &&
      this.phase !== "returning_to_standby" &&
      this.phase !== "paused" &&
      this.phase !== "assistant_speaking" &&
      this.phase !== "error_recovery"
    ) {
      return this.reject(`cannot_start_command_in_phase:${this.phase}`);
    }

    this.activeTurnId = requestedTurn;
    this.activeTtsSessionId = null;
    this.phase = "command_listening";
    this.micOwner = isPtt ? "ptt" : "command";
    this.lastError = null;
    return this.accept();
  }

  /**
   * Attempts to recover from an unexpected SpeechRecognition `onend` before utterance completion.
   * Bounded by maxConsecutiveRestarts to guarantee zero infinite restart loops.
   */
  canRestartCommandRecognition(turnId: string): VoiceConversationTransitionResult {
    if (this.emergencyLocked) {
      return this.reject("emergency_locked");
    }
    if (this.tabHidden) {
      return this.reject("tab_hidden");
    }
    if (this.phase !== "command_listening" || this.activeTurnId !== turnId) {
      return this.reject("inactive_turn");
    }
    if (this.consecutiveRestarts >= this.maxConsecutiveRestarts) {
      this.phase = "returning_to_standby";
      this.micOwner = "none";
      return this.reject("max_restarts_reached");
    }
    this.consecutiveRestarts += 1;
    return this.accept();
  }

  /**
   * Records command capture completion and enforces exact-once submission per turnId.
   */
  onCommandCaptured(
    turnId: string | null,
    autoSubmit: boolean
  ): VoiceConversationTransitionResult {
    if (this.emergencyLocked) {
      return this.reject("emergency_locked");
    }
    const targetTurn = turnId || this.activeTurnId;
    if (!targetTurn) {
      return this.reject("missing_turn_id");
    }
    if (this.activeTurnId && targetTurn !== this.activeTurnId) {
      return this.reject("stale_turn_id");
    }
    if (this.submittedTurnIds.has(targetTurn)) {
      return this.reject("duplicate_submission");
    }

    this.micOwner = "none";
    this.consecutiveRestarts = 0;

    if (!autoSubmit) {
      // Manual / non-autoSend mode: populate transcript only and return to standby/idle
      this.phase = this.wakeEnabled && !this.tabHidden ? "returning_to_standby" : "idle";
      this.activeTurnId = null;
      return this.accept();
    }

    this.submittedTurnIds.add(targetTurn);
    if (this.submittedTurnIds.size > 100) {
      const oldest = this.submittedTurnIds.values().next().value;
      if (oldest) this.submittedTurnIds.delete(oldest);
    }
    this.phase = "command_processing";
    return this.accept();
  }

  /**
   * Called when command capture ended without any speech or was manually cancelled.
   */
  onCommandCancelledOrEmpty(turnId?: string | null): VoiceConversationTransitionResult {
    if (this.emergencyLocked) {
      return this.reject("emergency_locked");
    }
    if (turnId && this.activeTurnId && turnId !== this.activeTurnId) {
      return this.reject("stale_turn_id");
    }
    this.micOwner = "none";
    this.consecutiveRestarts = 0;
    this.activeTurnId = null;
    if (this.wakeEnabled && !this.tabHidden) {
      this.phase = "returning_to_standby";
    } else {
      this.phase = this.tabHidden ? "paused" : "idle";
    }
    return this.accept();
  }

  /**
   * Called when the Gemini response stream/request settles.
   * If TTS utterances are actively playing or queued for `ttsSessionId`, moves to
   * `assistant_speaking` and waits for actual TTS completion. Otherwise moves to `returning_to_standby` / `idle`.
   */
  onResponseSettled(options: {
    ttsSessionId?: string | null;
    hasActiveTtsPlayback: boolean;
  }): VoiceConversationTransitionResult {
    if (this.emergencyLocked) {
      return this.reject("emergency_locked");
    }
    this.micOwner = "none";

    if (options.hasActiveTtsPlayback && options.ttsSessionId) {
      this.activeTtsSessionId = options.ttsSessionId;
      this.phase = "assistant_speaking";
      return this.accept();
    }

    this.activeTtsSessionId = null;
    this.activeTurnId = null;
    if (this.wakeEnabled && !this.tabHidden) {
      this.phase = "returning_to_standby";
    } else {
      this.phase = this.tabHidden ? "paused" : "idle";
    }
    return this.accept();
  }

  /**
   * Marks assistant speaking started during streaming TTS (even before full SSE finishes).
   */
  onTtsStarted(ttsSessionId: string): VoiceConversationTransitionResult {
    if (this.emergencyLocked) {
      return this.reject("emergency_locked");
    }
    this.activeTtsSessionId = ttsSessionId;
    if (this.phase === "command_processing" || this.phase === "idle" || this.phase === "returning_to_standby") {
      this.phase = "assistant_speaking";
      this.micOwner = "none";
    }
    return this.accept();
  }

  /**
   * Fired ONLY when the StreamingSpeechQueue finishes playing the final utterance of a completed stream.
   */
  onTtsPlaybackCompleted(ttsSessionId: string): VoiceConversationTransitionResult {
    if (this.emergencyLocked) {
      return this.reject("emergency_locked");
    }
    if (this.activeTtsSessionId && ttsSessionId !== this.activeTtsSessionId) {
      return this.reject("stale_tts_session");
    }
    this.activeTtsSessionId = null;
    this.activeTurnId = null;
    this.micOwner = "none";
    if (this.wakeEnabled && !this.tabHidden) {
      this.phase = "returning_to_standby";
    } else {
      this.phase = this.tabHidden ? "paused" : "idle";
    }
    return this.accept();
  }

  /**
   * Completes return from standby/TTS completion back to active wake listening.
   */
  completeReturnToStandby(): VoiceConversationTransitionResult {
    if (this.emergencyLocked) {
      return this.reject("emergency_locked");
    }
    if (!this.wakeEnabled) {
      this.phase = "idle";
      this.micOwner = "none";
      return this.accept();
    }
    if (this.tabHidden) {
      this.phase = "paused";
      this.micOwner = "none";
      return this.accept();
    }
    this.phase = "wake_standby";
    this.micOwner = "wake";
    this.consecutiveRestarts = 0;
    return this.accept();
  }

  /**
   * User interrupts TTS via Stop Speaking / barge-in.
   */
  onInterrupted(): VoiceConversationTransitionResult {
    if (this.emergencyLocked) {
      return this.reject("emergency_locked");
    }
    this.activeTtsSessionId = null;
    // If interruption came from starting command listening / PTT barge-in, preserve command_listening ownership
    if (this.phase === "command_listening") {
      return this.accept();
    }
    this.activeTurnId = null;
    this.micOwner = "none";
    if (this.wakeEnabled && !this.tabHidden) {
      this.phase = "returning_to_standby";
    } else {
      this.phase = this.tabHidden ? "paused" : "idle";
    }
    return this.accept();
  }

  onError(message: string): VoiceConversationTransitionResult {
    if (this.emergencyLocked) {
      return this.reject("emergency_locked");
    }
    this.lastError = message;
    this.micOwner = "none";
    this.phase = "error_recovery";
    return this.accept();
  }

  reset(): void {
    this.phase = "idle";
    this.micOwner = "none";
    this.activeTurnId = null;
    this.activeTtsSessionId = null;
    this.submittedTurnIds.clear();
    this.wakeEnabled = false;
    this.emergencyLocked = false;
    this.tabHidden = false;
    this.consecutiveRestarts = 0;
    this.lastError = null;
  }
}
