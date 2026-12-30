export interface SSEEventFrame {
  event: string;
  data: any;
}

/**
 * Parse a stream buffer into complete SSE event frames and remaining incomplete buffer text.
 * Resilient to arbitrary TCP chunk splits, multi-line frames, and malformed JSON.
 */
export function parseSSEBuffer(buffer: string): {
  events: SSEEventFrame[];
  remainder: string;
} {
  const normalized = buffer.replace(/\r\n/g, "\n");
  const blocks = normalized.split("\n\n");
  const remainder = blocks.pop() ?? "";
  const events: SSEEventFrame[] = [];

  for (const rawBlock of blocks) {
    const trimmedBlock = rawBlock.trim();
    if (!trimmedBlock) continue;

    let eventName = "message";
    const dataLines: string[] = [];

    for (const line of trimmedBlock.split("\n")) {
      if (line.startsWith(":")) {
        // SSE comment line
        continue;
      }
      if (line.startsWith("event:")) {
        eventName = line.slice(6).trim() || "message";
      } else if (line.startsWith("data:")) {
        dataLines.push(line.slice(5).trimStart());
      }
    }

    if (dataLines.length === 0) continue;
    const rawData = dataLines.join("\n");

    try {
      const parsed = JSON.parse(rawData);
      events.push({ event: eventName, data: parsed });
    } catch {
      // Malformed JSON frame: emit a safe structured parse_error without crashing the stream
      events.push({
        event: "parse_error",
        data: { raw: rawData, detail: "Received malformed streaming event data." },
      });
    }
  }

  return { events, remainder };
}

export interface ConversationSummary {
  id: string;
  title: string;
  created_at: string;
  updated_at: string;
  message_count?: number;
  last_message?: string | null;
}

/**
 * Filter conversations client-side by search query across title and last message preview.
 */
export function filterConversations(
  conversations: ConversationSummary[],
  query: string
): ConversationSummary[] {
  const q = (query || "").trim().toLowerCase();
  if (!q) return conversations;
  return conversations.filter(
    c =>
      c.title.toLowerCase().includes(q) ||
      (c.last_message && c.last_message.toLowerCase().includes(q))
  );
}

/**
 * Format an ISO timestamp into a concise relative or human-readable activity label.
 */
export function formatRelativeActivity(iso?: string): string {
  if (!iso) return "";
  try {
    const dt = new Date(iso);
    if (Number.isNaN(dt.getTime())) return "";
    const diffSec = Math.floor((Date.now() - dt.getTime()) / 1000);
    if (diffSec < 60) return "Just now";
    if (diffSec < 3600) return `${Math.floor(diffSec / 60)}m ago`;
    if (diffSec < 86400) return `${Math.floor(diffSec / 3600)}h ago`;
    return dt.toLocaleDateString(undefined, { month: "short", day: "numeric" });
  } catch {
    return "";
  }
}

export type MarkdownSegment =
  | { type: "code_block"; language: string; content: string }
  | { type: "paragraph"; content: string };

/**
 * Split assistant message text into fenced code blocks and standard text blocks
 * so both streaming and completed markdown render cleanly without external dependencies.
 */
export function splitMarkdownBlocks(text: string): MarkdownSegment[] {
  if (!text) return [];
  const segments: MarkdownSegment[] = [];
  const fenceRegex = /```([a-zA-Z0-9_-]*)\n?([\s\S]*?)```/g;
  let lastIndex = 0;
  let match: RegExpExecArray | null;

  while ((match = fenceRegex.exec(text)) !== null) {
    if (match.index > lastIndex) {
      segments.push({
        type: "paragraph",
        content: text.slice(lastIndex, match.index),
      });
    }
    segments.push({
      type: "code_block",
      language: match[1] || "code",
      content: match[2].replace(/\n$/, ""),
    });
    lastIndex = fenceRegex.lastIndex;
  }

  if (lastIndex < text.length) {
    const rest = text.slice(lastIndex);
    // Check if there is an unclosed streaming code fence
    const openFenceIdx = rest.indexOf("```");
    if (openFenceIdx !== -1) {
      if (openFenceIdx > 0) {
        segments.push({
          type: "paragraph",
          content: rest.slice(0, openFenceIdx),
        });
      }
      const afterFence = rest.slice(openFenceIdx + 3);
      const firstNewline = afterFence.indexOf("\n");
      const lang = firstNewline !== -1 ? afterFence.slice(0, firstNewline).trim() : "";
      const codeBody = firstNewline !== -1 ? afterFence.slice(firstNewline + 1) : afterFence;
      segments.push({
        type: "code_block",
        language: lang || "code",
        content: codeBody,
      });
    } else {
      segments.push({
        type: "paragraph",
        content: rest,
      });
    }
  }

  return segments;
}

export type ToolActivityStatus =
  | "requested"
  | "running"
  | "completed"
  | "unavailable"
  | "disabled"
  | "approval_required"
  | "failed";

export interface TurnIntelligenceMetadata {
  detectedLanguage?: "english" | "hindi" | "hinglish";
  ttsLocale?: string;
  intent?: string;
  memoryEnabled?: boolean;
  model?: string;
  provider?: string;
  routingTier?: string;
  taskComplexity?: string;
  thinkingLevel?: string;
  fallbackUsed?: boolean;
}

const VALID_TTS_LOCALES = new Set(["hi-IN", "en-IN", "en-US", "en-GB"]);

function normalizeTurnLanguage(raw: string): "english" | "hindi" | "hinglish" | undefined {
  const lower = raw.trim().toLowerCase();
  if (lower === "hindi" || lower === "hi") return "hindi";
  if (lower === "hinglish") return "hinglish";
  if (lower === "english" || lower === "en") return "english";
  return undefined;
}

/**
 * Extract structured language, intent, and provider metadata from SSE `start` or `done` frames.
 */
