import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { FormEvent } from "react";
import {
  Code2, Command, Database, LayoutDashboard,
  Mic, Monitor, Settings, ShieldCheck, MessageSquare,
  Sparkles, Smartphone,
  History, ListTodo, Compass
} from "lucide-react";
import { useBrowserVoice, type VoiceTranscriptMeta } from "./hooks/useBrowserVoice";
import { useWakeWord } from "./hooks/useWakeWord";
import {
  VoiceConversationController,
  type VoiceConversationPhase,
} from "./utils/voiceConversationMachine";
import {
  VoiceActionLifecycleEngine,
  resolveVoiceNavigationCommand,
  type VoiceActionRecord,
  type VoiceActionAuditEntry,
} from "./utils/voiceIntentEngine";
import { TaskWorkspace } from "./components/TaskWorkspace";
import { ProactiveDashboard } from "./components/ProactiveDashboard";
import { Sidebar } from "./components/Sidebar";
import { TopBar } from "./components/TopBar";
import { OverviewDashboard } from "./components/OverviewDashboard";
import { ConversationHistory } from "./components/ConversationHistory";
import { ChatWorkspace } from "./components/ChatWorkspace";
import { VoiceAssistantView } from "./components/VoiceAssistantView";
import { MemoryView } from "./components/MemoryView";
import { DevicesView } from "./components/DevicesView";
import { MobileCompanionView } from "./components/MobileCompanionView";
import { AutomationConsoleView } from "./components/AutomationConsoleView";
import { DeveloperConsoleView } from "./components/DeveloperConsoleView";
import { SettingsView } from "./components/SettingsView";
import { AppRuntimeNotices } from "./components/AppRuntimeNotices";
import { apiFetch, clearAuthSession } from "./utils/apiClient";
import {
  parseSSEBuffer,
  filterConversations,
  formatRelativeActivity,
  splitMarkdownBlocks,
  applyAgentSSEEvent,
  applyResearchSSEEvent,
  extractTurnMetadata,
  extractTurnAttachments,
  extractPendingApprovalFromFrame,
  resolveTurnTtsLocale,
  validateClientFileBeforeUpload,
  type ConversationSummary,
  type AgentToolActivity,
  type PendingChatApprovalItem,
  type ResearchActivityState,
  type UploadedAttachment,
  type FileAnalysisResult,
  type ChatMessageAttachmentRef,
  type MultimodalAnalysisMode,
} from "./utils/chatStream";
import "./index.css";

type Page = "Overview" | "Daily Assistant" | "AI Chat" | "Tasks & Workflows" | "Voice Assistant" | "My Devices" | "Mobile Companion" | "Automation" | "Developer Mode" | "Memory" | "Settings";
type Status = "checking" | "online" | "offline";
type ChatMessage = {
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
};
type Memory = { id: number; content: string; created_at?: string };

interface WindowsAgentToolMeta {
  name: string;
  label: string;
  requires_approval: boolean;
  approved: boolean;
}

interface WindowsAgentStatusSnapshot {
  state: "offline" | "connecting" | "connected" | "error" | "emergency_stopped";
  ui_label: "Agent Offline" | "Agent Connecting" | "Agent Connected" | "Agent Error" | "Emergency Stopped";
  connected: boolean;
  manually_disconnected: boolean;
  emergency_stopped?: boolean;
  token_configured: boolean;
  bridge_url: string;
  bind_host: string;
  last_heartbeat_utc: string | null;
  error: string | null;
  runtime_summary: {
    agent_version?: string;
    platform?: string;
    architecture?: string;
    bind_host?: string;
    read_only_mode?: boolean;
    uptime_seconds?: number;
  } | null;
  available_tools: WindowsAgentToolMeta[];
  approval: {
    approval_required_tools: string[];
    approved_tools: string[];
    all_read_only_approved: boolean;
    pending_requests: Array<{ tool: string; args?: Record<string, any>; requested_at: string }>;
    emergency_stopped?: boolean;
  };
}

const CONFIGURED_API = (import.meta.env.VITE_API_BASE_URL ?? "").trim();
const DEFAULT_API =
  CONFIGURED_API ||
  (typeof window !== "undefined" && window.location.protocol === "file:"
    ? "http://127.0.0.1:8000"
    : "");

const pages: { name: Page; icon: any }[] = [
  { name: "Overview", icon: LayoutDashboard },
  { name: "Daily Assistant", icon: Compass },
  { name: "AI Chat", icon: MessageSquare },
  { name: "Tasks & Workflows", icon: ListTodo },
  { name: "Voice Assistant", icon: Mic },
  { name: "My Devices", icon: Monitor },
  { name: "Mobile Companion", icon: Smartphone },
  { name: "Automation", icon: Command },
  { name: "Developer Mode", icon: Code2 },
  { name: "Memory", icon: Database },
  { name: "Settings", icon: Settings },
];

// resolveVoiceNavigationCommand is imported from ./utils/voiceIntentEngine for backward compatibility.

