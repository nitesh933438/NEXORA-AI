import React, { useMemo, useState } from "react";
import {
  Mic,
  MicOff,
  Square,
  Send,
  Volume2,
  ShieldCheck,
  ShieldAlert,
  Zap,
  Radio,
  RefreshCw,
  WifiOff,
  Cloud,
  CheckCircle2,
  XCircle,
  AlertTriangle,
  Play,
  Terminal,
  OctagonAlert,
  Clock,
  Lock,
} from "lucide-react";
import type { WakeWordEngineId } from "../utils/voiceEngines";
import {
  parseVoiceIntent,
  VOICE_INTENT_METADATA,
  type VoiceActionRecord,
  type VoiceActionAuditEntry,
  type VoiceActionLifecycleState,
  type VoiceIntentParseResult,
} from "../utils/voiceIntentEngine";

export interface VoiceAssistantViewProps {
  voice: any;
  wakeWord: any;
  conversationPhase?: string;
  emergencyStopped?: boolean;
  setActive: (page: any) => void;
  setMessage: (msg: string) => void;
  sendChat: (msg: string) => Promise<void>;
  currentVoiceAction?: VoiceActionRecord | null;
  voiceActionHistory?: VoiceActionAuditEntry[];
  executeVoiceCommand?: (
    rawCommand: string,
    options?: { treatUnmatchedAsRejectedCommand?: boolean }
  ) => Promise<{
    handled: boolean;
    parseResult: VoiceIntentParseResult;
    action: VoiceActionRecord | null;
  } | null>;
  confirmVoiceAction?: (actionId?: string) => Promise<VoiceActionRecord | null>;
  cancelVoiceAction?: (reason?: string) => VoiceActionRecord | null;
  triggerEmergencyStop?: () => Promise<void>;
}

const LIFECYCLE_STEPS: Array<{
  key: VoiceActionLifecycleState;
  label: string;
}> = [
  { key: "recognized", label: "1. Recognized" },
  { key: "parsed", label: "2. Parsed" },
  { key: "validated", label: "3. Validated" },
  { key: "awaiting_confirmation", label: "4. Confirmation Gate" },
  { key: "executing", label: "5. Executing" },
];

const SAMPLE_VOICE_COMMANDS: Array<{
  label: string;
  langBadge: string;
  command: string;
}> = [
  {
    label: "Navigate (EN)",
    langBadge: "EN",
    command: "Open Tasks and Workflows",
  },
  {
    label: "Navigate (Hinglish)",
    langBadge: "HI-EN",
    command: "Daily Assistant kholo",
  },
  {
    label: "Create Task (Confirm Gate)",
    langBadge: "EN",
    command: "Create task Review Q4 security architecture high priority",
  },
  {
    label: "Create Task (Hindi)",
    langBadge: "HI",
    command: "एक नया टास्क बनाओ क्लाउड बैकअप ऑडिट जरूरी",
  },
  {
    label: "Daily Briefing",
    langBadge: "HI-EN",
    command: "Aaj ki briefing batao",
  },
  {
    label: "Save Memory (Confirm Gate)",
    langBadge: "EN",
    command: "Remember that I prefer 90 minute deep work blocks every morning",
  },
  {
    label: "Start Focus Session (Confirm Gate)",
    langBadge: "EN",
    command: "Start a 25 minute focus session",
  },
  {
    label: "System Status",
    langBadge: "EN",
    command: "Check system status",
  },
  {
    label: "Agent Status",
    langBadge: "HI-EN",
    command: "Windows agent ka status batao",
  },
  {
    label: "Stop Voice Actions",
    langBadge: "HI",
    command: "आवाज बंद करो",
  },
];

function formatLanguageLabel(lang: string): string {
  if (lang === "hi") return "Hindi (Devanagari)";
  if (lang === "hinglish") return "Hinglish";
  return "English";
}