export function extractTurnMetadata(frame: SSEEventFrame): TurnIntelligenceMetadata {
  if (!frame || (frame.event !== "start" && frame.event !== "done") || !frame.data) {
    return {};
  }
  const rawLang = typeof frame.data.detected_language === "string"
    ? frame.data.detected_language
    : "";
  const rawLocale = typeof frame.data.tts_locale === "string"
    ? frame.data.tts_locale.trim()
    : "";
  return {
    detectedLanguage: normalizeTurnLanguage(rawLang),
    ttsLocale: VALID_TTS_LOCALES.has(rawLocale) ? rawLocale : undefined,
    intent: typeof frame.data.intent === "string" ? frame.data.intent.trim() : undefined,
    memoryEnabled:
      typeof frame.data.memory_enabled === "boolean" ? frame.data.memory_enabled : undefined,
    model: typeof frame.data.model === "string" ? frame.data.model.trim() : undefined,
    provider: typeof frame.data.provider === "string" ? frame.data.provider.trim() : undefined,
    routingTier:
      typeof frame.data.routing_tier === "string" ? frame.data.routing_tier.trim() : undefined,
    taskComplexity:
      typeof frame.data.task_complexity === "string" ? frame.data.task_complexity.trim() : undefined,
    thinkingLevel:
      typeof frame.data.thinking_level === "string" ? frame.data.thinking_level.trim() : undefined,
    fallbackUsed:
      typeof frame.data.fallback_used === "boolean" ? frame.data.fallback_used : undefined,
  };
}

/**
 * Resolve the best speech synthesis locale for an assistant reply while preserving user preference fallback.
 */
export function resolveTurnTtsLocale(
  detectedLocale?: string,
  configuredVoiceLocale?: string
): string {
  if (detectedLocale && VALID_TTS_LOCALES.has(detectedLocale.trim())) {
    return detectedLocale.trim();
  }
  if (configuredVoiceLocale && configuredVoiceLocale.trim()) {
    return configuredVoiceLocale.trim();
  }
  return "en-IN";
}

export function formatLanguageLabel(code?: string): string {
  const norm = normalizeTurnLanguage(code || "");
  if (norm === "hindi") return "Hindi";
  if (norm === "hinglish") return "Hinglish";
  if (norm === "english") return "English";
  return "";
}

export interface AgentToolActivity {
  call_id: string;
  tool: string;
  label: string;
  status: ToolActivityStatus;
  summary?: string;
  error?: string;
  approval_required?: boolean;
  ok?: boolean;
  verified?: boolean;
  artifacts?: Record<string, any>;
}

export interface PendingChatApprovalItem {
  approval_type: "desktop_action" | "automation_plan" | "voice_command" | string;
  target_id: string;
  action_id?: string | null;
  approval_id?: string | null;
  plan_id?: string | null;
  action_type?: string;
  params_hash?: string | null;
  expires_at_utc?: string | null;
  summary: string;
  can_companion_approve?: boolean;
  requires_primary_pc_approval?: boolean;
  resolved_status?: string;
  error?: string;
}

export interface AgentActivityState {
  agentStatus?: string;
  toolCalls: AgentToolActivity[];
}

export const DEFAULT_TOOL_LABELS: Record<string, string> = {
  get_datetime: "Checking current date and time",
  get_system_info: "Reading safe system information",
  get_saved_memories: "Looking up saved memories",
  search_web: "Searching the web",
  read_web_page: "Reading web page content",
  get_windows_system_info: "Reading Windows PC system info via Local Agent",
  list_running_processes: "Listing running Windows processes (read-only)",
  list_installed_applications: "Checking installed applications via Local Agent",
  get_agent_status: "Checking Windows Local Agent connection status",
  search_knowledge: "Searching personal Knowledge Base",
  search_personal_memory: "Searching adaptive personal memory",
  get_project_context: "Loading project context",
  list_active_projects: "Listing active workspace projects",
  save_approved_memory: "Saving approved personal memory",
  list_tasks: "Listing workspace tasks",
  get_project_task_summary: "Reading project task progress",
  generate_task_plan: "Generating draft task plan",
  list_allowlisted_apps: "Listing allowlisted Windows apps",
  list_allowed_browser_hosts: "Listing allowed browser domains",
  list_open_windows: "Listing open Windows windows",
  list_workspace_files: "Listing files in approved workspace",
  read_workspace_file: "Reading approved workspace file",
  list_reminders: "Checking smart reminders",
  list_automation_jobs: "Checking scheduled automation jobs",
  create_task: "Creating task",
  complete_task: "Marking task completed",
  create_reminder: "Creating smart reminder",
  request_launch_app: "Preparing Windows app launch approval",
  request_focus_window: "Preparing window focus approval",
  request_desktop_notification: "Preparing desktop notification approval",
  request_workspace_write: "Preparing workspace file write approval",
  request_browser_action: "Preparing browser automation approval",
  plan_and_schedule_automation: "Planning automation workflow",
  execute_automation_plan: "Running approved automation plan",
};

export function getHumanToolLabel(toolName: string, providedLabel?: string): string {
  if (providedLabel && providedLabel.trim()) return providedLabel.trim();
  return DEFAULT_TOOL_LABELS[toolName] || `Running ${toolName}`;
}

export function extractPendingApprovalFromFrame(
  frame: SSEEventFrame
): PendingChatApprovalItem | null {
  if (!frame || frame.event !== "approval_required" || !frame.data) {
    return null;
  }
  const d = frame.data;
  const approvalType = String(
    d.approval_type || (d.action_id ? "desktop_action" : "automation_plan")
  ).trim();
  const targetId = String(
    d.action_id || d.approval_id || d.plan_id || d.target_id || ""
  ).trim();
  if (!targetId) return null;
  return {
    approval_type: approvalType,
    target_id: targetId,
    action_id: d.action_id ?? null,
    approval_id: d.approval_id ?? null,
    plan_id: d.plan_id ?? null,
    action_type: d.action_type ? String(d.action_type) : undefined,
    params_hash: d.params_hash ?? null,
    expires_at_utc: d.expires_at_utc ?? null,
    summary: String(d.summary || d.action_type || "Action approval required"),
    can_companion_approve:
      typeof d.can_companion_approve === "boolean"
        ? d.can_companion_approve
        : approvalType !== "desktop_action",
    requires_primary_pc_approval:
      typeof d.requires_primary_pc_approval === "boolean"
        ? d.requires_primary_pc_approval
        : approvalType === "desktop_action",
  };
}

/**
 * Pure state transition helper for agent/tool SSE events.
 * Keeps tool call activity deterministic and easy to test.
 */
