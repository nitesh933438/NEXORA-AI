import React, { useRef, useState } from 'react';
import type { FormEvent } from 'react';
import {
  BrainCircuit,
  Search,
  Plus,
  Square,
  RefreshCw,
  Send,
  Volume2,
  Mic,
  Check,
  X,
  ExternalLink,
  Paperclip,
  FileText,
  Image as ImageIcon,
  FileSpreadsheet,
  Sparkles,
  GitCompare,
  Eye,
  AlertTriangle,
  UploadCloud,
} from 'lucide-react';
import {
  SUPPORTED_UPLOAD_EXTENSIONS,
  buildMultimodalStatusLabel,
  formatAttachmentStructureSummary,
  type ConversationSummary,
  type AgentToolActivity,
  type PendingChatApprovalItem,
  type ResearchActivityState,
  type UploadedAttachment,
  type FileAnalysisResult,
  type ChatMessageAttachmentRef,
  type MultimodalAnalysisMode,
} from '../utils/chatStream';

function isSafeHttpUrl(raw?: string): boolean {
  if (!raw) return false;
  return /^https?:\/\//i.test(raw.trim());
}

const ANALYSIS_MODE_LABELS: Record<MultimodalAnalysisMode, string> = {
  summarize: "Summary",
  qa: "Document Q&A",
  extract: "Structured Extraction",
  key_points: "Key Points",
  ocr: "Image Text / OCR",
  compare: "Side-by-Side Comparison",
};

export interface ChatWorkspaceProps {
  activeConversationObj?: ConversationSummary;
  sending: boolean;
  messagesLoading: boolean;
  backendLabel: string;
  stopGeneration: () => void;
  researchMode: boolean;
  setResearchMode: React.Dispatch<React.SetStateAction<boolean>>;
  newConversation: () => Promise<void>;
  chatScrollRef: any;
  handleChatScroll: () => void;
  messages: Array<{
    role: "user" | "assistant";
    text: string;
    streaming?: boolean;
    agentStatus?: string;
    toolCalls?: AgentToolActivity[];
    pendingApprovals?: PendingChatApprovalItem[];
    research?: ResearchActivityState;
    detectedLanguage?: string;
    ttsLocale?: string;
    attachments?: ChatMessageAttachmentRef[];
  }>;
  agentBridge: {
    approval: {
      approved_tools: string[];
    };
  };
  agentBusy: boolean;
  handleSetAgentApproval: (approved: boolean, tools: string[]) => Promise<void>;
  onResolveChatApproval?: (
    msgIdx: number,
    approval: PendingChatApprovalItem,
    decision: "approve" | "reject" | "cancel"
  ) => Promise<void>;
  renderFormattedText: (text: string) => React.ReactNode;
  voice: {
    listening: boolean;
    speaking: boolean;
    start: (lang?: string) => void;
    stop: () => void;
    stopSpeaking: () => void;
    speak: (text: string, lang?: string) => void;
    settings: {
      language: string;
      autoSpeak: boolean;
    };
  };
  error: string;
  lastFailedPrompt?: string;
  onRetryLastPrompt?: () => void;
  message: string;
  setMessage: (msg: string) => void;
  onChatSubmit: (e: FormEvent) => void;
  setHistoryDrawerOpen?: (open: boolean) => void;
  // Phase 28 Multimodal Props
  attachments: UploadedAttachment[];
  uploadBusy: boolean;
  analyzingFileId: string | null;
  activeAnalysis: FileAnalysisResult | null;
  analysisError: string;
  selectedCompareIds: string[];
  onUploadFiles: (files: FileList | File[]) => void;
  onRemoveAttachment: (fileId: string) => void;
  onCancelFileOp: (fileId: string) => void;
  onAnalyzeAttachment: (fileId: string, mode: MultimodalAnalysisMode, question?: string) => void;
  onToggleCompareSelection: (fileId: string) => void;
  onCompareSelected: () => void;
  onClearAnalysis: () => void;
  onAskFollowUpAboutAnalysis?: (prompt: string) => void;
}