export const VoiceAssistantView: React.FC<VoiceAssistantViewProps> = ({
  voice,
  wakeWord,
  conversationPhase,
  emergencyStopped = false,
  setActive,
  setMessage,
  sendChat,
  currentVoiceAction = null,
  voiceActionHistory = [],
  executeVoiceCommand,
  confirmVoiceAction,
  cancelVoiceAction,
  triggerEmergencyStop,
}) => {
  const [editableTranscript, setEditableTranscript] = useState("");
  const [isEditing, setIsEditing] = useState(false);
  const [confirmBusy, setConfirmBusy] = useState(false);

  const isLocked = Boolean(
    emergencyStopped || wakeWord.emergencyLocked || voice.emergencyLocked
  );
  const selectedEngineId: WakeWordEngineId =
    wakeWord.settings.engineId || "offline_acoustic";
  const effectivePermission: string =
    wakeWord.permissionState && wakeWord.permissionState !== "unknown"
      ? wakeWord.permissionState
      : voice.permissionState || "unknown";
  const micActive = Boolean(
    voice.listening ||
      wakeWord.state === "WakeListening" ||
      wakeWord.state === "Initializing" ||
      wakeWord.settings.enabled
  );

  // Sync latest transcript to editable text when not manually editing
  React.useEffect(() => {
    if (voice.transcript && !isEditing) {
      setEditableTranscript(voice.transcript);
    }
  }, [voice.transcript, isEditing]);

  const activeTranscript = isEditing
    ? editableTranscript
    : voice.transcript || editableTranscript;

  const liveIntentPreview = useMemo(() => {
    const trimmed = activeTranscript.trim();
    if (!trimmed) return null;
    return parseVoiceIntent(trimmed);
  }, [activeTranscript]);

  const handleSendChat = () => {
    const textToSend = activeTranscript.trim();
    if (!textToSend) return;
    setActive("AI Chat");
    setMessage(textToSend);
    void sendChat(textToSend);
  };

  const handleRunStructuredIntent = async (commandOverride?: string) => {
    const cmd = (commandOverride ?? activeTranscript).trim();
    if (!cmd || !executeVoiceCommand) return;
    if (commandOverride) {
      setIsEditing(true);
      setEditableTranscript(commandOverride);
    }
    await executeVoiceCommand(cmd, { treatUnmatchedAsRejectedCommand: true });
  };

  const handleConfirm = async () => {
    if (!confirmVoiceAction || !currentVoiceAction || confirmBusy) return;
    setConfirmBusy(true);
    try {
      await confirmVoiceAction(currentVoiceAction.actionId);
    } finally {
      setConfirmBusy(false);
    }
  };

  const handleCancelAction = () => {
    cancelVoiceAction?.("Cancelled by user from Voice Assistant");
  };

  const handleDisableAllMic = () => {
    cancelVoiceAction?.("Microphone capture disabled by user");
    voice.stop();
    voice.stopSpeaking();
    wakeWord.stop();
  };

  const getLifecycleBadgeClass = () => {
    if (isLocked || voice.lifecycleState === "emergency_locked") {
      return "voice-state-badge error";
    }
    switch (voice.lifecycleState) {
      case "listening":
      case "recognizing":
        return "voice-state-badge listening";
      case "speaking":
        return "voice-state-badge speaking";
      case "interrupted":
        return "voice-state-badge interrupted";
      case "error":
        return "voice-state-badge error";
      default:
        return "voice-state-badge";
    }
  };

  const getPermissionBadgeClass = () => {
    if (effectivePermission === "granted") return "voice-pill good";
    if (effectivePermission === "denied" || effectivePermission === "unavailable") {
      return "voice-pill danger";
    }
    return "voice-pill warn";
  };

  const getEngineDisplayName = () => {
    if (selectedEngineId === "offline_acoustic") {
      return "Offline Acoustic Mel-Trajectory DSP (100% Local, Non-Neural)";
    }
    if (selectedEngineId === "keyword_speech") {
      return "Browser Speech Keyword Spotter (Online/Vendor Speech Service)";
    }
    return "Audio Energy Heuristic (Legacy Volume Fallback - Non-Keyword)";
  };

  const getStepStatus = (
    record: VoiceActionRecord,
    stepKey: VoiceActionLifecycleState
  ): "done" | "active" | "skipped" | "pending" => {
    if (stepKey === "awaiting_confirmation" && !record.requiresConfirmation) {
      return "skipped";
    }
    if (record.lifecycleState === stepKey) {
      return "active";
    }
    if (record.stateHistory.includes(stepKey)) {
      return "done";
    }
    return "pending";
  };

  return (
    <section className="module-page" aria-label="Voice Assistant Workspace">
      <div className="eyebrow">
        <Mic size={15} /> DEDICATED OFFLINE WAKE &amp; PERMISSION-GATED VOICE INTELLIGENCE
      </div>
      <h1>Voice Assistant &amp; Structured Action Router</h1>
      <p className="page-description">
        100% offline Mel-spectrogram wake detection, multilingual intent recognition (English, Hindi &amp;
        Hinglish), permission-gated action confirmation, incremental streaming TTS, and Emergency Stop hardware lock.
      </p>

      <div className="feature-panel" style={{ textAlign: "center" }}>
        {/* Emergency Stop Lock Banner */}
        {isLocked && (
          <div className="voice-emergency-banner" role="alert">
            <ShieldAlert size={18} />
            <div>
              <strong>Emergency Stop Active — Microphone Capture &amp; Voice Actions Locked</strong>
              <small>
                All voice input, Push-to-Talk, wake-word capture, audio synthesis, and pending voice action
                executions are halted. Clear Emergency Stop in My Devices before re-enabling voice features.
              </small>
            </div>
          </div>
        )}

        {/* Visual Orb */}
        <div
          className={`voice-orb ${
            (voice.listening || voice.speaking) && !isLocked ? "pulse" : ""
          } ${voice.speaking && !isLocked ? "speaking" : ""}`}
          aria-hidden="true"
          style={{
            borderColor: isLocked
              ? "#be3c54"
              : voice.speaking
              ? "#9d90ff"
              : voice.listening
              ? "#67e8f9"
              : undefined,
          }}
        >
          {isLocked ? (
            <MicOff size={38} color="#ff9ba9" />
          ) : voice.listening ? (
            <Mic size={38} color="#89f3ca" />
          ) : voice.speaking ? (
            <Volume2 size={38} color="#c0b4ff" />
          ) : (
            <Mic size={38} color="#9cb0ce" />
          )}
        </div>

        {/* Status & Telemetry Badges */}
        <div className="voice-status-strip">
          <span className={getLifecycleBadgeClass()}>
            <Radio size={12} />
            Status:{" "}
            {isLocked
              ? "EMERGENCY LOCKED"
              : voice.lifecycleState
              ? voice.lifecycleState.toUpperCase().replace(/_/g, " ")
              : "IDLE"}
          </span>

          <span className={getPermissionBadgeClass()}>
            Mic Permission: {effectivePermission.toUpperCase()}
          </span>

          <span
            className={`voice-pill ${
              selectedEngineId === "keyword_speech" ? "cloud" : "good"
            }`}
          >
            {selectedEngineId === "keyword_speech" ? (
              <Cloud size={11} />
            ) : (
              <WifiOff size={11} />
            )}
            {selectedEngineId === "keyword_speech"
              ? "BROWSER SPEECH SERVICE"
              : "100% OFFLINE DSP"}
          </span>

          {conversationPhase && (
            <span
              className={`voice-pill ${
                conversationPhase === "emergency_locked"
                  ? "danger"
                  : conversationPhase === "command_listening" ||
                    conversationPhase === "wake_standby" ||
                    conversationPhase === "assistant_speaking"
                  ? "good"
                  : "warn"
              }`}
            >
              Session: {conversationPhase.toUpperCase().replace(/_/g, " ")}
            </span>
          )}

          {wakeWord.recoveryStatus && wakeWord.recoveryStatus !== "idle" && (
            <span
              className={`voice-pill ${
                wakeWord.recoveryStatus === "circuit_open"
                  ? "danger"
                  : wakeWord.recoveryStatus === "recovered"
                  ? "good"
                  : "warn"
              }`}
            >
              Recovery: {String(wakeWord.recoveryStatus).toUpperCase().replace(/_/g, " ")}
            </span>
          )}
        </div>

        <h2 aria-live="polite">
          {isLocked
            ? "Microphone Locked (Emergency Stop)"
            : voice.lifecycleState === "listening"
            ? "Listening to you…"
            : voice.lifecycleState === "recognizing"
            ? "Recognizing speech…"
            : voice.lifecycleState === "speaking"
            ? "Speaking response (barge-in enabled)…"
            : voice.lifecycleState === "interrupted"
            ? "Speech interrupted."
            : voice.lifecycleState === "processing"
            ? "Processing utterance…"
            : "Voice Assistant Ready"}
        </h2>

        <p aria-live="polite">
          {isLocked
            ? "Microphone activation and voice intent execution are disabled while Emergency Stop is active."
            : voice.interimTranscript
            ? `Hearing: "${voice.interimTranscript}"`
            : voice.supported
            ? "Speak in English, Hindi, or Hinglish. Mutating actions require explicit confirmation before execution."
            : "Web Speech dictation is unavailable in this browser; use the command bar below to test structured voice intents."}
        </p>

        {/* Animated Waveform */}
        {(voice.listening || voice.speaking) && !isLocked && (
          <div className="voice-waveform" aria-hidden="true">
            <span />
            <span />
            <span />
            <span />
            <span />
          </div>
        )}

        {/* Primary Controls */}
        <div className="voice-actions" style={{ justifyContent: "center", gap: "10px" }}>
          <button
            type="button"
            className={`primary-button ${voice.listening ? "danger-button" : ""}`}
            disabled={isLocked}
            onClick={() =>
              voice.listening ? voice.stop() : voice.start(voice.settings.language)
            }
            aria-label={voice.listening ? "Stop Listening" : "Start Voice Input"}
          >
            {voice.listening ? <MicOff size={16} /> : <Mic size={16} />}
            {voice.listening ? "Stop Listening" : "Start Voice Input"}
          </button>

          <button
            type="button"
            className={`secondary-button voice-ptt-button ${
              voice.isPttActive ? "active" : ""
            }`}
            disabled={isLocked}
            onMouseDown={voice.startPtt}
            onMouseUp={voice.stopPtt}
            onTouchStart={voice.startPtt}
            onTouchEnd={voice.stopPtt}
            title={isLocked ? "Locked during Emergency Stop" : "Press and hold to speak"}
            aria-label="Push to Talk"
          >
            <Zap size={15} />{" "}
            {voice.isPttActive ? "Release to Send" : "Hold: Push to Talk"}
          </button>

          {voice.speaking && (
            <button
              type="button"
              className="danger-button"
              onClick={voice.stopSpeaking}
              aria-label="Stop Speaking (Barge-in)"
            >
              <Square size={14} /> Stop Speaking (Barge-In)
            </button>
          )}

          {micActive && !isLocked && (
            <button
              type="button"
              className="danger-button"
              onClick={handleDisableAllMic}
              aria-label="Disable All Microphone Capture"
            >
              <MicOff size={14} /> Disable All Mic
            </button>
          )}

          {triggerEmergencyStop && !isLocked && (
            <button
              type="button"
              className="secondary-button emergency-stop-button"
              onClick={() => void triggerEmergencyStop()}
              aria-label="Engage Emergency Stop"
            >
              <OctagonAlert size={15} /> Emergency Stop
            </button>
          )}
        </div>

        {/* Recognized Command & Structured Intent Input Bar */}
        <div
          className="transcript-box voice-command-console"
          style={{ textAlign: "left", marginTop: "18px" }}
        >
          <div className="voice-console-header">
            <div>
              <strong>Recognized Speech &amp; Voice Command Inspector</strong>
              <small style={{ display: "block", color: "#8ea3c4", fontSize: "11px" }}>
                Speak via microphone or enter a command in English, Hindi, or Hinglish to evaluate through the allowlisted intent router
              </small>
            </div>
            {liveIntentPreview && (
              <span
                className={`voice-pill ${
                  liveIntentPreview.matched && liveIntentPreview.validationValid
                    ? "good"
                    : liveIntentPreview.rejectionReason &&
                      liveIntentPreview.rejectionReason !== "unsupported_command"
                    ? "danger"
                    : "warn"
                }`}
              >
                {liveIntentPreview.matched && liveIntentPreview.validationValid
                  ? `INTENT: ${liveIntentPreview.intent}`
                  : liveIntentPreview.rejectionReason === "unsafe_code_or_shell_blocked"
                  ? "BLOCKED: UNSAFE SHELL/CODE"
                  : liveIntentPreview.rejectionReason === "sensitive_secret_blocked"
                  ? "BLOCKED: SENSITIVE SECRET"
                  : liveIntentPreview.rejectionReason === "ambiguous_command"
                  ? "REJECTED: AMBIGUOUS"
                  : liveIntentPreview.rejectionReason === "missing_parameter" ||
                    liveIntentPreview.rejectionReason === "invalid_parameter"
                  ? `INVALID PARAMS (${liveIntentPreview.intent})`
                  : "CONVERSATIONAL / UNMATCHED"}
              </span>
            )}
          </div>

          <textarea
            className="voice-transcript-edit"
            value={activeTranscript}
            placeholder="Try: 'Create task Prepare security audit high priority', 'Aaj ki briefing batao', 'Remember that I prefer morning focus blocks', 'Start a 25 minute focus session'..."
            onChange={(e) => {
              setIsEditing(true);
              setEditableTranscript(e.target.value);
            }}
            rows={2}
            aria-label="Voice command or speech transcript"
          />

          {/* Live Parsed Intent Preview */}
          {liveIntentPreview && (
            <div className="voice-live-parse-preview" aria-live="polite">
              <div className="voice-parse-meta-grid">
                <div>
                  <span className="voice-meta-label">Detected Language</span>
                  <strong>{formatLanguageLabel(liveIntentPreview.languageDetected)}</strong>
                </div>
                <div>
                  <span className="voice-meta-label">Matched Intent</span>
                  <strong>
                    {liveIntentPreview.intent
                      ? `${liveIntentPreview.intent} (${VOICE_INTENT_METADATA[liveIntentPreview.intent].label})`
                      : "None (General Chat)"}
                  </strong>
                </div>
                <div>
                  <span className="voice-meta-label">Permission Scope</span>
                  <code>{liveIntentPreview.requiredScope}</code>
                </div>
                <div>
                  <span className="voice-meta-label">Confirmation Gate</span>
                  <strong>
                    {liveIntentPreview.requiresConfirmation
                      ? "Required (Mutating Action)"
                      : "Immediate (Read-Only / Local)"}
                  </strong>
                </div>
              </div>
              {liveIntentPreview.params && (
                <div className="voice-parse-params-row">
                  <span className="voice-meta-label">Parsed Parameters:</span>
                  <code>{JSON.stringify(liveIntentPreview.params)}</code>
                </div>
              )}
              {!liveIntentPreview.validationValid && liveIntentPreview.validationError && (
                <div className="voice-parse-validation-msg">
                  <AlertTriangle size={13} />
                  <span>{liveIntentPreview.validationError}</span>
                </div>
              )}
            </div>
          )}

          <div className="voice-console-actions">
            <button
              type="button"
              className="primary-button"
              disabled={isLocked || !activeTranscript.trim()}
              onClick={() => void handleRunStructuredIntent()}
            >
              <Play size={14} /> Run Voice Intent
            </button>
            <button
              type="button"
              className="secondary-button"
              disabled={!activeTranscript.trim()}
              onClick={handleSendChat}
            >
              Send to AI Chat <Send size={14} />
            </button>
            <button
              type="button"
              className="secondary-button"
              onClick={() => {
                setEditableTranscript("");
                setIsEditing(false);
                voice.stop();
              }}
            >
              Clear
            </button>
          </div>

          {/* Quick Multilingual Sample Intents */}
          <div className="voice-sample-chips-wrap">
            <span className="voice-meta-label">Quick Multilingual Intent Presets:</span>
            <div className="voice-sample-chips">
              {SAMPLE_VOICE_COMMANDS.map((sample) => (
                <button
                  key={sample.command}
                  type="button"
                  className="voice-sample-chip"
                  disabled={isLocked}
                  onClick={() => void handleRunStructuredIntent(sample.command)}
                  title={`Execute: "${sample.command}"`}
                >
                  <span className="chip-lang">{sample.langBadge}</span>
                  <span>{sample.label}</span>
                </button>
              ))}
            </div>
          </div>
        </div>

        {/* Structured Voice Action Lifecycle & Confirmation Card */}
        {currentVoiceAction && (
          <div
            className={`voice-lifecycle-card state-${currentVoiceAction.lifecycleState}`}
            role="region"
            aria-label="Active Voice Action Lifecycle"
          >
            <div className="voice-lifecycle-header">
              <div className="voice-lifecycle-title">
                <Terminal size={16} />
                <div>
                  <strong>
                    Voice Action:{" "}
                    {currentVoiceAction.intent
                      ? VOICE_INTENT_METADATA[currentVoiceAction.intent].label
                      : "Rejected Voice Command"}
                  </strong>
                  <small className="tabular-nums">
                    Action ID: {currentVoiceAction.actionId} · Endpoint:{" "}
                    <code>{currentVoiceAction.targetEndpoint}</code> · Scope:{" "}
                    <code>{currentVoiceAction.requiredScope}</code>
                  </small>
                </div>
              </div>

              <span
                className={`voice-pill ${
                  currentVoiceAction.lifecycleState === "succeeded"
                    ? "good"
                    : currentVoiceAction.lifecycleState === "failed" ||
                      currentVoiceAction.lifecycleState === "cancelled"
                    ? "danger"
                    : currentVoiceAction.lifecycleState === "awaiting_confirmation"
                    ? "warn"
                    : "cloud"
                }`}
              >
                {currentVoiceAction.lifecycleState.toUpperCase().replace(/_/g, " ")}
              </span>
            </div>

            {/* 6-Stage Lifecycle Pipeline Stepper */}
            <div className="voice-lifecycle-stepper" aria-label="Voice action lifecycle stages">
              {LIFECYCLE_STEPS.map((step) => {
                const status = getStepStatus(currentVoiceAction, step.key);
                return (
                  <div
                    key={step.key}
                    className={`voice-step-item ${status}`}
                  >
                    <span className="step-dot" />
                    <span>{step.label}</span>
                  </div>
                );
              })}
              <div
                className={`voice-step-item terminal ${
                  currentVoiceAction.lifecycleState === "succeeded"
                    ? "succeeded"
                    : currentVoiceAction.lifecycleState === "failed"
                    ? "failed"
                    : currentVoiceAction.lifecycleState === "cancelled"
                    ? "cancelled"
                    : "pending"
                }`}
              >
                <span className="step-dot" />
                <span>
                  6.{" "}
                  {currentVoiceAction.lifecycleState === "succeeded"
                    ? "Succeeded"
                    : currentVoiceAction.lifecycleState === "failed"
                    ? "Failed"
                    : currentVoiceAction.lifecycleState === "cancelled"
                    ? "Cancelled"
                    : "Outcome"}
                </span>
              </div>
            </div>

            {/* Mutating Action Confirmation Gate UI */}
            {currentVoiceAction.lifecycleState === "awaiting_confirmation" && (
              <div className="voice-confirmation-gate" role="alertdialog" aria-labelledby="voice-confirm-heading">
                <div className="voice-confirmation-info">
                  <Lock size={18} className="confirm-icon" />
                  <div>
                    <strong id="voice-confirm-heading">
                      Confirmation Required Before Mutating Action Execution
                    </strong>
                    <p>{currentVoiceAction.humanSummary}</p>
                    <small>
                      This action modifies workspace data via{" "}
                      <code>{currentVoiceAction.targetEndpoint}</code> and requires{" "}
                      <code>{currentVoiceAction.requiredScope}</code> authorization.
                    </small>
                  </div>
                </div>
                <div className="voice-confirmation-buttons">
                  <button
                    type="button"
                    className="primary-button"
                    disabled={isLocked || confirmBusy}
                    onClick={() => void handleConfirm()}
                  >
                    <CheckCircle2 size={15} />{" "}
                    {confirmBusy ? "Executing…" : "Confirm & Execute"}
                  </button>
                  <button
                    type="button"
                    className="danger-button"
                    disabled={confirmBusy}
                    onClick={handleCancelAction}
                  >
                    <XCircle size={15} /> Cancel Action
                  </button>
                </div>
              </div>
            )}

            {/* Executing State with Cancel Control */}
            {currentVoiceAction.lifecycleState === "executing" && (
              <div className="voice-executing-bar" role="status">
                <span>
                  Executing <code>{currentVoiceAction.targetEndpoint}</code> with backend permission validation…
                </span>
                <button
                  type="button"
                  className="danger-button tiny-btn"
                  onClick={handleCancelAction}
                >
                  Cancel Execution
                </button>
              </div>
            )}

            {/* Terminal Outcome Result Feedback */}
            {(currentVoiceAction.lifecycleState === "succeeded" ||
              currentVoiceAction.lifecycleState === "failed" ||
              currentVoiceAction.lifecycleState === "cancelled") &&
              currentVoiceAction.result && (
                <div
                  className={`voice-outcome-box ${currentVoiceAction.lifecycleState}`}
                  role="status"
                >
                  <div className="voice-outcome-headline">
                    {currentVoiceAction.lifecycleState === "succeeded" ? (
                      <CheckCircle2 size={17} />
                    ) : currentVoiceAction.lifecycleState === "cancelled" ? (
                      <AlertTriangle size={17} />
                    ) : (
                      <XCircle size={17} />
                    )}
                    <div>
                      <strong>{currentVoiceAction.result.summary}</strong>
                      {typeof currentVoiceAction.result.httpStatus === "number" && (
                        <small className="tabular-nums">
                          Backend HTTP Status: {currentVoiceAction.result.httpStatus} · Verified{" "}
                          {currentVoiceAction.result.ok ? "Success" : "Rejected/Failed"}
                        </small>
                      )}
                    </div>
                  </div>

                  {currentVoiceAction.result.createdTask && (
                    <div className="voice-outcome-detail-card">
                      <span>
                        <strong>Task ID:</strong>{" "}
                        <code className="tabular-nums">{currentVoiceAction.result.createdTask.id}</code>
                      </span>
                      <span>
                        <strong>Title:</strong> {currentVoiceAction.result.createdTask.title}
                      </span>
                      <span>
                        <strong>Priority:</strong> {currentVoiceAction.result.createdTask.priority}
                      </span>
                      <button
                        type="button"
                        className="secondary-button tiny-btn"
                        onClick={() => setActive("Tasks & Workflows")}
                      >
                        View in Tasks &amp; Workflows →
                      </button>
                    </div>
                  )}

                  {currentVoiceAction.result.dailyBriefing && (
                    <div className="voice-outcome-detail-card">
                      <span className="tabular-nums">
                        <strong>Date:</strong> {currentVoiceAction.result.dailyBriefing.briefingDate}
                      </span>
                      <span className="tabular-nums">
                        <strong>Top Priorities:</strong>{" "}
                        {currentVoiceAction.result.dailyBriefing.topPrioritiesCount}
                      </span>
                      <span className="tabular-nums">
                        <strong>Due Today:</strong>{" "}
                        {currentVoiceAction.result.dailyBriefing.dueTodayCount}
                      </span>
                      <span className="tabular-nums">
                        <strong>Overdue:</strong>{" "}
                        {currentVoiceAction.result.dailyBriefing.overdueCount}
                      </span>
                      <button
                        type="button"
                        className="secondary-button tiny-btn"
                        onClick={() => setActive("Daily Assistant")}
                      >
                        Open Daily Assistant →
                      </button>
                    </div>
                  )}

                  {currentVoiceAction.result.savedMemory && (
                    <div className="voice-outcome-detail-card">
                      <span>
                        <strong>Category:</strong> {currentVoiceAction.result.savedMemory.category}
                      </span>
                      <span>
                        <strong>Saved Content:</strong>{" "}
                        {currentVoiceAction.result.savedMemory.contentPreview}
                      </span>
                      <button
                        type="button"
                        className="secondary-button tiny-btn"
                        onClick={() => setActive("Memory")}
                      >
                        Open Memory Vault →
                      </button>
                    </div>
                  )}

                  {currentVoiceAction.result.focusSession && (
                    <div className="voice-outcome-detail-card">
                      <span>
                        <strong>Task:</strong> {currentVoiceAction.result.focusSession.taskTitle}
                      </span>
                      <span className="tabular-nums">
                        <strong>Duration:</strong>{" "}
                        {currentVoiceAction.result.focusSession.plannedMinutes} mins
                      </span>
                      <button
                        type="button"
                        className="secondary-button tiny-btn"
                        onClick={() => setActive("Daily Assistant")}
                      >
                        Open Focus Timer →
                      </button>
                    </div>
                  )}
                </div>
              )}
          </div>
        )}

        {/* Redacted Voice Action Audit Log */}
        {voiceActionHistory.length > 0 && (
          <div className="voice-audit-log-box" style={{ textAlign: "left", marginTop: "16px" }}>
            <div className="voice-audit-log-head">
              <strong>
                <Clock size={14} /> Session Voice Action Audit Log (Redacted)
              </strong>
              <span className="tabular-nums">{voiceActionHistory.length} event(s)</span>
            </div>
            <div className="voice-audit-log-list">
              {voiceActionHistory.slice(0, 6).map((item) => (
                <div key={`${item.actionId}_${item.timestamp}`} className="voice-audit-log-row">
                  <span
                    className={`voice-pill ${
                      item.lifecycleState === "succeeded"
                        ? "good"
                        : item.lifecycleState === "cancelled"
                        ? "warn"
                        : "danger"
                    }`}
                  >
                    {item.lifecycleState.toUpperCase()}
                  </span>
                  <code>{item.intent}</code>
                  <span className="voice-audit-summary">{item.outcomeSummary}</span>
                  <small className="tabular-nums">
                    {item.httpStatus ? `HTTP ${item.httpStatus} · ` : ""}
                    {new Date(item.timestamp).toLocaleTimeString()}
                  </small>
                </div>
              ))}
            </div>
          </div>
        )}

        {voice.error && (
          <div className="chat-error" role="alert" style={{ marginTop: "12px" }}>
            {voice.error}
          </div>
        )}

        {/* Wake Word Engine Configuration */}
        <h3 style={{ textAlign: "left", marginTop: "28px" }}>
          Wake Word Engine ("Hey Nexora")
        </h3>
        <label className="voice-settings-toggle">
          <span>Enable Wake Word Detection</span>
          <input
            type="checkbox"
            disabled={isLocked}
            checked={Boolean(wakeWord.settings.enabled) && !isLocked}
            onChange={(e) =>
              wakeWord.updateSettings({ enabled: e.target.checked })
            }
            style={{ width: "18px", height: "18px", accentColor: "#7062df" }}
          />
        </label>

        <div className="voice-settings-grid" style={{ textAlign: "left" }}>
          <div className="voice-settings-item">
            <label htmlFor="wake-engine-select">Wake Engine Architecture</label>
            <select
              id="wake-engine-select"
              disabled={isLocked}
              value={selectedEngineId}
              onChange={(e) =>
                wakeWord.updateSettings({
                  engineId: e.target.value as WakeWordEngineId,
                })
              }
            >
              <option value="offline_acoustic">
                Offline Acoustic Mel-Trajectory DSP (100% Offline, Non-Neural)
              </option>
              <option value="keyword_speech">
                Browser Speech Keyword Spotter (Online/Vendor Speech Service)
              </option>
              <option value="audio_energy_fallback">
                Audio Energy Heuristic (Legacy Volume Fallback - Non-Keyword)
              </option>
            </select>
          </div>

          <div className="voice-settings-item">
            <label htmlFor="wake-phrase-input">Wake Target Phrase</label>
            <input
              id="wake-phrase-input"
              type="text"
              disabled={isLocked}
              value={wakeWord.settings.wakePhrase}
              onChange={(e) =>
                wakeWord.updateSettings({ wakePhrase: e.target.value })
              }
              style={{
                background: "#131f36",
                color: "#e2ecff",
                border: "1px solid #304363",
                borderRadius: "7px",
                padding: "7px",
                fontSize: "12px",
              }}
            />
          </div>

          <div className="voice-settings-item">
            <label htmlFor="wake-sensitivity">
              Wake Sensitivity:{" "}
              <span className="tabular-nums">
                {wakeWord.settings.sensitivity}
              </span>
            </label>
            <input
              id="wake-sensitivity"
              type="range"
              disabled={isLocked}
              min="0.1"
              max="1.0"
              step="0.05"
              value={wakeWord.settings.sensitivity}
              onChange={(e) =>
                wakeWord.updateSettings({
                  sensitivity: parseFloat(e.target.value),
                })
              }
            />
          </div>

          <div className="voice-settings-item">
            <label htmlFor="wake-cooldown">
              Wake Cooldown:{" "}
              <span className="tabular-nums">
                {wakeWord.settings.cooldownSeconds}s
              </span>
            </label>
            <input
              id="wake-cooldown"
              type="range"
              disabled={isLocked}
              min="1.0"
              max="6.0"
              step="0.5"
              value={wakeWord.settings.cooldownSeconds}
              onChange={(e) =>
                wakeWord.updateSettings({
                  cooldownSeconds: parseFloat(e.target.value),
                })
              }
            />
          </div>
        </div>

        {/* Explicit Consent Gate for Browser Speech Keyword Service */}
        {selectedEngineId === "keyword_speech" && (
          <div className="voice-consent-box">
            <label className="voice-consent-label">
              <input
                type="checkbox"
                disabled={isLocked}
                checked={Boolean(wakeWord.settings.cloudSpeechConsent)}
                onChange={(e) =>
                  wakeWord.updateSettings({
                    cloudSpeechConsent: e.target.checked,
                  })
                }
                style={{ width: "17px", height: "17px", accentColor: "#7062df" }}
              />
              <div>
                <strong>
                  Cloud Speech Service Consent (Required for Browser Speech Spotter)
                </strong>
                <small>
                  Chrome/Edge Web Speech API may transmit microphone audio to browser vendor
                  speech servers for phrase transcription. Leave unchecked or select Offline
                  Acoustic DSP for strict zero-network local wake detection.
                </small>
              </div>
            </label>
          </div>
        )}

        {/* Truthful Engine Telemetry */}
        <div className="voice-telemetry-box">
          <div className="voice-telemetry-head">
            <span style={{ fontWeight: 600, color: "#d5e2fb" }}>
              Active Wake Engine: {getEngineDisplayName()}
            </span>
            <span
              className={`voice-pill ${
                selectedEngineId === "offline_acoustic"
                  ? "good"
                  : selectedEngineId === "keyword_speech"
                  ? "cloud"
                  : "warn"
              }`}
            >
              {selectedEngineId === "offline_acoustic"
                ? "OFFLINE MEL DSP (NON-NEURAL)"
                : selectedEngineId === "keyword_speech"
                ? "KEYWORD SPEECH MATCHING"
                : "HEURISTIC FALLBACK"}
            </span>
          </div>

          <div className="voice-telemetry-rows">
            <div>
              <strong>Engine State:</strong>{" "}
              <span
                style={{
                  color:
                    wakeWord.state === "WakeListening"
                      ? "#8df0ca"
                      : wakeWord.state === "EmergencyLocked" ||
                        wakeWord.state === "Error"
                      ? "#ff9fab"
                      : "#ffd47e",
                }}
              >
                {wakeWord.state}
              </span>
            </div>

            {selectedEngineId === "offline_acoustic" && (
              <div className="voice-telemetry-metrics">
                <span>
                  <strong>Noise Gating:</strong> 32-Band Mel + EMA Floor + SNR Gate
                </span>
                {typeof wakeWord.engineStatus?.snrDb === "number" && (
                  <span className="tabular-nums">
                    <strong>Last SNR:</strong> {wakeWord.engineStatus.snrDb.toFixed(1)} dB
                  </span>
                )}
                {typeof wakeWord.engineStatus?.avgLatencyMs === "number" && (
                  <span className="tabular-nums">
                    <strong>Frame Latency:</strong>{" "}
                    {wakeWord.engineStatus.avgLatencyMs.toFixed(3)} ms
                  </span>
                )}
              </div>
            )}

            {wakeWord.lastActivatedAt && (
              <div>
                <strong>Last Activation:</strong>{" "}
                <span className="tabular-nums">
                  {new Date(wakeWord.lastActivatedAt).toLocaleTimeString()}
                </span>
              </div>
            )}
          </div>

          {wakeWord.error && (
            <div style={{ color: "#ff9fab", marginTop: "6px" }} role="alert">
              {wakeWord.error}
            </div>
          )}

          {(wakeWord.recoveryStatus === "circuit_open" ||
            wakeWord.state === "Error") &&
            !isLocked && (
              <div style={{ marginTop: "8px" }}>
                <button
                  type="button"
                  className="secondary-button tiny-btn"
                  onClick={wakeWord.retry}
                >
                  <RefreshCw size={12} /> Retry Wake Engine
                </button>
              </div>
            )}
        </div>

        {/* Voice Synthesis Configuration */}
        <h3 style={{ textAlign: "left", marginTop: "28px" }}>
          Speech Synthesis, Audio Devices &amp; Barge-In
        </h3>
        <div className="voice-settings-grid" style={{ textAlign: "left" }}>
          <div className="voice-settings-item">
            <label htmlFor="voice-view-mic-device">
              Microphone Input Device
            </label>
            <div style={{ display: "flex", gap: "6px", alignItems: "center" }}>
              <select
                id="voice-view-mic-device"
                disabled={isLocked}
                value={voice.settings.deviceId || ""}
                onChange={(e) =>
                  voice.updateSettings({ deviceId: e.target.value })
                }
              >
                <option value="">System Default Microphone</option>
                {(voice.audioInputDevices || []).map((d: any) => (
                  <option key={d.deviceId} value={d.deviceId}>
                    {d.label}
                  </option>
                ))}
              </select>
              {voice.refreshAudioDevices && (
                <button
                  type="button"
                  className="secondary-button tiny-btn"
                  onClick={() => void voice.refreshAudioDevices()}
                  title="Refresh connected microphones"
                  aria-label="Refresh microphones"
                >
                  <RefreshCw size={12} />
                </button>
              )}
            </div>
          </div>

          <div className="voice-settings-item">
            <label htmlFor="voice-view-lang">Language / Dialect</label>
            <select
              id="voice-view-lang"
              value={voice.settings.language}
              onChange={(e) =>
                voice.updateSettings({ language: e.target.value })
              }
            >
              <option value="hi-IN">Hindi (India - hi-IN)</option>
              <option value="en-IN">English (India / Hinglish - en-IN)</option>
              <option value="en-US">English (United States - en-US)</option>
            </select>
          </div>

          <div className="voice-settings-item">
            <label htmlFor="voice-view-name">Synthesized System Voice</label>
            <select
              id="voice-view-name"
              value={voice.settings.voiceName}
              onChange={(e) =>
                voice.updateSettings({ voiceName: e.target.value })
              }
            >
              <option value="">Auto (Per-Sentence Hindi / English Match)</option>
              {voice.voices.map((v: any) => (
                <option key={v.name} value={v.name}>
                  {v.name} ({v.lang})
                </option>
              ))}
            </select>
          </div>

          <div className="voice-settings-item">
            <label htmlFor="voice-view-volume">
              TTS Volume:{" "}
              <span className="tabular-nums">
                {Math.round(((voice.settings.volume ?? 1.0) as number) * 100)}%
              </span>
            </label>
            <input
              id="voice-view-volume"
              type="range"
              min="0"
              max="1"
              step="0.05"
              value={voice.settings.volume ?? 1.0}
              onChange={(e) =>
                voice.updateSettings({ volume: parseFloat(e.target.value) })
              }
            />
          </div>

          <div className="voice-settings-item">
            <label htmlFor="voice-view-rate">
              Speech Rate:{" "}
              <span className="tabular-nums">{voice.settings.rate}x</span>
            </label>
            <input
              id="voice-view-rate"
              type="range"
              min="0.5"
              max="2.0"
              step="0.1"
              value={voice.settings.rate}
              onChange={(e) =>
                voice.updateSettings({ rate: parseFloat(e.target.value) })
              }
            />
          </div>

          <div className="voice-settings-item">
            <label htmlFor="voice-view-pitch">
              Speech Pitch:{" "}
              <span className="tabular-nums">{voice.settings.pitch}</span>
            </label>
            <input
              id="voice-view-pitch"
              type="range"
              min="0.5"
              max="1.5"
              step="0.1"
              value={voice.settings.pitch}
              onChange={(e) =>
                voice.updateSettings({ pitch: parseFloat(e.target.value) })
              }
            />
          </div>

          <div className="voice-settings-item">
            <label htmlFor="voice-view-silence">
              End-of-Speech Silence Timeout:{" "}
              <span className="tabular-nums">
                {(((voice.settings.silenceTimeoutMs ?? 1800) as number) / 1000).toFixed(1)}s
              </span>
            </label>
            <input
              id="voice-view-silence"
              type="range"
              disabled={isLocked}
              min="1000"
              max="4000"
              step="200"
              value={voice.settings.silenceTimeoutMs ?? 1800}
              onChange={(e) =>
                voice.updateSettings({
                  silenceTimeoutMs: parseInt(e.target.value, 10),
                })
              }
            />
          </div>

          <div className="voice-settings-item">
            <label htmlFor="voice-view-vad-sensitivity">
              Barge-In Speech Sensitivity:{" "}
              <span className="tabular-nums">
                {Math.round(((voice.settings.vadSensitivity ?? 0.7) as number) * 100)}%
              </span>
            </label>
            <input
              id="voice-view-vad-sensitivity"
              type="range"
              disabled={isLocked || !(voice.settings.voiceBargeIn ?? true)}
              min="0.2"
              max="1.0"
              step="0.05"
              value={voice.settings.vadSensitivity ?? 0.7}
              onChange={(e) =>
                voice.updateSettings({
                  vadSensitivity: parseFloat(e.target.value),
                })
              }
            />
          </div>
        </div>

        {/* Toggles */}
        <label className="voice-settings-toggle">
          <span>Auto-Speak AI Responses &amp; Voice Action Outcomes (Streaming TTS)</span>
          <input
            type="checkbox"
            checked={voice.settings.autoSpeak}
            onChange={(e) =>
              voice.updateSettings({ autoSpeak: e.target.checked })
            }
            style={{ width: "18px", height: "18px", accentColor: "#7062df" }}
          />
        </label>

        <label className="voice-settings-toggle">
          <span>Hands-Free Verbal Barge-In (Interrupt NEXORA simply by speaking)</span>
          <input
            type="checkbox"
            disabled={isLocked}
            checked={Boolean(voice.settings.voiceBargeIn ?? true)}
            onChange={(e) =>
              voice.updateSettings({ voiceBargeIn: e.target.checked })
            }
            style={{ width: "18px", height: "18px", accentColor: "#7062df" }}
          />
        </label>

        <label className="voice-settings-toggle">
          <span>Auto-Send Unmatched Conversational Speech directly to AI Chat</span>
          <input
            type="checkbox"
            checked={voice.settings.autoSend}
            onChange={(e) =>
              voice.updateSettings({ autoSend: e.target.checked })
            }
            style={{ width: "18px", height: "18px", accentColor: "#7062df" }}
          />
        </label>

        <label className="voice-settings-toggle">
          <span>Hands-Free Continuous Conversation Loop (Auto-Submits &amp; Loops)</span>
          <input
            type="checkbox"
            checked={voice.settings.handsFree}
            onChange={(e) =>
              voice.updateSettings({ handsFree: e.target.checked })
            }
            style={{ width: "18px", height: "18px", accentColor: "#7062df" }}
          />
        </label>

        <label className="voice-settings-toggle">
          <span>Play Wake Word Activation Chime</span>
          <input
            type="checkbox"
            checked={wakeWord.settings.activationSound}
            onChange={(e) =>
              wakeWord.updateSettings({ activationSound: e.target.checked })
            }
            style={{ width: "18px", height: "18px", accentColor: "#7062df" }}
          />
        </label>

        {/* Privacy & Security Disclosure Box */}
        <div className="voice-privacy-box">
          <div
            style={{
              display: "flex",
              alignItems: "center",
              gap: "6px",
              marginBottom: "4px",
            }}
          >
            <ShieldCheck size={16} color="#89f3ca" />
            <strong style={{ fontSize: "12px" }}>
              Privacy, Offline DSP, Permission Gates &amp; Emergency Stop Architecture
            </strong>
          </div>
          <div>
            1. <strong>Offline Default Wake Detection:</strong> The default{" "}
            <code>offline_acoustic</code> engine evaluates Web Audio FFT frames locally via a
            32-band Mel filterbank and SNR trajectory matcher with zero network calls and no
            external API keys. It is a non-neural DSP detector (not an ONNX/Porcupine neural
            model).
          </div>
          <div>
            2. <strong>Allowlisted Intent Router &amp; Confirmation Gate:</strong> Spoken commands
            are parsed into 8 typed, allowlisted intents. Mutating actions (<code>CREATE_TASK</code>,{" "}
            <code>SAVE_MEMORY</code>, <code>START_FOCUS_SESSION</code>) always require explicit user
            confirmation and backend permission revalidation before execution. Raw shell, code, or
            OS commands are strictly rejected.
          </div>
          <div>
            3. <strong>Cloud Speech Separation &amp; Consent:</strong> Browser{" "}
            <code>SpeechRecognition</code> (used for voice command dictation and optional{" "}
            <code>keyword_speech</code> mode) may route audio through OS or browser vendor
            servers and therefore requires explicit consent before continuous wake listening.
          </div>
          <div>
            4. <strong>Emergency Stop &amp; Immediate Cleanup:</strong> Engaging Emergency Stop or
            clicking Disable All Mic immediately terminates MediaStream tracks, closes Web Audio
            contexts, cancels queued TTS, aborts pending voice actions, and blocks reactivation.
          </div>
        </div>
      </div>
    </section>
  );
};