export function applyAgentSSEEvent(
  prev: AgentActivityState,
  frame: SSEEventFrame
): AgentActivityState {
  const toolCalls = prev.toolCalls ? [...prev.toolCalls] : [];

  const upsertTool = (
    callId: string,
    toolName: string,
    patch: Partial<AgentToolActivity>
  ) => {
    const idx = toolCalls.findIndex(t => t.call_id === callId);
    if (idx >= 0) {
      toolCalls[idx] = {
        ...toolCalls[idx],
        ...patch,
        label: patch.label || toolCalls[idx].label,
      };
    } else {
      toolCalls.push({
        call_id: callId,
        tool: toolName,
        label: getHumanToolLabel(toolName, patch.label),
        status: patch.status || "requested",
        summary: patch.summary,
        error: patch.error,
        approval_required: patch.approval_required,
      });
    }
  };

  if (frame.event === "agent_status") {
    const msg = typeof frame.data?.message === "string" ? frame.data.message.trim() : "";
    return {
      agentStatus: msg || prev.agentStatus,
      toolCalls,
    };
  }

  if (frame.event === "tool_requested") {
    const tool = String(frame.data?.tool || "tool");
    const callId = String(frame.data?.call_id || `${tool}_${toolCalls.length + 1}`);
    const label = getHumanToolLabel(tool, frame.data?.label);
    upsertTool(callId, tool, {
      status: "requested",
      label,
    });
    return {
      agentStatus: `${label}…`,
      toolCalls,
    };
  }

  if (frame.event === "tool_started") {
    const tool = String(frame.data?.tool || "tool");
    const callId = String(frame.data?.call_id || `${tool}_${toolCalls.length + 1}`);
    const label = getHumanToolLabel(tool, frame.data?.label);
    upsertTool(callId, tool, {
      status: "running",
      label,
    });
    return {
      agentStatus: `${label}…`,
      toolCalls,
    };
  }

  if (frame.event === "tool_completed") {
    const tool = String(frame.data?.tool || "tool");
    const callId = String(frame.data?.call_id || `${tool}_${toolCalls.length}`);
    const rawStatus = String(frame.data?.status || "completed");
    const isApprovalReq =
      rawStatus === "approval_required" || Boolean(frame.data?.approval_required);
    const status: ToolActivityStatus = isApprovalReq
      ? "approval_required"
      : rawStatus === "unavailable"
        ? "unavailable"
        : rawStatus === "disabled"
          ? "disabled"
          : "completed";
    const summary =
      typeof frame.data?.summary === "string" ? frame.data.summary.trim() : undefined;
    const artifacts =
      frame.data?.artifacts && typeof frame.data.artifacts === "object"
        ? frame.data.artifacts
        : undefined;
    upsertTool(callId, tool, {
      status,
      label: getHumanToolLabel(tool, frame.data?.label),
      summary,
      approval_required: isApprovalReq,
      ok: typeof frame.data?.ok === "boolean" ? frame.data.ok : undefined,
      verified: typeof frame.data?.verified === "boolean" ? frame.data.verified : undefined,
      artifacts,
    });
    return {
      agentStatus: prev.agentStatus,
      toolCalls,
    };
  }

  if (frame.event === "tool_failed") {
    const tool = String(frame.data?.tool || "tool");
    const callId = String(frame.data?.call_id || `${tool}_${toolCalls.length}`);
    const error =
      typeof frame.data?.error === "string"
        ? frame.data.error.trim()
        : "Tool execution failed.";
    upsertTool(callId, tool, {
      status: "failed",
      label: getHumanToolLabel(tool, frame.data?.label),
      error,
    });
    return {
      agentStatus: prev.agentStatus,
      toolCalls,
    };
  }

  if (frame.event === "chunk" || frame.event === "done") {
    return {
      agentStatus: undefined,
      toolCalls,
    };
  }

  return prev;
}

export interface ResearchSourceItem {
  source_id: string;
  title: string;
  domain: string;
  url: string;
  source_type?: string;
  snippet?: string;
  read_status?: string;
}

export interface ResearchActivityState {
  active?: boolean;
  phase?: string;
  subqueries?: string[];
  sources: ResearchSourceItem[];
  report?: any;
  error?: string;
}

export function applyResearchSSEEvent(
  prev: ResearchActivityState,
  frame: SSEEventFrame
): ResearchActivityState {
  const sources = prev.sources ? [...prev.sources] : [];

  if (frame.event === "research_started") {
    return { active: true, phase: "started", subqueries: [], sources: [], error: undefined };
  }
  if (frame.event === "research_plan") {
    return { ...prev, phase: "planned", subqueries: frame.data?.queries || [] };
  }
  if (frame.event === "research_query_started") {
    return { ...prev, phase: `searching: ${frame.data?.query || ""}` };
  }
  if (frame.event === "research_source_found") {
    const src: ResearchSourceItem = {
      source_id: frame.data?.source_id,
      title: frame.data?.title,
      domain: frame.data?.domain,
      url: frame.data?.url,
      source_type: frame.data?.source_type,
    };
    if (!sources.some(s => s.url === src.url)) {
      sources.push(src);
    }
    return { ...prev, sources };
  }
  if (frame.event === "research_source_reading") {
    const sId = frame.data?.source_id;
    return {
      ...prev,
      sources: sources.map(s => (s.source_id === sId ? { ...s, read_status: "reading…" } : s)),
    };
  }
  if (frame.event === "research_source_analyzed") {
    const sId = frame.data?.source_id;
    return {
      ...prev,
      sources: sources.map(s => (s.source_id === sId ? { ...s, read_status: "verified" } : s)),
    };
  }
  if (frame.event === "research_comparison_started") {
    return { ...prev, phase: "comparing sources & analyzing evidence" };
  }
  if (frame.event === "research_report_started") {
    return { ...prev, phase: "generating structured report" };
  }
  if (frame.event === "research_completed") {
    return { ...prev, phase: "completed", report: frame.data, active: false };
  }
  if (frame.event === "research_error") {
    return { ...prev, phase: "error", error: frame.data?.detail || "Research failed", active: false };
  }
  return prev;
}

// =====================================================================
// PHASE 6.5: AUTONOMOUS TASK PLANNING & WORKFLOW INTELLIGENCE TYPES/SSE
// =====================================================================

export type TaskStatus =
  | "pending"
  | "planned"
  | "ready"
  | "in_progress"
  | "blocked"
  | "awaiting_approval"
  | "completed"
  | "failed"
  | "cancelled";

export type TaskPriority = "low" | "normal" | "high" | "urgent";
export type TaskRiskLevel = "low" | "approval_required";

export interface ProjectItem {
  id: string;
  title: string;
  description?: string;
  goals?: string[];
  status?: string;
  created_at?: string;
  updated_at?: string;
}

