import { apiFetch } from "./apiClient";

export type VoiceTargetPage =
  | "Overview"
  | "Daily Assistant"
  | "AI Chat"
  | "Tasks & Workflows"
  | "Voice Assistant"
  | "My Devices"
  | "Automation"
  | "Developer Mode"
  | "Memory"
  | "Settings";

export type VoiceIntentType =
  | "NAVIGATE"
  | "CREATE_TASK"
  | "GET_DAILY_BRIEFING"
  | "SAVE_MEMORY"
  | "START_FOCUS_SESSION"
  | "CHECK_SYSTEM_STATUS"
  | "CHECK_AGENT_STATUS"
  | "STOP_VOICE_ACTIONS"
  | "RUN_AUTOMATION";

export type VoiceActionLifecycleState =
  | "recognized"
  | "parsed"
  | "validated"
  | "awaiting_confirmation"
  | "executing"
  | "succeeded"
  | "failed"
  | "cancelled";

export type VoicePermissionScope =
  | "none"
  | "read_only"
  | "app_operations"
  | "sensitive_device_ops";

export type VoiceLanguageDetected = "en" | "hi" | "hinglish";

export type VoiceRejectionReason =
  | "unsupported_command"
  | "ambiguous_command"
  | "unsafe_code_or_shell_blocked"
  | "sensitive_secret_blocked"
  | "missing_parameter"
  | "invalid_parameter"
  | "permission_denied"
  | "emergency_stop_active";

export type TaskPriorityLevel = "low" | "normal" | "high" | "urgent";

export interface NavigateIntentParams {
  targetPage: VoiceTargetPage;
}

export interface CreateTaskIntentParams {
  title: string;
  priority: TaskPriorityLevel;
  estimatedDurationMinutes?: number;
}

export interface GetDailyBriefingIntentParams {
  refresh: boolean;
}

export interface SaveMemoryIntentParams {
  content: string;
  category: "preference" | "goal" | "routine" | "constraint" | "context";
}

export interface StartFocusSessionIntentParams {
  durationMinutes: number;
  taskQuery?: string;
  taskId?: string;
}

export interface CheckSystemStatusIntentParams {
  includeDiagnostics: boolean;
}

export interface CheckAgentStatusIntentParams {
  probe: boolean;
}

export interface StopVoiceActionsIntentParams {
  reason: string;
}

export interface RunAutomationIntentParams {
  jobQuery: string;
}

export type VoiceIntentParamsMap = {
  NAVIGATE: NavigateIntentParams;
  CREATE_TASK: CreateTaskIntentParams;
  GET_DAILY_BRIEFING: GetDailyBriefingIntentParams;
  SAVE_MEMORY: SaveMemoryIntentParams;
  START_FOCUS_SESSION: StartFocusSessionIntentParams;
  CHECK_SYSTEM_STATUS: CheckSystemStatusIntentParams;
  CHECK_AGENT_STATUS: CheckAgentStatusIntentParams;
  STOP_VOICE_ACTIONS: StopVoiceActionsIntentParams;
  RUN_AUTOMATION: RunAutomationIntentParams;
};

export type AnyVoiceIntentParams = VoiceIntentParamsMap[VoiceIntentType];

export interface VoiceIntentParseResult {
  matched: boolean;
  isCommandAttempt: boolean;
  intent: VoiceIntentType | null;
  languageDetected: VoiceLanguageDetected;
  rawTranscript: string;
  normalizedTranscript: string;
  params: AnyVoiceIntentParams | null;
  requiresConfirmation: boolean;
  isMutating: boolean;
  requiredScope: VoicePermissionScope;
  targetEndpoint: string;
  validationValid: boolean;
  validationError?: string;
  rejectionReason?: VoiceRejectionReason;
  humanSummary: string;
}

export interface VoiceActionExecutionOutput {
  ok: boolean;
  httpStatus?: number;
  summary: string;
  spokenSummary: string;
  targetPage?: VoiceTargetPage;
  createdTask?: {
    id: string;
    title: string;
    priority: string;
    status: string;
  };
  dailyBriefing?: {
    summaryText: string;
    briefingDate: string;
    topPrioritiesCount: number;
    dueTodayCount: number;
    overdueCount: number;
  };
  savedMemory?: {
    contentPreview: string;
    category: string;
  };
  focusSession?: {
    sessionId: string;
    taskId: string;
    taskTitle: string;
    plannedMinutes: number;
  };
  systemStatus?: {
    status: string;
    version: string;
    database: string;
    aiConfigured: boolean;
    memoriesCount: number;
  };
  agentStatus?: {
    state: string;
    uiLabel: string;
    connected: boolean;
    emergencyStopped: boolean;
  };
  errorDetail?: string;
}

export interface VoiceActionRecord {
  actionId: string;
  createdAt: string;
  updatedAt: string;
  intent: VoiceIntentType | null;
  languageDetected: VoiceLanguageDetected;
  normalizedCommandPreview: string;
  params: AnyVoiceIntentParams | null;
  requiresConfirmation: boolean;
  isMutating: boolean;
  requiredScope: VoicePermissionScope;
  targetEndpoint: string;
  humanSummary: string;
  lifecycleState: VoiceActionLifecycleState;
  stateHistory: VoiceActionLifecycleState[];
  validationValid: boolean;
  validationError?: string;
  rejectionReason?: VoiceRejectionReason;
  result?: VoiceActionExecutionOutput;
}

export interface VoiceActionAuditEntry {
  actionId: string;
  timestamp: string;
  intent: VoiceIntentType | "REJECTED_COMMAND";
  lifecycleState: VoiceActionLifecycleState;
  requiredScope: VoicePermissionScope;
  requiresConfirmation: boolean;
  httpStatus?: number;
  outcomeSummary: string;
}

export type VoiceBackendFetchFn = (
  path: string,
  init?: RequestInit
) => Promise<Response>;

export interface VoiceActionCallbacks {
  onNavigate?: (page: VoiceTargetPage) => void;
  onStopVoiceActions?: (reason: string) => void;
  onTaskCreated?: (task: NonNullable<VoiceActionExecutionOutput["createdTask"]>) => void;
  onMemorySaved?: (memory: NonNullable<VoiceActionExecutionOutput["savedMemory"]>) => void;
  onFocusSessionStarted?: (session: NonNullable<VoiceActionExecutionOutput["focusSession"]>) => void;
  onBriefingLoaded?: (briefing: NonNullable<VoiceActionExecutionOutput["dailyBriefing"]>) => void;
  onSystemStatusChecked?: (status: NonNullable<VoiceActionExecutionOutput["systemStatus"]>) => void;
  onAgentStatusChecked?: (status: NonNullable<VoiceActionExecutionOutput["agentStatus"]>) => void;
  onStateChange?: (action: VoiceActionRecord | null, history: VoiceActionAuditEntry[]) => void;
}

export const VOICE_INTENT_METADATA: Record<
  VoiceIntentType,
  {
    label: string;
    requiresConfirmation: boolean;
    isMutating: boolean;
    requiredScope: VoicePermissionScope;
    targetEndpoint: string;
  }
> = {
  NAVIGATE: {
    label: "Workspace Navigation",
    requiresConfirmation: false,
    isMutating: false,
    requiredScope: "none",
    targetEndpoint: "local://workspace/navigate",
  },
  CREATE_TASK: {
    label: "Create Task",
    requiresConfirmation: true,
    isMutating: true,
    requiredScope: "app_operations",
    targetEndpoint: "POST /tasks",
  },
  GET_DAILY_BRIEFING: {
    label: "Daily Briefing",
    requiresConfirmation: false,
    isMutating: false,
    requiredScope: "read_only",
    targetEndpoint: "GET /daily-briefing",
  },
  SAVE_MEMORY: {
    label: "Save Memory",
    requiresConfirmation: true,
    isMutating: true,
    requiredScope: "app_operations",
    targetEndpoint: "POST /memories",
  },
  START_FOCUS_SESSION: {
    label: "Start Focus Session",
    requiresConfirmation: true,
    isMutating: true,
    requiredScope: "app_operations",
    targetEndpoint: "POST /focus-sessions/start",
  },
  CHECK_SYSTEM_STATUS: {
    label: "Check System Status",
    requiresConfirmation: false,
    isMutating: false,
    requiredScope: "read_only",
    targetEndpoint: "GET /health",
  },
  CHECK_AGENT_STATUS: {
    label: "Check Windows Agent Status",
    requiresConfirmation: false,
    isMutating: false,
    requiredScope: "read_only",
    targetEndpoint: "GET /agent/status?probe=true",
  },
  STOP_VOICE_ACTIONS: {
    label: "Stop Voice Actions",
    requiresConfirmation: false,
    isMutating: false,
    requiredScope: "none",
    targetEndpoint: "local://voice/stop",
  },
  RUN_AUTOMATION: {
    label: "Run Automation Workflow",
    requiresConfirmation: true,
    isMutating: true,
    requiredScope: "app_operations",
    targetEndpoint: "POST /automation/jobs/:id/run",
  },
};