export const ChatWorkspace: React.FC<ChatWorkspaceProps> = ({
  activeConversationObj,
  sending,
  messagesLoading,
  backendLabel,
  stopGeneration,
  researchMode,
  setResearchMode,
  newConversation,
  chatScrollRef,
  handleChatScroll,
  messages,
  agentBridge,
  agentBusy,
  handleSetAgentApproval,
  onResolveChatApproval,
  renderFormattedText,
  voice,
  error,
  lastFailedPrompt,
  onRetryLastPrompt,
  message,
  setMessage,
  onChatSubmit,
  attachments,
  uploadBusy,
  analyzingFileId,
  activeAnalysis,
  analysisError,
  selectedCompareIds,
  onUploadFiles,
  onRemoveAttachment,
  onCancelFileOp,
  onAnalyzeAttachment,
  onToggleCompareSelection,
  onCompareSelected,
  onClearAnalysis,
  onAskFollowUpAboutAnalysis,
}) => {
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const dragDepthRef = useRef(0);
  const [isDraggingOver, setIsDraggingOver] = useState(false);

  const readyAttachments = attachments.filter(a => a.processing_status === "ready");
  const acceptExtensions = SUPPORTED_UPLOAD_EXTENSIONS.join(",");

  const handleDragEnter = (e: React.DragEvent<HTMLDivElement>) => {
    if (!e.dataTransfer?.types?.includes("Files")) return;
    e.preventDefault();
    e.stopPropagation();
    dragDepthRef.current += 1;
    setIsDraggingOver(true);
  };

  const handleDragOver = (e: React.DragEvent<HTMLDivElement>) => {
    if (!e.dataTransfer?.types?.includes("Files")) return;
    e.preventDefault();
    e.stopPropagation();
  };

  const handleDragLeave = (e: React.DragEvent<HTMLDivElement>) => {
    if (!e.dataTransfer?.types?.includes("Files")) return;
    e.preventDefault();
    e.stopPropagation();
    dragDepthRef.current = Math.max(0, dragDepthRef.current - 1);
    if (dragDepthRef.current === 0) {
      setIsDraggingOver(false);
    }
  };

  const handleDrop = (e: React.DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    e.stopPropagation();
    dragDepthRef.current = 0;
    setIsDraggingOver(false);
    if (e.dataTransfer?.files && e.dataTransfer.files.length > 0) {
      onUploadFiles(e.dataTransfer.files);
    }
  };

  const renderAttachmentGlyph = (att: UploadedAttachment) => {
    if (att.media_category === "image") {
      if (att.localPreviewUrl) {
        return (
          <img
            src={att.localPreviewUrl}
            alt={`Preview of ${att.filename}`}
            className="attachment-thumb"
          />
        );
      }
      return (
        <div className="attachment-icon-box" aria-hidden="true">
          <ImageIcon size={18} />
        </div>
      );
    }
    if (att.detected_format === "csv" || att.detected_format === "xlsx") {
      return (
        <div className="attachment-icon-box sheet" aria-hidden="true">
          <FileSpreadsheet size={18} />
        </div>
      );
    }
    return (
      <div className="attachment-icon-box" aria-hidden="true">
        <FileText size={18} />
      </div>
    );
  };

  return (
    <div
      className={`chat-panel ${isDraggingOver ? "chat-panel-dragging" : ""}`}
      onDragEnter={handleDragEnter}
      onDragOver={handleDragOver}
      onDragLeave={handleDragLeave}
      onDrop={handleDrop}
    >
      {isDraggingOver && (
        <div className="chat-drop-overlay" aria-live="polite">
          <UploadCloud size={34} aria-hidden="true" />
          <strong>Drop documents or images to analyze</strong>
          <small>Supported: PDF, DOCX, TXT, MD, CSV, XLSX, PNG, JPG, WEBP, GIF (max 15 MB)</small>
        </div>
      )}

      <div className="chat-heading">
        <BrainCircuit aria-hidden="true"/>
        <div className="chat-heading-info">
          <strong>{activeConversationObj ? activeConversationObj.title : "NEXORA AI"}</strong>
          <small aria-live="polite">
            {sending
              ? "Streaming live response…"
              : uploadBusy
                ? "Processing uploaded file…"
                : messagesLoading
                  ? "Loading conversation…"
                  : backendLabel}
          </small>
        </div>
        <div className="chat-heading-actions">
          {sending && (
            <button
              type="button"
              className="danger-button stop-stream-button"
              onClick={stopGeneration}
            >
              <Square size={13}/> Stop generating
            </button>
          )}
          <button
            type="button"
            className={`secondary-button research-toggle-btn ${researchMode ? "active" : ""}`}
            onClick={() => setResearchMode(prev => !prev)}
            aria-pressed={researchMode}
            title="Toggle Live Web Search & Research Mode"
          >
            <Search size={14}/> Research Mode {researchMode ? "ON" : "OFF"}
          </button>
          <button
            type="button"
            className="secondary-button"
            onClick={() => void newConversation()}
            disabled={sending}
          >
            <Plus size={15}/> New chat
          </button>
        </div>
      </div>

      <div
        className="chat-scroll-area"
        ref={chatScrollRef}
        onScroll={handleChatScroll}
        role="log"
        aria-live="polite"
        aria-label="Conversation messages"
      >
        {messagesLoading ? (
          <div className="chat-empty" role="status">
            <RefreshCw size={28} className="spin-icon"/>
            <p>Loading conversation messages…</p>
          </div>
        ) : messages.length === 0 ? (
          <div className="chat-empty">
            <BrainCircuit size={42} aria-hidden="true"/>
            <h2>Namaste! Main NEXORA AI hoon.</h2>
            <p>Apna sawaal Hindi, Hinglish ya English mein poochho — ya documents aur images drop karke analyze karo.</p>
          </div>
        ) : (
          <div className="chat-messages">
            {messages.map((m, i) => (
              <div key={i} className={`chat-bubble ${m.role} ${m.streaming ? "streaming-bubble" : ""}`}>
                <div className="chat-bubble-header">
                  <strong>{m.role === "user" ? "You" : "NEXORA AI"}</strong>
                  {m.streaming && <span className="streaming-badge">Generating…</span>}
                </div>

                {m.role === "user" && m.attachments && m.attachments.length > 0 && (
                  <div className="bubble-attachments" aria-label="Attached files">
                    {m.attachments.map(ref => (
                      <span key={ref.file_id} className="bubble-attachment-item">
                        {ref.media_category === "image" ? <ImageIcon size={11} /> : <FileText size={11} />}
                        <span>{ref.filename}</span>
                      </span>
                    ))}
                  </div>
                )}

                {m.role === "assistant" && m.research && (
                  <div className="research-activity-box" aria-live="polite">
                    <div className="research-activity-head">
                      <span className="research-activity-title">
                        <Search size={12}/> Live Web Research
                      </span>
                      <span className={`tool-badge ${m.research.error ? "tool-badge-failed" : m.research.active ? "tool-badge-running" : "tool-badge-completed"}`}>
                        {m.research.error
                          ? "Error"
                          : m.research.active
                            ? (m.research.phase || "Researching…")
                            : `${m.research.sources?.length || 0} Sources`}
                      </span>
                    </div>
                    {m.research.error && (
                      <small className="tool-call-detail tool-call-error">{m.research.error}</small>
                    )}
                    {m.research.subqueries && m.research.subqueries.length > 0 && (
                      <div className="research-queries-list">
                        {m.research.subqueries.map((sq, sqIdx) => (
                          <span key={sqIdx} className="research-query-chip">{sq}</span>
                        ))}
                      </div>
                    )}
                    {m.research.sources && m.research.sources.length > 0 && (
                      <div className="research-sources-list">
                        {m.research.sources.map((src, sIdx) => (
                          <div key={src.source_id || sIdx} className="research-source-item">
                            <span className="research-source-id">[{src.source_id || `S${sIdx + 1}`}]</span>
                            <div className="research-source-meta">
                              <strong>{src.title || src.domain || "Web Source"}</strong>
                              <small>{src.domain}{src.read_status ? ` · ${src.read_status}` : ""}</small>
                            </div>
                            {isSafeHttpUrl(src.url) && (
                              <a
                                className="research-source-link"
                                href={src.url}
                                target="_blank"
                                rel="noopener noreferrer"
                                aria-label={`Open source ${src.title || src.domain}`}
                              >
                                <ExternalLink size={12}/>
                              </a>
                            )}
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                )}

                {m.role === "assistant" && ((m.toolCalls && m.toolCalls.length > 0) || (m.streaming && m.agentStatus)) && (
                  <div className="agent-activity-box" aria-live="polite">
                    {m.streaming && m.agentStatus && (
                      <div className="agent-status-line">
                        <RefreshCw size={12} className="spin-icon"/>
                        <span>{m.agentStatus}</span>
                      </div>
                    )}
                    {m.toolCalls && m.toolCalls.length > 0 && (
                      <div className="tool-calls-list">
                        {m.toolCalls.map(tc => {
                          const badgeLabel =
                            tc.status === "completed"
                              ? "Completed"
                              : tc.status === "approval_required"
                                ? "Approval Required"
                                : tc.status === "unavailable"
                                  ? "Unavailable"
                                  : tc.status === "disabled"
                                    ? "Disabled"
                                    : tc.status === "failed"
                                      ? "Failed"
                                      : tc.status === "running"
                                        ? "Running…"
                                        : "Requested…";
                          const isToolCurrentlyApproved = agentBridge.approval.approved_tools.includes(tc.tool);
                          return (
                            <div key={tc.call_id} className="tool-call-item">
                              <div className="tool-call-main">
                                <span className="tool-call-label">{tc.label}</span>
                                <span className={`tool-badge tool-badge-${tc.status}`}>{badgeLabel}</span>
                              </div>
                              {tc.summary && (
                                <small className="tool-call-detail">{tc.summary}</small>
                              )}
                              {tc.error && (
                                <small className="tool-call-detail tool-call-error">{tc.error}</small>
                              )}
                              {tc.status === "approval_required" &&
                                !tc.artifacts?.action_id &&
                                !tc.artifacts?.approval_id && (
                                <div className="tool-approval-prompt">
                                  <span>
                                    {isToolCurrentlyApproved
                                      ? "Read-only permission granted! You can now retry your question."
                                      : `Allow NEXORA to read '${tc.tool}' from your local Windows Agent?`}
                                  </span>
                                  <div className="tool-approval-actions">
                                    {!isToolCurrentlyApproved ? (
                                      <>
                                        <button
                                          type="button"
                                          className="primary-button approval-btn"
                                          disabled={agentBusy}
                                          onClick={() => void handleSetAgentApproval(true, [tc.tool])}
                                        >
                                          <Check size={12}/> Approve Read-Only
                                        </button>
                                        <button
                                          type="button"
                                          className="danger-button approval-btn"
                                          disabled={agentBusy}
                                          onClick={() => void handleSetAgentApproval(false, [tc.tool])}
                                        >
                                          <X size={12}/> Deny
                                        </button>
                                      </>
                                    ) : (
                                      <span className="tool-badge tool-badge-completed">Approved (15m)</span>
                                    )}
                                  </div>
                                </div>
                              )}
                            </div>
                          );
                        })}
                      </div>
                    )}
                  </div>
                )}

                {m.role === "assistant" && m.pendingApprovals && m.pendingApprovals.length > 0 && (
                  <div className="agent-activity-box" aria-label="Pending Action Approvals">
                    {m.pendingApprovals.map(card => (
                      <div key={`${card.approval_type}_${card.target_id}`} className="p5-approval-card">
                        <div className="p5-approval-card-header">
                          <div>
                            <strong>{card.summary}</strong>
                            <div>
                              <small>
                                {card.action_type || card.approval_type} · <code>{card.target_id}</code>
                              </small>
                            </div>
                          </div>
                          <span
                            className={`status-pill ${
                              card.resolved_status === "succeeded" ||
                              card.resolved_status === "executed" ||
                              card.resolved_status === "approved"
                                ? "good"
                                : card.resolved_status === "cancelled" ||
                                    card.resolved_status === "rejected" ||
                                    card.resolved_status === "failed"
                                  ? "bad"
                                  : "connecting"
                            }`}
                          >
                            {card.resolved_status || "Awaiting Approval"}
                          </span>
                        </div>
                        {card.error && (
                          <small className="tool-call-detail tool-call-error">{card.error}</small>
                        )}
                        {!card.resolved_status && onResolveChatApproval && (
                          <div className="tool-approval-actions" style={{ marginTop: 8 }}>
                            <button
                              type="button"
                              className="primary-button approval-btn"
                              disabled={agentBusy}
                              onClick={() => void onResolveChatApproval(i, card, "approve")}
                            >
                              <Check size={12}/> Approve &amp; Execute
                            </button>
                            <button
                              type="button"
                              className="danger-button approval-btn"
                              disabled={agentBusy}
                              onClick={() =>
                                void onResolveChatApproval(
                                  i,
                                  card,
                                  card.approval_type === "desktop_action" ? "cancel" : "reject"
                                )
                              }
                            >
                              <X size={12}/> Cancel
                            </button>
                          </div>
                        )}
                      </div>
                    ))}
                  </div>
                )}

                <div className="chat-bubble-content">
                  {m.text ? (
                    renderFormattedText(m.text)
                  ) : m.streaming ? (
                    <p className="thinking-dots">{m.agentStatus || "Thinking…"}</p>
                  ) : null}
                </div>
                {m.role === "assistant" && m.text && !m.streaming && (
                  <button
                    type="button"
                    className="speak-button"
                    onClick={() => voice.speak(m.text, m.ttsLocale)}
                    aria-label="Listen to response"
                  >
                    <Volume2 size={14}/> Listen
                  </button>
                )}
              </div>
            ))}
          </div>
        )}
      </div>

      {(analyzingFileId || activeAnalysis || analysisError) && (
        <div className="analysis-result-panel" role="region" aria-label="Multimodal file analysis">
          <div className="analysis-panel-head">
            <div className="analysis-panel-title">
              <Sparkles size={14} aria-hidden="true" />
              <strong>
                {analyzingFileId
                  ? "Running AI multimodal analysis…"
                  : activeAnalysis
                    ? ANALYSIS_MODE_LABELS[activeAnalysis.mode] || "File Analysis"
                    : "Analysis Error"}
              </strong>
              {activeAnalysis && (
                <span className="analysis-meta-tag tabular-nums">
                  {activeAnalysis.file_ids.length} {activeAnalysis.file_ids.length === 1 ? "file" : "files"}
                  {activeAnalysis.model ? ` · ${activeAnalysis.model}` : ""}
                </span>
              )}
            </div>
            <div className="analysis-panel-controls">
              {analyzingFileId && (
                <button
                  type="button"
                  className="danger-button tiny-btn"
                  onClick={() => onCancelFileOp(analyzingFileId)}
                >
                  <X size={12} /> Cancel
                </button>
              )}
              <button
                type="button"
                className="icon-button"
                onClick={onClearAnalysis}
                aria-label="Close analysis panel"
                title="Close analysis"
              >
                <X size={14} />
              </button>
            </div>
          </div>

          {analyzingFileId ? (
            <div className="analysis-loading-row">
              <RefreshCw size={14} className="spin-icon" />
              <span>Analyzing verified file contents with NEXORA Multimodal Engine…</span>
            </div>
          ) : analysisError ? (
            <div className="analysis-error-row" role="alert">
              <AlertTriangle size={14} />
              <span>{analysisError}</span>
            </div>
          ) : activeAnalysis ? (
            <>
              <div className="analysis-panel-body">
                {renderFormattedText(activeAnalysis.analysis)}
              </div>
              {onAskFollowUpAboutAnalysis && (
                <div className="analysis-panel-footer">
                  <button
                    type="button"
                    className="secondary-button tiny-btn"
                    onClick={() =>
                      onAskFollowUpAboutAnalysis(
                        `Regarding the ${ANALYSIS_MODE_LABELS[activeAnalysis.mode].toLowerCase()} above, please explain the most important takeaways in detail.`
                      )
                    }
                  >
                    Ask follow-up in chat
                  </button>
                </div>
              )}
            </>
          ) : null}
        </div>
      )}

      {attachments.length > 0 && (
        <div className="attachment-tray" role="region" aria-label="Uploaded file attachments">
          <div className="attachment-tray-head">
            <span className="tabular-nums">
              Attached ({attachments.length}/6) · {readyAttachments.length} ready for chat context
            </span>
            {readyAttachments.length >= 2 && (
              <button
                type="button"
                className="secondary-button tiny-btn compare-trigger-btn"
                disabled={selectedCompareIds.length < 2 || Boolean(analyzingFileId)}
                onClick={onCompareSelected}
                title={
                  selectedCompareIds.length < 2
                    ? "Select 2 to 4 files using their checkboxes to compare"
                    : `Compare ${selectedCompareIds.length} selected files`
                }
              >
                <GitCompare size={13} />
                Compare Selected ({selectedCompareIds.length})
              </button>
            )}
          </div>

          <div className="attachment-list">
            {attachments.map(att => {
              const isReady = att.processing_status === "ready";
              const isActiveOp =
                att.processing_status === "uploading" ||
                att.processing_status === "scanning" ||
                att.processing_status === "analyzing" ||
                analyzingFileId === att.file_id;
              const isChecked = selectedCompareIds.includes(att.file_id);

              return (
                <div
                  key={att.file_id}
                  className={`attachment-card status-${att.processing_status}`}
                >
                  {isReady && readyAttachments.length >= 2 && (
                    <label className="attachment-compare-check" title="Select for comparison">
                      <input
                        type="checkbox"
                        checked={isChecked}
                        disabled={!isChecked && selectedCompareIds.length >= 4}
                        onChange={() => onToggleCompareSelection(att.file_id)}
                        aria-label={`Select ${att.filename} for comparison`}
                      />
                    </label>
                  )}

                  {renderAttachmentGlyph(att)}

                  <div className="attachment-info">
                    <div className="attachment-name-row">
                      <strong title={att.filename}>{att.filename}</strong>
                      <span className={`attachment-status-label status-${att.processing_status}`}>
                        {buildMultimodalStatusLabel(att)}
                      </span>
                    </div>
                    <small className="tabular-nums">
                      {formatAttachmentStructureSummary(att)}
                    </small>
                  </div>

                  <div className="attachment-actions">
                    {isReady && (
                      <>
                        <button
                          type="button"
                          className="secondary-button tiny-btn"
                          disabled={Boolean(analyzingFileId) || sending}
                          onClick={() => onAnalyzeAttachment(att.file_id, "summarize")}
                          title="Summarize file"
                        >
                          Summarize
                        </button>
                        <button
                          type="button"
                          className="secondary-button tiny-btn"
                          disabled={Boolean(analyzingFileId) || sending}
                          onClick={() => onAnalyzeAttachment(att.file_id, "key_points")}
                          title="Extract key points"
                        >
                          Key Points
                        </button>
                        <button
                          type="button"
                          className="secondary-button tiny-btn"
                          disabled={Boolean(analyzingFileId) || sending}
                          onClick={() => onAnalyzeAttachment(att.file_id, "extract")}
                          title="Extract structured facts or tables"
                        >
                          Extract
                        </button>
                        {att.media_category === "image" && (
                          <button
                            type="button"
                            className="secondary-button tiny-btn"
                            disabled={Boolean(analyzingFileId) || sending}
                            onClick={() => onAnalyzeAttachment(att.file_id, "ocr")}
                            title="Extract readable text (OCR)"
                          >
                            <Eye size={12} /> OCR
                          </button>
                        )}
                      </>
                    )}

                    {isActiveOp && (
                      <button
                        type="button"
                        className="danger-button tiny-btn"
                        onClick={() => onCancelFileOp(att.file_id)}
                        aria-label={`Cancel operation for ${att.filename}`}
                      >
                        Cancel
                      </button>
                    )}

                    <button
                      type="button"
                      className="icon-button attachment-remove-btn"
                      onClick={() => onRemoveAttachment(att.file_id)}
                      aria-label={`Remove ${att.filename}`}
                      title="Remove attachment"
                    >
                      <X size={14} />
                    </button>
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      )}

      {error && (
        <div className="chat-error" role="alert">
          <span>{error}</span>
          {lastFailedPrompt && onRetryLastPrompt && !sending && (
            <button
              type="button"
              className="secondary-button ml-2.5"
              onClick={onRetryLastPrompt}
            >
              <RefreshCw size={13}/> Retry
            </button>
          )}
        </div>
      )}

      <form className="chat-input" onSubmit={onChatSubmit}>
        <input
          ref={fileInputRef}
          type="file"
          multiple
          accept={acceptExtensions}
          className="hidden-file-input"
          aria-label="Upload documents or images"
          onChange={e => {
            if (e.target.files && e.target.files.length > 0) {
              onUploadFiles(e.target.files);
              e.target.value = "";
            }
          }}
        />
        <button
          type="button"
          className="attach-file-btn"
          disabled={sending}
          onClick={() => fileInputRef.current?.click()}
          title="Attach PDF, DOCX, TXT, MD, CSV, XLSX, or Image"
          aria-label="Attach document or image"
        >
          <Paperclip size={17} />
        </button>
        <input
          value={message}
          onChange={e => setMessage(e.target.value)}
          placeholder={
            voice.listening
              ? "Listening to your voice..."
              : readyAttachments.length > 0
                ? "Ask anything about your attached files…"
                : "Ask NEXORA anything in Hindi, Hinglish or English…"
          }
          aria-label="Message NEXORA AI"
          disabled={sending}
          maxLength={8000}
        />
        <button
          type="button"
          className={`voice-mic-button ${voice.listening ? "listening" : ""}`}
          onClick={() => voice.listening ? voice.stop() : voice.start(voice.settings.language)}
          title={voice.listening ? "Stop listening" : "Start voice input"}
          aria-label={voice.listening ? "Stop voice input" : "Start voice input"}
        >
          <Mic size={17}/>
        </button>
        {sending ? (
          <button
            type="button"
            className="stop-btn"
            onClick={stopGeneration}
            aria-label="Stop generation"
            title="Stop generating"
          >
            <Square size={16}/>
          </button>
        ) : (
          <button type="submit" disabled={!message.trim()} aria-label="Send message">
            <Send size={18}/>
          </button>
        )}
      </form>
      <p className="chat-disclaimer">AI can make mistakes. Verify important information.</p>
    </div>
  );
};