export interface TaskItem {
  id: string;
  plan_id?: string | null;
  project_id?: string | null;
  parent_task_id?: string | null;
  phase_name: string;
  title: string;
  description: string;
  status: TaskStatus;
  priority: TaskPriority;
  ai_recommended_priority?: TaskPriority;
  priority_reason?: string;
  user_priority_override?: boolean;
  estimated_duration_minutes?: number | null;
  due_date?: string | null;
  scheduled_for?: string | null;
  recurrence_rule?: string | null;
  task_source?: string;
  source_ref_id?: string | null;
  execution_mode?: string;
  action_type: string;
  risk_level: TaskRiskLevel;
  approval_required: boolean;
  approved_for_execution: boolean;
  approved_at?: string | null;
  verification_criteria?: string;
  verification_status?: string;
  verification_details?: string | null;
  progress_percent?: number;
  retry_count?: number;
  max_retries?: number;
  dependency_ids: string[];
  blocking_count?: number;
  blocking_dependencies?: Array<{ id: string; title: string; status: string }>;
  created_at: string;
  updated_at: string;
  completed_at?: string | null;
}

export interface PlannedTaskDraft {
  key: string;
  phase: string;
  title: string;
  description: string;
  priority: TaskPriority;
  action_type: string;
  risk_level: TaskRiskLevel;
  approval_required: boolean;
  depends_on: string[];
  estimated_duration_minutes?: number | null;
  verification_criteria: string;
}

export interface TaskPlanItem {
  id: string;
  goal: string;
  expected_outcome?: string;
  project_id?: string | null;
  source_type?: string;
  source_ref_id?: string | null;
  status: "draft" | "approved" | "rejected";
  phases: string[];
  tasks: PlannedTaskDraft[];
  risks: string[];
  missing_information?: string[];
  required_permissions: string[];
  verification_criteria?: string[];
  created_at: string;
  updated_at: string;
  approved_at?: string | null;
}

export interface TaskExecutionStep {
  id?: number;
  step_index: number;
  action_type?: string;
  tool_name?: string | null;
  status: "started" | "completed" | "failed" | "paused" | "unavailable";
  output_summary?: string | null;
  error_message?: string | null;
  started_at?: string;
  finished_at?: string;
}

export interface TaskExecutionRun {
  id: string;
  task_id: string;
  plan_id?: string | null;
  status: string;
  tool_calls_used: number;
  retries_used: number;
  started_at: string;
  finished_at?: string | null;
  duration_ms?: number | null;
  summary?: string | null;
  error_message?: string | null;
  verification_passed: boolean;
  steps?: TaskExecutionStep[];
}

export interface ProjectTaskSummary {
  project: ProjectItem;
  total_tasks: number;
  counts: Record<string, number>;
  progress_percent: number;
  ready_tasks: TaskItem[];
  blocked_tasks: TaskItem[];
  phase_groups: Record<string, TaskItem[]>;
  next_recommended_action?: {
    task_id: string;
    title: string;
    priority: TaskPriority;
    reason: string;
  } | null;
}

export interface UpcomingSchedulePayload {
  evaluated_at_utc: string;
  upcoming_tasks: TaskItem[];
  missed_tasks: TaskItem[];
  scheduler_status: {
    daemon_running: boolean;
    mode: string;
    timezone: string;
    honest_notice: string;
  };
}

export interface TaskActivityState {
  active: boolean;
  phase: string;
  planId?: string;
  plan?: TaskPlanItem;
  taskId?: string;
  runId?: string;
  lifecycleStage?: "attempted" | "executed" | "verified" | "completed" | "paused" | "failed" | "cancelled";
  steps: TaskExecutionStep[];
  approvalRequired?: {
    task_id: string;
    action_type?: string;
    risk_level?: string;
    message: string;
  };
  verification?: {
    status: "running" | "passed" | "failed";
    details?: string;
  };
  summary?: string;
  error?: string;
}

export function createInitialTaskActivityState(): TaskActivityState {
  return {
    active: false,
    phase: "idle",
    steps: [],
  };
}

/**
 * Pure state transition helper for Phase 6.5 Task Planning & Execution SSE events.
 * Strictly preserves Attempted -> Executed -> Verified -> Completed separation.
 */
export function applyTaskSSEEvent(
  prev: TaskActivityState,
  frame: SSEEventFrame
): TaskActivityState {
  const steps = prev.steps ? [...prev.steps] : [];

  const upsertStep = (stepIndex: number, patch: Partial<TaskExecutionStep>) => {
    const idx = steps.findIndex(s => s.step_index === stepIndex);
    if (idx >= 0) {
      steps[idx] = { ...steps[idx], ...patch };
    } else {
      steps.push({
        step_index: stepIndex,
        action_type: patch.action_type,
        tool_name: patch.tool_name,
        status: patch.status || "started",
        output_summary: patch.output_summary,
        error_message: patch.error_message,
      });
    }
  };

  switch (frame.event) {
    case "task_plan_started":
      return {
        active: true,
        phase: "planning",
        steps: [],
        error: undefined,
        approvalRequired: undefined,
        verification: undefined,
      };
    case "task_plan_generated":
      return {
        ...prev,
        active: true,
        phase: "plan_generated",
        planId: frame.data?.plan_id || frame.data?.id || prev.planId,
        plan: frame.data?.plan || prev.plan,
      };
    case "task_plan_validated": {
      const isValid = frame.data?.valid !== false;
      const planObj: TaskPlanItem | undefined = frame.data?.plan || prev.plan;
      return {
        ...prev,
        active: false,
        phase: isValid ? "plan_validated" : "plan_invalid",
        planId: planObj?.id || frame.data?.plan_id || prev.planId,
        plan: planObj,
        error: isValid
          ? undefined
          : (Array.isArray(frame.data?.errors) ? frame.data.errors.join("; ") : frame.data?.detail) ||
            "Plan validation failed.",
      };
    }
    case "task_created":
      return {
        ...prev,
        phase: "task_created",
        taskId: frame.data?.id || frame.data?.task_id || prev.taskId,
      };
    case "task_started":
      return {
        active: true,
        phase: "running",
        taskId: frame.data?.task_id || prev.taskId,
        runId: frame.data?.run_id || prev.runId,
        lifecycleStage: "attempted",
        steps: [],
        approvalRequired: undefined,
        verification: undefined,
        summary: undefined,
        error: undefined,
      };
    case "task_step_started":
      upsertStep(Number(frame.data?.step_index ?? steps.length + 1), {
        action_type: frame.data?.action_type,
        tool_name: frame.data?.tool || frame.data?.tool_name || null,
        status: "started",
      });
      return {
        ...prev,
        active: true,
        phase: "step_running",
        lifecycleStage: "attempted",
        steps,
      };
    case "task_step_completed":
      upsertStep(Number(frame.data?.step_index ?? Math.max(1, steps.length)), {
        tool_name: frame.data?.tool || frame.data?.tool_name || null,
        status: "completed",
        output_summary: typeof frame.data?.summary === "string" ? frame.data.summary : null,
      });
      return {
        ...prev,
        active: true,
        phase: "step_completed",
        lifecycleStage: "executed",
        steps,
      };
    case "task_step_failed":
      upsertStep(Number(frame.data?.step_index ?? Math.max(1, steps.length)), {
        tool_name: frame.data?.tool || frame.data?.tool_name || null,
        status: "failed",
        error_message: String(frame.data?.error || "Step execution failed."),
      });
      return {
        ...prev,
        active: false,
        phase: "step_failed",
        lifecycleStage: "failed",
        steps,
        error: String(frame.data?.error || "Step execution failed."),
      };
    case "task_approval_required":
      return {
        ...prev,
        active: false,
        phase: "awaiting_approval",
        lifecycleStage: "paused",
        approvalRequired: {
          task_id: String(frame.data?.task_id || prev.taskId || ""),
          action_type: frame.data?.action_type,
          risk_level: frame.data?.risk_level,
          message: String(
            frame.data?.message ||
              frame.data?.reason ||
              "Explicit human approval is required before executing this task."
          ),
        },
      };
    case "task_execution_paused":
      return {
        ...prev,
        active: false,
        phase: "paused",
        lifecycleStage: "paused",
      };
    case "task_verification_started":
      return {
        ...prev,
        active: true,
        phase: "verifying",
        lifecycleStage: "executed",
        verification: { status: "running" },
      };
    case "task_verification_completed": {
      const passed = Boolean(frame.data?.passed);
      const details = String(frame.data?.details || frame.data?.summary || "");
      return {
        ...prev,
        active: passed,
        phase: passed ? "verified" : "verification_failed",
        lifecycleStage: passed ? "verified" : "failed",
        verification: {
          status: passed ? "passed" : "failed",
          details,
        },
        error: passed ? prev.error : details || "Verification failed.",
      };
    }
    case "task_completed":
      return {
        ...prev,
        active: false,
        phase: "completed",
        lifecycleStage: "completed",
        summary: String(frame.data?.summary || "Task verified and completed."),
      };
    case "task_cancelled":
      return {
        ...prev,
        active: false,
        phase: "cancelled",
        lifecycleStage: "cancelled",
        error: frame.data?.reason ? String(frame.data.reason) : undefined,
      };
    case "task_error":
      return {
        ...prev,
        active: false,
        phase: "error",
        lifecycleStage: "failed",
        error: String(frame.data?.detail || frame.data?.error || "Task execution error."),
      };
    default:
      return prev;
  }
}