const UNSAFE_CODE_OR_SHELL_PATTERNS: RegExp[] = [
  /\b(rm\s+-rf|rmdir\s+\/s|del\s+\/f|format\s+[a-z]:|mkfs)\b/i,
  /\b(powershell|pwsh|cmd\.exe|\/bin\/sh|\/bin\/bash|bash\s+-c|sh\s+-c|sudo\s+|su\s+-)\b/i,
  /\b(eval\s*\(|new\s+Function\s*\(|setTimeout\s*\(|setInterval\s*\(|execSync|child_process|os\.system|subprocess\.)\b/i,
  /<\s*script\b|javascript:/i,
  /\b(drop\s+table|delete\s+from\s+\w+|truncate\s+table|union\s+select|insert\s+into\s+\w+\s+values)\b/i,
  /\b(regedit|netsh|sc\s+delete|shutdown\s+-[sr]|taskkill\s+\/f)\b/i,
  /(?:&&|\|\||;\s*(?:rm|del|curl|wget|bash|sh|python|node|powershell)\b|`[^`]+`|\$\([^)]+\))/i,
];

const SENSITIVE_SECRET_PATTERNS: RegExp[] = [
  /\b(api[_-]?key|apikey|secret[_-]?key|private[_-]?key|access[_-]?token|session[_-]?token|pairing[_-]?secret)\s*[:=is]+\s*\S+/i,
  /\b(password|passcode|pin)\s*(?:is|[:=])\s*\S+/i,
  /\b(AIza[0-9A-Za-z_-]{20,}|sk-[0-9A-Za-z]{16,}|ghp_[0-9A-Za-z]{20,}|xox[baprs]-[0-9A-Za-z-]{10,})\b/,
  /\bBearer\s+[A-Za-z0-9._~+/-]{16,}\b/i,
];

const NAVIGATION_TARGETS: Array<{
  page: VoiceTargetPage;
  exactPhrases: string[];
  keywords: string[];
}> = [
  {
    page: "Overview",
    exactPhrases: [
      "open overview",
      "go to overview",
      "switch to overview",
      "show overview",
      "overview",
      "open dashboard",
      "go to dashboard",
      "show dashboard",
      "dashboard",
      "show system status",
      "system status",
      "dashboard kholo",
      "overview kholo",
      "home kholo",
      "open home",
      "ओवरव्यू खोलो",
      "डैशबोर्ड खोलो",
      "ओवरव्यू पर जाओ",
    ],
    keywords: ["overview", "dashboard", "home", "system status", "ओवरव्यू", "डैशबोर्ड"],
  },
  {
    page: "Daily Assistant",
    exactPhrases: [
      "open daily assistant",
      "go to daily assistant",
      "switch to daily assistant",
      "show daily assistant",
      "daily assistant",
      "daily assistant kholo",
      "briefing kholo",
      "डेली असिस्टेंट खोलो",
      "दैनिक सहायक खोलो",
      "डेली असिस्टेंट पर जाओ",
    ],
    keywords: ["daily assistant", "डेली असिस्टेंट", "दैनिक सहायक"],
  },
  {
    page: "AI Chat",
    exactPhrases: [
      "open ai chat",
      "open chat",
      "go to chat",
      "go to ai chat",
      "switch to ai chat",
      "switch to chat",
      "show ai chat",
      "ai chat kholo",
      "chat kholo",
      "चैट खोलो",
      "एआई चैट खोलो",
      "चैट पर जाओ",
    ],
    keywords: ["ai chat", "chat", "एआई चैट", "चैट"],
  },
  {
    page: "Tasks & Workflows",
    exactPhrases: [
      "open tasks",
      "open tasks and workflows",
      "go to tasks",
      "go to tasks and workflows",
      "switch to tasks",
      "show tasks",
      "tasks kholo",
      "task list kholo",
      "open projects",
      "projects kholo",
      "workflows kholo",
      "टास्क खोलो",
      "टास्क्स खोलो",
      "वर्कफ़्लो खोलो",
      "टास्क पर जाओ",
    ],
    keywords: ["tasks and workflows", "tasks & workflows", "task list", "tasks", "projects", "workflows", "टास्क", "टास्क्स", "वर्कफ़्लो"],
  },
  {
    page: "Voice Assistant",
    exactPhrases: [
      "open voice assistant",
      "go to voice assistant",
      "switch to voice assistant",
      "voice assistant",
      "voice assistant kholo",
      "voice mode kholo",
      "open voice mode",
      "वॉइस असिस्टेंट खोलो",
      "आवाज सहायक खोलो",
    ],
    keywords: ["voice assistant", "voice mode", "वॉइस असिस्टेंट", "आवाज सहायक"],
  },
  {
    page: "My Devices",
    exactPhrases: [
      "open my devices",
      "open devices",
      "go to my devices",
      "go to devices",
      "switch to devices",
      "show devices",
      "show connected devices",
      "connected devices",
      "devices kholo",
      "my devices kholo",
      "device manager kholo",
      "open device manager",
      "डिवाइस खोलो",
      "माय डिवाइसेज खोलो",
      "उपकरण खोलो",
    ],
    keywords: ["my devices", "device manager", "devices", "connected devices", "डिवाइस", "माय डिवाइसेज", "उपकरण"],
  },
  {
    page: "Automation",
    exactPhrases: [
      "open automation",
      "open automation console",
      "go to automation",
      "switch to automation",
      "show automation",
      "automation",
      "show pending approvals",
      "pending approvals",
      "open approvals",
      "automation kholo",
      "ऑटोमेशन खोलो",
      "स्वचालन खोलो",
    ],
    keywords: ["automation", "automation console", "approvals", "pending approvals", "ऑटोमेशन", "स्वचालन"],
  },
  {
    page: "Developer Mode",
    exactPhrases: [
      "open developer mode",
      "open developer console",
      "go to developer mode",
      "go to developer console",
      "switch to developer mode",
      "developer mode",
      "developer console",
      "show developer console",
      "show dev console",
      "developer mode kholo",
      "developer kholo",
      "डेवलपर मोड खोलो",
    ],
    keywords: ["developer mode", "developer console", "dev console", "डेवलपर मोड"],
  },
  {
    page: "Memory",
    exactPhrases: [
      "open memory",
      "go to memory",
      "switch to memory",
      "show memory",
      "memory kholo",
      "memories kholo",
      "मेमोरी खोलो",
      "यादें खोलो",
    ],
    keywords: ["memory", "memories", "मेमोरी", "यादें"],
  },
  {
    page: "Settings",
    exactPhrases: [
      "open settings",
      "go to settings",
      "switch to settings",
      "show settings",
      "settings kholo",
      "setting kholo",
      "सेटिंग्स खोलो",
      "सेटिंग खोलो",
    ],
    keywords: ["settings", "setting", "सेटिंग्स", "सेटिंग"],
  },
];

export function detectVoiceLanguage(raw: string): VoiceLanguageDetected {
  if (/[\u0900-\u097F]/.test(raw)) {
    return "hi";
  }
  const lower = raw.toLowerCase();
  const hinglishMarkers = [
    /\bkholo\b/,
    /\bbanao\b/,
    /\bbatao\b/,
    /\bdikhao\b/,
    /\bshuru\b/,
    /\bchalu\b/,
    /\bkaro\b/,
    /\bruko\b/,
    /\bband\b/,
    /\byaad\b/,
    /\brakhna\b/,
    /\brakho\b/,
    /\baaj\b/,
    /\bnaya\b/,
    /\bpar\s+jao\b/,
    /\bchup\b/,
  ];
  if (hinglishMarkers.some((rx) => rx.test(lower))) {
    return "hinglish";
  }
  return "en";
}

export function normalizeSpeechCommand(raw: string): string {
  return String(raw || "")
    .trim()
    .replace(/[।?!.,;:"'’“”]+/g, " ")
    .replace(/\s+/g, " ")
    .trim()
    .toLowerCase();
}

export function redactTranscriptPreview(raw: string, maxLen = 72): string {
  const cleaned = String(raw || "").trim().replace(/\s+/g, " ");
  for (const pattern of SENSITIVE_SECRET_PATTERNS) {
    if (pattern.test(cleaned)) {
      return "[REDACTED_SENSITIVE_INPUT]";
    }
  }
  if (cleaned.length <= maxLen) {
    return cleaned;
  }
  return `${cleaned.slice(0, maxLen - 1)}…`;
}

/**
 * Backward-compatible helper for 10-page local voice navigation.
 */
export function resolveVoiceNavigationCommand(transcript: string): VoiceTargetPage | null {
  const parsed = parseVoiceIntent(transcript);
  if (parsed.matched && parsed.intent === "NAVIGATE" && parsed.validationValid && parsed.params) {
    return (parsed.params as NavigateIntentParams).targetPage;
  }
  return null;
}

function makeRejectedParseResult(
  rawTranscript: string,
  normalizedTranscript: string,
  languageDetected: VoiceLanguageDetected,
  intent: VoiceIntentType | null,
  rejectionReason: VoiceRejectionReason,
  validationError: string
): VoiceIntentParseResult {
  const meta = intent ? VOICE_INTENT_METADATA[intent] : null;
  return {
    matched: Boolean(intent),
    isCommandAttempt: true,
    intent,
    languageDetected,
    rawTranscript,
    normalizedTranscript,
    params: null,
    requiresConfirmation: meta ? meta.requiresConfirmation : false,
    isMutating: meta ? meta.isMutating : false,
    requiredScope: meta ? meta.requiredScope : "none",
    targetEndpoint: meta ? meta.targetEndpoint : "none",
    validationValid: false,
    validationError,
    rejectionReason,
    humanSummary: validationError,
  };
}

function makeValidParseResult<T extends VoiceIntentType>(
  rawTranscript: string,
  normalizedTranscript: string,
  languageDetected: VoiceLanguageDetected,
  intent: T,
  params: VoiceIntentParamsMap[T],
  humanSummary: string
): VoiceIntentParseResult {
  const meta = VOICE_INTENT_METADATA[intent];
  return {
    matched: true,
    isCommandAttempt: true,
    intent,
    languageDetected,
    rawTranscript,
    normalizedTranscript,
    params,
    requiresConfirmation: meta.requiresConfirmation,
    isMutating: meta.isMutating,
    requiredScope: meta.requiredScope,
    targetEndpoint: meta.targetEndpoint,
    validationValid: true,
    humanSummary,
  };
}

function extractTaskPriorityAndCleanTitle(rawTitle: string): {
  title: string;
  priority: TaskPriorityLevel;
  estimatedDurationMinutes?: number;
} {
  let working = rawTitle.trim();
  let priority: TaskPriorityLevel = "normal";
  let estimatedDurationMinutes: number | undefined;

  // Extract duration if present: "for 45 minutes" / "45 minute ka" / "30 मिनट का"
  const durationMatch =
    working.match(/\bfor\s+(\d{1,3})\s*(?:minutes?|mins?)\b/i) ||
    working.match(/\b(\d{1,3})\s*(?:minutes?|mins?|मिनट)\s*(?:ka|के लिए|का)?\b/i);
  if (durationMatch) {
    const mins = Number.parseInt(durationMatch[1], 10);
    if (Number.isFinite(mins) && mins >= 1 && mins <= 480) {
      estimatedDurationMinutes = mins;
      working = working.replace(durationMatch[0], " ").trim();
    }
  }

  // Extract explicit priority tags (separate ASCII word-boundary checks from Devanagari checks)
  if (
    /\b(urgent|critical)\b/i.test(working) ||
    /(तुरंत|अति आवश्यक)/.test(working)
  ) {
    priority = "urgent";
    working = working
      .replace(/\b(with\s+)?(urgent|critical)\s*(priority)?\b/i, " ")
      .replace(/(तुरंत|अति आवश्यक)\s*(प्राथमिकता)?/g, " ")
      .trim();
  } else if (
    /\b(high\s+priority|important)\b/i.test(working) ||
    /(जरूरी|उच्च प्राथमिकता)/.test(working)
  ) {
    priority = "high";
    working = working
      .replace(/\b(with\s+)?(high\s+priority|important)\b/i, " ")
      .replace(/(जरूरी|उच्च प्राथमिकता)/g, " ")
      .trim();
  } else if (
    /\b(low\s+priority)\b/i.test(working) ||
    /कम प्राथमिकता/.test(working)
  ) {
    priority = "low";
    working = working
      .replace(/\b(with\s+)?low\s+priority\b/i, " ")
      .replace(/कम प्राथमिकता/g, " ")
      .trim();
  }

  // Strip leading connectors like "to ", "Called ", "named ", "ki ", "कि "
  working = working
    .replace(/^(?:to|called|named|for|titled|ki|कि|नाम का)\s+/i, "")
    .replace(/\s+/g, " ")
    .replace(/^[.,;:-]+|[.,;:-]+$/g, "")
    .trim();

  return { title: working, priority, estimatedDurationMinutes };
}

function inferMemoryCategory(
  content: string
): "preference" | "goal" | "routine" | "constraint" | "context" {
  const lower = content.toLowerCase();
  if (/\b(prefer|like|favorite)\b/.test(lower) || /(पसंद|चाहता)/.test(lower)) {
    return "preference";
  }
  if (/\b(goal|target|aim|objective)\b/.test(lower) || /लक्ष्य/.test(lower)) {
    return "goal";
  }
  if (
    /\b(every\s+day|daily|morning|evening|routine)\b/.test(lower) ||
    /(हर रोज|सुबह|शाम)/.test(lower)
  ) {
    return "routine";
  }
  if (
    /\b(never|must\s+not|cannot|allergic|deadline)\b/.test(lower) ||
    /कभी नहीं/.test(lower)
  ) {
    return "constraint";
  }
  return "context";
}

export function parseVoiceIntent(rawTranscript: string): VoiceIntentParseResult {
  const raw = String(rawTranscript || "").trim();
  const normalized = normalizeSpeechCommand(raw);
  const lang = detectVoiceLanguage(raw);

  if (!normalized) {
    return {
      matched: false,
      isCommandAttempt: false,
      intent: null,
      languageDetected: lang,
      rawTranscript: raw,
      normalizedTranscript: normalized,
      params: null,
      requiresConfirmation: false,
      isMutating: false,
      requiredScope: "none",
      targetEndpoint: "none",
      validationValid: false,
      rejectionReason: "unsupported_command",
      validationError: "Empty voice transcript.",
      humanSummary: "Empty voice transcript.",
    };
  }

  // Strip optional wake-word prefixes if spoken inline ("hey nexora ...", "nexora ...")
  const strippedNormalized = normalized
    .replace(/^(?:hey\s+nexora|hi\s+nexora|ok\s+nexora|nexora|हे\s+नेक्सोरा|नेक्सोरा)\s+/i, "")
    .trim();
  const strippedRaw = raw
    .replace(/^(?:hey\s+nexora|hi\s+nexora|ok\s+nexora|nexora|हे\s+नेक्सोरा|नेक्सोरा)[,\s]+/i, "")
    .trim();

  // 1. Security Guard: Block arbitrary shell, code, SQL, or OS execution patterns
  for (const unsafePattern of UNSAFE_CODE_OR_SHELL_PATTERNS) {
    if (unsafePattern.test(strippedRaw) || unsafePattern.test(strippedNormalized)) {
      return makeRejectedParseResult(
        raw,
        strippedNormalized,
        lang,
        null,
        "unsafe_code_or_shell_blocked",
        "Blocked unsafe command: raw shell, script, code, or system execution is strictly prohibited."
      );
    }
  }

  // 2. Security Guard: Block sensitive secrets/credentials in voice commands
  for (const secretPattern of SENSITIVE_SECRET_PATTERNS) {
    if (secretPattern.test(strippedRaw)) {
      return makeRejectedParseResult(
        raw,
        strippedNormalized,
        lang,
        null,
        "sensitive_secret_blocked",
        "Blocked sensitive input: API keys, passwords, tokens, and secrets cannot be processed or stored via voice commands."
      );
    }
  }

  // 3. Intent 8: STOP_VOICE_ACTIONS (Highest operational priority)
  const stopExactPatterns = [
    /^(?:stop|stop listening|stop speaking|stop voice|stop voice actions|cancel voice|abort voice|mute voice|quiet|silence)$/i,
    /^(?:ruko|ruk jao|band karo|awaz band karo|aawaz band karo|bolna band karo|sunna band karo|chup ho jao)$/i,
    /^(?:रुको|रुक जाओ|बंद करो|आवाज बंद करो|आवाज़ बंद करो|बोलना बंद करो|सुनना बंद करो|चुप हो जाओ)$/,
  ];
  if (stopExactPatterns.some((rx) => rx.test(strippedNormalized))) {
    return makeValidParseResult(
      raw,
      strippedNormalized,
      lang,
      "STOP_VOICE_ACTIONS",
      { reason: "User issued voice stop command" },
      "Stop active listening, speech output, and pending voice actions"
    );
  }

  // 4. Intent 3: GET_DAILY_BRIEFING
  const briefingPatterns = [
    /^(?:get|show|read|give|tell|fetch|open)\s+(?:my\s+|the\s+)?(?:today'?s\s+)?daily\s+briefing$/i,
    /^(?:daily\s+briefing|today'?s\s+briefing|morning\s+briefing|what\s+is\s+my\s+daily\s+briefing|what'?s\s+my\s+briefing\s+today)$/i,
    /^(?:aaj\s+ki\s+briefing(?:\s+batao|\s+dikhao|\s+sunao)?|daily\s+briefing\s+(?:batao|dikhao|sunao)|mera\s+daily\s+briefing\s+batao|aaj\s+ka\s+plan\s+batao)$/i,
    /^(?:आज\s+की\s+ब्रीफिंग(?:\s+बताओ|\s+दिखाओ|\s+सुनाओ)?|डेली\s+ब्रीफिंग(?:\s+बताओ|\s+दिखाओ)?|आज\s+का\s+प्लान\s+बताओ|आज\s+की\s+समरी\s+बताओ)$/,
  ];
  if (briefingPatterns.some((rx) => rx.test(strippedNormalized))) {
    return makeValidParseResult(
      raw,
      strippedNormalized,
      lang,
      "GET_DAILY_BRIEFING",
      { refresh: true },
      "Fetch today's Daily Briefing summary and priority breakdown"
    );
  }

  // 5. Intent 6: CHECK_SYSTEM_STATUS
  const systemStatusPatterns = [
    /^(?:check\s+)?(?:system|backend|server|nexora|health)\s+status$/i,
    /^(?:check\s+system\s+health|run\s+health\s+check|system\s+health\s+check|is\s+the\s+backend\s+online|status\s+of\s+system)$/i,
    /^(?:system\s+(?:ka\s+)?status\s+(?:batao|check\s+karo|dikhao)|backend\s+status\s+batao|system\s+kaisa\s+chal\s+raha\s+hai)$/i,
    /^(?:सिस्टम\s+(?:का\s+)?स्टेटस\s+(?:बताओ|चेक\s+करो|दिखाओ)|सिस्टम\s+की\s+स्थिति\s+बताओ|बैकएंड\s+स्टेटस\s+बताओ)$/,
  ];
  if (systemStatusPatterns.some((rx) => rx.test(strippedNormalized))) {
    return makeValidParseResult(
      raw,
      strippedNormalized,
      lang,
      "CHECK_SYSTEM_STATUS",
      { includeDiagnostics: false },
      "Check NEXORA backend health and runtime status"
    );
  }

  // 6. Intent 7: CHECK_AGENT_STATUS
  const agentStatusPatterns = [
    /^(?:check\s+)?(?:windows\s+agent|local\s+agent|device\s+agent|agent\s+bridge|agent|device)\s+status$/i,
    /^(?:is\s+(?:the\s+)?(?:windows\s+)?agent\s+connected|check\s+device\s+connection|probe\s+agent\s+status)$/i,
    /^(?:(?:windows\s+)?agent\s+(?:ka\s+)?status\s+(?:batao|check\s+karo|dikhao)|device\s+ka\s+status\s+batao)$/i,
    /^(?:(?:विंडोज\s+)?एजेंट\s+(?:का\s+)?स्टेटस\s+(?:बताओ|चेक\s+करो|दिखाओ)|एजेंट\s+की\s+स्थिति\s+बताओ|डिवाइस\s+स्टेटस\s+बताओ)$/,
  ];
  if (agentStatusPatterns.some((rx) => rx.test(strippedNormalized))) {
    return makeValidParseResult(
      raw,
      strippedNormalized,
      lang,
      "CHECK_AGENT_STATUS",
      { probe: true },
      "Probe local Windows Agent Bridge connection status"
    );
  }

  // 7. Intent 5: START_FOCUS_SESSION
  const isFocusAttempt =
    /\b(focus\s+session|focus\s+mode|focus\s+timer|pomodoro)\b/i.test(strippedNormalized) ||
    /(फोकस\s+सेशन|फोकस\s+मोड)/.test(strippedNormalized);

  if (
    isFocusAttempt &&
    (/\b(start|begin|launch|activate|shuru|chalu)\b/i.test(strippedNormalized) ||
      /(शुरू|चालू)/.test(strippedNormalized))
  ) {
    // Check if user specified any number in minutes
    const rawNumberMatch = strippedNormalized.match(
      /\b(\d+)\s*(?:minutes?|mins?|min|मिनट)\b/i
    );
    let durationMinutes = 25;
    if (rawNumberMatch) {
      durationMinutes = Number.parseInt(rawNumberMatch[1], 10);
      if (!Number.isFinite(durationMinutes) || durationMinutes < 1 || durationMinutes > 240) {
        return makeRejectedParseResult(
          raw,
          strippedNormalized,
          lang,
          "START_FOCUS_SESSION",
          "invalid_parameter",
          `Invalid focus duration (${rawNumberMatch[1]} minutes). Duration must be between 1 and 240 minutes.`
        );
      }
    }

    // Optional task query extraction: "on <task>" / "for <task>" / "<task> ke liye"
    let taskQuery: string | undefined;
    const enTaskMatch = strippedRaw.match(
      /\b(?:focus\s+(?:session|mode|timer))\s+(?:on|for)\s+(.+?)(?:\s+for\s+\d+\s*(?:minutes?|mins?))?$/i
    );
    if (enTaskMatch && enTaskMatch[1]) {
      const candidate = enTaskMatch[1]
        .replace(/^\d+\s*(?:minutes?|mins?)\s*/i, "")
        .trim();
      if (candidate && !/^\d+\s*(?:minutes?|mins?)$/i.test(candidate)) {
        taskQuery = candidate;
      }
    }

    const summary = taskQuery
      ? `Start a ${durationMinutes}-minute Focus Session on "${taskQuery}"`
      : `Start a ${durationMinutes}-minute Focus Session`;

    return makeValidParseResult(
      raw,
      strippedNormalized,
      lang,
      "START_FOCUS_SESSION",
      { durationMinutes, taskQuery },
      summary
    );
  }

  // 8. Intent 2: CREATE_TASK
  const createTaskPrefixPatterns: RegExp[] = [
    /^(?:create|add|make|schedule)\s+(?:a\s+|an\s+|new\s+)?task(?:\s+to|\s+called|\s+named|\s+for)?\s*(.*)$/i,
    /^(?:new\s+task)\s*(.*)$/i,
    /^(?:ek\s+)?(?:naya\s+)?task\s+(?:banao|add\s+karo|jodo|likho)(?:\s+ki)?\s*(.*)$/i,
    /^(?:task\s+create\s+karo)\s*(.*)$/i,
    /^(?:एक\s+)?(?:नया\s+)?टास्क\s+(?:बनाओ|जोड़ो|बनाएं|लिखो)(?:\s+कि)?\s*(.*)$/i,
  ];

  for (const pattern of createTaskPrefixPatterns) {
    const match = strippedRaw.match(pattern);
    if (match) {
      const rawTail = (match[1] || "").trim();
      const { title, priority, estimatedDurationMinutes } =
        extractTaskPriorityAndCleanTitle(rawTail);

      if (!title || title.length < 2) {
        return makeRejectedParseResult(
          raw,
          strippedNormalized,
          lang,
          "CREATE_TASK",
          "missing_parameter",
          "Task title is required (minimum 2 characters). Try saying: 'Create task Review quarterly report'."
        );
      }
      if (title.length > 240) {
        return makeRejectedParseResult(
          raw,
          strippedNormalized,
          lang,
          "CREATE_TASK",
          "invalid_parameter",
          "Task title exceeds maximum length of 240 characters."
        );
      }

      return makeValidParseResult(
        raw,
        strippedNormalized,
        lang,
        "CREATE_TASK",
        { title, priority, estimatedDurationMinutes },
        `Create ${priority} priority task: "${title}"`
      );
    }
  }

  // Handle Hindi/Hinglish suffix style: "<title> नाम का टास्क बनाओ" / "<title> task banao"
  const createTaskSuffixMatch =
    strippedRaw.match(/^(.+?)\s+(?:naam\s+ka\s+)?task\s+(?:banao|add\s+karo|jodo)$/i) ||
    strippedRaw.match(/^(.+?)\s+(?:का\s+|नाम\s+का\s+)?टास्क\s+(?:बनाओ|जोड़ो)$/);
  if (createTaskSuffixMatch && createTaskSuffixMatch[1]) {
    const rawPrefix = createTaskSuffixMatch[1]
      .replace(/^(?:ek|naya|एक|नया)\s+/i, "")
      .trim();
    const { title, priority, estimatedDurationMinutes } =
      extractTaskPriorityAndCleanTitle(rawPrefix);
    if (!title || title.length < 2) {
      return makeRejectedParseResult(
        raw,
        strippedNormalized,
        lang,
        "CREATE_TASK",
        "missing_parameter",
        "Task title is required (minimum 2 characters)."
      );
    }
    return makeValidParseResult(
      raw,
      strippedNormalized,
      lang,
      "CREATE_TASK",
      { title, priority, estimatedDurationMinutes },
      `Create ${priority} priority task: "${title}"`
    );
  }

  // 9. Intent 4: SAVE_MEMORY
  const saveMemoryPrefixPatterns: RegExp[] = [
    /^(?:save\s+(?:a\s+|to\s+)?memory|add\s+(?:a\s+|to\s+)?memory|store\s+memory|remember\s+that|remember\s+this|note\s+that|keep\s+in\s+mind\s+that)\s*(.*)$/i,
    /^(?:yaad\s+rakhna(?:\s+ki)?|yaad\s+rakho(?:\s+ki)?|memory\s+save\s+karo(?:\s+ki)?|memory\s+mein\s+save\s+karo(?:\s+ki)?)\s*(.*)$/i,
    /^(?:याद\s+रखना(?:\s+कि)?|याद\s+रखो(?:\s+कि)?|मेमोरी\s+सेव\s+करो(?:\s+कि)?|मेमोरी\s+में\s+सेव\s+करो(?:\s+कि)?)\s*(.*)$/i,
  ];

  for (const pattern of saveMemoryPrefixPatterns) {
    const match = strippedRaw.match(pattern);
    if (match) {
      const content = (match[1] || "")
        .replace(/^(?:that|ki|कि|to)\s+/i, "")
        .replace(/^[.,;:-]+|[.,;:-]+$/g, "")
        .trim();

      if (!content || content.length < 3) {
        return makeRejectedParseResult(
          raw,
          strippedNormalized,
          lang,
          "SAVE_MEMORY",
          "missing_parameter",
          "Memory content is required (minimum 3 characters). Try saying: 'Remember that I prefer morning focus blocks'."
        );
      }
      if (content.length > 2000) {
        return makeRejectedParseResult(
          raw,
          strippedNormalized,
          lang,
          "SAVE_MEMORY",
          "invalid_parameter",
          "Memory content exceeds maximum length of 2000 characters."
        );
      }

      const category = inferMemoryCategory(content);
      return makeValidParseResult(
        raw,
        strippedNormalized,
        lang,
        "SAVE_MEMORY",
        { content, category },
        `Save ${category} memory: "${redactTranscriptPreview(content, 60)}"`
      );
    }
  }

  // 10. Intent 1: NAVIGATE
  // First check exact phrases for backward compatibility
  for (const entry of NAVIGATION_TARGETS) {
    if (entry.exactPhrases.includes(strippedNormalized)) {
      return makeValidParseResult(
        raw,
        strippedNormalized,
        lang,
        "NAVIGATE",
        { targetPage: entry.page },
        `Navigate to ${entry.page}`
      );
    }
  }

  // Check natural navigation command wrappers ("open ...", "go to ...", "switch to ...", "... kholo", "... खोलो", "... पर जाओ")
  const navCommandMatch =
    strippedNormalized.match(/^(?:open|go\s+to|switch\s+to|navigate\s+to|take\s+me\s+to|show\s+me)\s*(.*)$/i) ||
    strippedNormalized.match(/^(.*?)\s+(?:kholo|par\s+jao|dikhao)$/i) ||
    strippedNormalized.match(/^(.*?)\s+(?:खोलो|पर\s+जाओ)$/);

  if (navCommandMatch) {
    const targetSegment = (navCommandMatch[1] || "").trim();
    if (!targetSegment) {
      return makeRejectedParseResult(
        raw,
        strippedNormalized,
        lang,
        "NAVIGATE",
        "ambiguous_command",
        "Ambiguous navigation command: please specify which workspace page to open (e.g., 'Open Settings' or 'Go to Overview')."
      );
    }

    const matchedPages: VoiceTargetPage[] = [];
    for (const entry of NAVIGATION_TARGETS) {
      if (entry.keywords.some((kw) => targetSegment.includes(kw))) {
        if (!matchedPages.includes(entry.page)) {
          matchedPages.push(entry.page);
        }
      }
    }

    if (matchedPages.length > 1) {
      return makeRejectedParseResult(
        raw,
        strippedNormalized,
        lang,
        "NAVIGATE",
        "ambiguous_command",
        `Ambiguous navigation command: matched multiple pages (${matchedPages.join(", ")}). Please name a single target page.`
      );
    }

    if (matchedPages.length === 1) {
      return makeValidParseResult(
        raw,
        strippedNormalized,
        lang,
        "NAVIGATE",
        { targetPage: matchedPages[0] },
        `Navigate to ${matchedPages[0]}`
      );
    }

    // If the user explicitly said "open <unknown thing>" or "<unknown> kholo"
    return makeRejectedParseResult(
      raw,
      strippedNormalized,
      lang,
      "NAVIGATE",
      "unsupported_command",
      `Unsupported navigation target "${redactTranscriptPreview(targetSegment, 40)}". Available pages: Overview, Daily Assistant, AI Chat, Tasks & Workflows, Voice Assistant, My Devices, Automation, Developer Mode, Memory, Settings.`
    );
  }

  // Check start / run automation intent ("start automation health check", "run daily briefing automation")
  const autoMatch =
    strippedNormalized.match(/^(?:start|run|trigger|execute)\s+(?:automation\s+|workflow\s+)?([a-z0-9_\-\s]+)$/i) ||
    strippedNormalized.match(/^([a-z0-9_\-\s]+)\s+(?:automation|workflow)\s+(?:chalao|shuru\s+karo)$/i);
  if (autoMatch && !navCommandMatch) {
    const rawJobQuery = autoMatch[1].trim();
    if (rawJobQuery && !["chat", "task", "tasks", "focus", "session", "briefing", "listening", "actions"].includes(rawJobQuery.toLowerCase())) {
      return makeValidParseResult(
        raw,
        strippedNormalized,
        lang,
        "RUN_AUTOMATION",
        { jobQuery: rawJobQuery },
        `Run automation workflow "${rawJobQuery}" (Requires explicit confirmation)`
      );
    }
  }

  // Not a recognized structured voice command
  return {
    matched: false,
    isCommandAttempt: false,
    intent: null,
    languageDetected: lang,
    rawTranscript: raw,
    normalizedTranscript: strippedNormalized,
    params: null,
    requiresConfirmation: false,
    isMutating: false,
    requiredScope: "none",
    targetEndpoint: "none",
    validationValid: false,
    rejectionReason: "unsupported_command",
    validationError: "Transcript did not match an allowlisted voice action intent.",
    humanSummary: "Conversational input (no allowlisted local/action intent matched).",
  };
}

let actionCounter = 0;
function createVoiceActionId(): string {
  actionCounter += 1;
  return `va_${Date.now()}_${actionCounter}`;
}

export class VoiceActionLifecycleEngine {
  private baseApi: string;
  private fetchFn: VoiceBackendFetchFn;
  private callbacks: VoiceActionCallbacks;
  private currentAction: VoiceActionRecord | null = null;
  private actionHistory: VoiceActionAuditEntry[] = [];
  private executedActionIds: Set<string> = new Set();
  private inFlightActionId: string | null = null;
  private activeAbortController: AbortController | null = null;
  private emergencyStopped = false;
  private availableScopes: Set<string> = new Set([
    "read_only",
    "chat",
    "app_operations",
  ]);

  constructor(options?: {
    baseApi?: string;
    fetchFn?: VoiceBackendFetchFn;
    callbacks?: VoiceActionCallbacks;
    initialEmergencyStopped?: boolean;
    availableScopes?: string[];
  }) {
    this.baseApi = options?.baseApi ?? "";
    this.fetchFn =
      options?.fetchFn ??
      ((path: string, init?: RequestInit) => apiFetch(this.baseApi, path, init));
    this.callbacks = options?.callbacks ?? {};
    this.emergencyStopped = Boolean(options?.initialEmergencyStopped);
    if (options?.availableScopes) {
      this.availableScopes = new Set(options.availableScopes);
    }
  }

  public setCallbacks(callbacks: VoiceActionCallbacks): void {
    this.callbacks = callbacks;
  }

  public setBaseApi(baseApi: string): void {
    this.baseApi = baseApi;
  }

  public setAvailableScopes(scopes: string[]): void {
    this.availableScopes = new Set(scopes);
  }

  public isEmergencyStopped(): boolean {
    return this.emergencyStopped;
  }

  public getCurrentAction(): VoiceActionRecord | null {
    return this.currentAction ? { ...this.currentAction, stateHistory: [...this.currentAction.stateHistory] } : null;
  }

  public getActionHistory(): VoiceActionAuditEntry[] {
    return [...this.actionHistory];
  }

  public setEmergencyStopped(locked: boolean, reason = "Emergency Stop engaged"): void {
    this.emergencyStopped = locked;
    if (locked) {
      this.cancelActiveAction(reason);
    }
  }

  public triggerEmergencyStop(reason = "Emergency Stop engaged"): void {
    this.setEmergencyStopped(true, reason);
  }

  private transitionAction(
    record: VoiceActionRecord,
    nextState: VoiceActionLifecycleState
  ): void {
    record.lifecycleState = nextState;
    record.updatedAt = new Date().toISOString();
    if (record.stateHistory[record.stateHistory.length - 1] !== nextState) {
      record.stateHistory.push(nextState);
    }
    this.notifyChange();
  }

  private appendAuditEntry(
    record: VoiceActionRecord,
    outcomeSummary: string,
    httpStatus?: number
  ): void {
    const entry: VoiceActionAuditEntry = {
      actionId: record.actionId,
      timestamp: new Date().toISOString(),
      intent: record.intent ?? "REJECTED_COMMAND",
      lifecycleState: record.lifecycleState,
      requiredScope: record.requiredScope,
      requiresConfirmation: record.requiresConfirmation,
      httpStatus,
      outcomeSummary: redactTranscriptPreview(outcomeSummary, 160),
    };
    this.actionHistory = [entry, ...this.actionHistory].slice(0, 25);
    this.notifyChange();
  }

  private notifyChange(): void {
    this.callbacks.onStateChange?.(this.getCurrentAction(), this.getActionHistory());
  }

  private hasClientScope(requiredScope: VoicePermissionScope): boolean {
    if (requiredScope === "none") return true;
    return this.availableScopes.has(requiredScope);
  }

  public cancelActiveAction(reason = "Cancelled by user"): VoiceActionRecord | null {
    if (this.activeAbortController) {
      try {
        this.activeAbortController.abort();
      } catch {
        // Ignore abort errors
      }
      this.activeAbortController = null;
    }
    this.inFlightActionId = null;

    if (
      this.currentAction &&
      (this.currentAction.lifecycleState === "recognized" ||
        this.currentAction.lifecycleState === "parsed" ||
        this.currentAction.lifecycleState === "validated" ||
        this.currentAction.lifecycleState === "awaiting_confirmation" ||
        this.currentAction.lifecycleState === "executing")
    ) {
      this.currentAction.result = {
        ok: false,
        summary: reason,
        spokenSummary: reason,
        errorDetail: reason,
      };
      this.transitionAction(this.currentAction, "cancelled");
      this.appendAuditEntry(this.currentAction, reason);
      return this.getCurrentAction();
    }
    return null;
  }

  public async processTranscript(
    rawTranscript: string,
    options?: { treatUnmatchedAsRejectedCommand?: boolean }
  ): Promise<{
    handled: boolean;
    parseResult: VoiceIntentParseResult;
    action: VoiceActionRecord | null;
  }> {
    const parseResult = parseVoiceIntent(rawTranscript);
    const now = new Date().toISOString();

    // Even if Emergency Stop is engaged, allow STOP_VOICE_ACTIONS to silence audio,
    // but block all other voice intents immediately.
    if (this.emergencyStopped && parseResult.intent !== "STOP_VOICE_ACTIONS") {
      const blockedRecord: VoiceActionRecord = {
        actionId: createVoiceActionId(),
        createdAt: now,
        updatedAt: now,
        intent: parseResult.intent,
        languageDetected: parseResult.languageDetected,
        normalizedCommandPreview: redactTranscriptPreview(parseResult.normalizedTranscript),
        params: null,
        requiresConfirmation: parseResult.requiresConfirmation,
        isMutating: parseResult.isMutating,
        requiredScope: parseResult.requiredScope,
        targetEndpoint: parseResult.targetEndpoint,
        humanSummary: "Blocked: Emergency Stop is active.",
        lifecycleState: "recognized",
        stateHistory: ["recognized"],
        validationValid: false,
        validationError: "Emergency Stop is active. Unlock Emergency Stop before running voice actions.",
        rejectionReason: "emergency_stop_active",
      };
      this.currentAction = blockedRecord;
      this.transitionAction(blockedRecord, "cancelled");
      blockedRecord.result = {
        ok: false,
        summary: "Voice action cancelled: Emergency Stop is active.",
        spokenSummary: "Emergency stop is active. Voice actions are blocked.",
        errorDetail: blockedRecord.validationError,
      };
      this.appendAuditEntry(blockedRecord, blockedRecord.result.summary);
      return {
        handled: true,
        parseResult,
        action: this.getCurrentAction(),
      };
    }

    // If not matched and not a command attempt (unless caller explicitly requested command rejection)
    if (!parseResult.matched && !parseResult.isCommandAttempt && !options?.treatUnmatchedAsRejectedCommand) {
      return {
        handled: false,
        parseResult,
        action: null,
      };
    }

    // Create action record starting at `recognized`
    const record: VoiceActionRecord = {
      actionId: createVoiceActionId(),
      createdAt: now,
      updatedAt: now,
      intent: parseResult.intent,
      languageDetected: parseResult.languageDetected,
      normalizedCommandPreview: redactTranscriptPreview(parseResult.normalizedTranscript),
      params: parseResult.params,
      requiresConfirmation: parseResult.requiresConfirmation,
      isMutating: parseResult.isMutating,
      requiredScope: parseResult.requiredScope,
      targetEndpoint: parseResult.targetEndpoint,
      humanSummary: parseResult.humanSummary,
      lifecycleState: "recognized",
      stateHistory: ["recognized"],
      validationValid: parseResult.validationValid,
      validationError: parseResult.validationError,
      rejectionReason: parseResult.rejectionReason,
    };

    this.currentAction = record;
    this.notifyChange();

    // Transition: recognized -> parsed
    this.transitionAction(record, "parsed");

    // Validate parameters & security boundaries
    if (!parseResult.matched || !parseResult.validationValid || !parseResult.intent) {
      const errMsg =
        parseResult.validationError ||
        "Unrecognized voice command. Use an allowlisted voice intent or send as AI Chat.";
      record.validationValid = false;
      record.validationError = errMsg;
      record.result = {
        ok: false,
        summary: errMsg,
        spokenSummary: errMsg,
        errorDetail: errMsg,
      };
      this.transitionAction(record, "failed");
      this.appendAuditEntry(record, errMsg);
      return {
        handled: true,
        parseResult,
        action: this.getCurrentAction(),
      };
    }

    // Client-side scope check before proceeding
    if (!this.hasClientScope(record.requiredScope)) {
      const permMsg = `Permission denied: current session lacks required '${record.requiredScope}' scope for ${record.intent}.`;
      record.validationValid = false;
      record.validationError = permMsg;
      record.rejectionReason = "permission_denied";
      record.result = {
        ok: false,
        httpStatus: 403,
        summary: permMsg,
        spokenSummary: "Permission denied for this voice action.",
        errorDetail: permMsg,
      };
      this.transitionAction(record, "failed");
      this.appendAuditEntry(record, permMsg, 403);
      return {
        handled: true,
        parseResult,
        action: this.getCurrentAction(),
      };
    }

    // Transition: parsed -> validated
    this.transitionAction(record, "validated");

    // Mutating actions MUST await explicit user confirmation before executing
    if (record.requiresConfirmation) {
      this.transitionAction(record, "awaiting_confirmation");
      return {
        handled: true,
        parseResult,
        action: this.getCurrentAction(),
      };
    }

    // Non-mutating / read-only / immediate safety actions execute directly
    const executed = await this.executeValidatedRecord(record);
    return {
      handled: true,
      parseResult,
      action: executed,
    };
  }

  public async confirmAndExecute(actionId?: string): Promise<VoiceActionRecord | null> {
    const record = this.currentAction;
    if (!record) return null;

    if (actionId && record.actionId !== actionId) {
      return this.getCurrentAction();
    }

    if (this.emergencyStopped) {
      return this.cancelActiveAction("Emergency Stop is active. Confirmation blocked.");
    }

    // If already in-flight for this actionId, return the active promise without firing a duplicate request
    if (this.inFlightActionId === record.actionId && this.inFlightPromise) {
      return this.inFlightPromise;
    }

    // Prevent duplicate confirmation submissions once settled
    if (
      this.executedActionIds.has(record.actionId) ||
      record.lifecycleState !== "awaiting_confirmation"
    ) {
      return this.getCurrentAction();
    }

    // Re-validate scope before executing
    if (!this.hasClientScope(record.requiredScope)) {
      const permMsg = `Permission denied: session does not hold '${record.requiredScope}' scope.`;
      record.result = {
        ok: false,
        httpStatus: 403,
        summary: permMsg,
        spokenSummary: "Permission denied for this voice action.",
        errorDetail: permMsg,
      };
      this.transitionAction(record, "failed");
      this.appendAuditEntry(record, permMsg, 403);
      return this.getCurrentAction();
    }

    return this.executeValidatedRecord(record);
  }

  private inFlightPromise: Promise<VoiceActionRecord | null> | null = null;

  private async executeValidatedRecord(
    record: VoiceActionRecord
  ): Promise<VoiceActionRecord | null> {
    if (this.inFlightActionId === record.actionId && this.inFlightPromise) {
      return this.inFlightPromise;
    }
    if (this.executedActionIds.has(record.actionId)) {
      return this.getCurrentAction();
    }

    if (this.emergencyStopped && record.intent !== "STOP_VOICE_ACTIONS") {
      return this.cancelActiveAction("Emergency Stop engaged prior to execution.");
    }

    this.executedActionIds.add(record.actionId);
    this.inFlightActionId = record.actionId;
    const abortController = new AbortController();
    this.activeAbortController = abortController;

    this.transitionAction(record, "executing");

    const executionTask = (async (): Promise<VoiceActionRecord | null> => {
      try {
        const output = await this.dispatchIntentToBackend(record, abortController.signal);

        // Check if cancelled or emergency-stopped while awaiting network response
        if (abortController.signal.aborted || (this.emergencyStopped && record.intent !== "STOP_VOICE_ACTIONS")) {
          if (record.lifecycleState !== "cancelled") {
            record.result = {
              ok: false,
              summary: "Voice action cancelled during execution.",
              spokenSummary: "Voice action cancelled.",
              errorDetail: "Execution aborted.",
            };
            this.transitionAction(record, "cancelled");
            this.appendAuditEntry(record, record.result.summary);
          }
          return this.getCurrentAction();
        }

        record.result = output;
        if (output.ok) {
          this.transitionAction(record, "succeeded");
          this.appendAuditEntry(record, output.summary, output.httpStatus ?? 200);
        } else {
          this.transitionAction(record, "failed");
          this.appendAuditEntry(record, output.summary, output.httpStatus);
        }
        return this.getCurrentAction();
      } catch (err: unknown) {
        if (abortController.signal.aborted || record.lifecycleState === "cancelled") {
          if (record.lifecycleState !== "cancelled") {
            record.result = {
              ok: false,
              summary: "Voice action cancelled.",
              spokenSummary: "Voice action cancelled.",
            };
            this.transitionAction(record, "cancelled");
            this.appendAuditEntry(record, "Voice action cancelled.");
          }
          return this.getCurrentAction();
        }

        const detail = err instanceof Error ? err.message : "Unexpected execution error";
        const failSummary = `Execution failed: ${detail}`;
        record.result = {
          ok: false,
          summary: failSummary,
          spokenSummary: "The voice action could not be completed due to a backend error.",
          errorDetail: detail,
        };
        this.transitionAction(record, "failed");
        this.appendAuditEntry(record, failSummary);
        return this.getCurrentAction();
      } finally {
        if (this.inFlightActionId === record.actionId) {
          this.inFlightActionId = null;
          this.inFlightPromise = null;
        }
        if (this.activeAbortController === abortController) {
          this.activeAbortController = null;
        }
      }
    })();

    this.inFlightPromise = executionTask;
    return executionTask;
  }

  private async extractBackendError(response: Response, fallback: string): Promise<string> {
    try {
      const data = await response.json();
      if (data && typeof data === "object") {
        if (typeof data.detail === "string") return data.detail;
        if (typeof data.message === "string") return data.message;
        if (typeof data.error === "string") return data.error;
      }
    } catch {
      // Fallback to status text
    }
    if (response.status === 401 || response.status === 403) {
      return `Permission denied (HTTP ${response.status}). Required permission scope is not authorized.`;
    }
    return `${fallback} (HTTP ${response.status})`;
  }

  private async dispatchIntentToBackend(
    record: VoiceActionRecord,
    signal: AbortSignal
  ): Promise<VoiceActionExecutionOutput> {
    const intent = record.intent;
    if (!intent || !record.params) {
      return {
        ok: false,
        summary: "Missing intent parameters.",
        spokenSummary: "Missing intent parameters.",
      };
    }

    switch (intent) {
      case "STOP_VOICE_ACTIONS": {
        const params = record.params as StopVoiceActionsIntentParams;
        this.callbacks.onStopVoiceActions?.(params.reason);
        return {
          ok: true,
          httpStatus: 200,
          summary: "Stopped active listening, speech output, and pending voice actions.",
          spokenSummary: "Voice actions stopped.",
        };
      }

      case "NAVIGATE": {
        const params = record.params as NavigateIntentParams;
        this.callbacks.onNavigate?.(params.targetPage);
        return {
          ok: true,
          httpStatus: 200,
          targetPage: params.targetPage,
          summary: `Switched workspace view to ${params.targetPage}.`,
          spokenSummary: `Opening ${params.targetPage}.`,
        };
      }

      case "CREATE_TASK": {
        const params = record.params as CreateTaskIntentParams;
        const response = await this.fetchFn("/tasks", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            title: params.title,
            priority: params.priority,
            estimated_duration_minutes: params.estimatedDurationMinutes,
            task_source: "user_request",
            action_type: "analysis",
          }),
          signal,
        });

        if (!response.ok) {
          const errDetail = await this.extractBackendError(response, "Failed to create task");
          return {
            ok: false,
            httpStatus: response.status,
            summary: `Task creation failed: ${errDetail}`,
            spokenSummary: `Task creation failed. ${errDetail}`,
            errorDetail: errDetail,
          };
        }

        const data = await response.json();
        const createdTask = {
          id: String(data?.id || ""),
          title: String(data?.title || params.title),
          priority: String(data?.priority || params.priority),
          status: String(data?.status || "pending"),
        };
        this.callbacks.onTaskCreated?.(createdTask);

        return {
          ok: true,
          httpStatus: response.status,
          createdTask,
          summary: `Created task "${createdTask.title}" (${createdTask.priority} priority).`,
          spokenSummary: `Task created: ${createdTask.title}.`,
        };
      }

      case "GET_DAILY_BRIEFING": {
        const response = await this.fetchFn("/daily-briefing", {
          method: "GET",
          signal,
        });

        if (!response.ok) {
          const errDetail = await this.extractBackendError(response, "Failed to load daily briefing");
          return {
            ok: false,
            httpStatus: response.status,
            summary: `Daily briefing request failed: ${errDetail}`,
            spokenSummary: `Could not load daily briefing. ${errDetail}`,
            errorDetail: errDetail,
          };
        }

        const data = await response.json();
        const dailyBriefing = {
          summaryText: String(data?.summary_text || "Daily briefing loaded."),
          briefingDate: String(data?.briefing_date || new Date().toISOString().slice(0, 10)),
          topPrioritiesCount: Array.isArray(data?.top_priorities) ? data.top_priorities.length : 0,
          dueTodayCount: Array.isArray(data?.due_today) ? data.due_today.length : 0,
          overdueCount: Array.isArray(data?.overdue_tasks) ? data.overdue_tasks.length : 0,
        };
        this.callbacks.onBriefingLoaded?.(dailyBriefing);

        return {
          ok: true,
          httpStatus: response.status,
          dailyBriefing,
          summary: dailyBriefing.summaryText,
          spokenSummary: dailyBriefing.summaryText,
        };
      }

      case "SAVE_MEMORY": {
        const params = record.params as SaveMemoryIntentParams;
        const response = await this.fetchFn("/memories", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ content: params.content }),
          signal,
        });

        if (!response.ok) {
          const errDetail = await this.extractBackendError(response, "Failed to save memory");
          return {
            ok: false,
            httpStatus: response.status,
            summary: `Memory save failed: ${errDetail}`,
            spokenSummary: `Could not save memory. ${errDetail}`,
            errorDetail: errDetail,
          };
        }

        await response.json();
        const savedMemory = {
          contentPreview: redactTranscriptPreview(params.content, 80),
          category: params.category,
        };
        this.callbacks.onMemorySaved?.(savedMemory);

        return {
          ok: true,
          httpStatus: response.status,
          savedMemory,
          summary: `Saved to NEXORA memory (${params.category}): "${savedMemory.contentPreview}".`,
          spokenSummary: "Saved to your memory.",
        };
      }

      case "START_FOCUS_SESSION": {
        const params = record.params as StartFocusSessionIntentParams;
        let resolvedTaskId = params.taskId || "";
        let resolvedTaskTitle = params.taskQuery || "";

        if (!resolvedTaskId) {
          const tasksRes = await this.fetchFn("/tasks?limit=50", {
            method: "GET",
            signal,
          });

          if (!tasksRes.ok) {
            const errDetail = await this.extractBackendError(
              tasksRes,
              "Failed to query tasks for Focus Session"
            );
            return {
              ok: false,
              httpStatus: tasksRes.status,
              summary: `Could not start Focus Session: ${errDetail}`,
              spokenSummary: `Could not start Focus Session. ${errDetail}`,
              errorDetail: errDetail,
            };
          }

          const tasksPayload = await tasksRes.json();
          const tasksList: Array<{ id?: string; title?: string; status?: string }> = Array.isArray(
            tasksPayload?.tasks
          )
            ? tasksPayload.tasks
            : [];

          const openTasks = tasksList.filter(
            (t) => t && t.id && t.status !== "completed" && t.status !== "cancelled" && t.status !== "archived"
          );

          if (openTasks.length === 0) {
            const noTaskMsg =
              "No open task available to attach a Focus Session. Create a task first, then start your Focus Session.";
            return {
              ok: false,
              httpStatus: 400,
              summary: noTaskMsg,
              spokenSummary: noTaskMsg,
              errorDetail: noTaskMsg,
            };
          }

          if (params.taskQuery) {
            const q = params.taskQuery.toLowerCase();
            const matchedTask = openTasks.find((t) =>
              String(t.title || "").toLowerCase().includes(q)
            );
            if (!matchedTask) {
              const notFoundMsg = `No open task matching "${params.taskQuery}" was found.`;
              return {
                ok: false,
                httpStatus: 404,
                summary: notFoundMsg,
                spokenSummary: notFoundMsg,
                errorDetail: notFoundMsg,
              };
            }
            resolvedTaskId = String(matchedTask.id);
            resolvedTaskTitle = String(matchedTask.title || params.taskQuery);
          } else {
            resolvedTaskId = String(openTasks[0].id);
            resolvedTaskTitle = String(openTasks[0].title || "Active Task");
          }
        }

        const startRes = await this.fetchFn("/focus-sessions/start", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            task_id: resolvedTaskId,
            planned_minutes: params.durationMinutes,
            objective: resolvedTaskTitle
              ? `Voice-initiated focus session on ${resolvedTaskTitle}`
              : undefined,
          }),
          signal,
        });

        if (!startRes.ok) {
          const errDetail = await this.extractBackendError(
            startRes,
            "Failed to start Focus Session"
          );
          return {
            ok: false,
            httpStatus: startRes.status,
            summary: `Focus Session failed: ${errDetail}`,
            spokenSummary: `Could not start Focus Session. ${errDetail}`,
            errorDetail: errDetail,
          };
        }

        const sessionData = await startRes.json();
        const sessionObj = sessionData?.session || sessionData;
        const focusSession = {
          sessionId: String(sessionObj?.id || ""),
          taskId: resolvedTaskId,
          taskTitle: resolvedTaskTitle || "Selected Task",
          plannedMinutes: Number(sessionObj?.planned_minutes || params.durationMinutes),
        };
        this.callbacks.onFocusSessionStarted?.(focusSession);

        return {
          ok: true,
          httpStatus: startRes.status,
          focusSession,
          summary: `Started ${focusSession.plannedMinutes}-minute Focus Session on "${focusSession.taskTitle}".`,
          spokenSummary: `Started a ${focusSession.plannedMinutes} minute focus session on ${focusSession.taskTitle}.`,
        };
      }

      case "CHECK_SYSTEM_STATUS": {
        const response = await this.fetchFn("/health", {
          method: "GET",
          signal,
        });

        if (!response.ok) {
          const errDetail = await this.extractBackendError(
            response,
            "System health check failed"
          );
          return {
            ok: false,
            httpStatus: response.status,
            summary: `System status check failed: ${errDetail}`,
            spokenSummary: `System status check failed. ${errDetail}`,
            errorDetail: errDetail,
          };
        }

        const data = await response.json();
        const systemStatus = {
          status: String(data?.status || "unknown"),
          version: String(data?.version || "unknown"),
          database: String(data?.database || "unknown"),
          aiConfigured: Boolean(data?.ai_configured),
          memoriesCount: Number(data?.memories_count || 0),
        };
        this.callbacks.onSystemStatusChecked?.(systemStatus);

        const summary = `Backend is ${systemStatus.status} (v${systemStatus.version}, database: ${systemStatus.database}, AI configured: ${systemStatus.aiConfigured ? "yes" : "no"}, memories: ${systemStatus.memoriesCount}).`;
        return {
          ok: true,
          httpStatus: response.status,
          systemStatus,
          summary,
          spokenSummary: `NEXORA backend is ${systemStatus.status}. Database is ${systemStatus.database}.`,
        };
      }

      case "CHECK_AGENT_STATUS": {
        const response = await this.fetchFn("/agent/status?probe=true", {
          method: "GET",
          signal,
        });

        if (!response.ok) {
          const errDetail = await this.extractBackendError(
            response,
            "Windows Agent status check failed"
          );
          return {
            ok: false,
            httpStatus: response.status,
            summary: `Agent status check failed: ${errDetail}`,
            spokenSummary: `Could not check Windows Agent status. ${errDetail}`,
            errorDetail: errDetail,
          };
        }

        const data = await response.json();
        const agentStatus = {
          state: String(data?.state || "offline"),
          uiLabel: String(data?.ui_label || "Disconnected"),
          connected: Boolean(data?.connected),
          emergencyStopped: Boolean(data?.emergency_stopped),
        };
        this.callbacks.onAgentStatusChecked?.(agentStatus);

        const summary = `Windows Agent Bridge is ${agentStatus.uiLabel} (connected: ${agentStatus.connected ? "yes" : "no"}, emergency stop: ${agentStatus.emergencyStopped ? "engaged" : "clear"}).`;
        return {
          ok: true,
          httpStatus: response.status,
          agentStatus,
          summary,
          spokenSummary: `Windows Agent Bridge is currently ${agentStatus.uiLabel}.`,
        };
      }

      case "RUN_AUTOMATION": {
        const params = record.params as RunAutomationIntentParams;
        const listRes = await this.fetchFn("/automation/jobs", { method: "GET", signal });
        if (!listRes.ok) {
          const errDetail = await this.extractBackendError(listRes, "Failed to load automation jobs");
          return {
            ok: false,
            httpStatus: listRes.status,
            summary: `Automation execution failed: ${errDetail}`,
            spokenSummary: `Could not list automations. ${errDetail}`,
            errorDetail: errDetail,
          };
        }
        const listData = await listRes.json();
        const jobs = Array.isArray(listData?.jobs) ? listData.jobs : [];
        const q = params.jobQuery.toLowerCase();
        const matched = jobs.find((j: any) =>
          j.name.toLowerCase().includes(q) ||
          j.workflow_type.toLowerCase().includes(q) ||
          j.job_id.toLowerCase().includes(q)
        );
        if (!matched) {
          return {
            ok: false,
            httpStatus: 404,
            summary: `No automation workflow found matching "${params.jobQuery}".`,
            spokenSummary: `No automation workflow matched "${params.jobQuery}".`,
            errorDetail: "Job not found",
          };
        }
        const runRes = await this.fetchFn(`/automation/jobs/${encodeURIComponent(matched.job_id)}/run`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ approval_confirmed: true, triggered_by: "voice" }),
          signal,
        });
        if (!runRes.ok) {
          const errDetail = await this.extractBackendError(runRes, "Failed to execute automation job");
          return {
            ok: false,
            httpStatus: runRes.status,
            summary: `Failed to run "${matched.name}": ${errDetail}`,
            spokenSummary: `Automation run failed. ${errDetail}`,
            errorDetail: errDetail,
          };
        }
        const runData = await runRes.json();
        const sum = runData.output_summary || `Executed ${matched.name} successfully.`;
        return {
          ok: true,
          httpStatus: 200,
          summary: `Automation "${matched.name}" finished: ${sum}`,
          spokenSummary: `Automation ${matched.name} completed.`,
        };
      }
    }
  }
}