function renderFormattedText(text: string) {
  const blocks = splitMarkdownBlocks(text);
  return blocks.map((block, idx) => {
    if (block.type === "code_block") {
      return (
        <pre key={idx} className="chat-code-block">
          {block.language && <div className="chat-code-lang">{block.language}</div>}
          <code>{block.content}</code>
        </pre>
      );
    }
    // Render inline bold (**text**) and inline code (`code`) safely via React elements
    const parts = block.content.split(/(\*\*[^*]+\*\*|`[^`]+`)/g);
    return (
      <p key={idx} className="chat-paragraph">
        {parts.map((part, pIdx) => {
          if (part.startsWith("**") && part.endsWith("**") && part.length > 4) {
            return <strong key={pIdx} className="chat-inline-bold">{part.slice(2, -2)}</strong>;
          }
          if (part.startsWith("`") && part.endsWith("`") && part.length > 2) {
            return <code key={pIdx} className="chat-inline-code">{part.slice(1, -1)}</code>;
          }
          return <span key={pIdx}>{part}</span>;
        })}
      </p>
    );
  });
}

function App() {
  const [active, setActive] = useState<Page>(() => {
    if (typeof window !== "undefined") {
      const mode = new URLSearchParams(window.location.search).get("mode");
      if (mode === "companion") return "Mobile Companion";
    }
    return "Overview";
  });
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [backend, setBackend] = useState<Status>("checking");
  const [message, setMessage] = useState("");
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [conversationId, setConversationId] = useState<string | null>(() => localStorage.getItem("nexora_conversation_id"));
  const [sending, setSending] = useState(false);
  const [error, setError] = useState("");
  const [researchMode, setResearchMode] = useState(false);

  // Conversation history state
  const [conversations, setConversations] = useState<ConversationSummary[]>([]);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [historyError, setHistoryError] = useState("");
  const [messagesLoading, setMessagesLoading] = useState(false);
  const [historySearch, setHistorySearch] = useState("");
  const [historyDrawerOpen, setHistoryDrawerOpen] = useState(false);
  const [editingConvId, setEditingConvId] = useState<string | null>(null);
  const [editingTitle, setEditingTitle] = useState("");
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);
  const [draftsByConv, setDraftsByConv] = useState<Record<string, string>>({});

  // Phase 28 Multimodal attachments & analysis state
  const [attachments, setAttachments] = useState<UploadedAttachment[]>([]);
  const [uploadBusy, setUploadBusy] = useState(false);
  const [analyzingFileId, setAnalyzingFileId] = useState<string | null>(null);
  const [activeAnalysis, setActiveAnalysis] = useState<FileAnalysisResult | null>(null);
  const [analysisError, setAnalysisError] = useState("");
  const [selectedCompareIds, setSelectedCompareIds] = useState<string[]>([]);
  const uploadAbortRefs = useRef<Map<string, AbortController>>(new Map());
  const analysisAbortRef = useRef<AbortController | null>(null);
  const blobUrlsRef = useRef<Set<string>>(new Set());

  // Memory & settings state
  const [memories, setMemories] = useState<Memory[]>([]);
  const [memoryInput, setMemoryInput] = useState("");
  const [memoryBusy, setMemoryBusy] = useState(false);
  const [memoryEnabled, setMemoryEnabled] = useState(true);
  const [memoryToggleBusy, setMemoryToggleBusy] = useState(false);
  const [lastFailedPrompt, setLastFailedPrompt] = useState("");
  const [apiUrl, setApiUrl] = useState<string>(() => localStorage.getItem("nexora_api_url") || DEFAULT_API);
  const [settingsUrl, setSettingsUrl] = useState(apiUrl);
  const [settingsSaved, setSettingsSaved] = useState(false);

  // Phase 8 / Universal Appearance Theme state (system | dark | light)
  const [themeMode, setThemeMode] = useState<'system' | 'dark' | 'light'>(() => {
    try {
      const stored = localStorage.getItem("nexora_theme");
      if (stored === "light" || stored === "dark" || stored === "system") return stored;
    } catch {}
    return "system";
  });

  const [systemPrefersDark, setSystemPrefersDark] = useState<boolean>(() => {
    if (typeof window === "undefined" || !window.matchMedia) return true;
    return window.matchMedia("(prefers-color-scheme: dark)").matches;
  });

  useEffect(() => {
    if (typeof window === "undefined" || !window.matchMedia) return;
    const mq = window.matchMedia("(prefers-color-scheme: dark)");
    const onChange = (event: MediaQueryListEvent) => setSystemPrefersDark(event.matches);
    mq.addEventListener("change", onChange);
    return () => mq.removeEventListener("change", onChange);
  }, []);

  const theme: 'dark' | 'light' =
    themeMode === "system" ? (systemPrefersDark ? "dark" : "light") : themeMode;

  useEffect(() => {
    try {
      document.documentElement.setAttribute("data-theme", theme);
      document.documentElement.classList.toggle("dark", theme === "dark");
      localStorage.setItem("nexora_theme", themeMode);
    } catch {}
  }, [theme, themeMode]);

  const toggleTheme = useCallback(() => {
    setThemeMode((prev) => {
      const currentEffective = prev === "system" ? (systemPrefersDark ? "dark" : "light") : prev;
      return currentEffective === "dark" ? "light" : "dark";
    });
  }, [systemPrefersDark]);
  const sendChatRef = useRef<((text: string, voiceTurnId?: string) => Promise<void>) | null>(null);
  const voiceAutoSubmitRef = useRef(false);
  const conversationCtrlRef = useRef<VoiceConversationController>(new VoiceConversationController());
  const [conversationPhase, setConversationPhase] = useState<VoiceConversationPhase>("idle");
  const wakeWordRef = useRef<any>(null);
  const voiceRef = useRef<any>(null);
  const emergencyRef = useRef(false);
  const pttHeldRef = useRef(false);
  const lastTurnWasVoiceRef = useRef(false);
  const currentTurnLocaleRef = useRef<string | undefined>(undefined);

  // Phase 4.2 Windows Local Agent Bridge & Human Approval state
  const [agentBridge, setAgentBridge] = useState<WindowsAgentStatusSnapshot>({
    state: "offline",
    ui_label: "Agent Offline",
    connected: false,
    manually_disconnected: false,
    token_configured: false,
    bridge_url: "http://127.0.0.1:8765",
    bind_host: "127.0.0.1",
    last_heartbeat_utc: null,
    error: null,
    runtime_summary: null,
    available_tools: [
      { name: "get_windows_system_info", label: "Windows System Information", requires_approval: true, approved: false },
      { name: "list_running_processes", label: "Running Windows Processes (Sanitized)", requires_approval: true, approved: false },
      { name: "list_installed_applications", label: "Installed Applications Summary", requires_approval: true, approved: false },
      { name: "get_agent_status", label: "Windows Agent Bridge Status", requires_approval: false, approved: true },
    ],
    approval: {
      approval_required_tools: ["get_windows_system_info", "list_running_processes", "list_installed_applications"],
      approved_tools: [],
      all_read_only_approved: false,
      pending_requests: [],
    },
  });
  const [agentBusy, setAgentBusy] = useState(false);

  const isVoiceEmergencyLocked = Boolean(
    agentBridge?.approval?.emergency_stopped ||
    agentBridge?.emergency_stopped ||
    agentBridge?.state === "emergency_stopped"
  );
  emergencyRef.current = isVoiceEmergencyLocked;

  const [currentVoiceAction, setCurrentVoiceAction] = useState<VoiceActionRecord | null>(null);
  const [voiceActionHistory, setVoiceActionHistory] = useState<VoiceActionAuditEntry[]>([]);
  const loadMemoriesRef = useRef<(() => Promise<void>) | null>(null);
  const loadAgentStatusRef = useRef<((probe?: boolean) => Promise<void>) | null>(null);

  const voiceActionEngineRef = useRef<VoiceActionLifecycleEngine | null>(null);
  if (!voiceActionEngineRef.current) {
    voiceActionEngineRef.current = new VoiceActionLifecycleEngine({
      baseApi: apiUrl.trim(),
      initialEmergencyStopped: isVoiceEmergencyLocked,
      callbacks: {
        onNavigate: (targetPage) => {
          setActive(targetPage);
          setSidebarOpen(false);
          setError("");
        },
        onStopVoiceActions: () => {
          voiceRef.current?.stop();
          voiceRef.current?.stopSpeaking();
          const res = conversationCtrlRef.current.onInterrupted();
          setConversationPhase(res.snapshot.phase);
        },
        onMemorySaved: () => {
          void loadMemoriesRef.current?.();
        },
        onSystemStatusChecked: (status) => {
          setBackend(status.status === "healthy" ? "online" : "offline");
        },
        onAgentStatusChecked: () => {
          void loadAgentStatusRef.current?.(false);
        },
        onStateChange: (action, history) => {
          setCurrentVoiceAction(action);
          setVoiceActionHistory(history);
        },
      },
    });
  }

  const speakVoiceActionOutcomeIfEnabled = useCallback((action: VoiceActionRecord | null) => {
    if (!action || emergencyRef.current) return;
    if (!voiceRef.current?.settings?.autoSpeak) return;
    if (action.intent === "STOP_VOICE_ACTIONS") return;

    if (action.lifecycleState === "awaiting_confirmation") {
      voiceRef.current.speak(
        `Confirmation required to ${action.humanSummary}. Please confirm or cancel.`,
        voiceRef.current.settings.language
      );
      return;
    }

    if (
      (action.lifecycleState === "succeeded" || action.lifecycleState === "failed") &&
      action.result?.spokenSummary
    ) {
      voiceRef.current.speak(
        action.result.spokenSummary,
        voiceRef.current.settings.language
      );
    }
  }, []);

  const handleExecuteVoiceCommand = useCallback(
    async (rawCommand: string, options?: { treatUnmatchedAsRejectedCommand?: boolean }) => {
      const engine = voiceActionEngineRef.current;
      if (!engine) return null;
      const res = await engine.processTranscript(rawCommand, options);
      if (res.handled && res.action) {
        speakVoiceActionOutcomeIfEnabled(res.action);
      }
      return res;
    },
    [speakVoiceActionOutcomeIfEnabled]
  );

  const handleConfirmVoiceAction = useCallback(
    async (actionId?: string) => {
      const engine = voiceActionEngineRef.current;
      if (!engine) return null;
      const updated = await engine.confirmAndExecute(actionId);
      speakVoiceActionOutcomeIfEnabled(updated);
      return updated;
    },
    [speakVoiceActionOutcomeIfEnabled]
  );

  const handleCancelVoiceAction = useCallback((reason = "Cancelled by user") => {
    const engine = voiceActionEngineRef.current;
    if (!engine) return null;
    return engine.cancelActiveAction(reason);
  }, []);

  const voice = useBrowserVoice(
    useCallback(
      (finalText: string, meta?: VoiceTranscriptMeta) => {
        if (!finalText) return;
        setMessage(finalText);

        void (async () => {
          const engine = voiceActionEngineRef.current;
          if (engine) {
            const intentOutcome = await engine.processTranscript(finalText);
            if (intentOutcome.handled) {
              const cmdRes = conversationCtrlRef.current.onCommandCaptured(
                meta?.turnId || null,
                false
              );
              setConversationPhase(cmdRes.snapshot.phase);
              if (cmdRes.accepted && intentOutcome.action) {
                speakVoiceActionOutcomeIfEnabled(intentOutcome.action);
              }
              return;
            }
          }

          // Fallback for legacy navigation check if engine was unavailable
          const navigationTarget = resolveVoiceNavigationCommand(finalText);
          if (navigationTarget) {
            const navigationResult = conversationCtrlRef.current.onCommandCaptured(
              meta?.turnId || null,
              false
            );
            setConversationPhase(navigationResult.snapshot.phase);
            if (navigationResult.accepted) {
              setActive(navigationTarget);
              setSidebarOpen(false);
              setError("");
            }
            return;
          }

          const autoSubmit = Boolean(voiceAutoSubmitRef.current);
          const res = conversationCtrlRef.current.onCommandCaptured(
            meta?.turnId || null,
            autoSubmit
          );
          setConversationPhase(res.snapshot.phase);
          if (!res.accepted) {
            return;
          }
          if (autoSubmit && sendChatRef.current) {
            lastTurnWasVoiceRef.current = true;
            if (wakeWordRef.current?.settings?.enabled) {
              wakeWordRef.current.setExternalState("Processing");
            }
            void sendChatRef.current(finalText, res.snapshot.activeTurnId || meta?.turnId);
          }
        })();
      },
      [speakVoiceActionOutcomeIfEnabled]
    ),
    {
      emergencyStopped: isVoiceEmergencyLocked,
      canRestartCommand: useCallback((turnId: string) => {
        const res = conversationCtrlRef.current.canRestartCommandRecognition(turnId);
        setConversationPhase(res.snapshot.phase);
        return res.accepted;
      }, []),
      onCommandEndedEmpty: useCallback((_reason: string, turnId?: string) => {
        const res = conversationCtrlRef.current.onCommandCancelledOrEmpty(turnId);
        setConversationPhase(res.snapshot.phase);
      }, []),
      onTtsStarted: useCallback((sessionId: string) => {
        const res = conversationCtrlRef.current.onTtsStarted(sessionId);
        setConversationPhase(res.snapshot.phase);
        if (wakeWordRef.current?.settings?.enabled) {
          wakeWordRef.current.setExternalState("Speaking");
        }
      }, []),
      onTtsSessionComplete: useCallback((sessionId: string) => {
        const res = conversationCtrlRef.current.onTtsPlaybackCompleted(sessionId);
        setConversationPhase(res.snapshot.phase);
        // Preserve non-wake hands-free continuous conversation loop when wake word is disabled
        if (
          !wakeWordRef.current?.settings?.enabled &&
          voiceRef.current?.settings?.handsFree &&
          lastTurnWasVoiceRef.current &&
          !emergencyRef.current &&
          !(typeof document !== "undefined" && document.hidden)
        ) {
          lastTurnWasVoiceRef.current = false;
          window.setTimeout(() => {
            if (
              !emergencyRef.current &&
              !(typeof document !== "undefined" && document.hidden) &&
              voiceRef.current &&
              !voiceRef.current.listening &&
              !voiceRef.current.speaking
            ) {
              const cmdRes = conversationCtrlRef.current.beginCommandListening({ isPtt: false });
              setConversationPhase(cmdRes.snapshot.phase);
              if (cmdRes.accepted) {
                voiceRef.current.start(voiceRef.current.settings.language, {
                  turnId: cmdRes.snapshot.activeTurnId || undefined,
                  isWakeTriggered: false,
                });
              }
            }
          }, 250);
        }
      }, []),
      onTtsSessionInterrupted: useCallback(() => {
        const res = conversationCtrlRef.current.onInterrupted();
        setConversationPhase(res.snapshot.phase);
      }, []),
      onBargeInDetected: useCallback(() => {
        const interRes = conversationCtrlRef.current.onInterrupted();
        setConversationPhase(interRes.snapshot.phase);
        if (
          emergencyRef.current ||
          (typeof document !== "undefined" && document.hidden)
        ) {
          return;
        }
        const cmdRes = conversationCtrlRef.current.beginCommandListening({ isPtt: false });
        setConversationPhase(cmdRes.snapshot.phase);
        if (cmdRes.accepted && voiceRef.current) {
          if (wakeWordRef.current?.settings?.enabled) {
            wakeWordRef.current.setExternalState("CommandListening");
          }
          window.setTimeout(() => {
            if (
              !emergencyRef.current &&
              !(typeof document !== "undefined" && document.hidden) &&
              voiceRef.current &&
              !voiceRef.current.listening
            ) {
              voiceRef.current.start(voiceRef.current.settings.language, {
                turnId: cmdRes.snapshot.activeTurnId || undefined,
                isWakeTriggered: false,
              });
            }
          }, 90);
        }
      }, []),
    }
  );
  voiceRef.current = voice;
  voiceAutoSubmitRef.current = Boolean(voice.settings.autoSend || voice.settings.handsFree);

  const wakeWord = useWakeWord(
    useCallback(() => {
      const wakeRes = conversationCtrlRef.current.onWakeDetected();
      setConversationPhase(wakeRes.snapshot.phase);
      if (!wakeRes.accepted) return;

      const turnId = wakeRes.snapshot.activeTurnId;
      void (async () => {
        if (wakeWordRef.current) {
          await wakeWordRef.current.pauseAndRelease();
        }
        if (
          emergencyRef.current ||
          (typeof document !== "undefined" && document.hidden) ||
          !turnId
        ) {
          const cancelRes = conversationCtrlRef.current.onCommandCancelledOrEmpty(turnId);
          setConversationPhase(cancelRes.snapshot.phase);
          return;
        }
        const cmdRes = conversationCtrlRef.current.beginCommandListening({ turnId });
        setConversationPhase(cmdRes.snapshot.phase);
        if (!cmdRes.accepted) return;

        if (wakeWordRef.current?.settings?.enabled) {
          wakeWordRef.current.setExternalState("CommandListening");
        }
        const started = voiceRef.current?.start(voiceRef.current.settings.language, {
          turnId,
          isWakeTriggered: true,
        });
        if (!started) {
          const failRes = conversationCtrlRef.current.onCommandCancelledOrEmpty(turnId);
          setConversationPhase(failRes.snapshot.phase);
        }
      })();
    }, []),
    undefined,
    {
      emergencyStopped: isVoiceEmergencyLocked,
      deviceId: voice.settings.deviceId,
      assistantSpeaking:
        voice.speaking &&
        conversationPhase !== "returning_to_standby" &&
        conversationPhase !== "wake_standby",
    }
  );
  wakeWordRef.current = wakeWord;

  // Keep conversation controller & voice action engine synchronized with Emergency Stop, wake-enabled state, and tab visibility
  useEffect(() => {
    const res = conversationCtrlRef.current.setEmergencyLocked(isVoiceEmergencyLocked);
    setConversationPhase(res.snapshot.phase);
    voiceActionEngineRef.current?.setEmergencyStopped(
      isVoiceEmergencyLocked,
      "Emergency Stop engaged — voice action cancelled"
    );
  }, [isVoiceEmergencyLocked]);

  useEffect(() => {
    const res = conversationCtrlRef.current.setWakeEnabled(Boolean(wakeWord.settings.enabled));
    setConversationPhase(res.snapshot.phase);
  }, [wakeWord.settings.enabled]);

  useEffect(() => {
    const onVisChange = () => {
      const res = conversationCtrlRef.current.setTabHidden(document.hidden);
      setConversationPhase(res.snapshot.phase);
    };
    document.addEventListener("visibilitychange", onVisChange);

    // Pause voice/wake capture cleanly when desktop Electron window is hidden to tray
    const desktopApi = (window as unknown as {
      nexoraAPI?: {
        on?: (channel: string, listener: (...args: unknown[]) => void) => () => void;
      };
    }).nexoraAPI;
    const unsubscribeDesktopVisibility = desktopApi?.on?.("nexora:window-visibility-changed", (payload: unknown) => {
      const visible = Boolean((payload as { visible?: boolean } | null)?.visible);
      const res = conversationCtrlRef.current.setTabHidden(!visible);
      setConversationPhase(res.snapshot.phase);
      if (!visible) {
        voiceRef.current?.stop();
        voiceRef.current?.stopSpeaking();
      }
    });

    return () => {
      document.removeEventListener("visibilitychange", onVisChange);
      unsubscribeDesktopVisibility?.();
    };
  }, []);

  // Deterministic return to wake standby: executes ONLY after response settles AND voice.speaking is false
  useEffect(() => {
    if (
      conversationPhase === "returning_to_standby" &&
      !voice.speaking &&
      !sending &&
      !isVoiceEmergencyLocked &&
      !(typeof document !== "undefined" && document.hidden)
    ) {
      const res = conversationCtrlRef.current.completeReturnToStandby();
      setConversationPhase(res.snapshot.phase);
      if (res.snapshot.phase === "wake_standby" && wakeWord.settings.enabled) {
        void wakeWord.resumeImmediate();
      }
    }
  }, [
    conversationPhase,
    voice.speaking,
    sending,
    isVoiceEmergencyLocked,
    wakeWord,
  ]);

  // Wrap manual voice input & PTT so wake engine cleanly releases the mic first
  const startManualVoice = useCallback(async (customLang?: string) => {
    if (emergencyRef.current || (typeof document !== "undefined" && document.hidden)) return;
    if (
      wakeWordRef.current &&
      (wakeWordRef.current.state === "WakeListening" ||
        wakeWordRef.current.state === "Initializing")
    ) {
      await wakeWordRef.current.pauseAndRelease();
    }
    const cmdRes = conversationCtrlRef.current.beginCommandListening({ isPtt: false });
    setConversationPhase(cmdRes.snapshot.phase);
    if (!cmdRes.accepted) return;
    if (wakeWordRef.current?.settings?.enabled) {
      wakeWordRef.current.setExternalState("CommandListening");
    }
    const started = voiceRef.current.start(customLang || voiceRef.current.settings.language, {
      turnId: cmdRes.snapshot.activeTurnId || undefined,
      isWakeTriggered: false,
    });
    if (!started) {
      const failRes = conversationCtrlRef.current.onCommandCancelledOrEmpty(cmdRes.snapshot.activeTurnId);
      setConversationPhase(failRes.snapshot.phase);
    }
  }, []);

  const startManualPtt = useCallback(() => {
    if (emergencyRef.current || (typeof document !== "undefined" && document.hidden)) return;
    pttHeldRef.current = true;
    void (async () => {
      if (
        wakeWordRef.current &&
        (wakeWordRef.current.state === "WakeListening" ||
          wakeWordRef.current.state === "Initializing")
      ) {
        await wakeWordRef.current.pauseAndRelease();
      }
      if (!pttHeldRef.current || emergencyRef.current || (typeof document !== "undefined" && document.hidden)) {
        return;
      }
      const cmdRes = conversationCtrlRef.current.beginCommandListening({ isPtt: true });
      setConversationPhase(cmdRes.snapshot.phase);
      if (!cmdRes.accepted) return;
      if (wakeWordRef.current?.settings?.enabled) {
        wakeWordRef.current.setExternalState("CommandListening");
      }
      voiceRef.current.startPtt(cmdRes.snapshot.activeTurnId || undefined);
    })();
  }, []);

  const stopManualPtt = useCallback(() => {
    pttHeldRef.current = false;
    voiceRef.current.stopPtt();
  }, []);

  const voiceWithHandoff = useMemo(
    () => ({
      ...voice,
      start: startManualVoice,
      startPtt: startManualPtt,
      stopPtt: stopManualPtt,
    }),
    [voice, startManualVoice, startManualPtt, stopManualPtt]
  );

  // Streaming & smart autoscroll refs
  const abortControllerRef = useRef<AbortController | null>(null);
  const userStoppedRef = useRef(false);
  const skipNextRestoreRef = useRef(false);
  const chatScrollRef = useRef<HTMLDivElement | null>(null);
  const isNearBottomRef = useRef(true);

  const baseApi = apiUrl.trim();

  const handleChatScroll = () => {
    const el = chatScrollRef.current;
    if (!el) return;
    const distanceFromBottom = el.scrollHeight - el.scrollTop - el.clientHeight;
    isNearBottomRef.current = distanceFromBottom < 90;
  };

  const scrollToBottomIfPinned = useCallback((force = false) => {
    const el = chatScrollRef.current;
    if (!el) return;
    if (force || isNearBottomRef.current) {
      el.scrollTop = el.scrollHeight;
    }
  }, []);

  useEffect(() => {
    scrollToBottomIfPinned(false);
  }, [messages, scrollToBottomIfPinned]);

  const checkHealth = useCallback(async () => {
    try {
      const r = await apiFetch(baseApi, "/health");
      if (!r.ok) throw new Error();
      const d = await r.json();
      setBackend(d.status === "healthy" ? "online" : "offline");
    } catch {
      setBackend("offline");
    }
  }, [baseApi]);

  const loadConversations = useCallback(async () => {
    setHistoryLoading(true);
    setHistoryError("");
    try {
      const r = await apiFetch(baseApi, "/conversations");
      if (!r.ok) throw new Error("Could not load conversation history.");
      const data: ConversationSummary[] = await r.json();
      setConversations(Array.isArray(data) ? data : []);
    } catch (e) {
      setHistoryError(e instanceof Error ? e.message : "Failed to load conversation history.");
    } finally {
      setHistoryLoading(false);
    }
  }, [baseApi]);

  const loadMemories = useCallback(async () => {
    try {
      const [memRes, settingsRes] = await Promise.all([
        apiFetch(baseApi, "/memories"),
        apiFetch(baseApi, "/memories/settings").catch(() => null),
      ]);
      if (!memRes.ok) throw new Error("Memory service unavailable");
      setMemories(await memRes.json());
      if (settingsRes && settingsRes.ok) {
        const sData = await settingsRes.json();
        if (typeof sData?.memory_enabled === "boolean") {
          setMemoryEnabled(sData.memory_enabled);
        }
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not load memories");
    }
  }, [baseApi]);

  const toggleMemoryEnabled = useCallback(async (enabled: boolean) => {
    setMemoryToggleBusy(true);
    setError("");
    try {
      const r = await apiFetch(baseApi, "/memories/settings", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ memory_enabled: enabled }),
      });
      const data = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(data?.detail || "Could not update memory setting.");
      setMemoryEnabled(Boolean(data.memory_enabled));
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not update memory setting.");
    } finally {
      setMemoryToggleBusy(false);
    }
  }, [baseApi]);

  const loadAgentStatus = useCallback(async (probe = true) => {
    try {
      const r = await apiFetch(baseApi, `/agent/status?probe=${probe ? "true" : "false"}`);
      if (!r.ok) throw new Error("Could not check Windows Local Agent status.");
      const data: WindowsAgentStatusSnapshot = await r.json();
      setAgentBridge(data);
    } catch {
      setAgentBridge(prev => ({
        ...prev,
        state: "offline",
        ui_label: "Agent Offline",
        connected: false,
      }));
    }
  }, [baseApi]);

  const handleConnectAgent = async () => {
    setAgentBusy(true);
    setAgentBridge(prev => ({ ...prev, state: "connecting", ui_label: "Agent Connecting", error: null }));
    try {
      const r = await apiFetch(baseApi, "/agent/connect", { method: "POST" });
      if (!r.ok) throw new Error("Failed to connect to Windows Local Agent bridge.");
      const data: WindowsAgentStatusSnapshot = await r.json();
      setAgentBridge(data);
    } catch (e) {
      setAgentBridge(prev => ({
        ...prev,
        state: "error",
        ui_label: "Agent Error",
        connected: false,
        error: e instanceof Error ? e.message : "Connection failed.",
      }));
    } finally {
      setAgentBusy(false);
    }
  };

  const handleDisconnectAgent = async () => {
    setAgentBusy(true);
    try {
      const r = await apiFetch(baseApi, "/agent/disconnect", { method: "POST" });
      if (!r.ok) throw new Error("Failed to disconnect Windows Local Agent.");
      const data: WindowsAgentStatusSnapshot = await r.json();
      setAgentBridge(data);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not disconnect agent.");
    } finally {
      setAgentBusy(false);
    }
  };

  loadMemoriesRef.current = loadMemories;
  loadAgentStatusRef.current = loadAgentStatus;

  useEffect(() => {
    voiceActionEngineRef.current?.setBaseApi(baseApi);
  }, [baseApi]);

  const handleEmergencyStopAgent = async () => {
    const lockRes = conversationCtrlRef.current.setEmergencyLocked(true);
    setConversationPhase(lockRes.snapshot.phase);
    voiceActionEngineRef.current?.triggerEmergencyStop("Emergency Stop triggered by user");
    voice.stop();
    voice.stopSpeaking();
    wakeWord.stop();
    setAgentBusy(true);
    setError("");
    try {
      const r = await apiFetch(baseApi, "/agent/emergency-stop", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ reason: "Emergency stop triggered from My Devices." }),
      });
      if (!r.ok) {
        const errData = await r.json().catch(() => ({}));
        throw new Error(errData?.detail || "Failed to engage Emergency Stop.");
      }
      const data: WindowsAgentStatusSnapshot = await r.json();
      setAgentBridge(data);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Emergency Stop failed.");
    } finally {
      setAgentBusy(false);
    }
  };

  const handleSetAgentApproval = async (approved: boolean, tools?: string[]) => {
    setAgentBusy(true);
    setError("");
    try {
      const r = await apiFetch(baseApi, "/agent/approval", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ approved, tools, duration_seconds: 900 }),
      });
      if (!r.ok) {
        const errData = await r.json().catch(() => ({}));
        throw new Error(errData?.detail || "Could not update Windows Agent permissions.");
      }
      const data: WindowsAgentStatusSnapshot = await r.json();
      setAgentBridge(data);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Approval update failed.");
    } finally {
      setAgentBusy(false);
    }
  };

  const handleResolveChatApproval = async (
    msgIdx: number,
    approval: PendingChatApprovalItem,
    decision: "approve" | "reject" | "cancel"
  ) => {
    setAgentBusy(true);
    setError("");
    const patchApproval = (patch: Partial<PendingChatApprovalItem>) => {
      setMessages(prev =>
        prev.map((m, i) => {
          if (i !== msgIdx || !m.pendingApprovals) return m;
          return {
            ...m,
            pendingApprovals: m.pendingApprovals.map(item =>
              item.target_id === approval.target_id && item.approval_type === approval.approval_type
                ? { ...item, ...patch }
                : item
            ),
          };
        })
      );
    };

    try {
      if (approval.approval_type === "desktop_action") {
        const actionId = approval.action_id || approval.target_id;
        const endpoint =
          decision === "approve"
            ? `/agent/actions/${encodeURIComponent(actionId)}/approve`
            : `/agent/actions/${encodeURIComponent(actionId)}/cancel`;
        const body =
          decision === "approve"
            ? { execute: true, expected_params_hash: approval.params_hash || undefined }
            : { reason: "Cancelled by user in AI Chat." };
        const resp = await apiFetch(baseApi, endpoint, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        });
        const data = await resp.json().catch(() => ({}));
        if (!resp.ok) {
          throw new Error(data?.detail || `Action ${decision} failed (HTTP ${resp.status})`);
        }
        patchApproval({
          resolved_status: String(data?.lifecycle_state || data?.status || decision),
          error: undefined,
        });
      } else {
        const approvalId = approval.approval_id || approval.target_id;
        const endpoint =
          decision === "approve"
            ? `/automation/approvals/${encodeURIComponent(approvalId)}/approve`
            : `/automation/approvals/${encodeURIComponent(approvalId)}/${decision === "cancel" ? "cancel" : "reject"}`;
        const body =
          decision === "approve"
            ? { expected_params_hash: approval.params_hash || undefined }
            : { reason: `User ${decision}ed in AI Chat.` };
        const resp = await apiFetch(baseApi, endpoint, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        });
        const data = await resp.json().catch(() => ({}));
        if (!resp.ok) {
          throw new Error(data?.detail || `Approval ${decision} failed (HTTP ${resp.status})`);
        }
        let finalStatus = String(data?.status || decision);
        if (decision === "approve" && approval.plan_id) {
          const execResp = await apiFetch(
            baseApi,
            `/automation/plans/${encodeURIComponent(approval.plan_id)}/execute`,
            {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({
                approval_id: approvalId,
                expected_params_hash: approval.params_hash || undefined,
              }),
            }
          );
          if (execResp.ok) {
            const execData = await execResp.json().catch(() => ({}));
            finalStatus = String(execData?.status || "executed");
          }
        }
        patchApproval({ resolved_status: finalStatus, error: undefined });
      }
    } catch (e) {
      patchApproval({ error: e instanceof Error ? e.message : "Approval failed." });
    } finally {
      setAgentBusy(false);
    }
  };

  useEffect(() => {
    void checkHealth();
    void loadAgentStatus(false);
    const timer = window.setInterval(() => {
      void checkHealth();
      void loadAgentStatus(false);
    }, 10000);
    return () => window.clearInterval(timer);
  }, [checkHealth, loadAgentStatus]);

  useEffect(() => {
    if (active === "Memory") void loadMemories();
    if (active === "AI Chat") void loadConversations();
    if (active === "My Devices" || active === "Automation") void loadAgentStatus(true);
  }, [active, loadMemories, loadConversations, loadAgentStatus]);

  const revokeBlobUrl = useCallback((url?: string | null) => {
    if (!url || !blobUrlsRef.current.has(url)) return;
    try {
      URL.revokeObjectURL(url);
    } catch {
      // ignore
    }
    blobUrlsRef.current.delete(url);
  }, []);

  const clearAllMultimodalState = useCallback(() => {
    for (const ctrl of uploadAbortRefs.current.values()) {
      ctrl.abort();
    }
    uploadAbortRefs.current.clear();
    if (analysisAbortRef.current) {
      analysisAbortRef.current.abort();
      analysisAbortRef.current = null;
    }
    for (const url of Array.from(blobUrlsRef.current)) {
      try {
        URL.revokeObjectURL(url);
      } catch {
        // ignore
      }
      blobUrlsRef.current.delete(url);
    }
    setAttachments([]);
    setUploadBusy(false);
    setAnalyzingFileId(null);
    setActiveAnalysis(null);
    setAnalysisError("");
    setSelectedCompareIds([]);
  }, []);

  useEffect(() => {
    return () => {
      for (const ctrl of uploadAbortRefs.current.values()) {
        ctrl.abort();
      }
      if (analysisAbortRef.current) {
        analysisAbortRef.current.abort();
      }
      for (const url of Array.from(blobUrlsRef.current)) {
        try {
          URL.revokeObjectURL(url);
        } catch {
          // ignore
        }
      }
      blobUrlsRef.current.clear();
    };
  }, []);

  const fetchAuthorizedPreviewUrl = useCallback(
    async (previewUrl?: string | null): Promise<string | undefined> => {
      if (!previewUrl) return undefined;
      try {
        const resp = await apiFetch(baseApi, previewUrl);
        if (!resp.ok) return undefined;
        const blob = await resp.blob();
        const objUrl = URL.createObjectURL(blob);
        blobUrlsRef.current.add(objUrl);
        return objUrl;
      } catch {
        return undefined;
      }
    },
    [baseApi]
  );

  // Restore messages & attachments when conversationId changes (unless updated inline by active stream)
  useEffect(() => {
    if (!conversationId) return;
    if (skipNextRestoreRef.current) {
      skipNextRestoreRef.current = false;
      return;
    }
    let cancelled = false;
    clearAllMultimodalState();
    const restoreConversation = async () => {
      setMessagesLoading(true);
      try {
        const response = await apiFetch(baseApi, `/conversations/${conversationId}/messages`);
        if (response.status === 404) {
          localStorage.removeItem("nexora_conversation_id");
          if (!cancelled) {
            setConversationId(null);
            setMessages([]);
          }
          return;
        }
        if (!response.ok) throw new Error("Could not restore the selected conversation.");
        const rows: { role: "user" | "assistant"; content: string }[] = await response.json();
        if (!cancelled) {
          setMessages(rows.map(row => ({ role: row.role, text: row.content })));
          isNearBottomRef.current = true;
          setTimeout(() => scrollToBottomIfPinned(true), 20);
        }

        // Load attachments bound to this conversation
        const filesRes = await apiFetch(
          baseApi,
          `/files?conversation_id=${encodeURIComponent(conversationId)}`
        ).catch(() => null);
        if (filesRes && filesRes.ok && !cancelled) {
          const filesPayload = await filesRes.json().catch(() => ({ files: [] }));
          const rawFiles: UploadedAttachment[] = Array.isArray(filesPayload?.files)
            ? filesPayload.files
            : [];
          const hydrated = await Promise.all(
            rawFiles.map(async item => {
              if (item.media_category === "image" && item.preview_url) {
                const localPreviewUrl = await fetchAuthorizedPreviewUrl(item.preview_url);
                return { ...item, localPreviewUrl };
              }
              return item;
            })
          );
          if (!cancelled) {
            setAttachments(hydrated);
          } else {
            hydrated.forEach(item => revokeBlobUrl(item.localPreviewUrl));
          }
        }
      } catch (e) {
        if (!cancelled) setError(e instanceof Error ? e.message : "Conversation restore failed.");
      } finally {
        if (!cancelled) setMessagesLoading(false);
      }
    };
    void restoreConversation();
    return () => {
      cancelled = true;
    };
  }, [conversationId, baseApi, scrollToBottomIfPinned, clearAllMultimodalState, fetchAuthorizedPreviewUrl, revokeBlobUrl]);

  const handleUploadFiles = useCallback(
    async (fileList: FileList | File[]) => {
      const incoming = Array.from(fileList || []);
      if (incoming.length === 0) return;
      setError("");

      const activeSlots = attachments.filter(a => a.processing_status !== "failed" && a.processing_status !== "cancelled").length;
      const availableSlots = Math.max(0, 6 - activeSlots);
      if (availableSlots === 0) {
        setError("Maximum 6 active attachments per conversation reached. Remove an attachment first.");
        return;
      }

      const toProcess = incoming.slice(0, availableSlots);
      if (incoming.length > availableSlots) {
        setError(`Only ${availableSlots} more file(s) can be attached (limit 6 per conversation).`);
      }

      setUploadBusy(true);
      try {
        await Promise.all(
          toProcess.map(async file => {
            const check = validateClientFileBeforeUpload(file);
            if (!check.valid) {
              const failId = `tmp_err_${Date.now()}_${Math.random().toString(36).slice(2, 7)}`;
              setAttachments(prev => [
                ...prev,
                {
                  file_id: failId,
                  filename: file.name || "invalid-file",
                  mime_type: file.type || "application/octet-stream",
                  detected_format: check.extension.replace(".", "") || "file",
                  media_category: "document",
                  size_bytes: Number(file.size) || 0,
                  processing_status: "failed",
                  error_message: check.reason,
                },
              ]);
              setError(check.reason);
              return;
            }

            const tempId = `tmp_${Date.now()}_${Math.random().toString(36).slice(2, 7)}`;
            const controller = new AbortController();
            uploadAbortRefs.current.set(tempId, controller);

            setAttachments(prev => [
              ...prev,
              {
                file_id: tempId,
                conversation_id: conversationId,
                filename: file.name,
                mime_type: file.type || "application/octet-stream",
                detected_format: check.extension.replace(".", ""),
                media_category: [".png", ".jpg", ".jpeg", ".webp", ".gif"].includes(check.extension)
                  ? "image"
                  : "document",
                size_bytes: file.size,
                processing_status: "uploading",
              },
            ]);

            try {
              const fd = new FormData();
              fd.append("file", file, file.name);
              if (conversationId) {
                fd.append("conversation_id", conversationId);
              }
              const res = await apiFetch(baseApi, "/files/upload", {
                method: "POST",
                body: fd,
                signal: controller.signal,
              });
              const data = await res.json().catch(() => ({}));
              if (!res.ok) {
                throw new Error(String(data?.detail || `Upload failed (${res.status})`));
              }
              const uploaded = data as UploadedAttachment;
              let localPreviewUrl: string | undefined;
              if (uploaded.media_category === "image" && uploaded.preview_url) {
                localPreviewUrl = await fetchAuthorizedPreviewUrl(uploaded.preview_url);
              }
              setAttachments(prev =>
                prev.map(item =>
                  item.file_id === tempId ? { ...uploaded, localPreviewUrl } : item
                )
              );
            } catch (err) {
              const isAbort = err instanceof Error && err.name === "AbortError";
              const msg = isAbort
                ? "Cancelled by user"
                : err instanceof Error
                  ? err.message
                  : "Upload failed";
              if (!isAbort) setError(msg);
              setAttachments(prev =>
                prev.map(item =>
                  item.file_id === tempId
                    ? {
                        ...item,
                        processing_status: isAbort ? "cancelled" : "failed",
                        error_message: isAbort ? null : msg,
                      }
                    : item
                )
              );
            } finally {
              uploadAbortRefs.current.delete(tempId);
            }
          })
        );
      } finally {
        setUploadBusy(uploadAbortRefs.current.size > 0);
      }
    },
    [attachments, baseApi, conversationId, fetchAuthorizedPreviewUrl]
  );

  const handleCancelFileOp = useCallback(
    async (fileId: string) => {
      const uploadCtrl = uploadAbortRefs.current.get(fileId);
      if (uploadCtrl) {
        uploadCtrl.abort();
        uploadAbortRefs.current.delete(fileId);
        setUploadBusy(uploadAbortRefs.current.size > 0);
        return;
      }
      if (analyzingFileId === fileId || analyzingFileId === "compare") {
        analysisAbortRef.current?.abort();
        analysisAbortRef.current = null;
        setAnalyzingFileId(null);
      }
      if (!fileId.startsWith("tmp_") && fileId !== "compare") {
        await apiFetch(baseApi, `/files/${encodeURIComponent(fileId)}/cancel`, {
          method: "POST",
        }).catch(() => null);
      }
    },
    [analyzingFileId, baseApi]
  );

  const handleRemoveAttachment = useCallback(
    async (fileId: string) => {
      const uploadCtrl = uploadAbortRefs.current.get(fileId);
      if (uploadCtrl) {
        uploadCtrl.abort();
        uploadAbortRefs.current.delete(fileId);
      }
      const existing = attachments.find(a => a.file_id === fileId);
      revokeBlobUrl(existing?.localPreviewUrl);
      setAttachments(prev => prev.filter(a => a.file_id !== fileId));
      setSelectedCompareIds(prev => prev.filter(id => id !== fileId));
      setActiveAnalysis(prev => (prev && prev.file_ids.includes(fileId) ? null : prev));

      if (!fileId.startsWith("tmp_")) {
        try {
          await apiFetch(baseApi, `/files/${encodeURIComponent(fileId)}`, { method: "DELETE" });
        } catch {
          // Keep UI clean; server TTL or next delete cleans up if offline
        }
      }
    },
    [attachments, baseApi, revokeBlobUrl]
  );

  const handleAnalyzeAttachment = useCallback(
    async (fileId: string, mode: MultimodalAnalysisMode, question?: string) => {
      if (analyzingFileId) return;
      setAnalysisError("");
      setActiveAnalysis(null);
      setAnalyzingFileId(fileId);
      setAttachments(prev =>
        prev.map(item =>
          item.file_id === fileId ? { ...item, processing_status: "analyzing" } : item
        )
      );

      const ctrl = new AbortController();
      analysisAbortRef.current = ctrl;
      try {
        const res = await apiFetch(baseApi, `/files/${encodeURIComponent(fileId)}/analyze`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            mode,
            question: question?.trim() || undefined,
          }),
          signal: ctrl.signal,
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) {
          throw new Error(String(data?.detail || `Analysis failed (${res.status})`));
        }
        setActiveAnalysis(data as FileAnalysisResult);
      } catch (err) {
        if (err instanceof Error && err.name === "AbortError") {
          setAnalysisError("File analysis was cancelled.");
        } else {
          setAnalysisError(err instanceof Error ? err.message : "Could not analyze file.");
        }
      } finally {
        analysisAbortRef.current = null;
        setAnalyzingFileId(null);
        setAttachments(prev =>
          prev.map(item =>
            item.file_id === fileId && item.processing_status === "analyzing"
              ? { ...item, processing_status: "ready" }
              : item
          )
        );
      }
    },
    [analyzingFileId, baseApi]
  );

  const handleToggleCompareSelection = useCallback((fileId: string) => {
    setSelectedCompareIds(prev => {
      if (prev.includes(fileId)) return prev.filter(id => id !== fileId);
      if (prev.length >= 4) return prev;
      return [...prev, fileId];
    });
  }, []);

  const handleCompareSelected = useCallback(async () => {
    if (selectedCompareIds.length < 2 || analyzingFileId) return;
    setAnalysisError("");
    setActiveAnalysis(null);
    setAnalyzingFileId("compare");
    const ctrl = new AbortController();
    analysisAbortRef.current = ctrl;

    try {
      const res = await apiFetch(baseApi, "/files/compare", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ file_ids: selectedCompareIds }),
        signal: ctrl.signal,
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(String(data?.detail || `Comparison failed (${res.status})`));
      }
      setActiveAnalysis(data as FileAnalysisResult);
    } catch (err) {
      if (err instanceof Error && err.name === "AbortError") {
        setAnalysisError("Comparison was cancelled.");
      } else {
        setAnalysisError(err instanceof Error ? err.message : "Could not compare selected files.");
      }
    } finally {
      analysisAbortRef.current = null;
      setAnalyzingFileId(null);
    }
  }, [analyzingFileId, baseApi, selectedCompareIds]);

  const stopGeneration = useCallback(() => {
    if (abortControllerRef.current) {
      userStoppedRef.current = true;
      abortControllerRef.current.abort();
      abortControllerRef.current = null;
    }
    voice.stopSpeaking();
    setSending(false);
    setMessages(prev =>
      prev.map((m, idx) =>
        idx === prev.length - 1 && m.streaming
          ? {
              ...m,
              streaming: false,
              research: m.research ? { ...m.research, active: false } : m.research,
            }
          : m
      )
    );
  }, []);

  const sendChat = async (text: string, voiceTurnId?: string) => {
    const clean = text.trim();
    if (!clean || sending) {
      if (voiceTurnId) {
        const cancelRes = conversationCtrlRef.current.onCommandCancelledOrEmpty(voiceTurnId);
        setConversationPhase(cancelRes.snapshot.phase);
      }
      return;
    }

    const readyAttachments = attachments.filter(a => a.processing_status === "ready");
    const attachmentIds = readyAttachments.map(a => a.file_id);
    const attachmentRefs: ChatMessageAttachmentRef[] = readyAttachments.map(a => ({
      file_id: a.file_id,
      filename: a.filename,
      media_category: a.media_category,
      detected_format: a.detected_format,
      size_bytes: a.size_bytes,
    }));

    setError("");
    setLastFailedPrompt("");
    const currentDraftKey = conversationId || "__new__";
    setDraftsByConv(prev => {
      const next = { ...prev };
      delete next[currentDraftKey];
      return next;
    });

    setMessages(prev => [
      ...prev,
      { role: "user", text: clean, attachments: attachmentRefs.length > 0 ? attachmentRefs : undefined },
      {
        role: "assistant",
        text: "",
        streaming: true,
        research: researchMode ? { active: true, phase: "started", subqueries: [], sources: [] } : undefined,
      },
    ]);
    setMessage("");
    setSending(true);
    userStoppedRef.current = false;
    isNearBottomRef.current = true;
    setTimeout(() => scrollToBottomIfPinned(true), 10);

    const controller = new AbortController();
    abortControllerRef.current = controller;
    const timeoutId = window.setTimeout(() => controller.abort(), 180000);

    let activeConvId = conversationId;
    let accumulatedReply = "";
    const chatSessionId = `chat_${Date.now()}`;
    let ttsActiveOrPending = false;
    currentTurnLocaleRef.current = voice.settings.language;

    try {
      const r = await apiFetch(baseApi, "/chat/stream", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          message: clean,
          conversation_id: conversationId,
          research_mode: researchMode,
          attachment_ids: attachmentIds,
        }),
        signal: controller.signal,
      });

      const contentType = r.headers.get("content-type") || "";

      if (!r.ok) {
        let detail = `Request failed (${r.status})`;
        try {
          const errJson = await r.json();
          if (errJson?.detail) detail = errJson.detail;
        } catch {
          // ignore JSON parse error on error response
        }
        throw new Error(detail);
      }

      if (contentType.includes("text/event-stream") && r.body) {
        const reader = r.body.getReader();
        const decoder = new TextDecoder();
        let buffer = "";

        while (true) {
          const { value, done } = await reader.read();
          if (done) break;
          buffer += decoder.decode(value, { stream: true });
          const parsed = parseSSEBuffer(buffer);
          buffer = parsed.remainder;

          for (const frame of parsed.events) {
            if (frame.event === "start") {
              if (frame.data?.conversation_id) {
                const newId = String(frame.data.conversation_id);
                if (newId !== activeConvId) {
                  activeConvId = newId;
                  skipNextRestoreRef.current = true;
                  setConversationId(newId);
                  localStorage.setItem("nexora_conversation_id", newId);
                }
              }
              const turnAtts = extractTurnAttachments(frame);
              if (turnAtts.length > 0 && attachmentRefs.length === 0) {
                setMessages(prev => {
                  const copy = [...prev];
                  const userIdx = copy.length - 2;
                  if (userIdx >= 0 && copy[userIdx].role === "user") {
                    copy[userIdx] = { ...copy[userIdx], attachments: turnAtts };
                  }
                  return copy;
                });
              }
              const meta = extractTurnMetadata(frame);
              if (meta.detectedLanguage || meta.ttsLocale) {
                const resolvedLocale = resolveTurnTtsLocale(meta.ttsLocale, voice.settings.language);
                currentTurnLocaleRef.current = resolvedLocale;
                setMessages(prev => {
                  const copy = [...prev];
                  const lastIdx = copy.length - 1;
                  if (lastIdx >= 0 && copy[lastIdx].role === "assistant") {
                    copy[lastIdx] = {
                      ...copy[lastIdx],
                      detectedLanguage: meta.detectedLanguage,
                      ttsLocale: resolvedLocale,
                    };
                  }
                  return copy;
                });
              }
            } else if (
              frame.event === "research_started" ||
              frame.event === "research_plan" ||
              frame.event === "research_query_started" ||
              frame.event === "research_query_completed" ||
              frame.event === "research_source_found" ||
              frame.event === "research_source_reading" ||
              frame.event === "research_source_analyzed" ||
              frame.event === "research_analyzing" ||
              frame.event === "research_comparison_started" ||
              frame.event === "research_comparison_completed" ||
              frame.event === "research_report_started" ||
              frame.event === "research_completed" ||
              frame.event === "research_error"
            ) {
              setMessages(prev => {
                const copy = [...prev];
                const lastIdx = copy.length - 1;
                if (lastIdx >= 0 && copy[lastIdx].role === "assistant") {
                  const current = copy[lastIdx];
                  copy[lastIdx] = {
                    ...current,
                    research: applyResearchSSEEvent(current.research ?? { sources: [] }, frame),
                  };
                }
                return copy;
              });
            } else if (
              frame.event === "agent_status" ||
              frame.event === "tool_requested" ||
              frame.event === "tool_started" ||
              frame.event === "tool_completed" ||
              frame.event === "tool_failed"
            ) {
              setMessages(prev => {
                const copy = [...prev];
                const lastIdx = copy.length - 1;
                if (lastIdx >= 0 && copy[lastIdx].role === "assistant") {
                  const current = copy[lastIdx];
                  const nextAgent = applyAgentSSEEvent(
                    {
                      agentStatus: current.agentStatus,
                      toolCalls: current.toolCalls ?? [],
                    },
                    frame
                  );
                  copy[lastIdx] = {
                    ...current,
                    agentStatus: nextAgent.agentStatus,
                    toolCalls: nextAgent.toolCalls,
                  };
                }
                return copy;
              });
            } else if (frame.event === "approval_required") {
              const card = extractPendingApprovalFromFrame(frame);
              if (card) {
                setMessages(prev => {
                  const copy = [...prev];
                  const lastIdx = copy.length - 1;
                  if (lastIdx >= 0 && copy[lastIdx].role === "assistant") {
                    const current = copy[lastIdx];
                    const existing = current.pendingApprovals ?? [];
                    const deduped = existing.filter(
                      a => !(a.approval_type === card.approval_type && a.target_id === card.target_id)
                    );
                    copy[lastIdx] = {
                      ...current,
                      pendingApprovals: [...deduped, card],
                    };
                  }
                  return copy;
                });
              }
            } else if (frame.event === "chunk") {
              const chunkText = String(frame.data?.text ?? "");
              if (chunkText) {
                accumulatedReply += chunkText;
                const snapshot = accumulatedReply;
                if (voice.settings.autoSpeak) {
                  voice.feedStreamingText(snapshot, false, chatSessionId, currentTurnLocaleRef.current);
                }
                setMessages(prev => {
                  const copy = [...prev];
                  const lastIdx = copy.length - 1;
                  if (lastIdx >= 0 && copy[lastIdx].role === "assistant") {
                    const current = copy[lastIdx];
                    copy[lastIdx] = {
                      ...current,
                      role: "assistant",
                      text: snapshot,
                      streaming: true,
                      agentStatus: undefined,
                    };
                  }
                  return copy;
                });
              }
            } else if (frame.event === "done") {
              if (frame.data?.conversation_id) {
                const newId = String(frame.data.conversation_id);
                if (newId !== activeConvId) {
                  activeConvId = newId;
                  skipNextRestoreRef.current = true;
                  setConversationId(newId);
                  localStorage.setItem("nexora_conversation_id", newId);
                }
              }
              if (frame.data?.reply && !accumulatedReply) {
                accumulatedReply = String(frame.data.reply);
              }
              const doneMeta = extractTurnMetadata(frame);
              if (doneMeta.detectedLanguage || doneMeta.ttsLocale) {
                const resolvedLocale = resolveTurnTtsLocale(doneMeta.ttsLocale, voice.settings.language);
                currentTurnLocaleRef.current = resolvedLocale;
                setMessages(prev => {
                  const copy = [...prev];
                  const lastIdx = copy.length - 1;
                  if (lastIdx >= 0 && copy[lastIdx].role === "assistant") {
                    copy[lastIdx] = {
                      ...copy[lastIdx],
                      detectedLanguage: doneMeta.detectedLanguage || copy[lastIdx].detectedLanguage,
                      ttsLocale: resolvedLocale,
                    };
                  }
                  return copy;
                });
              }
            } else if (frame.event === "error") {
              throw new Error(frame.data?.detail || "Streaming error occurred.");
            }
          }
        }
      } else {
        // Fallback if server responds with regular JSON
        const data = await r.json();
        if (!data.reply) throw new Error("AI returned an empty response.");
        accumulatedReply = String(data.reply);
        if (data.conversation_id) {
          activeConvId = String(data.conversation_id);
          skipNextRestoreRef.current = true;
          setConversationId(activeConvId);
          localStorage.setItem("nexora_conversation_id", activeConvId);
        }
      }

      if (!accumulatedReply.trim() && !userStoppedRef.current) {
        throw new Error("AI returned an empty response.");
      }

      setMessages(prev => {
        const copy = [...prev];
        const lastIdx = copy.length - 1;
        if (lastIdx >= 0 && copy[lastIdx].role === "assistant") {
          const current = copy[lastIdx];
          if (accumulatedReply.trim()) {
            copy[lastIdx] = {
              ...current,
              role: "assistant",
              text: accumulatedReply,
              streaming: false,
              agentStatus: undefined,
              research: current.research ? { ...current.research, active: false } : current.research,
            };
          } else {
            copy.pop();
          }
        }
        return copy;
      });
      if (voice.settings.autoSpeak && accumulatedReply.trim()) {
        ttsActiveOrPending = voice.feedStreamingText(
          accumulatedReply,
          true,
          chatSessionId,
          currentTurnLocaleRef.current
        );
      }
    } catch (e) {
      if (userStoppedRef.current || (e instanceof Error && e.name === "AbortError" && userStoppedRef.current)) {
        voice.stopSpeaking();
        ttsActiveOrPending = false;
        // User intentionally cancelled generation — keep partial response if any, or remove empty placeholder
        setMessages(prev => {
          const copy = [...prev];
          const lastIdx = copy.length - 1;
          if (lastIdx >= 0 && copy[lastIdx].role === "assistant") {
            if (copy[lastIdx].text.trim()) {
              copy[lastIdx] = { ...copy[lastIdx], streaming: false };
            } else {
              copy.pop();
            }
          }
          return copy;
        });
      } else {
        voice.stopSpeaking();
        ttsActiveOrPending = false;
        const errMsg =
          e instanceof Error
            ? e.name === "AbortError"
              ? "Request timed out. Please try again."
              : e.message
            : "Request failed";
        setError(errMsg);
        setLastFailedPrompt(clean);
        setMessages(prev => {
          const copy = [...prev];
          const lastIdx = copy.length - 1;
          if (lastIdx >= 0 && copy[lastIdx].role === "assistant") {
            if (copy[lastIdx].text.trim()) {
              copy[lastIdx] = { ...copy[lastIdx], streaming: false };
            } else {
              copy.pop();
            }
          }
          return copy;
        });
      }
    } finally {
      window.clearTimeout(timeoutId);
      abortControllerRef.current = null;
      setSending(false);
      void loadConversations();

      const hasPendingTtsNow = ttsActiveOrPending || voiceRef.current.hasPendingTts(chatSessionId);
      const curSnap = conversationCtrlRef.current.getSnapshot();
      if (voiceTurnId || curSnap.phase === "command_processing") {
        const settled = conversationCtrlRef.current.onResponseSettled({
          ttsSessionId: chatSessionId,
          hasActiveTtsPlayback: hasPendingTtsNow,
        });
        setConversationPhase(settled.snapshot.phase);

        if (
          !hasPendingTtsNow &&
          !wakeWordRef.current?.settings?.enabled &&
          voiceRef.current?.settings?.handsFree &&
          lastTurnWasVoiceRef.current &&
          !emergencyRef.current &&
          !(typeof document !== "undefined" && document.hidden)
        ) {
          lastTurnWasVoiceRef.current = false;
          window.setTimeout(() => {
            void startManualVoice(voiceRef.current?.settings?.language);
          }, 250);
        }
      }
    }
  };
  sendChatRef.current = sendChat;

  const onChatSubmit = (e: FormEvent) => {
    e.preventDefault();
    void sendChat(message);
  };

  const selectConversation = (targetId: string) => {
    if (sending) {
      setError("Please wait for the active response to finish or click Stop before switching conversations.");
      return;
    }
    if (targetId === conversationId) {
      setHistoryDrawerOpen(false);
      return;
    }
    // Save current unsent input draft
    const currentKey = conversationId || "__new__";
    if (message.trim()) {
      setDraftsByConv(prev => ({ ...prev, [currentKey]: message }));
    }
    setError("");
    setLastFailedPrompt("");
    setEditingConvId(null);
    setConfirmDeleteId(null);
    setConversationId(targetId);
    localStorage.setItem("nexora_conversation_id", targetId);
    setMessage(draftsByConv[targetId] ?? "");
    setHistoryDrawerOpen(false);
  };

  const newConversation = async () => {
    if (sending) {
      setError("Please wait for the active response to finish or click Stop before starting a new chat.");
      return;
    }
    const currentKey = conversationId || "__new__";
    if (message.trim()) {
      setDraftsByConv(prev => ({ ...prev, [currentKey]: message }));
    }
    setError("");
    setLastFailedPrompt("");
    setEditingConvId(null);
    setConfirmDeleteId(null);
    setConversationId(null);
    localStorage.removeItem("nexora_conversation_id");
    setMessages([]);
    clearAllMultimodalState();
    setMessage(draftsByConv["__new__"] ?? "");
    setHistoryDrawerOpen(false);
  };

  const startRenameConversation = (conv: ConversationSummary) => {
    setEditingConvId(conv.id);
    setEditingTitle(conv.title);
    setConfirmDeleteId(null);
  };

  const submitRenameConversation = async (id: string) => {
    const clean = editingTitle.trim();
    if (!clean) return;
    try {
      const r = await apiFetch(baseApi, `/conversations/${id}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ title: clean }),
      });
      const data = await r.json();
      if (!r.ok) throw new Error(data.detail || "Could not rename conversation.");
      setConversations(prev => prev.map(c => (c.id === id ? { ...c, title: data.title, updated_at: data.updated_at } : c)));
      setEditingConvId(null);
      setEditingTitle("");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not rename conversation.");
    }
  };

  const confirmDeleteConversation = async (id: string) => {
    try {
      const r = await apiFetch(baseApi, `/conversations/${id}`, { method: "DELETE" });
      if (!r.ok) {
        const data = await r.json().catch(() => ({}));
        throw new Error(data.detail || "Could not delete conversation.");
      }
      setConversations(prev => prev.filter(c => c.id !== id));
      setConfirmDeleteId(null);
      if (conversationId === id) {
        setConversationId(null);
        localStorage.removeItem("nexora_conversation_id");
        setMessages([]);
        clearAllMultimodalState();
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not delete conversation.");
    }
  };

  const addMemory = async (e: FormEvent) => {
    e.preventDefault();
    if (!memoryInput.trim() || memoryBusy) return;
    setMemoryBusy(true);
    setError("");
    try {
      const r = await apiFetch(baseApi, "/memories", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ content: memoryInput.trim() })
      });
      const data = await r.json();
      if (!r.ok) throw new Error(data.detail || "Could not save memory");
      setMemoryInput("");
      await loadMemories();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not save memory");
    } finally {
      setMemoryBusy(false);
    }
  };

  const removeMemory = async (id: number) => {
    try {
      const r = await apiFetch(baseApi, `/memories/${id}`, { method: "DELETE" });
      if (!r.ok) throw new Error("Could not delete memory");
      setMemories(prev => prev.filter(m => m.id !== id));
    } catch (e) {
      setError(e instanceof Error ? e.message : "Delete failed");
    }
  };

  const saveApiSettings = (url: string) => {
    const val = url.trim();
    if (val !== apiUrl.trim()) {
      clearAuthSession(baseApi);
    }
    setApiUrl(val);
    setSettingsUrl(val);
    if (val) {
      localStorage.setItem("nexora_api_url", val);
    } else {
      localStorage.removeItem("nexora_api_url");
    }
    setSettingsSaved(true);
    setTimeout(() => setSettingsSaved(false), 3000);
  };

  const go = (name: Page) => {
    setActive(name);
    setSidebarOpen(false);
    setError("");
  };

  const backendLabel = backend === "online" ? "Connected" : backend === "offline" ? "Disconnected" : "Checking…";
  const filteredHistory = filterConversations(conversations, historySearch);
  const activeConversationObj = conversations.find(c => c.id === conversationId);

  return (
    <div className="app-shell">
      <AppRuntimeNotices />
      <Sidebar
        sidebarOpen={sidebarOpen}
        setSidebarOpen={setSidebarOpen}
        active={active}
        go={go}
        pages={pages}
      />
      <main className="main-area">
        <TopBar
          sidebarOpen={sidebarOpen}
          setSidebarOpen={setSidebarOpen}
          active={active}
          agentBridge={agentBridge}
          go={go}
          backend={backend}
          backendLabel={backendLabel}
          checkHealth={checkHealth}
          loadAgentStatus={loadAgentStatus}
          theme={theme}
          toggleTheme={toggleTheme}
          voiceListening={voice.listening}
          wakeListening={wakeWord.state === "WakeListening" || wakeWord.state === "Initializing"}
          voiceSpeaking={voice.speaking}
          emergencyLocked={isVoiceEmergencyLocked}
          onStopAllVoice={() => {
            voice.stop();
            voice.stopSpeaking();
            wakeWord.stop();
          }}
        />
        <div className="content">
          {active === "Overview" && (
            <OverviewDashboard
              backend={backend}
              backendLabel={backendLabel}
              go={go}
              baseApi={apiUrl}
              agentBridge={agentBridge}
            />
          )}

          {active === "Daily Assistant" && (
            <ProactiveDashboard baseApi={baseApi} onOpenTasks={() => go("Tasks & Workflows")} />
          )}

          {active === "Tasks & Workflows" && (
            <TaskWorkspace baseApi={baseApi} />
          )}

          {active === "AI Chat" && (
            <section className="module-page chat-module-page">
              <div className="eyebrow"><Sparkles size={15}/> NEXORA INTELLIGENCE</div>
              <div className="chat-page-header">
                <div>
                  <h1>AI Chat</h1>
                  <p className="page-description">Real-time streaming chat with persistent conversation history and memory context.</p>
                </div>
                <button
                  type="button"
                  className="secondary-button mobile-history-toggle"
                  onClick={() => setHistoryDrawerOpen(prev => !prev)}
                >
                  <History size={15}/> History ({conversations.length})
                </button>
              </div>

              <div className="chat-workspace">
                <ConversationHistory
                  historyDrawerOpen={historyDrawerOpen}
                  setHistoryDrawerOpen={setHistoryDrawerOpen}
                  conversations={conversations}
                  historyLoading={historyLoading}
                  historyError={historyError}
                  loadConversations={loadConversations}
                  historySearch={historySearch}
                  setHistorySearch={setHistorySearch}
                  filteredHistory={filteredHistory}
                  conversationId={conversationId}
                  selectConversation={selectConversation}
                  newConversation={newConversation}
                  sending={sending}
                  editingConvId={editingConvId}
                  editingTitle={editingTitle}
                  setEditingTitle={setEditingTitle}
                  setEditingConvId={setEditingConvId}
                  submitRenameConversation={submitRenameConversation}
                  confirmDeleteId={confirmDeleteId}
                  setConfirmDeleteId={setConfirmDeleteId}
                  confirmDeleteConversation={confirmDeleteConversation}
                  startRenameConversation={startRenameConversation}
                  formatRelativeActivity={formatRelativeActivity}
                />

                <ChatWorkspace
                  activeConversationObj={activeConversationObj}
                  sending={sending}
                  messagesLoading={messagesLoading}
                  backendLabel={backendLabel}
                  stopGeneration={stopGeneration}
                  researchMode={researchMode}
                  setResearchMode={setResearchMode}
                  newConversation={newConversation}
                  chatScrollRef={chatScrollRef}
                  handleChatScroll={handleChatScroll}
                  messages={messages}
                  agentBridge={agentBridge}
                  agentBusy={agentBusy}
                  handleSetAgentApproval={handleSetAgentApproval}
                  onResolveChatApproval={handleResolveChatApproval}
                  renderFormattedText={renderFormattedText}
                  voice={voiceWithHandoff}
                  error={error}
                  lastFailedPrompt={lastFailedPrompt}
                  onRetryLastPrompt={
                    lastFailedPrompt
                      ? () => {
                          const retryText = lastFailedPrompt;
                          setLastFailedPrompt("");
                          void sendChat(retryText);
                        }
                      : undefined
                  }
                  message={message}
                  setMessage={setMessage}
                  onChatSubmit={onChatSubmit}
                  setHistoryDrawerOpen={setHistoryDrawerOpen}
                  attachments={attachments}
                  uploadBusy={uploadBusy}
                  analyzingFileId={analyzingFileId}
                  activeAnalysis={activeAnalysis}
                  analysisError={analysisError}
                  selectedCompareIds={selectedCompareIds}
                  onUploadFiles={handleUploadFiles}
                  onRemoveAttachment={handleRemoveAttachment}
                  onCancelFileOp={handleCancelFileOp}
                  onAnalyzeAttachment={handleAnalyzeAttachment}
                  onToggleCompareSelection={handleToggleCompareSelection}
                  onCompareSelected={handleCompareSelected}
                  onClearAnalysis={() => {
                    setActiveAnalysis(null);
                    setAnalysisError("");
                  }}
                  onAskFollowUpAboutAnalysis={prompt => setMessage(prompt)}
                />
              </div>
            </section>
          )}

          {active !== "Voice Assistant" &&
            currentVoiceAction &&
            currentVoiceAction.lifecycleState === "awaiting_confirmation" && (
              <div className="voice-global-confirm-banner" role="region" aria-label="Pending Voice Action Confirmation">
                <div className="voice-global-confirm-info">
                  <strong>Voice Action Awaiting Confirmation ({currentVoiceAction.intent})</strong>
                  <span>
                    {currentVoiceAction.humanSummary} · Target: <code>{currentVoiceAction.targetEndpoint}</code> · Scope:{" "}
                    <code>{currentVoiceAction.requiredScope}</code>
                  </span>
                </div>
                <div className="voice-global-confirm-actions">
                  <button
                    type="button"
                    className="primary-button tiny-btn"
                    disabled={isVoiceEmergencyLocked}
                    onClick={() => void handleConfirmVoiceAction(currentVoiceAction.actionId)}
                  >
                    Confirm &amp; Execute
                  </button>
                  <button
                    type="button"
                    className="secondary-button tiny-btn"
                    onClick={() => handleCancelVoiceAction("Cancelled by user")}
                  >
                    Cancel
                  </button>
                  <button
                    type="button"
                    className="secondary-button tiny-btn"
                    onClick={() => go("Voice Assistant")}
                  >
                    Inspect in Voice Tab
                  </button>
                </div>
              </div>
            )}

          {active === "Voice Assistant" && (
            <VoiceAssistantView
              voice={voiceWithHandoff}
              wakeWord={wakeWord}
              conversationPhase={conversationPhase}
              emergencyStopped={isVoiceEmergencyLocked}
              setActive={setActive}
              setMessage={setMessage}
              sendChat={(msg: string) =>
                sendChatRef.current ? sendChatRef.current(msg) : Promise.resolve()
              }
              currentVoiceAction={currentVoiceAction}
              voiceActionHistory={voiceActionHistory}
              executeVoiceCommand={handleExecuteVoiceCommand}
              confirmVoiceAction={handleConfirmVoiceAction}
              cancelVoiceAction={handleCancelVoiceAction}
              triggerEmergencyStop={handleEmergencyStopAgent}
            />
          )}

          {active === "Memory" && (
            <MemoryView
              memories={memories}
              memoryInput={memoryInput}
              setMemoryInput={setMemoryInput}
              memoryBusy={memoryBusy}
              addMemory={addMemory}
              removeMemory={removeMemory}
              loadMemories={loadMemories}
              error={error}
              memoryEnabled={memoryEnabled}
              memoryToggleBusy={memoryToggleBusy}
              onToggleMemoryEnabled={toggleMemoryEnabled}
              baseApi={apiUrl}
              emergencyStopped={isVoiceEmergencyLocked}
            />
          )}

          {active === "My Devices" && (
            <DevicesView
              agentBridge={agentBridge}
              agentBusy={agentBusy}
              handleConnectAgent={handleConnectAgent}
              handleDisconnectAgent={handleDisconnectAgent}
              handleEmergencyStopAgent={handleEmergencyStopAgent}
              handleSetAgentApproval={handleSetAgentApproval}
              formatRelativeActivity={formatRelativeActivity}
              baseApi={apiUrl}
            />
          )}

          {active === "Mobile Companion" && (
            <MobileCompanionView baseApi={apiUrl} />
          )}

          {active === "Automation" && (
            <AutomationConsoleView baseApi={apiUrl} />
          )}

          {active === "Developer Mode" && (
            <DeveloperConsoleView baseApi={apiUrl} />
          )}

          {active === "Settings" && (
            <SettingsView
              settingsUrl={settingsUrl}
              setSettingsUrl={setSettingsUrl}
              saveApiSettings={saveApiSettings}
              settingsSaved={settingsSaved}
              voice={voice}
              wakeWord={wakeWord}
              checkHealth={checkHealth}
              themeMode={themeMode}
              onThemeModeChange={setThemeMode}
            />
          )}

          <footer className="footer">
            <span>© 2026 NEXORA AI</span>
            <span><ShieldCheck size={14}/> Local personal intelligence workspace</span>
          </footer>
        </div>
      </main>
      <nav className="mobile-bottom-nav" aria-label="Quick navigation">
        {([
          { name: "Overview" as Page, label: "Home", icon: LayoutDashboard },
          { name: "AI Chat" as Page, label: "Chat", icon: MessageSquare },
          { name: "Voice Assistant" as Page, label: "Voice", icon: Mic },
          { name: "My Devices" as Page, label: "Devices", icon: Monitor },
          { name: "Settings" as Page, label: "More", icon: Settings },
        ]).map(({ name, label, icon: Icon }) => (
          <button
            key={name}
            type="button"
            className={`mobile-bottom-nav-item ${active === name ? "active" : ""}`}
            onClick={() => name === "Settings" ? setSidebarOpen(true) : go(name)}
            aria-current={name !== "Settings" && active === name ? "page" : undefined}
            aria-expanded={name === "Settings" ? sidebarOpen : undefined}
            aria-label={name === "Settings" ? "Open more navigation options" : label}
          >
            <Icon size={19} aria-hidden="true" />
            <span>{label}</span>
          </button>
        ))}
      </nav>
    </div>
  );
}

export default App;