// =====================================================================
// PHASE 6.6 — PROACTIVE INTELLIGENCE & SMART DAILY ASSISTANT TYPES/SSE
// =====================================================================

export interface DailyPriorityItem {
  task_id: string;
  title: string;
  project_id: string | null;
  project_title: string | null;
  status: string;
  priority: TaskPriority;
  user_priority_override: boolean;
  due_date: string | null;
  scheduled_for: string | null;
  estimated_duration_minutes: number | null;
  verification_criteria: string;
  score: number;
  reasons: string[];
  unblocks_count: number;
  is_blocked: boolean;
}

export interface ProjectHealthItem {
  project_id: string;
  title: string;
  project_status: string;
  is_active_project: boolean;
  health_status: "On Track" | "Needs Attention" | "Blocked" | "At Risk" | "Inactive" | "Completed";
  reasons: string[];
  missing_milestones: string[];
  metrics: {
    total_tasks: number;
    completed_tasks: number;
    open_tasks: number;
    ready_tasks: number;
    blocked_tasks: number;
    awaiting_approval_tasks: number;
    failed_tasks: number;
    overdue_tasks: number;
    upcoming_7d_tasks: number;
    completion_percent: number;
    days_since_last_activity: number;
  };
}

export interface DeadlineAlertItem {
  kind: string;
  risk_level: "Low" | "Moderate" | "High";
  task_id?: string;
  project_id?: string | null;
  title: string;
  reason: string;
}

export interface NextBestAction {
  has_recommendation: boolean;
  insufficient_context: boolean;
  action_type: string;
  title: string;
  reason: string;
  task_id: string | null;
  project_id: string | null;
  project_title?: string | null;
  focus_session_id?: string;
  related_knowledge: Array<{
    knowledge_id?: number;
    title: string;
    knowledge_type?: string;
    source_url?: string | null;
    reason?: string;
  }>;
  user_instruction_hints: string[];
}

export interface ProactiveSuggestionItem {
  id: string;
  fingerprint: string;
  suggestion_type: string;
  severity: "low" | "moderate" | "high";
  title: string;
  reason: string;
  recommended_action: string;
  evidence: Array<Record<string, any>>;
  project_id: string | null;
  task_id: string | null;
  status: "new" | "viewed" | "accepted" | "dismissed" | "expired";
  created_at: string;
  updated_at: string;
}

export interface FocusSessionItem {
  id: string;
  task_id: string | null;
  project_id: string | null;
  project_title?: string | null;
  task_title_snapshot: string;
  objective: string;
  verification_criteria: string;
  status: "active" | "paused" | "completed" | "stopped";
  planned_minutes: number;
  elapsed_seconds: number;
  elapsed_seconds_live: number;
  last_resumed_at: string | null;
  started_at: string;
  paused_at: string | null;
  ended_at: string | null;
  reflection_note: string;
  follow_up_task_id: string | null;
  related_knowledge: Array<{
    id: number;
    title: string;
    knowledge_type: string;
    source_url: string | null;
  }>;
}

export interface DailyBriefingPayload {
  id?: string;
  briefing_date: string;
  date_local: string;
  timezone: string;
  generated_at_utc: string;
  cached: boolean;
  active_project_id: string | null;
  active_projects_overview: ProjectHealthItem[];
  scheduled_today: Array<Record<string, any>>;
  due_today: Array<Record<string, any>>;
  overdue_tasks: Array<Record<string, any>>;
  high_priority_pending: Array<Record<string, any>>;
  blocked_tasks: Array<Record<string, any>>;
  recently_completed: Array<Record<string, any>>;
  upcoming_deadlines: Array<Record<string, any>>;
  top_priorities: DailyPriorityItem[];
  next_best_action: NextBestAction;
  risks: {
    overall_risk_level: "Low" | "Moderate" | "High";
    counts: Record<string, number>;
    alerts: DeadlineAlertItem[];
  };
  knowledge_suggestions: Array<{
    knowledge_id: number;
    title: string;
    knowledge_type: string;
    category: string;
    source_url: string | null;
    excerpt: string;
    reason: string;
    suggestion_action: string;
  }>;
  active_focus_session: FocusSessionItem | null;
  available_focus_minutes: number | null;
  available_focus_note: string;
  summary_text: string;
  generated_by: string;
}

