import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { FormEvent } from "react";
import {
  AlertCircle,
  AlertTriangle,
  Calendar,
  Check,
  CheckCircle2,
  Clock,
  FolderKanban,
  GitBranch,
  History,
  LayoutGrid,
  ListTodo,
  Lock,
  Play,
  Plus,
  RefreshCw,
  RotateCcw,
  Search,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  Square,
  Trash2,
  X,
} from "lucide-react";
import {
  applyTaskSSEEvent,
  createInitialTaskActivityState,
  formatRelativeActivity,
  parseSSEBuffer,
  type ProjectItem,
  type ProjectTaskSummary,
  type TaskActivityState,
  type TaskExecutionRun,
  type TaskItem,
  type TaskPlanItem,
  type TaskPriority,
  type UpcomingSchedulePayload,
} from "../utils/chatStream";
import { apiFetch } from "../utils/apiClient";

interface TaskWorkspaceProps {
  baseApi: string;
}

type WorkspaceView = "list" | "board" | "project" | "planner";

const STATUS_LABELS: Record<string, string> = {
  pending: "Pending",
  planned: "Planned",
  ready: "Ready",
  in_progress: "In Progress",
  blocked: "Blocked",
  awaiting_approval: "Awaiting Approval",
  completed: "Completed",
  failed: "Failed",
  cancelled: "Cancelled",
};

const ACTION_TYPE_OPTIONS = [
  { value: "analysis", label: "Analysis (Low Risk)" },
  { value: "summarize", label: "Summarize (Low Risk)" },
  { value: "draft_content", label: "Draft Content (Low Risk)" },
  { value: "read_project", label: "Read Project Context (Low Risk)" },
  { value: "search_knowledge", label: "Search Knowledge Base (Low Risk)" },
  { value: "web_research", label: "Web Research (Low Risk)" },
  { value: "write_file", label: "Write / Modify File (Approval Required)" },
  { value: "execute_command", label: "Execute Command (Approval Required / Policy Gated)" },
];