export interface DailyReviewPayload {
  review_date: string;
  timezone: string;
  generated_at_utc: string;
  completed_today: Array<{ task_id: string; title: string; project_title?: string | null; priority: TaskPriority }>;
  started_unfinished: Array<{ task_id: string; title: string; project_title?: string | null; priority: TaskPriority; status: string }>;
  blocked_tasks: Array<{ task_id: string; title: string; project_title?: string | null; status: string }>;
  overdue_tasks: Array<{ task_id: string; title: string; reason: string; days_overdue?: number }>;
  focus_sessions_today: FocusSessionItem[];
  total_focus_minutes: number;
  project_progress: Array<{
    project_id: string;
    title: string;
    completed_today: number;
    completed_total: number;
    total_tasks: number;
    completion_percent: number;
  }>;
  significant_accomplishments: string[];
  recommended_carry_forward: Array<{ task_id: string; title: string; priority: TaskPriority; status: string }>;
  tomorrow_suggested_priorities: DailyPriorityItem[];
  saved_review: {
    id: string;
    confirmed_accomplishments: string[];
    reflection_notes: string;
    carry_forward_task_ids: string[];
    tomorrow_priority_task_ids: string[];
    updated_at: string;
  } | null;
}

export interface IntelligencePreferences {
  proactive_enabled: boolean;
  timezone: string;
  daily_briefing_hour: number;
  daily_briefing_minute: number;
  daily_review_hour: number;
  daily_review_minute: number;
  deadline_reminder_hours: number;
  scheduler_enabled: boolean;
  refresh_interval_minutes: number;
  quiet_hours_start: number;
  quiet_hours_end: number;
  in_app_notifications_enabled: boolean;
  browser_notifications_enabled: boolean;
  browser_permission_state: "default" | "granted" | "denied" | "unsupported";
  use_llm_commentary: boolean;
  reminders_enabled?: boolean;
  suggest_pending_tasks?: boolean;
  suggest_upcoming_reminders?: boolean;
  suggest_repeated_workflows?: boolean;
  suggest_incomplete_operations?: boolean;
  desktop_notifications_enabled?: boolean;
  android_notifications_enabled?: boolean;
  max_notifications_per_hour?: number;
  quiet_hours_allow_urgent?: boolean;
  updated_at?: string;
}

export interface SchedulerStatusPayload {
  daemon_running: boolean;
  scheduler_enabled: boolean;
  proactive_enabled: boolean;
  mode: string;
  leader_lock_held: boolean;
  timezone: string;
  quiet_hours: {
    start_hour: number;
    end_hour: number;
    currently_quiet: boolean;
  };
  last_tick_utc: string | null;
  last_error: string | null;
  unread_notifications_count: number;
  next_scheduled_events: Record<string, any> | null;
  recent_runs: Array<Record<string, any>>;
  honest_notice: string;
}

export interface NotificationActionItem {
  action: "snooze" | "complete" | "dismiss" | "cancel" | string;
  label: string;
  params?: Record<string, any>;
}

export interface ProactiveNotificationItem {
  id: string;
  notification_type: string;
  title: string;
  body: string;
  severity: string;
  priority?: "low" | "normal" | "high" | "urgent" | string;
  project_id: string | null;
  task_id: string | null;
  suggestion_id: string | null;
  target_type?: string | null;
  target_id?: string | null;
  channel: string;
  delivery_status: string;
  actions?: NotificationActionItem[];
  last_error?: string;
  cancelled_at?: string | null;
  read_at: string | null;
  created_at: string;
}

export interface ProactiveStreamState {
  streaming: boolean;
  briefing: DailyBriefingPayload | null;
  priorities: DailyPriorityItem[];
  projectHealth: ProjectHealthItem[];
  alerts: DeadlineAlertItem[];
  suggestions: ProactiveSuggestionItem[];
  activeFocus: FocusSessionItem | null;
  schedulerStatus: SchedulerStatusPayload | null;
  dailyReviewSaved: boolean;
  error?: string;
}

export function createInitialProactiveStreamState(): ProactiveStreamState {
  return {
    streaming: false,
    briefing: null,
    priorities: [],
    projectHealth: [],
    alerts: [],
    suggestions: [],
    activeFocus: null,
    schedulerStatus: null,
    dailyReviewSaved: false,
  };
}

export function applyProactiveSSEEvent(
  prev: ProactiveStreamState,
  frame: SSEEventFrame
): ProactiveStreamState {
  switch (frame.event) {
    case "briefing_started":
      return { ...prev, streaming: true, error: undefined };
    case "briefing_completed":
      return {
        ...prev,
        streaming: false,
        briefing: frame.data?.briefing || prev.briefing,
      };
    case "priorities_updated":
      return {
        ...prev,
        priorities: Array.isArray(frame.data?.priorities) ? frame.data.priorities : prev.priorities,
      };
    case "project_health_updated":
      return {
        ...prev,
        projectHealth: Array.isArray(frame.data?.projects) ? frame.data.projects : prev.projectHealth,
      };
    case "deadline_alert": {
      const alert = frame.data as DeadlineAlertItem;
      if (!alert?.title) return prev;
      const exists = prev.alerts.some(a => a.title === alert.title && a.kind === alert.kind);
      return exists ? prev : { ...prev, alerts: [...prev.alerts, alert] };
    }
    case "suggestion_created": {
      const sug = frame.data as ProactiveSuggestionItem;
      if (!sug?.id) return prev;
      const idx = prev.suggestions.findIndex(s => s.id === sug.id);
      if (idx >= 0) {
        const next = [...prev.suggestions];
        next[idx] = sug;
        return { ...prev, suggestions: next };
      }
      return { ...prev, suggestions: [sug, ...prev.suggestions] };
    }
    case "suggestion_accepted":
      return {
        ...prev,
        suggestions: prev.suggestions.map(s =>
          s.id === frame.data?.id ? { ...s, status: "accepted" } : s
        ),
      };
    case "suggestion_dismissed":
      return {
        ...prev,
        suggestions: prev.suggestions.filter(s => s.id !== frame.data?.id),
      };
    case "focus_started":
    case "focus_paused":
    case "focus_resumed":
      return {
        ...prev,
        activeFocus: frame.data?.session || frame.data || prev.activeFocus,
      };
    case "focus_completed":
      return {
        ...prev,
        activeFocus: null,
      };
    case "daily_review_saved":
      return {
        ...prev,
        dailyReviewSaved: true,
      };
    case "scheduler_status":
      return {
        ...prev,
        streaming: false,
        schedulerStatus: frame.data || prev.schedulerStatus,
      };
    case "task_error":
      return {
        ...prev,
        streaming: false,
        error: String(frame.data?.detail || "Proactive stream error."),
      };
    default:
      return prev;
  }
}

// =====================================================================
// PHASE 28 — MULTIMODAL DOCUMENT & IMAGE INTELLIGENCE HELPERS
// =====================================================================

export type MultimodalAnalysisMode =
  | "summarize"
  | "qa"
  | "extract"
  | "key_points"
  | "ocr"
  | "compare";

export interface ChatMessageAttachmentRef {
  file_id: string;
  filename: string;
  media_category: "image" | "document" | string;
  detected_format: string;
  size_bytes?: number;
}

export interface UploadedAttachment {
  file_id: string;
  conversation_id?: string | null;
  filename: string;
  mime_type: string;
  detected_format: string;
  media_category: "image" | "document" | string;
  size_bytes: number;
  sha256?: string;
  processing_status:
    | "uploading"
    | "scanning"
    | "analyzing"
    | "ready"
    | "failed"
    | "cancelled"
    | string;
  ocr_status?: string;
  scan_status?: string;
  scan_detail?: string | null;
  error_message?: string | null;
  structured_metadata?: Record<string, any>;
  has_extracted_text?: boolean;
  extracted_char_count?: number;
  preview_url?: string | null;
  localPreviewUrl?: string;
  expires_at_utc?: string;
  created_at_utc?: string;
}

export interface FileAnalysisResult {
  analysis_id: string;
  mode: MultimodalAnalysisMode;
  file_ids: string[];
  model: string;
  detected_language?: string;
  analysis: string;
  created_at_utc?: string;
}

export const SUPPORTED_UPLOAD_EXTENSIONS = [
  ".pdf",
  ".txt",
  ".md",
  ".markdown",
  ".docx",
  ".csv",
  ".xlsx",
  ".png",
  ".jpg",
  ".jpeg",
  ".webp",
  ".gif",
] as const;

export const BLOCKED_UPLOAD_EXTENSIONS = [
  ".exe",
  ".bat",
  ".cmd",
  ".sh",
  ".ps1",
  ".msi",
  ".dll",
  ".vbs",
  ".js",
  ".mjs",
  ".jar",
  ".html",
  ".htm",
  ".svg",
  ".xml",
  ".docm",
  ".xlsm",
  ".apk",
] as const;

export const MAX_CLIENT_UPLOAD_BYTES = 15 * 1024 * 1024;

export function getFileExtension(filename: string): string {
  const clean = (filename || "").trim().split(/[\\/]/).pop() || "";
  const dotIdx = clean.lastIndexOf(".");
  if (dotIdx <= 0) return "";
  return clean.slice(dotIdx).toLowerCase();
}

export function validateClientFileBeforeUpload(
  file: { name: string; size: number; type?: string },
  maxBytes: number = MAX_CLIENT_UPLOAD_BYTES
): { valid: true; extension: string } | { valid: false; reason: string; extension: string } {
  const rawName = (file?.name || "").trim();
  if (!rawName) {
    return { valid: false, reason: "Selected file does not have a valid filename.", extension: "" };
  }
  if (rawName.includes("\0") || rawName.includes("..")) {
    return { valid: false, reason: "Filename contains unsafe path characters.", extension: "" };
  }
  const ext = getFileExtension(rawName);
  if ((BLOCKED_UPLOAD_EXTENSIONS as readonly string[]).includes(ext)) {
    return {
      valid: false,
      reason: `File type '${ext}' is blocked by security policy.`,
      extension: ext,
    };
  }
  if (!(SUPPORTED_UPLOAD_EXTENSIONS as readonly string[]).includes(ext)) {
    return {
      valid: false,
      reason: `Unsupported file type '${ext || "(none)"}'. Supported: PDF, TXT, MD, DOCX, CSV, XLSX, PNG, JPG, WEBP, GIF.`,
      extension: ext,
    };
  }
  if (!Number.isFinite(file.size) || file.size <= 0) {
    return {
      valid: false,
      reason: `File '${rawName}' is empty (0 bytes).`,
      extension: ext,
    };
  }
  if (file.size > maxBytes) {
    return {
      valid: false,
      reason: `File '${rawName}' (${formatFileSize(file.size)}) exceeds the ${formatFileSize(maxBytes)} limit.`,
      extension: ext,
    };
  }
  return { valid: true, extension: ext };
}