export function TaskWorkspace({ baseApi }: TaskWorkspaceProps) {
  const [view, setView] = useState<WorkspaceView>("list");
  const [tasks, setTasks] = useState<TaskItem[]>([]);
  const [projects, setProjects] = useState<ProjectItem[]>([]);
  const [plans, setPlans] = useState<TaskPlanItem[]>([]);
  const [upcoming, setUpcoming] = useState<UpcomingSchedulePayload | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  // Filters
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState<string>("all");
  const [projectFilter, setProjectFilter] = useState<string>("all");

  // Selected Task & Execution State
  const [selectedTaskId, setSelectedTaskId] = useState<string | null>(null);
  const [taskHistory, setTaskHistory] = useState<TaskExecutionRun[]>([]);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [execState, setExecState] = useState<TaskActivityState>(createInitialTaskActivityState);
  const [confirmDeleteTaskId, setConfirmDeleteTaskId] = useState<string | null>(null);
  const [editingTaskId, setEditingTaskId] = useState<string | null>(null);
  const [editTitle, setEditTitle] = useState("");
  const [editPriority, setEditPriority] = useState<TaskPriority>("normal");
  const execAbortRef = useRef<AbortController | null>(null);

  // Project View State
  const [activeProjectId, setActiveProjectId] = useState<string>("");
  const [projectSummary, setProjectSummary] = useState<ProjectTaskSummary | null>(null);
  const [showNewProject, setShowNewProject] = useState(false);
  const [newProjTitle, setNewProjTitle] = useState("");
  const [newProjDesc, setNewProjDesc] = useState("");
  const [newProjGoals, setNewProjGoals] = useState("");

  // Create Task Form State
  const [showCreateTask, setShowCreateTask] = useState(false);
  const [newTitle, setNewTitle] = useState("");
  const [newDesc, setNewDesc] = useState("");
  const [newProjectId, setNewProjectId] = useState("");
  const [newPriority, setNewPriority] = useState<string>("");
  const [newActionType, setNewActionType] = useState("analysis");
  const [newDueDate, setNewDueDate] = useState("");
  const [newScheduledFor, setNewScheduledFor] = useState("");
  const [newVerification, setNewVerification] = useState("");
  const [newDeps, setNewDeps] = useState<string[]>([]);
  const [creatingTask, setCreatingTask] = useState(false);

  // AI Task Planner State
  const [plannerGoal, setPlannerGoal] = useState("");
  const [plannerProjectId, setPlannerProjectId] = useState("");
  const [plannerMode, setPlannerMode] = useState<"goal" | "research">("goal");
  const [researchFindingsInput, setResearchFindingsInput] = useState("");
  const [researchSourcesInput, setResearchSourcesInput] = useState("");
  const [plannerState, setPlannerState] = useState<TaskActivityState>(createInitialTaskActivityState);
  const [draftPlan, setDraftPlan] = useState<TaskPlanItem | null>(null);
  const [removedDraftKeys, setRemovedDraftKeys] = useState<string[]>([]);
  const [draftEdits, setDraftEdits] = useState<Record<string, { title?: string; priority?: TaskPriority }>>({});
  const [plannerBusy, setPlannerBusy] = useState(false);

  const selectedTask = useMemo(
    () => tasks.find(t => t.id === selectedTaskId) || null,
    [tasks, selectedTaskId]
  );

  const loadWorkspaceData = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const [tasksRes, projectsRes, plansRes, upcomingRes] = await Promise.all([
        apiFetch(baseApi, "/tasks"),
        apiFetch(baseApi, "/projects"),
        apiFetch(baseApi, "/task-plans"),
        apiFetch(baseApi, "/tasks/upcoming"),
      ]);
      if (!tasksRes.ok) throw new Error("Failed to load workspace tasks.");
      const [tasksData, projectsData, plansData, upcomingData] = await Promise.all([
        tasksRes.json(),
        projectsRes.ok ? projectsRes.json() : [],
        plansRes.ok ? plansRes.json() : [],
        upcomingRes.ok ? upcomingRes.json() : null,
      ]);
      setTasks(Array.isArray(tasksData) ? tasksData : []);
      const projList: ProjectItem[] = Array.isArray(projectsData)
        ? projectsData
        : Array.isArray(projectsData?.projects)
          ? projectsData.projects
          : [];
      setProjects(projList);
      setPlans(Array.isArray(plansData) ? plansData : []);
      setUpcoming(upcomingData);
      const preferredProjId =
        !Array.isArray(projectsData) && typeof projectsData?.active_project_id === "string"
          ? projectsData.active_project_id
          : "";
      setActiveProjectId(prev => prev || preferredProjId || (projList[0]?.id ?? ""));
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not load task workspace.");
    } finally {
      setLoading(false);
    }
  }, [baseApi]);

  const loadTaskHistory = useCallback(
    async (taskId: string) => {
      setHistoryLoading(true);
      try {
        const r = await apiFetch(baseApi, `/tasks/${taskId}/history`);
        if (r.ok) {
          const data = await r.json();
          setTaskHistory(Array.isArray(data) ? data : []);
        }
      } catch {
        setTaskHistory([]);
      } finally {
        setHistoryLoading(false);
      }
    },
    [baseApi]
  );

  const loadProjectSummary = useCallback(
    async (projId: string) => {
      if (!projId) {
        setProjectSummary(null);
        return;
      }
      try {
        const r = await apiFetch(baseApi, `/projects/${projId}/task-summary`);
        if (r.ok) {
          setProjectSummary(await r.json());
        }
      } catch {
        setProjectSummary(null);
      }
    },
    [baseApi]
  );

  useEffect(() => {
    void loadWorkspaceData();
  }, [loadWorkspaceData]);

  useEffect(() => {
    if (selectedTaskId) {
      void loadTaskHistory(selectedTaskId);
    } else {
      setTaskHistory([]);
    }
  }, [selectedTaskId, loadTaskHistory]);

  useEffect(() => {
    if (view === "project" && activeProjectId) {
      void loadProjectSummary(activeProjectId);
    }
  }, [view, activeProjectId, tasks, loadProjectSummary]);

  const metrics = useMemo(() => {
    const counts = {
      total: tasks.length,
      ready: 0,
      in_progress: 0,
      blocked: 0,
      awaiting_approval: 0,
      completed: 0,
      failed: 0,
    };
    for (const t of tasks) {
      if (t.status === "ready" || t.status === "pending" || t.status === "planned") counts.ready++;
      else if (t.status === "in_progress") counts.in_progress++;
      else if (t.status === "blocked") counts.blocked++;
      else if (t.status === "awaiting_approval") counts.awaiting_approval++;
      else if (t.status === "completed") counts.completed++;
      else if (t.status === "failed") counts.failed++;
    }
    return counts;
  }, [tasks]);

  const filteredTasks = useMemo(() => {
    const q = search.trim().toLowerCase();
    return tasks.filter(t => {
      if (statusFilter !== "all" && t.status !== statusFilter) return false;
      if (projectFilter !== "all") {
        if (projectFilter === "none" && t.project_id) return false;
        if (projectFilter !== "none" && t.project_id !== projectFilter) return false;
      }
      if (q) {
        const hay = `${t.title} ${t.description} ${t.phase_name} ${t.action_type}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }, [tasks, statusFilter, projectFilter, search]);

  const projectNameById = useMemo(() => {
    const map: Record<string, string> = {};
    for (const p of projects) map[p.id] = p.title;
    return map;
  }, [projects]);

  const showFlash = (msg: string) => {
    setNotice(msg);
    window.setTimeout(() => setNotice(prev => (prev === msg ? "" : prev)), 4000);
  };

  // ---------------- CREATE PROJECT ----------------
  const handleCreateProject = async (e: FormEvent) => {
    e.preventDefault();
    if (!newProjTitle.trim()) return;
    setError("");
    try {
      const goals = newProjGoals
        .split("\n")
        .map(g => g.trim())
        .filter(Boolean);
      const r = await apiFetch(baseApi, "/projects", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          title: newProjTitle.trim(),
          description: newProjDesc.trim(),
          goals,
        }),
      });
      const data = await r.json();
      if (!r.ok) throw new Error(data.detail || "Could not create project.");
      setNewProjTitle("");
      setNewProjDesc("");
      setNewProjGoals("");
      setShowNewProject(false);
      setActiveProjectId(data.id);
      await loadWorkspaceData();
      showFlash(`Project "${data.title}" created.`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not create project.");
    }
  };

  // ---------------- CREATE MANUAL TASK ----------------
  const handleCreateTask = async (e: FormEvent) => {
    e.preventDefault();
    if (!newTitle.trim() || creatingTask) return;
    setCreatingTask(true);
    setError("");
    try {
      const payload: Record<string, any> = {
        title: newTitle.trim(),
        description: newDesc.trim(),
        project_id: newProjectId || null,
        action_type: newActionType,
        verification_criteria: newVerification.trim(),
        dependency_ids: newDeps,
      };
      if (newPriority) payload.priority = newPriority;
      if (newDueDate) payload.due_date = new Date(newDueDate).toISOString();
      if (newScheduledFor) payload.scheduled_for = new Date(newScheduledFor).toISOString();

      const r = await apiFetch(baseApi, "/tasks", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const data = await r.json();
      if (!r.ok) throw new Error(data.detail || "Could not create task.");
      setNewTitle("");
      setNewDesc("");
      setNewPriority("");
      setNewDueDate("");
      setNewScheduledFor("");
      setNewVerification("");
      setNewDeps([]);
      setShowCreateTask(false);
      setSelectedTaskId(data.id);
      await loadWorkspaceData();
      showFlash(`Task "${data.title}" created (${STATUS_LABELS[data.status] || data.status}).`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Task creation failed.");
    } finally {
      setCreatingTask(false);
    }
  };

  // ---------------- TASK ACTIONS ----------------
  const handleApproveTask = async (taskId: string, approved: boolean) => {
    setError("");
    try {
      const r = await apiFetch(baseApi, `/tasks/${taskId}/approve`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ approved }),
      });
      const data = await r.json();
      if (!r.ok) throw new Error(data.detail || "Could not update approval.");
      await loadWorkspaceData();
      showFlash(approved ? "Task execution approval granted." : "Task approval revoked.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Approval failed.");
    }
  };

  const handleCompleteTask = async (taskId: string) => {
    setError("");
    try {
      const r = await apiFetch(baseApi, `/tasks/${taskId}/complete`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ confirmed: true, verification_note: "Confirmed manually via Task Workspace." }),
      });
      const data = await r.json();
      if (!r.ok) throw new Error(data.detail || "Could not complete task.");
      await loadWorkspaceData();
      showFlash(`Task "${data.title}" completed. Downstream dependencies recalculated.`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not complete task.");
    }
  };

  const handleCancelTask = async (taskId: string) => {
    setError("");
    try {
      const r = await apiFetch(baseApi, `/tasks/${taskId}/cancel`, { method: "POST" });
      const data = await r.json();
      if (!r.ok) throw new Error(data.detail || "Could not cancel task.");
      await loadWorkspaceData();
      showFlash("Task cancelled.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not cancel task.");
    }
  };

  const handleRetryTask = async (taskId: string) => {
    setError("");
    try {
      const r = await apiFetch(baseApi, `/tasks/${taskId}/retry`, { method: "POST" });
      const data = await r.json();
      if (!r.ok) throw new Error(data.detail || "Could not reset task for retry.");
      await loadWorkspaceData();
      showFlash("Failed task reset to Ready. You may re-run it now.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Retry failed.");
    }
  };

  const handleDeleteTask = async (taskId: string) => {
    setError("");
    try {
      const r = await apiFetch(baseApi, `/tasks/${taskId}`, { method: "DELETE" });
      if (!r.ok) {
        const data = await r.json().catch(() => ({}));
        throw new Error(data.detail || "Could not delete task.");
      }
      setConfirmDeleteTaskId(null);
      if (selectedTaskId === taskId) setSelectedTaskId(null);
      await loadWorkspaceData();
      showFlash("Task deleted.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Delete failed.");
    }
  };

  const handleSaveTaskEdit = async (taskId: string) => {
    if (!editTitle.trim()) return;
    setError("");
    try {
      const r = await apiFetch(baseApi, `/tasks/${taskId}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ title: editTitle.trim(), priority: editPriority }),
      });
      const data = await r.json();
      if (!r.ok) throw new Error(data.detail || "Could not update task.");
      setEditingTaskId(null);
      await loadWorkspaceData();
      showFlash("Task updated (manual priority override preserved).");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Update failed.");
    }
  };

  // ---------------- BOUNDED SSE TASK EXECUTION ----------------
  const handleExecuteTask = async (taskId: string) => {
    if (execState.active) return;
    setSelectedTaskId(taskId);
    setError("");
    setExecState({ ...createInitialTaskActivityState(), active: true, phase: "connecting", taskId });

    const controller = new AbortController();
    execAbortRef.current = controller;

    try {
      const r = await apiFetch(baseApi, `/tasks/${taskId}/execute`, {
        method: "POST",
        signal: controller.signal,
      });
      if (!r.ok) {
        const errData = await r.json().catch(() => ({}));
        throw new Error(errData.detail || `Execution failed (${r.status})`);
      }
      if (r.body) {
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
            setExecState(prev => applyTaskSSEEvent(prev, frame));
          }
        }
      }
    } catch (err) {
      if (!(err instanceof Error && err.name === "AbortError")) {
        const msg = err instanceof Error ? err.message : "Task execution error.";
        setExecState(prev => ({ ...prev, active: false, phase: "error", lifecycleStage: "failed", error: msg }));
      }
    } finally {
      execAbortRef.current = null;
      await loadWorkspaceData();
      await loadTaskHistory(taskId);
    }
  };

  const handleStopExecution = async (taskId: string) => {
    try {
      await apiFetch(baseApi, `/tasks/${taskId}/cancel-execution`, { method: "POST" });
    } catch {
      // best effort
    }
    if (execAbortRef.current) {
      execAbortRef.current.abort();
      execAbortRef.current = null;
    }
    setExecState(prev => ({ ...prev, active: false, phase: "cancelled", lifecycleStage: "cancelled" }));
    await loadWorkspaceData();
  };

  // ---------------- AI PLAN GENERATION (SSE) ----------------
  const handleGeneratePlan = async (e: FormEvent) => {
    e.preventDefault();
    if (!plannerGoal.trim() || plannerBusy) return;
    setPlannerBusy(true);
    setError("");
    setDraftPlan(null);
    setRemovedDraftKeys([]);
    setDraftEdits({});
    setPlannerState({ ...createInitialTaskActivityState(), active: true, phase: "planning" });

    try {
      const payload: Record<string, any> = {
        goal: plannerGoal.trim(),
        project_id: plannerProjectId || null,
        source_type: plannerMode === "research" ? "research" : "user_request",
      };
      if (plannerMode === "research") {
        const findings = researchFindingsInput
          .split("\n")
          .map(s => s.trim())
          .filter(Boolean);
        const sources = researchSourcesInput
          .split("\n")
          .map(s => s.trim())
          .filter(Boolean)
          .map((line, idx) => ({ id: `S${idx + 1}`, domain: line }));
        payload.research_report = { findings, sources };
      }

      const r = await apiFetch(baseApi, "/task-plans/generate/stream", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });

      const contentType = r.headers.get("content-type") || "";
      if (!r.ok) {
        const errData = await r.json().catch(() => ({}));
        throw new Error(errData.detail || "Could not generate task plan.");
      }

      if (contentType.includes("text/event-stream") && r.body) {
        const reader = r.body.getReader();
        const decoder = new TextDecoder();
        let buffer = "";
        let latestPlan: TaskPlanItem | null = null;
        while (true) {
          const { value, done } = await reader.read();
          if (done) break;
          buffer += decoder.decode(value, { stream: true });
          const parsed = parseSSEBuffer(buffer);
          buffer = parsed.remainder;
          for (const frame of parsed.events) {
            setPlannerState(prev => applyTaskSSEEvent(prev, frame));
            if (frame.event === "task_plan_validated" && frame.data?.plan) {
              latestPlan = frame.data.plan;
            }
            if (frame.event === "task_error") {
              throw new Error(frame.data?.detail || "Plan generation failed.");
            }
          }
        }
        if (latestPlan) setDraftPlan(latestPlan);
      } else {
        const planData: TaskPlanItem = await r.json();
        setDraftPlan(planData);
      }
      await loadWorkspaceData();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not generate task plan.");
    } finally {
      setPlannerBusy(false);
    }
  };

  const handleApprovePlan = async (planId: string) => {
    setPlannerBusy(true);
    setError("");
    try {
      const r = await apiFetch(baseApi, `/task-plans/${planId}/approve`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          removed_task_keys: removedDraftKeys,
          task_edits: draftEdits,
        }),
      });
      const data = await r.json();
      if (!r.ok) throw new Error(data.detail || "Could not approve plan.");
      setDraftPlan(null);
      setPlannerGoal("");
      setRemovedDraftKeys([]);
      setDraftEdits({});
      await loadWorkspaceData();
      setView("list");
      showFlash(`Plan approved! Created ${data.created_tasks?.length || 0} validated tasks with dependencies.`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Plan approval failed.");
    } finally {
      setPlannerBusy(false);
    }
  };

  const handleRejectPlan = async (planId: string) => {
    setPlannerBusy(true);
    setError("");
    try {
      const r = await apiFetch(baseApi, `/task-plans/${planId}/reject`, { method: "POST" });
      if (!r.ok) {
        const data = await r.json().catch(() => ({}));
        throw new Error(data.detail || "Could not reject plan.");
      }
      setDraftPlan(null);
      await loadWorkspaceData();
      showFlash("Draft plan rejected and archived.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not reject plan.");
    } finally {
      setPlannerBusy(false);
    }
  };

  const boardColumns: Array<{ key: string; title: string; statuses: string[] }> = [
    { key: "ready", title: "Ready", statuses: ["ready", "pending", "planned"] },
    { key: "in_progress", title: "In Progress", statuses: ["in_progress"] },
    { key: "awaiting_approval", title: "Awaiting Approval", statuses: ["awaiting_approval"] },
    { key: "blocked", title: "Blocked", statuses: ["blocked"] },
    { key: "done", title: "Completed / Failed", statuses: ["completed", "failed", "cancelled"] },
  ];

  return (
    <section className="module-page task-workspace-page">
      <div className="eyebrow">
        <ListTodo size={15} /> AUTONOMOUS TASK PLANNING &amp; WORKFLOW INTELLIGENCE
      </div>
      <div className="task-header-row">
        <div>
          <h1>Tasks &amp; Workflows</h1>
          <p className="page-description">
            Decompose goals into dependency-aware plans, review approval gates, execute safe allowlisted steps, and verify outcomes.
          </p>
        </div>
        <div className="task-header-actions">
          <button type="button" className="secondary-button" onClick={() => void loadWorkspaceData()} disabled={loading}>
            <RefreshCw size={14} className={loading ? "spin-icon" : ""} /> Refresh
          </button>
          <button
            type="button"
            className="secondary-button"
            onClick={() => {
              setShowCreateTask(prev => !prev);
              setError("");
            }}
          >
            <Plus size={14} /> New Task
          </button>
          <button
            type="button"
            className="primary-button"
            style={{ marginTop: 0 }}
            onClick={() => setView("planner")}
          >
            <Sparkles size={14} /> Plan with AI
          </button>
        </div>
      </div>

      {/* KPI Metrics Bar */}
      <div className="task-kpi-grid">
        {[
          { key: "all", label: "Total Tasks", count: metrics.total, cls: "" },
          { key: "ready", label: "Ready", count: metrics.ready, cls: "kpi-ready" },
          { key: "in_progress", label: "In Progress", count: metrics.in_progress, cls: "kpi-progress" },
          { key: "awaiting_approval", label: "Awaiting Approval", count: metrics.awaiting_approval, cls: "kpi-approval" },
          { key: "blocked", label: "Blocked", count: metrics.blocked, cls: "kpi-blocked" },
          { key: "completed", label: "Completed", count: metrics.completed, cls: "kpi-done" },
        ].map(k => (
          <button
            key={k.key}
            type="button"
            className={`task-kpi-card ${k.cls} ${statusFilter === k.key && view === "list" ? "kpi-active" : ""}`}
            onClick={() => {
              setStatusFilter(k.key);
              setView("list");
            }}
          >
            <span>{k.label}</span>
            <strong>{k.count}</strong>
          </button>
        ))}
      </div>

      {/* Honest Scheduler & Upcoming Strip */}
      {upcoming && (
        <div className="scheduler-honest-bar" role="status">
          <div className="scheduler-honest-main">
            <Clock size={15} />
            <div>
              <strong>
                Scheduler Mode: On-Demand UTC Evaluation{" "}
                <span className="scheduler-badge">
                  {upcoming.scheduler_status.daemon_running ? "Daemon Active" : "No Background Cron"}
                </span>
              </strong>
              <small>{upcoming.scheduler_status.honest_notice}</small>
            </div>
          </div>
          <div className="scheduler-counts">
            <span>
              <Calendar size={12} /> Upcoming (7d): <strong>{upcoming.upcoming_tasks.length}</strong>
            </span>
            <span className={upcoming.missed_tasks.length > 0 ? "missed-warn" : ""}>
              <AlertTriangle size={12} /> Overdue / Missed: <strong>{upcoming.missed_tasks.length}</strong>
            </span>
          </div>
        </div>
      )}

      {error && (
        <div className="chat-error" role="alert">
          <AlertCircle size={14} style={{ verticalAlign: "middle", marginRight: 6 }} />
          {error}
        </div>
      )}
      {notice && (
        <div className="task-notice-banner" role="status">
          <CheckCircle2 size={14} /> {notice}
        </div>
      )}

      {/* View Switcher & Filters */}
      <div className="task-toolbar">
        <div className="task-view-tabs" role="tablist" aria-label="Task workspace views">
          <button
            type="button"
            role="tab"
            aria-selected={view === "list"}
            className={`task-tab ${view === "list" ? "active" : ""}`}
            onClick={() => setView("list")}
          >
            <ListTodo size={14} /> List
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={view === "board"}
            className={`task-tab ${view === "board" ? "active" : ""}`}
            onClick={() => setView("board")}
          >
            <LayoutGrid size={14} /> Board
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={view === "project"}
            className={`task-tab ${view === "project" ? "active" : ""}`}
            onClick={() => setView("project")}
          >
            <FolderKanban size={14} /> Project Plan ({projects.length})
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={view === "planner"}
            className={`task-tab ${view === "planner" ? "active" : ""}`}
            onClick={() => setView("planner")}
          >
            <Sparkles size={14} /> AI Planner ({plans.filter(p => p.status === "draft").length} Draft)
          </button>
        </div>

        {(view === "list" || view === "board") && (
          <div className="task-filters">
            <div className="task-search-box">
              <Search size={13} />
              <input
                value={search}
                onChange={e => setSearch(e.target.value)}
                placeholder="Search tasks, phases, actions…"
                aria-label="Search tasks"
              />
            </div>
            <select
              value={projectFilter}
              onChange={e => setProjectFilter(e.target.value)}
              aria-label="Filter by project"
            >
              <option value="all">All Projects</option>
              <option value="none">Unassigned</option>
              {projects.map(p => (
                <option key={p.id} value={p.id}>
                  {p.title}
                </option>
              ))}
            </select>
            <select
              value={statusFilter}
              onChange={e => setStatusFilter(e.target.value)}
              aria-label="Filter by status"
            >
              <option value="all">All Statuses</option>
              {Object.entries(STATUS_LABELS).map(([k, lbl]) => (
                <option key={k} value={k}>
                  {lbl}
                </option>
              ))}
            </select>
          </div>
        )}
      </div>

      {/* Inline Manual Task Creation Panel */}
      {showCreateTask && (
        <form className="task-create-panel" onSubmit={handleCreateTask}>
          <div className="task-panel-header">
            <strong>Create Task</strong>
            <button type="button" className="icon-button" onClick={() => setShowCreateTask(false)} aria-label="Close">
              <X size={16} />
            </button>
          </div>
          <div className="task-form-grid">
            <div className="task-field full-span">
              <label>Task Title *</label>
              <input
                value={newTitle}
                onChange={e => setNewTitle(e.target.value)}
                placeholder="e.g., Audit authentication middleware and document edge cases"
                required
                maxLength={240}
              />
            </div>
            <div className="task-field full-span">
              <label>Description</label>
              <textarea
                value={newDesc}
                onChange={e => setNewDesc(e.target.value)}
                placeholder="Context, deliverables, and constraints (credentials/API keys are blocked automatically)"
                rows={2}
              />
            </div>
            <div className="task-field">
              <label>Project</label>
              <select value={newProjectId} onChange={e => setNewProjectId(e.target.value)}>
                <option value="">None (Workspace-level)</option>
                {projects.map(p => (
                  <option key={p.id} value={p.id}>
                    {p.title}
                  </option>
                ))}
              </select>
            </div>
            <div className="task-field">
              <label>Action Type &amp; Risk Gate</label>
              <select value={newActionType} onChange={e => setNewActionType(e.target.value)}>
                {ACTION_TYPE_OPTIONS.map(o => (
                  <option key={o.value} value={o.value}>
                    {o.label}
                  </option>
                ))}
              </select>
            </div>
            <div className="task-field">
              <label>Priority (Blank = AI Auto-Recommend)</label>
              <select value={newPriority} onChange={e => setNewPriority(e.target.value)}>
                <option value="">Auto-Recommend (Priority Intelligence)</option>
                <option value="low">Low (Manual Override)</option>
                <option value="normal">Normal (Manual Override)</option>
                <option value="high">High (Manual Override)</option>
                <option value="urgent">Urgent (Manual Override)</option>
              </select>
            </div>
            <div className="task-field">
              <label>Due Date (Local → Stored UTC)</label>
              <input type="datetime-local" value={newDueDate} onChange={e => setNewDueDate(e.target.value)} />
            </div>
            <div className="task-field">
              <label>Scheduled Reminder (UTC)</label>
              <input type="datetime-local" value={newScheduledFor} onChange={e => setNewScheduledFor(e.target.value)} />
            </div>
            <div className="task-field">
              <label>Verification Criteria</label>
              <input
                value={newVerification}
                onChange={e => setNewVerification(e.target.value)}
                placeholder="What must be verified before marking completed?"
              />
            </div>
            {tasks.length > 0 && (
              <div className="task-field full-span">
                <label>Depends On (Cycle-Checked Upstream Tasks)</label>
                <div className="dep-checkbox-list">
                  {tasks.slice(0, 12).map(t => {
                    const checked = newDeps.includes(t.id);
                    return (
                      <label key={t.id} className={`dep-chip ${checked ? "selected" : ""}`}>
                        <input
                          type="checkbox"
                          checked={checked}
                          onChange={() =>
                            setNewDeps(prev =>
                              checked ? prev.filter(id => id !== t.id) : [...prev, t.id]
                            )
                          }
                        />
                        <span>{t.title}</span>
                      </label>
                    );
                  })}
                </div>
              </div>
            )}
          </div>
          <div className="task-form-footer">
            <button type="button" className="secondary-button" onClick={() => setShowCreateTask(false)}>
              Cancel
            </button>
            <button type="submit" className="primary-button" style={{ marginTop: 0 }} disabled={creatingTask || !newTitle.trim()}>
              <Plus size={14} /> {creatingTask ? "Creating…" : "Create Task"}
            </button>
          </div>
        </form>
      )}

      {/* ==================== AI PLANNER VIEW ==================== */}
      {view === "planner" && (
        <div className="planner-grid">
          <form className="feature-panel planner-form-panel" onSubmit={handleGeneratePlan}>
            <div className="planner-mode-row">
              <h3>
                <Sparkles size={15} style={{ verticalAlign: "middle", marginRight: 6 }} />
                Goal-to-Workflow Decomposition
              </h3>
              <div className="planner-mode-toggle">
                <button
                  type="button"
                  className={plannerMode === "goal" ? "active" : ""}
                  onClick={() => setPlannerMode("goal")}
                >
                  Goal Plan
                </button>
                <button
                  type="button"
                  className={plannerMode === "research" ? "active" : ""}
                  onClick={() => setPlannerMode("research")}
                >
                  Research-to-Tasks
                </button>
              </div>
            </div>
            <p className="planner-sub">
              Generated plans are strictly validated (schema, cycle check, max 20 tasks) and saved as a <strong>Draft</strong> for your review — never auto-executed.
            </p>

            <div className="task-field">
              <label>{plannerMode === "research" ? "Research Objective / Topic *" : "What goal do you want to plan? *"}</label>
              <textarea
                value={plannerGoal}
                onChange={e => setPlannerGoal(e.target.value)}
                placeholder={
                  plannerMode === "research"
                    ? "e.g., Turn FastAPI security research findings into a hardened backend checklist"
                    : "e.g., Build and test an automated backup workflow for our SQLite workspace"
                }
                rows={3}
                required
              />
            </div>

            <div className="task-field" style={{ marginTop: 10 }}>
              <label>Bind to Project (Optional)</label>
              <select value={plannerProjectId} onChange={e => setPlannerProjectId(e.target.value)}>
                <option value="">No specific project</option>
                {projects.map(p => (
                  <option key={p.id} value={p.id}>
                    {p.title}
                  </option>
                ))}
              </select>
            </div>

            {plannerMode === "research" && (
              <>
                <div className="task-field" style={{ marginTop: 10 }}>
                  <label>Research Findings (One per line)</label>
                  <textarea
                    value={researchFindingsInput}
                    onChange={e => setResearchFindingsInput(e.target.value)}
                    placeholder="Enable SQLite WAL mode and foreign keys&#10;Enforce strict parameterized queries on all routes"
                    rows={3}
                  />
                </div>
                <div className="task-field" style={{ marginTop: 10 }}>
                  <label>Source Domains / Citations (One per line)</label>
                  <textarea
                    value={researchSourcesInput}
                    onChange={e => setResearchSourcesInput(e.target.value)}
                    placeholder="owasp.org&#10;docs.python.org"
                    rows={2}
                  />
                </div>
              </>
            )}

            <button
              type="submit"
              className="primary-button"
              disabled={plannerBusy || plannerGoal.trim().length < 3}
            >
              <Sparkles size={15} /> {plannerBusy ? "Generating & Validating Plan…" : "Generate Draft Plan (SSE)"}
            </button>

            {plannerState.phase !== "idle" && (
              <div className="planner-stream-status">
                <strong>Planner Stream Status:</strong> <span>{plannerState.phase}</span>
              </div>
            )}

            {/* Recent Plans History */}
            {plans.length > 0 && (
              <div className="recent-plans-box">
                <h4>Recent Task Plans</h4>
                <div className="recent-plans-list">
                  {plans.slice(0, 6).map(p => (
                    <button
                      key={p.id}
                      type="button"
                      className={`recent-plan-item ${draftPlan?.id === p.id ? "active" : ""}`}
                      onClick={() => {
                        setDraftPlan(p);
                        setRemovedDraftKeys([]);
                        setDraftEdits({});
                      }}
                    >
                      <div>
                        <strong>{p.goal}</strong>
                        <small>
                          {p.tasks.length} tasks · {p.phases.length} phases · {formatRelativeActivity(p.created_at)}
                        </small>
                      </div>
                      <span className={`task-status-badge status-${p.status}`}>{p.status}</span>
                    </button>
                  ))}
                </div>
              </div>
            )}
          </form>

          {/* Draft Plan Review & Approval Panel */}
          <div className="feature-panel planner-review-panel">
            {!draftPlan ? (
              <div className="task-empty-state">
                <Sparkles size={34} />
                <h3>Draft Plan Review</h3>
                <p>
                  Generate a plan on the left or select an existing draft to inspect its phases, dependencies, risks, required permissions, and verification criteria before approving.
                </p>
              </div>
            ) : (
              <div className="plan-review-content">
                <div className="plan-review-header">
                  <div>
                    <span className={`task-status-badge status-${draftPlan.status}`}>
                      {draftPlan.status.toUpperCase()} PLAN
                    </span>
                    <h3>{draftPlan.goal}</h3>
                    {draftPlan.expected_outcome && <p className="plan-outcome">{draftPlan.expected_outcome}</p>}
                  </div>
                </div>

                <div className="plan-meta-pills">
                  <span>Phases: {draftPlan.phases.join(" → ")}</span>
                  <span>Tasks: {draftPlan.tasks.length - removedDraftKeys.length} active</span>
                </div>

                {draftPlan.required_permissions.length > 0 && (
                  <div className="plan-warning-box">
                    <strong>
                      <ShieldAlert size={14} /> Required Human Approvals ({draftPlan.required_permissions.length})
                    </strong>
                    <ul>
                      {draftPlan.required_permissions.map((perm, i) => (
                        <li key={i}>{perm}</li>
                      ))}
                    </ul>
                  </div>
                )}

                {draftPlan.risks.length > 0 && (
                  <div className="plan-risks-box">
                    <strong>Identified Risks</strong>
                    <ul>
                      {draftPlan.risks.map((r, i) => (
                        <li key={i}>{r}</li>
                      ))}
                    </ul>
                  </div>
                )}

                <div className="plan-tasks-review-list">
                  {draftPlan.tasks.map(t => {
                    const isRemoved = removedDraftKeys.includes(t.key);
                    const edited = draftEdits[t.key] || {};
                    return (
                      <div key={t.key} className={`plan-draft-task ${isRemoved ? "removed" : ""}`}>
                        <div className="plan-draft-task-top">
                          <span className="draft-key">{t.key}</span>
                          <span className="draft-phase">{t.phase}</span>
                          {t.approval_required && (
                            <span className="risk-badge approval">
                              <Lock size={11} /> Approval Required
                            </span>
                          )}
                          {draftPlan.status === "draft" && (
                            <button
                              type="button"
                              className="secondary-button tiny-btn"
                              onClick={() =>
                                setRemovedDraftKeys(prev =>
                                  isRemoved ? prev.filter(k => k !== t.key) : [...prev, t.key]
                                )
                              }
                            >
                              {isRemoved ? "Restore" : "Remove"}
                            </button>
                          )}
                        </div>
                        {draftPlan.status === "draft" && !isRemoved ? (
                          <div className="draft-edit-row">
                            <input
                              value={edited.title ?? t.title}
                              onChange={e =>
                                setDraftEdits(prev => ({
                                  ...prev,
                                  [t.key]: { ...prev[t.key], title: e.target.value },
                                }))
                              }
                              aria-label={`Edit title for ${t.key}`}
                            />
                            <select
                              value={edited.priority ?? t.priority}
                              onChange={e =>
                                setDraftEdits(prev => ({
                                  ...prev,
                                  [t.key]: { ...prev[t.key], priority: e.target.value as TaskPriority },
                                }))
                              }
                              aria-label={`Edit priority for ${t.key}`}
                            >
                              <option value="low">low</option>
                              <option value="normal">normal</option>
                              <option value="high">high</option>
                              <option value="urgent">urgent</option>
                            </select>
                          </div>
                        ) : (
                          <strong>{t.title}</strong>
                        )}
                        <p>{t.description}</p>
                        <div className="draft-task-meta">
                          <span>Action: <code>{t.action_type}</code></span>
                          {t.depends_on.length > 0 && (
                            <span>
                              <GitBranch size={11} /> Depends on: {t.depends_on.join(", ")}
                            </span>
                          )}
                          <span>Verify: {t.verification_criteria}</span>
                        </div>
                      </div>
                    );
                  })}
                </div>

                {draftPlan.status === "draft" && (
                  <div className="plan-approval-actions">
                    <button
                      type="button"
                      className="primary-button"
                      style={{ marginTop: 0 }}
                      disabled={plannerBusy || draftPlan.tasks.length - removedDraftKeys.length < 1}
                      onClick={() => void handleApprovePlan(draftPlan.id)}
                    >
                      <Check size={15} /> Approve &amp; Create {draftPlan.tasks.length - removedDraftKeys.length} Tasks
                    </button>
                    <button
                      type="button"
                      className="danger-button"
                      disabled={plannerBusy}
                      onClick={() => void handleRejectPlan(draftPlan.id)}
                    >
                      <X size={15} /> Reject Plan
                    </button>
                  </div>
                )}
              </div>
            )}
          </div>
        </div>
      )}

      {/* ==================== PROJECT PLAN VIEW ==================== */}
      {view === "project" && (
        <div className="project-view-wrap">
          <div className="project-selector-bar">
            <select
              value={activeProjectId}
              onChange={e => setActiveProjectId(e.target.value)}
              aria-label="Select project"
            >
              <option value="">Select a project…</option>
              {projects.map(p => (
                <option key={p.id} value={p.id}>
                  {p.title}
                </option>
              ))}
            </select>
            <button
              type="button"
              className="secondary-button"
              onClick={() => setShowNewProject(prev => !prev)}
            >
              <Plus size={14} /> New Project
            </button>
          </div>

          {showNewProject && (
            <form className="task-create-panel" onSubmit={handleCreateProject}>
              <div className="task-panel-header">
                <strong>Create Workspace Project</strong>
                <button type="button" className="icon-button" onClick={() => setShowNewProject(false)}>
                  <X size={16} />
                </button>
              </div>
              <div className="task-form-grid">
                <div className="task-field">
                  <label>Project Title *</label>
                  <input
                    value={newProjTitle}
                    onChange={e => setNewProjTitle(e.target.value)}
                    placeholder="e.g., NEXORA Core Launch"
                    required
                  />
                </div>
                <div className="task-field">
                  <label>Description</label>
                  <input
                    value={newProjDesc}
                    onChange={e => setNewProjDesc(e.target.value)}
                    placeholder="Brief scope of this project"
                  />
                </div>
                <div className="task-field full-span">
                  <label>Project Goals (One per line — informs Priority Intelligence)</label>
                  <textarea
                    value={newProjGoals}
                    onChange={e => setNewProjGoals(e.target.value)}
                    placeholder="Ship verified task engine&#10;Zero security regressions"
                    rows={2}
                  />
                </div>
              </div>
              <div className="task-form-footer">
                <button type="submit" className="primary-button" style={{ marginTop: 0 }}>
                  Create Project
                </button>
              </div>
            </form>
          )}

          {!activeProjectId || !projectSummary ? (
            <div className="feature-panel task-empty-state">
              <FolderKanban size={34} />
              <h3>No Project Selected</h3>
              <p>Create a project above or assign tasks to a project to track milestones, phase progress, and next recommended actions.</p>
            </div>
          ) : (
            <div className="feature-panel project-summary-panel">
              <div className="project-summary-top">
                <div>
                  <h3>{projectSummary.project.title}</h3>
                  {projectSummary.project.description && <p>{projectSummary.project.description}</p>}
                </div>
                <div className="project-progress-box">
                  <span>Completion</span>
                  <strong>{projectSummary.progress_percent}%</strong>
                  <div className="progress-track">
                    <div className="progress-fill" style={{ width: `${projectSummary.progress_percent}%` }} />
                  </div>
                </div>
              </div>

              {projectSummary.next_recommended_action && (
                <div className="next-action-card">
                  <div>
                    <span className="eyebrow">NEXT RECOMMENDED ACTION</span>
                    <strong>{projectSummary.next_recommended_action.title}</strong>
                    <small>{projectSummary.next_recommended_action.reason}</small>
                  </div>
                  <button
                    type="button"
                    className="primary-button"
                    style={{ marginTop: 0 }}
                    onClick={() => {
                      setSelectedTaskId(projectSummary.next_recommended_action!.task_id);
                      setView("list");
                    }}
                  >
                    Inspect Task →
                  </button>
                </div>
              )}

              <div className="project-phases-grid">
                {Object.entries(projectSummary.phase_groups).map(([phaseName, phaseTasks]) => (
                  <div key={phaseName} className="phase-group-card">
                    <div className="phase-group-head">
                      <strong>{phaseName}</strong>
                      <span>{phaseTasks.length} task(s)</span>
                    </div>
                    <div className="phase-task-items">
                      {phaseTasks.map(t => (
                        <button
                          key={t.id}
                          type="button"
                          className="phase-task-btn"
                          onClick={() => {
                            setSelectedTaskId(t.id);
                            setView("list");
                          }}
                        >
                          <span>{t.title}</span>
                          <span className={`task-status-badge status-${t.status}`}>
                            {STATUS_LABELS[t.status] || t.status}
                          </span>
                        </button>
                      ))}
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      )}

      {/* ==================== BOARD VIEW ==================== */}
      {view === "board" && (
        <div className="task-board-grid">
          {boardColumns.map(col => {
            const colTasks = filteredTasks.filter(t => col.statuses.includes(t.status));
            return (
              <div key={col.key} className="task-board-col">
                <div className="board-col-head">
                  <strong>{col.title}</strong>
                  <span>{colTasks.length}</span>
                </div>
                <div className="board-col-list">
                  {colTasks.length === 0 ? (
                    <div className="board-empty">No tasks</div>
                  ) : (
                    colTasks.map(t => (
                      <button
                        key={t.id}
                        type="button"
                        className={`board-card ${selectedTaskId === t.id ? "selected" : ""}`}
                        onClick={() => {
                          setSelectedTaskId(t.id);
                          setView("list");
                        }}
                      >
                        <div className="board-card-top">
                          <span className={`priority-badge priority-${t.priority}`}>{t.priority}</span>
                          {t.approval_required && (
                            <span className={`risk-badge ${t.approved_for_execution ? "approved" : "approval"}`}>
                              {t.approved_for_execution ? "Approved" : "Approval Req"}
                            </span>
                          )}
                        </div>
                        <strong>{t.title}</strong>
                        <small>
                          {t.phase_name}
                          {t.dependency_ids.length > 0 ? ` · ${t.dependency_ids.length} dep(s)` : ""}
                        </small>
                      </button>
                    ))
                  )}
                </div>
              </div>
            );
          })}
        </div>
      )}

      {/* ==================== LIST + DETAIL INSPECTOR VIEW ==================== */}
      {view === "list" && (
        <div className="task-split-layout">
          <div className="task-list-panel">
            {filteredTasks.length === 0 ? (
              <div className="task-empty-state">
                <ListTodo size={34} />
                <h3>No Tasks Found</h3>
                <p>Create a manual task or use "Plan with AI" to decompose a goal into a validated dependency workflow.</p>
              </div>
            ) : (
              filteredTasks.map(t => (
                <div
                  key={t.id}
                  className={`task-row-card ${selectedTaskId === t.id ? "selected" : ""}`}
                  onClick={() => setSelectedTaskId(t.id)}
                  role="button"
                  tabIndex={0}
                  onKeyDown={e => {
                    if (e.key === "Enter" || e.key === " ") setSelectedTaskId(t.id);
                  }}
                >
                  <div className="task-row-top">
                    <span className={`task-status-badge status-${t.status}`}>
                      {STATUS_LABELS[t.status] || t.status}
                    </span>
                    <span className={`priority-badge priority-${t.priority}`}>{t.priority}</span>
                    {t.approval_required && (
                      <span className={`risk-badge ${t.approved_for_execution ? "approved" : "approval"}`}>
                        <Lock size={10} /> {t.approved_for_execution ? "Approved" : "Needs Approval"}
                      </span>
                    )}
                    {t.project_id && projectNameById[t.project_id] && (
                      <span className="project-tag">{projectNameById[t.project_id]}</span>
                    )}
                  </div>
                  <div className="task-row-title">{t.title}</div>
                  <div className="task-row-meta">
                    <span>Phase: {t.phase_name || "General"}</span>
                    <span>Action: <code>{t.action_type}</code></span>
                    {t.dependency_ids.length > 0 && (
                      <span>
                        <GitBranch size={11} /> {t.dependency_ids.length} dep(s)
                      </span>
                    )}
                    {t.due_date && (
                      <span>
                        <Calendar size={11} /> Due {new Date(t.due_date).toLocaleDateString()}
                      </span>
                    )}
                  </div>
                </div>
              ))
            )}
          </div>

          {/* Right Task Detail & Execution Inspector */}
          <aside className="task-detail-panel">
            {!selectedTask ? (
              <div className="task-empty-state">
                <ShieldCheck size={32} />
                <h3>Task Inspector</h3>
                <p>Select any task to inspect dependencies, priority reasoning, approval gates, bounded execution steps, and verification history.</p>
              </div>
            ) : (
              <div className="task-detail-body">
                <div className="detail-top-badges">
                  <span className={`task-status-badge status-${selectedTask.status}`}>
                    {STATUS_LABELS[selectedTask.status] || selectedTask.status}
                  </span>
                  <span className={`priority-badge priority-${selectedTask.priority}`}>
                    Priority: {selectedTask.priority}
                    {selectedTask.user_priority_override ? " (Override)" : " (AI)"}
                  </span>
                  <span className={`risk-badge ${selectedTask.approval_required ? "approval" : "low"}`}>
                    {selectedTask.risk_level}
                  </span>
                </div>

                {editingTaskId === selectedTask.id ? (
                  <div className="detail-edit-form">
                    <input
                      value={editTitle}
                      onChange={e => setEditTitle(e.target.value)}
                      aria-label="Edit task title"
                    />
                    <select
                      value={editPriority}
                      onChange={e => setEditPriority(e.target.value as TaskPriority)}
                      aria-label="Edit task priority"
                    >
                      <option value="low">low</option>
                      <option value="normal">normal</option>
                      <option value="high">high</option>
                      <option value="urgent">urgent</option>
                    </select>
                    <div className="detail-edit-actions">
                      <button type="button" className="primary-button tiny-btn" style={{ marginTop: 0 }} onClick={() => void handleSaveTaskEdit(selectedTask.id)}>
                        Save
                      </button>
                      <button type="button" className="secondary-button tiny-btn" onClick={() => setEditingTaskId(null)}>
                        Cancel
                      </button>
                    </div>
                  </div>
                ) : (
                  <div className="detail-title-row">
                    <h3>{selectedTask.title}</h3>
                    <button
                      type="button"
                      className="secondary-button tiny-btn"
                      onClick={() => {
                        setEditingTaskId(selectedTask.id);
                        setEditTitle(selectedTask.title);
                        setEditPriority(selectedTask.priority);
                      }}
                    >
                      Edit
                    </button>
                  </div>
                )}

                {selectedTask.description && <p className="detail-desc">{selectedTask.description}</p>}

                {/* Priority Intelligence Card */}
                {selectedTask.priority_reason && (
                  <div className="detail-info-box">
                    <strong>Priority Intelligence</strong>
                    <small>{selectedTask.priority_reason}</small>
                  </div>
                )}

                {/* Dependencies & Blocking */}
                <div className="detail-info-box">
                  <strong>
                    <GitBranch size={13} /> Dependencies ({selectedTask.dependency_ids.length})
                  </strong>
                  {selectedTask.blocking_dependencies && selectedTask.blocking_dependencies.length > 0 ? (
                    <ul className="blocking-list">
                      {selectedTask.blocking_dependencies.map(b => (
                        <li key={b.id}>
                          Blocked by <strong>{b.title}</strong> ({b.status})
                        </li>
                      ))}
                    </ul>
                  ) : (
                    <small>All upstream dependencies satisfied.</small>
                  )}
                </div>

                {/* Approval Gate Controls */}
                {selectedTask.approval_required && (
                  <div className="detail-approval-box">
                    <div>
                      <strong>
                        <ShieldAlert size={14} /> Human Approval Gate ({selectedTask.action_type})
                      </strong>
                      <small>
                        {selectedTask.approved_for_execution
                          ? `Approved ${selectedTask.approved_at ? formatRelativeActivity(selectedTask.approved_at) : ""}.`
                          : "Execution is strictly paused until you grant explicit per-task approval."}
                      </small>
                    </div>
                    <button
                      type="button"
                      className={selectedTask.approved_for_execution ? "danger-button" : "primary-button"}
                      style={{ marginTop: 0 }}
                      onClick={() => void handleApproveTask(selectedTask.id, !selectedTask.approved_for_execution)}
                    >
                      {selectedTask.approved_for_execution ? "Revoke Approval" : "Approve Execution"}
                    </button>
                  </div>
                )}

                {/* Execution & Lifecycle Actions */}
                <div className="detail-action-bar">
                  {execState.active && execState.taskId === selectedTask.id ? (
                    <button
                      type="button"
                      className="danger-button"
                      onClick={() => void handleStopExecution(selectedTask.id)}
                    >
                      <Square size={13} /> Stop Execution
                    </button>
                  ) : (
                    <button
                      type="button"
                      className="primary-button"
                      style={{ marginTop: 0 }}
                      disabled={
                        selectedTask.status === "completed" ||
                        selectedTask.status === "cancelled" ||
                        selectedTask.status === "blocked"
                      }
                      onClick={() => void handleExecuteTask(selectedTask.id)}
                    >
                      <Play size={13} /> Run Task (Bounded SSE)
                    </button>
                  )}

                  {selectedTask.status === "failed" && (
                    <button
                      type="button"
                      className="secondary-button"
                      onClick={() => void handleRetryTask(selectedTask.id)}
                    >
                      <RotateCcw size={13} /> Retry ({selectedTask.retry_count || 0}/{selectedTask.max_retries || 3})
                    </button>
                  )}

                  {selectedTask.status !== "completed" && selectedTask.status !== "cancelled" && (
                    <button
                      type="button"
                      className="secondary-button"
                      disabled={selectedTask.status === "blocked"}
                      onClick={() => void handleCompleteTask(selectedTask.id)}
                    >
                      <Check size={13} /> Mark Complete
                    </button>
                  )}

                  {selectedTask.status !== "cancelled" && selectedTask.status !== "completed" && (
                    <button
                      type="button"
                      className="secondary-button"
                      onClick={() => void handleCancelTask(selectedTask.id)}
                    >
                      Cancel
                    </button>
                  )}

                  {confirmDeleteTaskId === selectedTask.id ? (
                    <div className="inline-confirm">
                      <button
                        type="button"
                        className="danger-button"
                        onClick={() => void handleDeleteTask(selectedTask.id)}
                      >
                        Confirm Delete
                      </button>
                      <button
                        type="button"
                        className="secondary-button"
                        onClick={() => setConfirmDeleteTaskId(null)}
                      >
                        Keep
                      </button>
                    </div>
                  ) : (
                    <button
                      type="button"
                      className="danger-button"
                      onClick={() => setConfirmDeleteTaskId(selectedTask.id)}
                    >
                      <Trash2 size={13} /> Delete
                    </button>
                  )}
                </div>

                {/* Live SSE Execution & Verification Stage Tracker */}
                {execState.taskId === selectedTask.id && execState.phase !== "idle" && (
                  <div className="live-exec-box">
                    <div className="live-exec-head">
                      <strong>Live Execution Lifecycle</strong>
                      <span className="lifecycle-stage-pill">{execState.lifecycleStage || execState.phase}</span>
                    </div>
                    <div className="lifecycle-stepper">
                      {["attempted", "executed", "verified", "completed"].map(stage => {
                        const order = ["attempted", "executed", "verified", "completed"];
                        const curIdx = order.indexOf(execState.lifecycleStage || "");
                        const sIdx = order.indexOf(stage);
                        const reached = curIdx >= sIdx && curIdx !== -1;
                        return (
                          <span key={stage} className={`step-node ${reached ? "reached" : ""}`}>
                            {stage}
                          </span>
                        );
                      })}
                    </div>

                    {execState.steps.map(st => (
                      <div key={st.step_index} className="exec-step-row">
                        <div>
                          <strong>
                            Step {st.step_index}: <code>{st.tool_name || st.action_type || "action"}</code>
                          </strong>
                          {st.output_summary && <small>{st.output_summary}</small>}
                          {st.error_message && <small className="tool-call-error">{st.error_message}</small>}
                        </div>
                        <span className={`task-status-badge status-${st.status}`}>{st.status}</span>
                      </div>
                    ))}

                    {execState.approvalRequired && (
                      <div className="plan-warning-box">
                        <strong>Approval Required:</strong> {execState.approvalRequired.message}
                      </div>
                    )}

                    {execState.verification && (
                      <div className={`verif-box verif-${execState.verification.status}`}>
                        <strong>Verification ({execState.verification.status}):</strong>{" "}
                        {execState.verification.details || "Checking execution output against criteria…"}
                      </div>
                    )}

                    {execState.error && <div className="chat-error">{execState.error}</div>}
                  </div>
                )}

                {/* Verification Status */}
                <div className="detail-info-box">
                  <strong>Verification Criteria &amp; Status</strong>
                  <small>
                    Criteria: {selectedTask.verification_criteria || "Output validated against action result."}
                  </small>
                  <small>
                    Status: <strong>{selectedTask.verification_status || "not_started"}</strong>
                    {selectedTask.verification_details ? ` — ${selectedTask.verification_details}` : ""}
                  </small>
                </div>

                {/* Execution History */}
                <div className="detail-history-box">
                  <div className="detail-history-head">
                    <strong>
                      <History size={13} /> Execution History ({taskHistory.length})
                    </strong>
                    <button
                      type="button"
                      className="icon-button"
                      onClick={() => void loadTaskHistory(selectedTask.id)}
                      aria-label="Refresh history"
                    >
                      <RefreshCw size={12} className={historyLoading ? "spin-icon" : ""} />
                    </button>
                  </div>
                  {taskHistory.length === 0 ? (
                    <small className="muted-note">No execution runs recorded yet.</small>
                  ) : (
                    <div className="history-runs-list">
                      {taskHistory.map(run => (
                        <div key={run.id} className="history-run-item">
                          <div className="history-run-top">
                            <span className={`task-status-badge status-${run.status}`}>{run.status}</span>
                            <small>
                              Tools: {run.tool_calls_used} · Verified: {run.verification_passed ? "Yes" : "No"}
                              {run.duration_ms != null ? ` · ${run.duration_ms}ms` : ""}
                            </small>
                          </div>
                          {run.summary && <small>{run.summary}</small>}
                          {run.error_message && <small className="tool-call-error">{run.error_message}</small>}
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              </div>
            )}
          </aside>
        </div>
      )}
    </section>
  );
}