export function formatFileSize(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes < 0) return "0 B";
  if (bytes < 1024) return `${Math.round(bytes)} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export function buildMultimodalStatusLabel(
  att: Pick<UploadedAttachment, "processing_status" | "scan_status" | "ocr_status" | "error_message">
): string {
  switch (att.processing_status) {
    case "uploading":
      return "Uploading & scanning…";
    case "scanning":
      return "Running security checks…";
    case "analyzing":
      return "Analyzing with AI…";
    case "cancelled":
      return "Cancelled";
    case "failed":
      return att.error_message ? `Failed: ${att.error_message}` : "Upload failed";
    case "ready": {
      if (att.ocr_status === "completed" || att.ocr_status === "local_tesseract_completed") {
        return "Ready · OCR extracted";
      }
      if (
        att.ocr_status === "deferred_to_gemini_vision" ||
        att.ocr_status === "vision_model_only" ||
        att.ocr_status === "local_tesseract_no_text"
      ) {
        return "Ready · Vision ready";
      }
      return "Ready · Verified";
    }
    default:
      return att.processing_status || "Pending";
  }
}

export function formatAttachmentStructureSummary(att: UploadedAttachment): string {
  const parts: string[] = [];
  if (att.detected_format) parts.push(att.detected_format.toUpperCase());
  parts.push(formatFileSize(att.size_bytes));
  const meta = att.structured_metadata || {};
  if (typeof meta.page_count === "number" && meta.page_count > 0) {
    parts.push(`${meta.page_count} ${meta.page_count === 1 ? "page" : "pages"}`);
  }
  if (typeof meta.sheet_count === "number" && meta.sheet_count > 0) {
    parts.push(`${meta.sheet_count} ${meta.sheet_count === 1 ? "sheet" : "sheets"}`);
  }
  if (typeof meta.row_count === "number" && meta.row_count > 0) {
    parts.push(`${meta.row_count} rows`);
  }
  if (typeof meta.width === "number" && typeof meta.height === "number" && meta.width > 0) {
    parts.push(`${meta.width}×${meta.height}`);
  }
  return parts.join(" · ");
}

export function extractTurnAttachments(frame: SSEEventFrame): ChatMessageAttachmentRef[] {
  if (!frame || frame.event !== "start" || !Array.isArray(frame.data?.attachments)) {
    return [];
  }
  return frame.data.attachments
    .filter((item: any) => item && typeof item.file_id === "string" && item.file_id.trim())
    .map((item: any) => ({
      file_id: String(item.file_id),
      filename: String(item.filename || "attachment"),
      media_category: String(item.media_category || "document"),
      detected_format: String(item.detected_format || ""),
      size_bytes: typeof item.size_bytes === "number" ? item.size_bytes : undefined,
    }));
}

// =====================================================================
// PHASE 29 — SMART REMINDERS, CONTEXTUAL WORKFLOWS & PRIVACY HELPERS
// =====================================================================

export type ReminderRecurrenceType =
  | "once"
  | "daily"
  | "weekdays"
  | "weekly"
  | "monthly"
  | "interval"
  | "cron";

export type ReminderPriority = "low" | "normal" | "high" | "urgent";

export interface SmartReminderItem {
  id: string;
  title: string;
  notes: string;
  due_at_utc: string;
  due_at_local: string;
  next_fire_at_utc: string;
  next_fire_at_local: string;
  local_time_spec: string;
  timezone: string;
  recurrence_type: ReminderRecurrenceType;
  recurrence_config: Record<string, any>;
  priority: ReminderPriority;
  status: "active" | "snoozed" | "completed" | "cancelled" | "expired";
  snoozed_until_utc: string | null;
  snooze_count: number;
  last_fired_at_utc: string | null;
  source_channel: string;
  confirmed_by_user: boolean;
  created_at: string;
  updated_at: string;
  completed_at: string | null;
}

export interface ReminderDraftPreview {
  title: string;
  original_text: string;
  explicit_intent: boolean;
  requires_confirmation: boolean;
  due_at_utc: string;
  due_at_local: string;
  local_time_spec: string;
  timezone: string;
  recurrence_type: ReminderRecurrenceType;
  recurrence_config: Record<string, any>;
  priority: ReminderPriority;
  dst_adjusted: boolean;
  dst_transition: string;
}

export interface ReminderHistoryItem {
  id: string;
  reminder_id: string;
  event_type: string;
  scheduled_for_utc: string | null;
  occurred_at_utc: string;
  slot_key: string | null;
  notification_id: string | null;
  details: string;
}

export interface ContextualWorkflowItem {
  id: string;
  name: string;
  description: string;
  natural_language_prompt: string;
  trigger_type:
    | "reminder_schedule"
    | "event_task_completed"
    | "schedule_weekdays"
    | "event_device_disconnected"
    | "schedule_recurring";
  trigger_config: Record<string, any>;
  action_type:
    | "create_reminder_alert"
    | "send_notification"
    | "run_approved_workflow"
    | "create_task";
  action_config: Record<string, any>;
  timezone: string;
  status: "pending_confirmation" | "active" | "paused" | "cancelled" | "completed";
  confirmed_by_user: boolean;
  confirmed_at: string | null;
  next_run_at_utc: string | null;
  last_run_at_utc: string | null;
  last_run_status: string | null;
  run_count: number;
  failure_count: number;
  last_error: string;
  created_at: string;
  updated_at: string;
}

export interface ContextualWorkflowDraftPreview {
  name: string;
  description: string;
  natural_language_prompt: string;
  trigger_type: ContextualWorkflowItem["trigger_type"];
  trigger_config: Record<string, any>;
  action_type: ContextualWorkflowItem["action_type"];
  action_config: Record<string, any>;
  timezone: string;
  next_run_at_utc: string | null;
  requires_confirmation: boolean;
  status: "pending_confirmation";
}

export interface ProactivePrivacyInfo {
  proactive_enabled: boolean;
  local_data_sources_used: Array<{
    source: string;
    purpose: string;
    controlled_by: string;
    enabled: boolean;
  }>;
  strictly_never_monitored: string[];
  confirmation_guarantees: string[];
}

export function formatReminderRecurrenceLabel(
  recurrenceType: ReminderRecurrenceType | string,
  recurrenceConfig?: Record<string, any>
): string {
  switch (recurrenceType) {
    case "once":
      return "One-time";
    case "daily":
      return "Daily";
    case "weekdays":
      return "Every Weekday (Mon–Fri)";
    case "weekly":
      return "Weekly";
    case "monthly":
      return "Monthly";
    case "interval": {
      const mins = Number(recurrenceConfig?.interval_minutes || 60);
      if (mins >= 60 && mins % 60 === 0) {
        return `Every ${mins / 60}h`;
      }
      return `Every ${mins}m`;
    }
    case "cron":
      return `Cron (${recurrenceConfig?.cron_expr || "custom"})`;
    default:
      return String(recurrenceType || "One-time");
  }
}

export function isReminderOverdue(
  reminder: Pick<SmartReminderItem, "status" | "next_fire_at_utc">,
  nowMs: number = Date.now()
): boolean {
  if (reminder.status !== "active" && reminder.status !== "snoozed") {
    return false;
  }
  const dueMs = Date.parse(reminder.next_fire_at_utc);
  if (Number.isNaN(dueMs)) return false;
  return dueMs < nowMs;
}

export function formatWorkflowTriggerLabel(triggerType: ContextualWorkflowItem["trigger_type"] | string): string {
  switch (triggerType) {
    case "reminder_schedule":
      return "Scheduled Time Trigger";
    case "event_task_completed":
      return "When Approved Task Completes";
    case "schedule_weekdays":
      return "Every Weekday Schedule";
    case "event_device_disconnected":
      return "On Paired Device Disconnect";
    case "schedule_recurring":
      return "Recurring Schedule";
    default:
      return String(triggerType || "Custom Trigger");
  }
}

export function formatNotificationDeliveryStatus(status: string): string {
  switch (status) {
    case "delivered_in_app":
      return "Delivered";
    case "acknowledged":
      return "Acknowledged";
    case "suppressed_quiet_hours":
      return "Deferred (Quiet Hours)";
    case "suppressed_opt_out":
      return "Suppressed (Opt-Out)";
    case "suppressed_rate_limit":
      return "Deferred (Rate Cap)";
    case "cancelled":
      return "Cancelled";
    case "failed":
      return "Delivery Failed";
    case "delivered_partial_error":
      return "Partial Delivery";
    default:
      return status.replace(/_/g, " ");
  }
}


