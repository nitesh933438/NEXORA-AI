import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { FormEvent } from "react";
import {
  AlertCircle,
  AlertTriangle,
  Bell,
  BookOpen,
  Calendar,
  Check,
  CheckCircle2,
  Clock,
  Compass,
  FolderKanban,
  Lightbulb,
  Pause,
  Play,
  Plus,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  Square,
  Target,
  X,
} from "lucide-react";
import {
  applyProactiveSSEEvent,
  createInitialProactiveStreamState,
  formatNotificationDeliveryStatus,
  formatRelativeActivity,
  formatReminderRecurrenceLabel,
  formatWorkflowTriggerLabel,
  isReminderOverdue,
  parseSSEBuffer,
  type ContextualWorkflowDraftPreview,
  type ContextualWorkflowItem,
  type DailyBriefingPayload,
  type DailyPriorityItem,
  type DailyReviewPayload,
  type FocusSessionItem,
  type IntelligencePreferences,
  type ProactiveNotificationItem,
  type ProactivePrivacyInfo,
  type ProactiveSuggestionItem,
  type ProjectHealthItem,
  type ReminderDraftPreview,
  type ReminderHistoryItem,
  type ReminderPriority,
  type ReminderRecurrenceType,
  type SchedulerStatusPayload,
  type SmartReminderItem,
  type TaskItem,
} from "../utils/chatStream";
import { apiFetch } from "../utils/apiClient";

interface ProactiveDashboardProps {
  baseApi: string;
  onOpenTasks?: () => void;
}

type AssistantTab = "briefing" | "reminders" | "focus" | "review" | "preferences";

const COMMON_TIMEZONES = [
  "UTC",
  "Asia/Kolkata",
  "America/New_York",
  "America/Los_Angeles",
  "Europe/London",
  "Europe/Berlin",
  "Asia/Tokyo",
  "Australia/Sydney",
];

function formatDurationClock(totalSeconds: number): string {
  const sec = Math.max(0, Math.floor(totalSeconds));
  const hrs = Math.floor(sec / 3600);
  const mins = Math.floor((sec % 3600) / 60);
  const rem = sec % 60;
  const mm = String(mins).padStart(2, "0");
  const ss = String(rem).padStart(2, "0");
  return hrs > 0 ? `${hrs}:${mm}:${ss}` : `${mm}:${ss}`;
}

export function ProactiveDashboard({ baseApi, onOpenTasks }: ProactiveDashboardProps) {
  const [tab, setTab] = useState<AssistantTab>("briefing");
  const [loading, setLoading] = useState(false);
  const [streaming, setStreaming] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const [briefing, setBriefing] = useState<DailyBriefingPayload | null>(null);
  const [suggestions, setSuggestions] = useState<ProactiveSuggestionItem[]>([]);
  const [expandedSugId, setExpandedSugId] = useState<string | null>(null);
  const [tasks, setTasks] = useState<TaskItem[]>([]);

  // Focus Mode state
  const [activeFocus, setActiveFocus] = useState<FocusSessionItem | null>(null);
  const [focusHistory, setFocusHistory] = useState<FocusSessionItem[]>([]);
  const [focusTaskId, setFocusTaskId] = useState("");
  const [focusPlannedMins, setFocusPlannedMins] = useState(25);
  const [focusTickSeconds, setFocusTickSeconds] = useState(0);
  const [focusReflection, setFocusReflection] = useState("");
  const [focusFollowUpTitle, setFocusFollowUpTitle] = useState("");
  const [focusBusy, setFocusBusy] = useState(false);

  // Daily Review state
  const [dailyReview, setDailyReview] = useState<DailyReviewPayload | null>(null);
  const [reviewNotes, setReviewNotes] = useState("");
  const [confirmedAccs, setConfirmedAccs] = useState<string[]>([]);
  const [carryForwardIds, setCarryForwardIds] = useState<string[]>([]);
  const [tomorrowTaskTitle, setTomorrowTaskTitle] = useState("");
  const [reviewBusy, setReviewBusy] = useState(false);

  // Preferences, Scheduler, Notifications & Privacy Info
  const [prefs, setPrefs] = useState<IntelligencePreferences | null>(null);
  const [schedulerStatus, setSchedulerStatus] = useState<SchedulerStatusPayload | null>(null);
  const [notifications, setNotifications] = useState<ProactiveNotificationItem[]>([]);
  const [privacyInfo, setPrivacyInfo] = useState<ProactivePrivacyInfo | null>(null);
  const [prefsBusy, setPrefsBusy] = useState(false);

  // Phase 29: Smart Reminders & Contextual Workflows state
  const [reminders, setReminders] = useState<SmartReminderItem[]>([]);
  const [reminderHistory, setReminderHistory] = useState<ReminderHistoryItem[]>([]);
  const [reminderFilter, setReminderFilter] = useState<"active" | "all" | "completed">("active");
  const [nlReminderPrompt, setNlReminderPrompt] = useState("");
  const [reminderDraft, setReminderDraft] = useState<ReminderDraftPreview | null>(null);
  const [editingReminderId, setEditingReminderId] = useState<string | null>(null);
  const [editReminderTitle, setEditReminderTitle] = useState("");
  const [editReminderPriority, setEditReminderPriority] = useState<ReminderPriority>("normal");
  const [editReminderRecurrence, setEditReminderRecurrence] = useState<ReminderRecurrenceType>("once");
  const [reminderBusy, setReminderBusy] = useState(false);

  const [workflows, setWorkflows] = useState<ContextualWorkflowItem[]>([]);
  const [nlWorkflowPrompt, setNlWorkflowPrompt] = useState("");
  const [workflowDraft, setWorkflowDraft] = useState<ContextualWorkflowDraftPreview | null>(null);
  const [workflowBusy, setWorkflowBusy] = useState(false);

  const streamAbortRef = useRef<AbortController | null>(null);

  const loadAllProactiveData = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const [
        briefRes,
        sugRes,
        tasksRes,
        focusActRes,
        focusHistRes,
        reviewRes,
        prefsRes,
        schedRes,
        notifRes,
        remRes,
        remHistRes,
        wfRes,
        privRes,
      ] = await Promise.all([
        apiFetch(baseApi, "/daily-briefing"),
        apiFetch(baseApi, "/proactive-suggestions"),
        apiFetch(baseApi, "/tasks"),
        apiFetch(baseApi, "/focus-sessions/active"),
        apiFetch(baseApi, "/focus-sessions"),
        apiFetch(baseApi, "/daily-review"),
        apiFetch(baseApi, "/notifications/preferences"),
        apiFetch(baseApi, "/scheduler/status"),
        apiFetch(baseApi, "/notifications"),
        apiFetch(baseApi, "/reminders"),
        apiFetch(baseApi, "/reminders/history?limit=25"),
        apiFetch(baseApi, "/contextual-workflows"),
        apiFetch(baseApi, "/proactive/privacy-info"),
      ]);

      if (!briefRes.ok) throw new Error("Failed to load Smart Daily Briefing.");
      const [
        briefData,
        sugData,
        tasksData,
        focusActData,
        focusHistData,
        reviewData,
        prefsData,
        schedData,
        notifData,
        remData,
        remHistData,
        wfData,
        privData,
      ] = await Promise.all([
        briefRes.json(),
        sugRes.ok ? sugRes.json() : [],
        tasksRes.ok ? tasksRes.json() : [],
        focusActRes.ok ? focusActRes.json() : { active_session: null },
        focusHistRes.ok ? focusHistRes.json() : [],
        reviewRes.ok ? reviewRes.json() : null,
        prefsRes.ok ? prefsRes.json() : null,
        schedRes.ok ? schedRes.json() : null,
        notifRes.ok ? notifRes.json() : [],
        remRes.ok ? remRes.json() : [],
        remHistRes.ok ? remHistRes.json() : [],
        wfRes.ok ? wfRes.json() : [],
        privRes.ok ? privRes.json() : null,
      ]);

      setBriefing(briefData);
      setSuggestions(Array.isArray(sugData) ? sugData : []);
      const loadedTasks: TaskItem[] = Array.isArray(tasksData) ? tasksData : [];
      setTasks(loadedTasks);
      const actSession: FocusSessionItem | null = focusActData?.active_session || null;
      setActiveFocus(actSession);
      setFocusTickSeconds(actSession?.elapsed_seconds_live || 0);
      setFocusHistory(Array.isArray(focusHistData) ? focusHistData : []);

      if (reviewData) {
        setDailyReview(reviewData);
        setReviewNotes(reviewData.saved_review?.reflection_notes || "");
        setConfirmedAccs(
          reviewData.saved_review?.confirmed_accomplishments?.length
            ? reviewData.saved_review.confirmed_accomplishments
            : reviewData.significant_accomplishments || []
        );
        setCarryForwardIds(
          reviewData.saved_review?.carry_forward_task_ids?.length
            ? reviewData.saved_review.carry_forward_task_ids
            : []
        );
      }

      if (prefsData) setPrefs(prefsData);
      if (schedData) setSchedulerStatus(schedData);
      setNotifications(Array.isArray(notifData) ? notifData : []);
      setReminders(Array.isArray(remData) ? remData : []);
      setReminderHistory(Array.isArray(remHistData) ? remHistData : []);
      setWorkflows(Array.isArray(wfData) ? wfData : []);
      if (privData) setPrivacyInfo(privData);

      setFocusTaskId(prev => {
        if (prev && loadedTasks.some(t => t.id === prev && !["completed", "cancelled"].includes(t.status))) {
          return prev;
        }
        const firstReady =
          briefData?.top_priorities?.[0]?.task_id ||
          loadedTasks.find(t => !["completed", "cancelled"].includes(t.status))?.id ||
          "";
        return firstReady;
      });
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not load Daily Assistant workspace.");
    } finally {
      setLoading(false);
    }
  }, [baseApi]);

  useEffect(() => {
    void loadAllProactiveData();
    return () => {
      streamAbortRef.current?.abort();
    };
  }, [loadAllProactiveData]);

  // Live non-blocking Focus timer ticker
  useEffect(() => {
    if (!activeFocus) {
      setFocusTickSeconds(0);
      return;
    }
    setFocusTickSeconds(activeFocus.elapsed_seconds_live || 0);
    if (activeFocus.status !== "active") return;
    const id = setInterval(() => {
      setFocusTickSeconds(prev => prev + 1);
    }, 1000);
    return () => clearInterval(id);
  }, [activeFocus]);

  const handleStreamRefresh = async () => {
    streamAbortRef.current?.abort();
    const ctrl = new AbortController();
    streamAbortRef.current = ctrl;
    setStreaming(true);
    setError("");
    setNotice("");
    let state = createInitialProactiveStreamState();
    try {
      const resp = await apiFetch(baseApi, "/daily-briefing/stream", {
        method: "POST",
        signal: ctrl.signal,
      });
      if (!resp.ok || !resp.body) throw new Error("Could not stream briefing refresh.");
      const reader = resp.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const parsed = parseSSEBuffer(buffer);
        buffer = parsed.remainder;
        for (const frame of parsed.events) {
          state = applyProactiveSSEEvent(state, frame);
          if (state.briefing) setBriefing(state.briefing);
          if (state.suggestions.length > 0) setSuggestions(state.suggestions);
          if (state.schedulerStatus) setSchedulerStatus(state.schedulerStatus);
          if (state.error) setError(state.error);
        }
      }
      setNotice("Briefing, priorities, project health, and suggestions refreshed.");
      await loadAllProactiveData();
    } catch (e: any) {
      if (e?.name !== "AbortError") {
        setError(e?.message || "Failed to refresh briefing.");
      }
    } finally {
      setStreaming(false);
    }
  };

  const handleAcceptSuggestion = async (sug: ProactiveSuggestionItem, createTaskFlag: boolean) => {
    setError("");
    try {
      const r = await apiFetch(baseApi, `/proactive-suggestions/${sug.id}/accept`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ create_follow_up_task: createTaskFlag }),
      });
      const d = await r.json();
      if (!r.ok) throw new Error(d.detail || "Could not accept suggestion.");
      setNotice(
        d.created_task
          ? `Accepted suggestion and created task '${d.created_task.title}'.`
          : `Accepted suggestion '${sug.title}'.`
      );
      await loadAllProactiveData();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not accept suggestion.");
    }
  };

  const handleDismissSuggestion = async (sugId: string) => {
    setError("");
    try {
      const r = await apiFetch(baseApi, `/proactive-suggestions/${sugId}/dismiss`, { method: "POST" });
      if (!r.ok) {
        const d = await r.json().catch(() => ({}));
        throw new Error(d.detail || "Could not dismiss suggestion.");
      }
      setSuggestions(prev => prev.filter(s => s.id !== sugId));
      setNotice("Suggestion dismissed and suppressed from future repeats.");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not dismiss suggestion.");
    }
  };

  const handleStartFocus = async (targetTaskId?: string) => {
    const tid = targetTaskId || focusTaskId;
    if (!tid) {
      setError("Select an open task before starting Focus Mode.");
      return;
    }
    setFocusBusy(true);
    setError("");
    setNotice("");
    try {
      const r = await apiFetch(baseApi, "/focus-sessions/start", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ task_id: tid, planned_minutes: focusPlannedMins }),
      });
      const d = await r.json();
      if (!r.ok) throw new Error(d.detail || "Could not start Focus Mode.");
      setActiveFocus(d);
      setFocusTickSeconds(d.elapsed_seconds_live || 0);
      setTab("focus");
      setNotice(`Focus Mode started for '${d.task_title_snapshot}'.`);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not start Focus Mode.");
    } finally {
      setFocusBusy(false);
    }
  };

  const handlePauseFocus = async () => {
    if (!activeFocus) return;
    setFocusBusy(true);
    try {
      const r = await apiFetch(baseApi, `/focus-sessions/${activeFocus.id}/pause`, { method: "POST" });
      const d = await r.json();
      if (!r.ok) throw new Error(d.detail || "Could not pause focus session.");
      setActiveFocus(d);
      setFocusTickSeconds(d.elapsed_seconds_live || 0);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Pause failed.");
    } finally {
      setFocusBusy(false);
    }
  };

  const handleResumeFocus = async () => {
    if (!activeFocus) return;
    setFocusBusy(true);
    try {
      const r = await apiFetch(baseApi, `/focus-sessions/${activeFocus.id}/resume`, { method: "POST" });
      const d = await r.json();
      if (!r.ok) throw new Error(d.detail || "Could not resume focus session.");
      setActiveFocus(d);
      setFocusTickSeconds(d.elapsed_seconds_live || 0);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Resume failed.");
    } finally {
      setFocusBusy(false);
    }
  };

  const handleEndFocus = async (outcome: "completed" | "stopped") => {
    if (!activeFocus) return;
    setFocusBusy(true);
    setError("");
    try {
      const r = await apiFetch(baseApi, `/focus-sessions/${activeFocus.id}/end`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          outcome,
          reflection_note: focusReflection,
          follow_up_task_title: focusFollowUpTitle.trim() || null,
        }),
      });
      const d = await r.json();
      if (!r.ok) throw new Error(d.detail || "Could not end focus session.");
      setActiveFocus(null);
      setFocusReflection("");
      setFocusFollowUpTitle("");
      setNotice(
        `Focus session saved (${Math.round((d.elapsed_seconds_live || 0) / 60)}m). Target task remains open until you explicitly mark it complete.`
      );
      await loadAllProactiveData();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not end focus session.");
    } finally {
      setFocusBusy(false);
    }
  };

  const handleSaveDailyReview = async (e: FormEvent) => {
    e.preventDefault();
    if (!dailyReview) return;
    setReviewBusy(true);
    setError("");
    setNotice("");
    try {
      const payload = {
        review_date: dailyReview.review_date,
        reflection_notes: reviewNotes,
        confirmed_accomplishments: confirmedAccs,
        move_task_ids_to_tomorrow: carryForwardIds,
        new_tasks: tomorrowTaskTitle.trim() ? [{ title: tomorrowTaskTitle.trim(), priority: "normal", for_tomorrow: true }] : [],
      };
      const r = await apiFetch(baseApi, "/daily-review", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const d = await r.json();
      if (!r.ok) throw new Error(d.detail || "Could not save daily review.");
      setTomorrowTaskTitle("");
      setNotice("Daily review saved and selected tomorrow updates applied.");
      await loadAllProactiveData();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to save daily review.");
    } finally {
      setReviewBusy(false);
    }
  };

  const handleUpdatePreferences = async (patch: Partial<IntelligencePreferences>) => {
    setPrefsBusy(true);
    setError("");
    try {
      const r = await apiFetch(baseApi, "/notifications/preferences", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(patch),
      });
      const d = await r.json();
      if (!r.ok) throw new Error(d.detail || "Could not update preferences.");
      if (d.preferences) setPrefs(d.preferences);
      if (d.scheduler_status) setSchedulerStatus(d.scheduler_status);
      setNotice("Proactive preferences & scheduler configuration updated.");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Preferences update failed.");
    } finally {
      setPrefsBusy(false);
    }
  };

  const handleRequestBrowserPermission = async () => {
    if (typeof window === "undefined" || !("Notification" in window)) {
      await handleUpdatePreferences({ browser_permission_state: "unsupported", browser_notifications_enabled: false });
      return;
    }
    try {
      const res = await window.Notification.requestPermission();
      const mapped = res === "granted" || res === "denied" ? res : "default";
      await handleUpdatePreferences({
        browser_permission_state: mapped,
        browser_notifications_enabled: mapped === "granted",
      });
    } catch {
      setError("Browser notification permission prompt could not complete.");
    }
  };

  const handleMarkNotificationRead = async (nid: string) => {
    try {
      await apiFetch(baseApi, `/notifications/${nid}/read`, { method: "POST" });
      await loadAllProactiveData();
    } catch {
      // non-fatal
    }
  };

  const handleMarkAllRead = async () => {
    try {
      await apiFetch(baseApi, "/notifications/read-all", { method: "POST" });
      await loadAllProactiveData();
    } catch {
      // non-fatal
    }
  };

  const handleNotificationAction = async (
    notificationId: string,
    action: string,
    params?: Record<string, any>
  ) => {
    setError("");
    try {
      const r = await apiFetch(baseApi, `/notifications/${notificationId}/action`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action, params: params || {} }),
      });
      const d = await r.json();
      if (!r.ok) throw new Error(d.detail || "Notification action failed.");
      setNotice(`Notification action '${action}' executed.`);
      await loadAllProactiveData();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not execute notification action.");
    }
  };

  const handleParseReminderDraft = async (e?: FormEvent) => {
    if (e) e.preventDefault();
    if (!nlReminderPrompt.trim()) return;
    setReminderBusy(true);
    setError("");
    try {
      const r = await apiFetch(baseApi, "/reminders/parse", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          text: nlReminderPrompt.trim(),
          timezone: prefs?.timezone || "UTC",
        }),
      });
      const d = await r.json();
      if (!r.ok) throw new Error(d.detail || "Could not parse reminder request.");
      setReminderDraft(d);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not parse reminder.");
    } finally {
      setReminderBusy(false);
    }
  };

  const handleConfirmReminderDraft = async () => {
    if (!reminderDraft) return;
    setReminderBusy(true);
    setError("");
    try {
      const r = await apiFetch(baseApi, "/reminders", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          title: reminderDraft.title,
          due_at_utc: reminderDraft.due_at_utc,
          local_time_spec: reminderDraft.local_time_spec,
          timezone: reminderDraft.timezone,
          recurrence_type: reminderDraft.recurrence_type,
          recurrence_config: reminderDraft.recurrence_config,
          priority: reminderDraft.priority,
          notes: `Created from prompt: ${reminderDraft.original_text}`,
          source_channel: "web",
          confirmed: true,
        }),
      });
      const d = await r.json();
      if (!r.ok) throw new Error(d.detail || "Could not schedule reminder.");
      setReminderDraft(null);
      setNlReminderPrompt("");
      setNotice(`Confirmed & scheduled reminder '${d.title}'.`);
      await loadAllProactiveData();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not schedule reminder.");
    } finally {
      setReminderBusy(false);
    }
  };

  const handleSnoozeReminder = async (reminderId: string, minutes: number) => {
    setReminderBusy(true);
    setError("");
    try {
      const r = await apiFetch(baseApi, `/reminders/${reminderId}/snooze`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ snooze_minutes: minutes }),
      });
      const d = await r.json();
      if (!r.ok) throw new Error(d.detail || "Could not snooze reminder.");
      setNotice(`Snoozed '${d.title}' for ${minutes} minutes.`);
      await loadAllProactiveData();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not snooze reminder.");
    } finally {
      setReminderBusy(false);
    }
  };

  const handleCompleteReminder = async (reminderId: string) => {
    setReminderBusy(true);
    setError("");
    try {
      const r = await apiFetch(baseApi, `/reminders/${reminderId}/complete`, { method: "POST" });
      const d = await r.json();
      if (!r.ok) throw new Error(d.detail || "Could not complete reminder.");
      setNotice(
        d.recurrence_type !== "once"
          ? `Completed occurrence for '${d.title}'; advanced to next scheduled time.`
          : `Completed reminder '${d.title}'.`
      );
      await loadAllProactiveData();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not complete reminder.");
    } finally {
      setReminderBusy(false);
    }
  };

  const handleSaveReminderEdit = async (reminderId: string) => {
    if (!editReminderTitle.trim()) return;
    setReminderBusy(true);
    setError("");
    try {
      const r = await apiFetch(baseApi, `/reminders/${reminderId}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          title: editReminderTitle.trim(),
          priority: editReminderPriority,
          recurrence_type: editReminderRecurrence,
        }),
      });
      const d = await r.json();
      if (!r.ok) throw new Error(d.detail || "Could not update reminder.");
      setEditingReminderId(null);
      setNotice(`Updated reminder '${d.title}'.`);
      await loadAllProactiveData();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not update reminder.");
    } finally {
      setReminderBusy(false);
    }
  };

  const handleDeleteReminder = async (reminderId: string) => {
    setReminderBusy(true);
    setError("");
    try {
      const r = await apiFetch(baseApi, `/reminders/${reminderId}`, { method: "DELETE" });
      if (!r.ok) {
        const d = await r.json().catch(() => ({}));
        throw new Error(d.detail || "Could not delete reminder.");
      }
      setNotice("Reminder deleted and pending notifications cancelled.");
      await loadAllProactiveData();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not delete reminder.");
    } finally {
      setReminderBusy(false);
    }
  };

  const handleRecoverMissedReminders = async () => {
    setReminderBusy(true);
    setError("");
    try {
      const r = await apiFetch(baseApi, "/reminders/recover", { method: "POST" });
      const d = await r.json();
      if (!r.ok) throw new Error(d.detail || "Recovery check failed.");
      const count = (d.recovered?.length || 0) + (d.fired?.length || 0);
      setNotice(
        count > 0
          ? `Recovered ${count} overdue/missed reminder(s).`
          : "All due reminders are up to date — no missed reminders found."
      );
      await loadAllProactiveData();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not run missed-reminder recovery.");
    } finally {
      setReminderBusy(false);
    }
  };

  const handleParseWorkflowDraft = async (promptOverride?: string) => {
    const promptText = (promptOverride ?? nlWorkflowPrompt).trim();
    if (!promptText) return;
    if (promptOverride) setNlWorkflowPrompt(promptOverride);
    setWorkflowBusy(true);
    setError("");
    try {
      const r = await apiFetch(baseApi, "/contextual-workflows/parse", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          text: promptText,
          timezone: prefs?.timezone || "UTC",
        }),
      });
      const d = await r.json();
      if (!r.ok) throw new Error(d.detail || "Could not parse contextual workflow.");
      setWorkflowDraft(d);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not parse contextual workflow.");
    } finally {
      setWorkflowBusy(false);
    }
  };

  const handleCreateWorkflowFromDraft = async (confirmImmediately: boolean) => {
    if (!workflowDraft) return;
    setWorkflowBusy(true);
    setError("");
    try {
      const r = await apiFetch(baseApi, "/contextual-workflows", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name: workflowDraft.name,
          description: workflowDraft.description,
          natural_language_prompt: workflowDraft.natural_language_prompt,
          trigger_type: workflowDraft.trigger_type,
          trigger_config: workflowDraft.trigger_config,
          action_type: workflowDraft.action_type,
          action_config: workflowDraft.action_config,
          timezone: workflowDraft.timezone,
          confirmed: confirmImmediately,
        }),
      });
      const d = await r.json();
      if (!r.ok) throw new Error(d.detail || "Could not create contextual workflow.");
      setWorkflowDraft(null);
      setNlWorkflowPrompt("");
      setNotice(
        confirmImmediately
          ? `Confirmed & activated contextual workflow '${d.name}'.`
          : `Saved workflow '${d.name}' as Pending Confirmation.`
      );
      await loadAllProactiveData();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not save contextual workflow.");
    } finally {
      setWorkflowBusy(false);
    }
  };

  const handleWorkflowLifecycle = async (
    workflowId: string,
    action: "confirm" | "pause" | "resume" | "delete"
  ) => {
    setWorkflowBusy(true);
    setError("");
    try {
      const r =
        action === "delete"
          ? await apiFetch(baseApi, `/contextual-workflows/${workflowId}`, { method: "DELETE" })
          : await apiFetch(baseApi, `/contextual-workflows/${workflowId}/${action}`, { method: "POST" });
      const d = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(d.detail || `Could not ${action} workflow.`);
      setNotice(`Workflow ${action === "delete" ? "deleted" : `${action}ed`} successfully.`);
      await loadAllProactiveData();
    } catch (err) {
      setError(err instanceof Error ? err.message : `Workflow ${action} failed.`);
    } finally {
      setWorkflowBusy(false);
    }
  };

  const openTasksForFocus = useMemo(
    () => tasks.filter(t => !["completed", "cancelled"].includes(t.status)),
    [tasks]
  );

  const unreadNotifs = useMemo(
    () => notifications.filter(n => !n.read_at).length,
    [notifications]
  );

  const activeRemindersCount = useMemo(
    () => reminders.filter(r => r.status === "active" || r.status === "snoozed").length,
    [reminders]
  );

  const filteredReminders = useMemo(() => {
    if (reminderFilter === "active") {
      return reminders.filter(r => r.status === "active" || r.status === "snoozed");
    }
    if (reminderFilter === "completed") {
      return reminders.filter(r => r.status === "completed" || r.status === "cancelled");
    }
    return reminders;
  }, [reminders, reminderFilter]);

  const healthClass = (status: ProjectHealthItem["health_status"]) => {
    if (status === "On Track" || status === "Completed") return "health-good";
    if (status === "At Risk" || status === "Blocked") return "health-high";
    if (status === "Needs Attention") return "health-mod";
    return "health-muted";
  };

  return (
    <section className="module-page proactive-page">
      <div className="proactive-header-row">
        <div>
          <div className="eyebrow">
            <Compass size={14} /> PROACTIVE INTELLIGENCE · {briefing?.date_local || "Today"} ·{" "}
            {briefing?.timezone || prefs?.timezone || "UTC"}
          </div>
          <h1>Smart Daily Assistant</h1>
          <p className="page-description">
            Evidence-based daily briefing, priority focus recommendations, project health diagnostics, distraction-free Focus Mode, and end-of-day review.
          </p>
        </div>

        <div className="proactive-header-actions">
          <button
            type="button"
            className="secondary-button"
            onClick={() => void handleStreamRefresh()}
            disabled={streaming || loading}
          >
            <RefreshCw size={14} className={streaming || loading ? "spin-icon" : ""} />
            {streaming ? "Refreshing…" : "Refresh Briefing"}
          </button>
          {onOpenTasks && (
            <button type="button" className="secondary-button" onClick={onOpenTasks}>
              <FolderKanban size={14} /> Tasks &amp; Projects
            </button>
          )}
        </div>
      </div>

      {/* Persistent Non-Blocking Focus Mode Strip whenever active/paused */}
      {activeFocus && (
        <div className="focus-sticky-bar" role="status" aria-live="polite">
          <div className="focus-sticky-info">
            <Target size={16} />
            <div>
              <strong>
                Focus {activeFocus.status === "paused" ? "Paused" : "Active"}: {activeFocus.task_title_snapshot}
              </strong>
              <span className="tabular-nums">
                {formatDurationClock(focusTickSeconds)} / {activeFocus.planned_minutes}:00 planned
                {activeFocus.project_title ? ` · ${activeFocus.project_title}` : ""}
              </span>
            </div>
          </div>
          <div className="focus-sticky-actions">
            {activeFocus.status === "active" ? (
              <button type="button" className="secondary-button tiny-btn" onClick={() => void handlePauseFocus()} disabled={focusBusy}>
                <Pause size={13} /> Pause
              </button>
            ) : (
              <button type="button" className="secondary-button tiny-btn" onClick={() => void handleResumeFocus()} disabled={focusBusy}>
                <Play size={13} /> Resume
              </button>
            )}
            <button type="button" className="primary-button tiny-btn" style={{ marginTop: 0 }} onClick={() => setTab("focus")}>
              Open Focus Panel
            </button>
          </div>
        </div>
      )}

      {/* Honest Scheduler & Status Bar */}
      {schedulerStatus && (
        <div className="scheduler-honest-bar">
          <Clock size={14} />
          <span>
            <strong>Scheduler:</strong>{" "}
            {schedulerStatus.daemon_running && schedulerStatus.scheduler_enabled
              ? `Opt-in active (${schedulerStatus.timezone})`
              : "On-demand only (opt-in alerts disabled)"}{" "}
            · {schedulerStatus.honest_notice}
          </span>
        </div>
      )}

      {/* Sub-navigation */}
      <div className="workspace-subnav" role="tablist" aria-label="Daily Assistant views">
        <button
          type="button"
          role="tab"
          aria-selected={tab === "briefing"}
          className={`subnav-tab ${tab === "briefing" ? "active" : ""}`}
          onClick={() => setTab("briefing")}
        >
          <Sparkles size={14} /> Briefing &amp; Priorities
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={tab === "reminders"}
          className={`subnav-tab ${tab === "reminders" ? "active" : ""}`}
          onClick={() => setTab("reminders")}
        >
          <Clock size={14} /> Smart Reminders &amp; Workflows{" "}
          {activeRemindersCount > 0 ? `(${activeRemindersCount})` : ""}
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={tab === "focus"}
          className={`subnav-tab ${tab === "focus" ? "active" : ""}`}
          onClick={() => setTab("focus")}
        >
          <Target size={14} /> Focus Mode {activeFocus ? "(Active)" : ""}
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={tab === "review"}
          className={`subnav-tab ${tab === "review" ? "active" : ""}`}
          onClick={() => setTab("review")}
        >
          <CheckCircle2 size={14} /> Daily Review
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={tab === "preferences"}
          className={`subnav-tab ${tab === "preferences" ? "active" : ""}`}
          onClick={() => setTab("preferences")}
        >
          <Bell size={14} /> Notifications, Controls &amp; Privacy {unreadNotifs > 0 ? `(${unreadNotifs})` : ""}
        </button>
      </div>

      {error && (
        <div className="chat-error" role="alert">
          <AlertCircle size={15} /> {error}
        </div>
      )}
      {notice && (
        <div className="workspace-notice" role="status">
          <CheckCircle2 size={15} /> {notice}
        </div>
      )}

      {/* ==================== TAB 1: DAILY BRIEFING & PRIORITIES ==================== */}
      {tab === "briefing" && (
        <div className="proactive-stack">
          {loading && !briefing ? (
            <div className="feature-panel task-empty-state">
              <RefreshCw size={28} className="spin-icon" />
              <p>Evaluating tasks, deadlines, dependencies, and project health…</p>
            </div>
          ) : briefing ? (
            <>
              {/* Section A: Daily Briefing Card + KPI Strip */}
              <div className="feature-panel briefing-hero-card">
                <div className="briefing-summary-head">
                  <div>
                    <span className="eyebrow">DAILY BRIEFING · {briefing.date_local}</span>
                    <h2>{briefing.summary_text}</h2>
                    <small className="muted-note">
                      Evaluated {formatRelativeActivity(briefing.generated_at_utc)} · {briefing.available_focus_note}
                    </small>
                  </div>
                  <div className={`risk-badge-text risk-${briefing.risks.overall_risk_level.toLowerCase()}`}>
                    Overall Risk: {briefing.risks.overall_risk_level}
                  </div>
                </div>

                <div className="task-kpi-grid tabular-nums">
                  <div className="task-kpi-card">
                    <span>Due Today</span>
                    <strong>{briefing.due_today.length}</strong>
                  </div>
                  <div className="task-kpi-card">
                    <span>Scheduled Today</span>
                    <strong>{briefing.scheduled_today.length}</strong>
                  </div>
                  <div className="task-kpi-card">
                    <span>Overdue</span>
                    <strong>{briefing.overdue_tasks.length}</strong>
                  </div>
                  <div className="task-kpi-card">
                    <span>Blocked</span>
                    <strong>{briefing.blocked_tasks.length}</strong>
                  </div>
                  <div className="task-kpi-card">
                    <span>Done Recently</span>
                    <strong>{briefing.recently_completed.length}</strong>
                  </div>
                </div>
              </div>

              {/* Section F: Context-Aware Next Best Action */}
              <div className="feature-panel next-best-action-panel">
                <div className="nba-content">
                  <span className="eyebrow">NEXT BEST ACTION</span>
                  <h3>{briefing.next_best_action.title}</h3>
                  <p>{briefing.next_best_action.reason}</p>
                  {briefing.next_best_action.user_instruction_hints.length > 0 && (
                    <small className="muted-note">
                      Preference context: {briefing.next_best_action.user_instruction_hints.join(" · ")}
                    </small>
                  )}
                </div>
                <div className="nba-actions">
                  {briefing.next_best_action.task_id && !briefing.next_best_action.focus_session_id && (
                    <button
                      type="button"
                      className="primary-button"
                      style={{ marginTop: 0 }}
                      onClick={() => void handleStartFocus(briefing.next_best_action.task_id!)}
                    >
                      <Target size={14} /> Start Focus Mode
                    </button>
                  )}
                  {briefing.next_best_action.focus_session_id && (
                    <button
                      type="button"
                      className="primary-button"
                      style={{ marginTop: 0 }}
                      onClick={() => setTab("focus")}
                    >
                      <Play size={14} /> Open Focus Session
                    </button>
                  )}
                  {onOpenTasks && (
                    <button type="button" className="secondary-button" onClick={onOpenTasks}>
                      Inspect in Tasks
                    </button>
                  )}
                </div>
              </div>

              <div className="proactive-two-col">
                {/* Section B: Top Priorities (max 3) */}
                <div className="feature-panel">
                  <div className="panel-section-head">
                    <h3>Top Priorities (Max 3)</h3>
                    <span className="muted-note">Advisory · Never alters manual overrides</span>
                  </div>
                  {briefing.top_priorities.length === 0 ? (
                    <p className="muted-note">No pending tasks to rank right now.</p>
                  ) : (
                    <div className="priority-list">
                      {briefing.top_priorities.map((p: DailyPriorityItem, idx: number) => (
                        <div key={p.task_id} className="priority-row-card">
                          <div className="priority-row-main">
                            <div className="priority-rank-line">
                              <span className="rank-num tabular-nums">#{idx + 1}</span>
                              <strong>{p.title}</strong>
                            </div>
                            <div className="meta-line tabular-nums">
                              {p.priority.toUpperCase()}
                              {p.user_priority_override ? " (User Override)" : ""}
                              {p.project_title ? ` · ${p.project_title}` : ""}
                              {p.due_date ? ` · Due ${new Date(p.due_date).toLocaleDateString()}` : ""}
                              {` · Score ${p.score}`}
                            </div>
                            <small className="reason-text">{p.reasons.join(" · ")}</small>
                          </div>
                          <button
                            type="button"
                            className="secondary-button tiny-btn"
                            onClick={() => void handleStartFocus(p.task_id)}
                            disabled={p.is_blocked || focusBusy}
                            title={p.is_blocked ? "Task is blocked by incomplete dependencies" : "Start Focus Mode"}
                          >
                            <Target size={13} /> Focus
                          </button>
                        </div>
                      ))}
                    </div>
                  )}
                </div>

                {/* Section C: Project Health Summary */}
                <div className="feature-panel">
                  <div className="panel-section-head">
                    <h3>Project Health</h3>
                    <span className="muted-note">{briefing.active_projects_overview.length} project(s)</span>
                  </div>
                  {briefing.active_projects_overview.length === 0 ? (
                    <p className="muted-note">No projects created yet. Add one in Tasks &amp; Workflows.</p>
                  ) : (
                    <div className="project-health-list">
                      {briefing.active_projects_overview.map(ph => (
                        <div key={ph.project_id} className="project-health-card">
                          <div className="ph-top">
                            <strong>{ph.title}</strong>
                            <span className={`health-label ${healthClass(ph.health_status)}`}>
                              {ph.health_status}
                            </span>
                          </div>
                          <div className="meta-line tabular-nums">
                            {ph.metrics.completed_tasks}/{ph.metrics.total_tasks} completed ({ph.metrics.completion_percent}%) ·{" "}
                            {ph.metrics.ready_tasks} ready · {ph.metrics.blocked_tasks} blocked ·{" "}
                            {ph.metrics.overdue_tasks} overdue
                          </div>
                          <div className="progress-track">
                            <div className="progress-fill" style={{ width: `${ph.metrics.completion_percent}%` }} />
                          </div>
                          <small className="reason-text">{ph.reasons.join(" ")}</small>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              </div>

              <div className="proactive-two-col">
                {/* Section D: Today's Tasks & Upcoming Deadlines */}
                <div className="feature-panel">
                  <div className="panel-section-head">
                    <h3>Today &amp; Upcoming Deadlines</h3>
                  </div>
                  {briefing.due_today.length === 0 &&
                  briefing.scheduled_today.length === 0 &&
                  briefing.upcoming_deadlines.length === 0 ? (
                    <p className="muted-note">No tasks scheduled or due within the next 7 days.</p>
                  ) : (
                    <ul className="plain-data-list tabular-nums">
                      {briefing.due_today.map(item => (
                        <li key={`due-${item.task_id}`}>
                          <strong>{item.title}</strong>
                          <span>Due Today · {item.priority}</span>
                        </li>
                      ))}
                      {briefing.scheduled_today.map(item => (
                        <li key={`sched-${item.task_id}`}>
                          <strong>{item.title}</strong>
                          <span>Scheduled Today · {new Date(item.scheduled_for).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}</span>
                        </li>
                      ))}
                      {briefing.upcoming_deadlines.map(item => (
                        <li key={`up-${item.task_id}`}>
                          <strong>{item.title}</strong>
                          <span>{item.reason}</span>
                        </li>
                      ))}
                    </ul>
                  )}
                </div>

                {/* Section E: Alerts & Risks */}
                <div className="feature-panel">
                  <div className="panel-section-head">
                    <h3>Deadline &amp; Dependency Risks</h3>
                    <span className={`risk-badge-text risk-${briefing.risks.overall_risk_level.toLowerCase()}`}>
                      {briefing.risks.overall_risk_level}
                    </span>
                  </div>
                  {briefing.risks.alerts.length === 0 ? (
                    <p className="muted-note">No overdue tasks, dependency threats, or stale bottlenecks detected.</p>
                  ) : (
                    <ul className="risk-alert-list">
                      {briefing.risks.alerts.map((al, i) => (
                        <li key={`${al.kind}-${i}`}>
                          <AlertTriangle size={14} />
                          <div>
                            <strong>{al.title}</strong> ({al.risk_level})
                            <small>{al.reason}</small>
                          </div>
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
              </div>

              {/* Section G: Proactive Suggestions & Knowledge Links */}
              <div className="feature-panel">
                <div className="panel-section-head">
                  <h3>
                    <Lightbulb size={15} /> Proactive Suggestions
                  </h3>
                  <span className="muted-note">
                    {prefs && !prefs.proactive_enabled
                      ? "Proactive suggestions disabled in preferences"
                      : `${suggestions.length} active suggestion(s)`}
                  </span>
                </div>
                {suggestions.length === 0 ? (
                  <p className="muted-note">
                    {prefs && !prefs.proactive_enabled
                      ? "Proactive suggestions are turned off. Re-enable them under Notifications & Scheduler."
                      : "No active suggestions right now — dismissed items remain suppressed."}
                  </p>
                ) : (
                  <div className="suggestions-list">
                    {suggestions.map(s => (
                      <div key={s.id} className="suggestion-card">
                        <div className="suggestion-main">
                          <div className="meta-line">
                            <strong>{s.title}</strong> · {s.suggestion_type.replace(/_/g, " ")} · Severity: {s.severity}
                          </div>
                          <p>{s.reason}</p>
                          {expandedSugId === s.id && s.evidence.length > 0 && (
                            <pre className="suggestion-evidence">
                              {JSON.stringify(s.evidence, null, 2)}
                            </pre>
                          )}
                        </div>
                        <div className="suggestion-actions">
                          <button
                            type="button"
                            className="primary-button tiny-btn"
                            style={{ marginTop: 0 }}
                            onClick={() => void handleAcceptSuggestion(s, true)}
                          >
                            <Check size={13} /> Accept
                          </button>
                          <button
                            type="button"
                            className="secondary-button tiny-btn"
                            onClick={() => setExpandedSugId(prev => (prev === s.id ? null : s.id))}
                          >
                            Details
                          </button>
                          <button
                            type="button"
                            className="danger-button tiny-btn"
                            onClick={() => void handleDismissSuggestion(s.id)}
                          >
                            <X size={13} /> Dismiss
                          </button>
                        </div>
                      </div>
                    ))}
                  </div>
                )}

                {briefing.knowledge_suggestions.length > 0 && (
                  <div className="kb-suggestions-block">
                    <h4>
                      <BookOpen size={14} /> Relevant Saved Knowledge &amp; Research
                    </h4>
                    <ul className="plain-data-list">
                      {briefing.knowledge_suggestions.map(kb => (
                        <li key={kb.knowledge_id}>
                          <strong>
                            {kb.title} ({kb.knowledge_type})
                          </strong>
                          <span>
                            {kb.reason}
                            {kb.source_url ? ` · ${kb.source_url}` : ""}
                          </span>
                        </li>
                      ))}
                    </ul>
                  </div>
                )}
              </div>
            </>
          ) : null}
        </div>
      )}

      {/* ==================== TAB 2: FOCUS MODE ==================== */}
      {tab === "focus" && (
        <div className="proactive-stack">
          {!activeFocus ? (
            <div className="feature-panel">
              <div className="panel-section-head">
                <h3>Start Distraction-Free Focus Session</h3>
                <span className="muted-note">Timer completion never auto-marks tasks complete</span>
              </div>
              <div className="task-form-grid">
                <div className="task-field">
                  <label htmlFor="focus-task-select">Select Task</label>
                  <select
                    id="focus-task-select"
                    value={focusTaskId}
                    onChange={e => setFocusTaskId(e.target.value)}
                  >
                    <option value="">Choose a pending or ready task…</option>
                    {openTasksForFocus.map(t => (
                      <option key={t.id} value={t.id}>
                        [{t.priority}] {t.title} ({t.status})
                      </option>
                    ))}
                  </select>
                </div>
                <div className="task-field">
                  <label htmlFor="focus-minutes-input">Planned Focus Duration (minutes)</label>
                  <input
                    id="focus-minutes-input"
                    type="number"
                    min={1}
                    max={240}
                    value={focusPlannedMins}
                    onChange={e => setFocusPlannedMins(Math.max(1, Math.min(240, Number(e.target.value) || 25)))}
                  />
                </div>
              </div>
              <div className="task-form-footer">
                <button
                  type="button"
                  className="primary-button"
                  style={{ marginTop: 0 }}
                  disabled={!focusTaskId || focusBusy}
                  onClick={() => void handleStartFocus()}
                >
                  <Target size={15} /> Start Focus Mode
                </button>
              </div>
            </div>
          ) : (
            <div className="feature-panel focus-active-card">
              <div className="focus-active-head">
                <div>
                  <span className="eyebrow">
                    FOCUS SESSION · {activeFocus.status.toUpperCase()}
                    {activeFocus.project_title ? ` · ${activeFocus.project_title}` : ""}
                  </span>
                  <h2>{activeFocus.task_title_snapshot}</h2>
                </div>
                <div className="focus-clock tabular-nums">
                  {formatDurationClock(focusTickSeconds)}
                  <small>Planned {activeFocus.planned_minutes}m</small>
                </div>
              </div>

              <div className="proactive-two-col">
                <div className="detail-info-box">
                  <strong>Objective</strong>
                  <small>{activeFocus.objective || "Complete planned task work."}</small>
                </div>
                <div className="detail-info-box">
                  <strong>Verification Criteria</strong>
                  <small>{activeFocus.verification_criteria}</small>
                </div>
              </div>

              {activeFocus.related_knowledge && activeFocus.related_knowledge.length > 0 && (
                <div className="detail-info-box" style={{ marginTop: "12px" }}>
                  <strong>Relevant Knowledge Base References</strong>
                  <ul className="plain-data-list">
                    {activeFocus.related_knowledge.map(kb => (
                      <li key={kb.id}>
                        <span>{kb.title}</span>
                        <span>{kb.knowledge_type}</span>
                      </li>
                    ))}
                  </ul>
                </div>
              )}

              <div className="task-form-grid" style={{ marginTop: "14px" }}>
                <div className="task-field full-span">
                  <label htmlFor="focus-reflection">Completion Reflection / Progress Notes</label>
                  <textarea
                    id="focus-reflection"
                    rows={2}
                    value={focusReflection}
                    onChange={e => setFocusReflection(e.target.value)}
                    placeholder="What progress did you make? Any blockers discovered?"
                  />
                </div>
                <div className="task-field full-span">
                  <label htmlFor="focus-followup">Optional Follow-Up Task Title</label>
                  <input
                    id="focus-followup"
                    value={focusFollowUpTitle}
                    onChange={e => setFocusFollowUpTitle(e.target.value)}
                    placeholder="Optional: create a follow-up task when ending this session"
                  />
                </div>
              </div>

              <div className="detail-action-bar" style={{ marginTop: "14px" }}>
                {activeFocus.status === "active" ? (
                  <button type="button" className="secondary-button" onClick={() => void handlePauseFocus()} disabled={focusBusy}>
                    <Pause size={14} /> Pause Timer
                  </button>
                ) : (
                  <button type="button" className="secondary-button" onClick={() => void handleResumeFocus()} disabled={focusBusy}>
                    <Play size={14} /> Resume Timer
                  </button>
                )}
                <button
                  type="button"
                  className="primary-button"
                  style={{ marginTop: 0 }}
                  onClick={() => void handleEndFocus("completed")}
                  disabled={focusBusy}
                >
                  <Check size={14} /> Finish Focus Session
                </button>
                <button type="button" className="danger-button" onClick={() => void handleEndFocus("stopped")} disabled={focusBusy}>
                  <Square size={14} /> Stop Early
                </button>
              </div>
              <small className="muted-note" style={{ display: "block", marginTop: "10px" }}>
                Finishing or stopping Focus Mode logs elapsed focus time without automatically marking the task completed.
              </small>
            </div>
          )}

          <div className="feature-panel">
            <div className="panel-section-head">
              <h3>Recent Focus Sessions</h3>
              <span className="muted-note tabular-nums">{focusHistory.length} session(s)</span>
            </div>
            {focusHistory.length === 0 ? (
              <p className="muted-note">No focus sessions recorded yet.</p>
            ) : (
              <ul className="plain-data-list tabular-nums">
                {focusHistory.slice(0, 8).map(fs => (
                  <li key={fs.id}>
                    <div>
                      <strong>{fs.task_title_snapshot}</strong>
                      {fs.reflection_note && <small className="muted-note"> — {fs.reflection_note}</small>}
                    </div>
                    <span>
                      {fs.status} · {Math.round((fs.elapsed_seconds_live || 0) / 60)}m
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </div>
      )}

      {/* ==================== TAB 3: DAILY REVIEW ==================== */}
      {tab === "review" && dailyReview && (
        <div className="proactive-stack">
          <div className="feature-panel">
            <div className="panel-section-head">
              <div>
                <span className="eyebrow">
                  <Calendar size={13} /> DAILY REVIEW · {dailyReview.review_date} ({dailyReview.timezone})
                </span>
                <h3>End-of-Day Summary &amp; Tomorrow Plan</h3>
              </div>
              {dailyReview.saved_review && (
                <span className="health-label health-good">
                  Saved {formatRelativeActivity(dailyReview.saved_review.updated_at)}
                </span>
              )}
            </div>

            <div className="task-kpi-grid tabular-nums">
              <div className="task-kpi-card">
                <span>Completed Today</span>
                <strong>{dailyReview.completed_today.length}</strong>
              </div>
              <div className="task-kpi-card">
                <span>Started &amp; Open</span>
                <strong>{dailyReview.started_unfinished.length}</strong>
              </div>
              <div className="task-kpi-card">
                <span>Blocked</span>
                <strong>{dailyReview.blocked_tasks.length}</strong>
              </div>
              <div className="task-kpi-card">
                <span>Overdue</span>
                <strong>{dailyReview.overdue_tasks.length}</strong>
              </div>
              <div className="task-kpi-card">
                <span>Focus Logged</span>
                <strong>{dailyReview.total_focus_minutes}m</strong>
              </div>
            </div>
          </div>

          <form className="feature-panel" onSubmit={handleSaveDailyReview}>
            <div className="proactive-two-col">
              <div>
                <h4>Confirm Significant Accomplishments</h4>
                {dailyReview.significant_accomplishments.length === 0 ? (
                  <p className="muted-note">No completed tasks or long focus blocks logged yet today.</p>
                ) : (
                  <div className="review-checkbox-list">
                    {dailyReview.significant_accomplishments.map(acc => {
                      const checked = confirmedAccs.includes(acc);
                      return (
                        <label key={acc} className="review-check-item">
                          <input
                            type="checkbox"
                            checked={checked}
                            onChange={e =>
                              setConfirmedAccs(prev =>
                                e.target.checked ? [...prev, acc] : prev.filter(x => x !== acc)
                              )
                            }
                          />
                          <span>{acc}</span>
                        </label>
                      );
                    })}
                  </div>
                )}
              </div>

              <div>
                <h4>Carry Forward Unfinished Tasks to Tomorrow</h4>
                {dailyReview.recommended_carry_forward.length === 0 ? (
                  <p className="muted-note">No pending tasks flagged for carry-forward.</p>
                ) : (
                  <div className="review-checkbox-list">
                    {dailyReview.recommended_carry_forward.map(t => {
                      const checked = carryForwardIds.includes(t.task_id);
                      return (
                        <label key={t.task_id} className="review-check-item">
                          <input
                            type="checkbox"
                            checked={checked}
                            onChange={e =>
                              setCarryForwardIds(prev =>
                                e.target.checked
                                  ? [...prev, t.task_id]
                                  : prev.filter(x => x !== t.task_id)
                              )
                            }
                          />
                          <span>
                            {t.title} ({t.priority} · {t.status})
                          </span>
                        </label>
                      );
                    })}
                  </div>
                )}
              </div>
            </div>

            {dailyReview.tomorrow_suggested_priorities.length > 0 && (
              <div className="detail-info-box" style={{ marginTop: "14px" }}>
                <strong>Tomorrow&apos;s Suggested Priorities</strong>
                <small>
                  {dailyReview.tomorrow_suggested_priorities
                    .map((p, i) => `#${i + 1} ${p.title} (${p.reasons[0] || p.priority})`)
                    .join(" · ")}
                </small>
              </div>
            )}

            <div className="task-form-grid" style={{ marginTop: "14px" }}>
              <div className="task-field full-span">
                <label htmlFor="daily-review-notes">Daily Reflection Notes</label>
                <textarea
                  id="daily-review-notes"
                  rows={3}
                  value={reviewNotes}
                  onChange={e => setReviewNotes(e.target.value)}
                  placeholder="Summarize wins, blockers, and key context for tomorrow…"
                />
              </div>
              <div className="task-field full-span">
                <label htmlFor="daily-review-new-task">Optional New Task for Tomorrow</label>
                <input
                  id="daily-review-new-task"
                  value={tomorrowTaskTitle}
                  onChange={e => setTomorrowTaskTitle(e.target.value)}
                  placeholder="Add a follow-up task scheduled for tomorrow morning…"
                />
              </div>
            </div>

            <div className="task-form-footer">
              <button type="submit" className="primary-button" style={{ marginTop: 0 }} disabled={reviewBusy}>
                <Plus size={14} /> {reviewBusy ? "Saving…" : "Save Daily Review"}
              </button>
            </div>
          </form>
        </div>
      )}

      {/* ==================== TAB 1.5: SMART REMINDERS & CONTEXTUAL WORKFLOWS ==================== */}
      {tab === "reminders" && (
        <div className="proactive-stack">
          <div className="proactive-two-col">
            {/* Natural-Language Smart Reminder Drafter */}
            <div className="feature-panel">
              <div className="panel-section-head">
                <div>
                  <span className="eyebrow">EXPLICIT CONFIRMATION REQUIRED</span>
                  <h3>Natural-Language Smart Reminder</h3>
                </div>
                <span className="muted-note">{prefs?.timezone || "UTC"}</span>
              </div>
              <p className="muted-note" style={{ marginBottom: "10px" }}>
                Draft in English, Hindi, or Hinglish (e.g., &ldquo;Remind me tomorrow at 10am to review architecture doc&rdquo;, &ldquo;Remind me every weekday at 9:30 to check standup notes&rdquo;, or &ldquo;Kal subah 10 baje document review ka reminder lagao&rdquo;). Reminders are never created silently from chat.
              </p>
              <form onSubmit={e => void handleParseReminderDraft(e)}>
                <div className="task-field">
                  <label htmlFor="nl-reminder-input">Reminder Instruction</label>
                  <input
                    id="nl-reminder-input"
                    value={nlReminderPrompt}
                    onChange={e => setNlReminderPrompt(e.target.value)}
                    placeholder="Remind me tomorrow at 10:00am to review the security report…"
                  />
                </div>
                <div className="detail-action-bar" style={{ marginTop: "10px" }}>
                  <button
                    type="submit"
                    className="secondary-button tiny-btn"
                    disabled={reminderBusy || !nlReminderPrompt.trim()}
                  >
                    <Sparkles size={13} /> Parse &amp; Preview Schedule
                  </button>
                  <button
                    type="button"
                    className="secondary-button tiny-btn"
                    onClick={() => void handleRecoverMissedReminders()}
                    disabled={reminderBusy}
                  >
                    <RefreshCw size={13} /> Recover Missed Reminders
                  </button>
                </div>
              </form>

              {reminderDraft && (
                <div className="detail-info-box" style={{ marginTop: "14px" }}>
                  <strong>Reminder Preview — Awaiting Your Confirmation</strong>
                  <div className="tabular-nums" style={{ marginTop: "6px", fontSize: "0.88rem" }}>
                    <div>
                      <strong>Title:</strong> {reminderDraft.title}
                    </div>
                    <div>
                      <strong>Scheduled Local Time:</strong> {reminderDraft.due_at_local} ({reminderDraft.timezone})
                    </div>
                    <div>
                      <strong>Recurrence:</strong>{" "}
                      {formatReminderRecurrenceLabel(reminderDraft.recurrence_type, reminderDraft.recurrence_config)}
                    </div>
                    <div>
                      <strong>Priority:</strong> {reminderDraft.priority.toUpperCase()}
                    </div>
                    {reminderDraft.dst_adjusted && (
                      <div className="muted-note">
                        DST Transition Adjustment: {reminderDraft.dst_transition}
                      </div>
                    )}
                  </div>
                  <div className="detail-action-bar" style={{ marginTop: "10px" }}>
                    <button
                      type="button"
                      className="primary-button tiny-btn"
                      style={{ marginTop: 0 }}
                      disabled={reminderBusy}
                      onClick={() => void handleConfirmReminderDraft()}
                    >
                      <Check size={13} /> Confirm &amp; Schedule Reminder
                    </button>
                    <button
                      type="button"
                      className="secondary-button tiny-btn"
                      onClick={() => setReminderDraft(null)}
                    >
                      Cancel Preview
                    </button>
                  </div>
                </div>
              )}
            </div>

            {/* Natural-Language Contextual Workflow Builder */}
            <div className="feature-panel">
              <div className="panel-section-head">
                <div>
                  <span className="eyebrow">USER-APPROVED WORKFLOWS</span>
                  <h3>Contextual Workflow Builder</h3>
                </div>
                <ShieldCheck size={16} />
              </div>
              <p className="muted-note" style={{ marginBottom: "10px" }}>
                Create event-driven or recurring personal assistant workflows. Every workflow requires explicit confirmation before activation and can be paused, resumed, or deleted at any time.
              </p>

              <div className="detail-action-bar" style={{ marginBottom: "10px", flexWrap: "wrap" }}>
                {[
                  "Remind me tomorrow to review a document.",
                  "Notify me when an approved scheduled task finishes.",
                  "Repeat an approved workflow every weekday.",
                  "Alert me when a paired device disconnects.",
                ].map(template => (
                  <button
                    key={template}
                    type="button"
                    className="secondary-button tiny-btn"
                    onClick={() => void handleParseWorkflowDraft(template)}
                    disabled={workflowBusy}
                  >
                    {template}
                  </button>
                ))}
              </div>

              <div className="task-field">
                <label htmlFor="nl-workflow-input">Custom Workflow Prompt</label>
                <input
                  id="nl-workflow-input"
                  value={nlWorkflowPrompt}
                  onChange={e => setNlWorkflowPrompt(e.target.value)}
                  placeholder="e.g., Notify me when an approved scheduled task finishes…"
                />
              </div>
              <div className="detail-action-bar" style={{ marginTop: "10px" }}>
                <button
                  type="button"
                  className="secondary-button tiny-btn"
                  disabled={workflowBusy || !nlWorkflowPrompt.trim()}
                  onClick={() => void handleParseWorkflowDraft()}
                >
                  <Sparkles size={13} /> Preview Contextual Workflow
                </button>
              </div>

              {workflowDraft && (
                <div className="detail-info-box" style={{ marginTop: "14px" }}>
                  <strong>Contextual Workflow Preview — Requires Confirmation</strong>
                  <div style={{ marginTop: "6px", fontSize: "0.88rem" }}>
                    <div>
                      <strong>Workflow:</strong> {workflowDraft.name}
                    </div>
                    <div>
                      <strong>Trigger:</strong> {formatWorkflowTriggerLabel(workflowDraft.trigger_type)}
                    </div>
                    <div>
                      <strong>Action:</strong> {workflowDraft.action_type.replace(/_/g, " ")}
                    </div>
                    <div>
                      <strong>Description:</strong> {workflowDraft.description}
                    </div>
                  </div>
                  <div className="detail-action-bar" style={{ marginTop: "10px" }}>
                    <button
                      type="button"
                      className="primary-button tiny-btn"
                      style={{ marginTop: 0 }}
                      disabled={workflowBusy}
                      onClick={() => void handleCreateWorkflowFromDraft(true)}
                    >
                      <Check size={13} /> Confirm &amp; Activate Workflow
                    </button>
                    <button
                      type="button"
                      className="secondary-button tiny-btn"
                      disabled={workflowBusy}
                      onClick={() => void handleCreateWorkflowFromDraft(false)}
                    >
                      Save as Pending Draft
                    </button>
                    <button
                      type="button"
                      className="secondary-button tiny-btn"
                      onClick={() => setWorkflowDraft(null)}
                    >
                      Cancel
                    </button>
                  </div>
                </div>
              )}
            </div>
          </div>

          {/* Active & Scheduled Reminders List */}
          <div className="feature-panel">
            <div className="panel-section-head">
              <h3>Scheduled Smart Reminders ({filteredReminders.length})</h3>
              <div className="detail-action-bar">
                {(["active", "all", "completed"] as const).map(f => (
                  <button
                    key={f}
                    type="button"
                    className={`secondary-button tiny-btn ${reminderFilter === f ? "active" : ""}`}
                    onClick={() => setReminderFilter(f)}
                  >
                    {f === "active" ? "Active & Snoozed" : f === "completed" ? "Completed" : "All"}
                  </button>
                ))}
              </div>
            </div>

            {filteredReminders.length === 0 ? (
              <p className="muted-note">
                No reminders in this view. Use the Natural-Language Smart Reminder drafter above to preview and confirm a reminder.
              </p>
            ) : (
              <div className="suggestions-list tabular-nums">
                {filteredReminders.map(rem => {
                  const overdue = isReminderOverdue(rem);
                  const isEditing = editingReminderId === rem.id;
                  return (
                    <div key={rem.id} className="suggestion-card">
                      <div className="suggestion-main">
                        {isEditing ? (
                          <div className="task-form-grid">
                            <div className="task-field">
                              <label>Title</label>
                              <input
                                value={editReminderTitle}
                                onChange={e => setEditReminderTitle(e.target.value)}
                              />
                            </div>
                            <div className="task-field">
                              <label>Priority</label>
                              <select
                                value={editReminderPriority}
                                onChange={e => setEditReminderPriority(e.target.value as ReminderPriority)}
                              >
                                <option value="low">Low</option>
                                <option value="normal">Normal</option>
                                <option value="high">High</option>
                                <option value="urgent">Urgent</option>
                              </select>
                            </div>
                            <div className="task-field">
                              <label>Recurrence</label>
                              <select
                                value={editReminderRecurrence}
                                onChange={e =>
                                  setEditReminderRecurrence(e.target.value as ReminderRecurrenceType)
                                }
                              >
                                <option value="once">One-time</option>
                                <option value="daily">Daily</option>
                                <option value="weekdays">Every Weekday</option>
                                <option value="weekly">Weekly</option>
                                <option value="monthly">Monthly</option>
                              </select>
                            </div>
                          </div>
                        ) : (
                          <>
                            <div className="meta-line">
                              <strong>{rem.title}</strong> ·{" "}
                              {formatReminderRecurrenceLabel(rem.recurrence_type, rem.recurrence_config)} · Priority:{" "}
                              {rem.priority.toUpperCase()} · Status: {rem.status.toUpperCase()}
                              {overdue ? " · OVERDUE" : ""}
                            </div>
                            <p>
                              Next trigger: {rem.next_fire_at_local} ({rem.timezone})
                              {rem.snooze_count > 0 ? ` · Snoozed ${rem.snooze_count}x` : ""}
                            </p>
                          </>
                        )}
                      </div>

                      <div className="suggestion-actions">
                        {isEditing ? (
                          <>
                            <button
                              type="button"
                              className="primary-button tiny-btn"
                              style={{ marginTop: 0 }}
                              onClick={() => void handleSaveReminderEdit(rem.id)}
                              disabled={reminderBusy}
                            >
                              Save
                            </button>
                            <button
                              type="button"
                              className="secondary-button tiny-btn"
                              onClick={() => setEditingReminderId(null)}
                            >
                              Cancel
                            </button>
                          </>
                        ) : (
                          <>
                            {(rem.status === "active" || rem.status === "snoozed") && (
                              <>
                                <button
                                  type="button"
                                  className="primary-button tiny-btn"
                                  style={{ marginTop: 0 }}
                                  onClick={() => void handleCompleteReminder(rem.id)}
                                  disabled={reminderBusy}
                                >
                                  <Check size={13} /> Complete
                                </button>
                                <button
                                  type="button"
                                  className="secondary-button tiny-btn"
                                  onClick={() => void handleSnoozeReminder(rem.id, 15)}
                                  disabled={reminderBusy}
                                >
                                  Snooze 15m
                                </button>
                                <button
                                  type="button"
                                  className="secondary-button tiny-btn"
                                  onClick={() => void handleSnoozeReminder(rem.id, 60)}
                                  disabled={reminderBusy}
                                >
                                  Snooze 1h
                                </button>
                              </>
                            )}
                            <button
                              type="button"
                              className="secondary-button tiny-btn"
                              onClick={() => {
                                setEditingReminderId(rem.id);
                                setEditReminderTitle(rem.title);
                                setEditReminderPriority(rem.priority);
                                setEditReminderRecurrence(rem.recurrence_type);
                              }}
                            >
                              Edit
                            </button>
                            <button
                              type="button"
                              className="danger-button tiny-btn"
                              onClick={() => void handleDeleteReminder(rem.id)}
                              disabled={reminderBusy}
                            >
                              <X size={13} /> Delete
                            </button>
                          </>
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>

          {/* Contextual Workflows List & Controls */}
          <div className="feature-panel">
            <div className="panel-section-head">
              <h3>Contextual Workflows ({workflows.length})</h3>
              <span className="muted-note">Confirm, pause, resume, or delete</span>
            </div>
            {workflows.length === 0 ? (
              <p className="muted-note">
                No contextual workflows configured yet. Choose a quick template or enter a custom workflow above.
              </p>
            ) : (
              <div className="suggestions-list tabular-nums">
                {workflows.map(wf => (
                  <div key={wf.id} className="suggestion-card">
                    <div className="suggestion-main">
                      <div className="meta-line">
                        <strong>{wf.name}</strong> · {formatWorkflowTriggerLabel(wf.trigger_type)} · Status:{" "}
                        {wf.status.replace(/_/g, " ").toUpperCase()}
                      </div>
                      <p>{wf.description}</p>
                      <small className="muted-note">
                        Runs: {wf.run_count} · Failures: {wf.failure_count}
                        {wf.next_run_at_utc ? ` · Next run: ${wf.next_run_at_utc}` : ""}
                        {wf.last_error ? ` · Last error: ${wf.last_error}` : ""}
                      </small>
                    </div>
                    <div className="suggestion-actions">
                      {wf.status === "pending_confirmation" && (
                        <button
                          type="button"
                          className="primary-button tiny-btn"
                          style={{ marginTop: 0 }}
                          onClick={() => void handleWorkflowLifecycle(wf.id, "confirm")}
                          disabled={workflowBusy}
                        >
                          <Check size={13} /> Confirm &amp; Activate
                        </button>
                      )}
                      {wf.status === "active" && (
                        <button
                          type="button"
                          className="secondary-button tiny-btn"
                          onClick={() => void handleWorkflowLifecycle(wf.id, "pause")}
                          disabled={workflowBusy}
                        >
                          <Pause size={13} /> Pause
                        </button>
                      )}
                      {wf.status === "paused" && (
                        <button
                          type="button"
                          className="secondary-button tiny-btn"
                          onClick={() => void handleWorkflowLifecycle(wf.id, "resume")}
                          disabled={workflowBusy}
                        >
                          <Play size={13} /> Resume
                        </button>
                      )}
                      <button
                        type="button"
                        className="danger-button tiny-btn"
                        onClick={() => void handleWorkflowLifecycle(wf.id, "delete")}
                        disabled={workflowBusy}
                      >
                        <X size={13} /> Delete
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>

          {/* Reminder Audit History */}
          <div className="feature-panel">
            <div className="panel-section-head">
              <h3>Reminder Execution &amp; Recovery History</h3>
              <span className="muted-note tabular-nums">{reminderHistory.length} event(s)</span>
            </div>
            {reminderHistory.length === 0 ? (
              <p className="muted-note">No reminder history events recorded yet.</p>
            ) : (
              <ul className="plain-data-list tabular-nums">
                {reminderHistory.slice(0, 12).map(h => (
                  <li key={h.id}>
                    <div>
                      <strong>{h.event_type.replace(/_/g, " ").toUpperCase()}</strong>
                      <small className="muted-note"> — {h.details}</small>
                    </div>
                    <span>{formatRelativeActivity(h.occurred_at_utc)}</span>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </div>
      )}

      {/* ==================== TAB 4: NOTIFICATIONS, CONTROLS & PRIVACY ==================== */}
      {tab === "preferences" && prefs && (
        <div className="proactive-stack">
          <div className="proactive-two-col">
            <div className="feature-panel">
              <div className="panel-section-head">
                <h3>Proactive Controls, Channels &amp; Quiet Hours</h3>
                <ShieldCheck size={16} />
              </div>

              <div className="voice-settings-toggle">
                <span>Global Proactive Assistance Engine</span>
                <input
                  type="checkbox"
                  checked={prefs.proactive_enabled}
                  disabled={prefsBusy}
                  onChange={e => void handleUpdatePreferences({ proactive_enabled: e.target.checked })}
                />
              </div>

              <div className="voice-settings-toggle">
                <span>Smart Reminders Evaluation</span>
                <input
                  type="checkbox"
                  checked={prefs.reminders_enabled ?? true}
                  disabled={prefsBusy}
                  onChange={e => void handleUpdatePreferences({ reminders_enabled: e.target.checked })}
                />
              </div>

              <div className="voice-settings-toggle">
                <span>Suggest Pending Tasks &amp; Deadlines</span>
                <input
                  type="checkbox"
                  checked={prefs.suggest_pending_tasks ?? true}
                  disabled={prefsBusy}
                  onChange={e => void handleUpdatePreferences({ suggest_pending_tasks: e.target.checked })}
                />
              </div>

              <div className="voice-settings-toggle">
                <span>Suggest Upcoming Reminders (24h Window)</span>
                <input
                  type="checkbox"
                  checked={prefs.suggest_upcoming_reminders ?? true}
                  disabled={prefsBusy}
                  onChange={e => void handleUpdatePreferences({ suggest_upcoming_reminders: e.target.checked })}
                />
              </div>

              <div className="voice-settings-toggle">
                <span>Suggest Recurring Schedules for Repeated Workflows</span>
                <input
                  type="checkbox"
                  checked={prefs.suggest_repeated_workflows ?? true}
                  disabled={prefsBusy}
                  onChange={e => void handleUpdatePreferences({ suggest_repeated_workflows: e.target.checked })}
                />
              </div>

              <div className="voice-settings-toggle">
                <span>Suggest Resuming Incomplete Operations</span>
                <input
                  type="checkbox"
                  checked={prefs.suggest_incomplete_operations ?? true}
                  disabled={prefsBusy}
                  onChange={e => void handleUpdatePreferences({ suggest_incomplete_operations: e.target.checked })}
                />
              </div>

              <div className="voice-settings-toggle">
                <span>Opt-In Background Scheduler</span>
                <input
                  type="checkbox"
                  checked={prefs.scheduler_enabled}
                  disabled={prefsBusy}
                  onChange={e => void handleUpdatePreferences({ scheduler_enabled: e.target.checked })}
                />
              </div>

              <div className="voice-settings-toggle">
                <span>In-App Notification Feed</span>
                <input
                  type="checkbox"
                  checked={prefs.in_app_notifications_enabled}
                  disabled={prefsBusy}
                  onChange={e =>
                    void handleUpdatePreferences({ in_app_notifications_enabled: e.target.checked })
                  }
                />
              </div>

              <div className="voice-settings-toggle">
                <span>Windows Desktop Native Notifications</span>
                <input
                  type="checkbox"
                  checked={prefs.desktop_notifications_enabled ?? false}
                  disabled={prefsBusy}
                  onChange={e =>
                    void handleUpdatePreferences({ desktop_notifications_enabled: e.target.checked })
                  }
                />
              </div>

              <div className="voice-settings-toggle">
                <span>Android Companion Notification Sync</span>
                <input
                  type="checkbox"
                  checked={prefs.android_notifications_enabled ?? true}
                  disabled={prefsBusy}
                  onChange={e =>
                    void handleUpdatePreferences({ android_notifications_enabled: e.target.checked })
                  }
                />
              </div>

              <div className="voice-settings-toggle">
                <span>Allow Urgent Priority Alerts During Quiet Hours</span>
                <input
                  type="checkbox"
                  checked={prefs.quiet_hours_allow_urgent ?? false}
                  disabled={prefsBusy}
                  onChange={e =>
                    void handleUpdatePreferences({ quiet_hours_allow_urgent: e.target.checked })
                  }
                />
              </div>

              <div className="task-form-grid" style={{ marginTop: "12px" }}>
                <div className="task-field">
                  <label htmlFor="pref-timezone">Timezone</label>
                  <select
                    id="pref-timezone"
                    value={prefs.timezone}
                    disabled={prefsBusy}
                    onChange={e => void handleUpdatePreferences({ timezone: e.target.value })}
                  >
                    {Array.from(new Set([prefs.timezone, ...COMMON_TIMEZONES])).map(tz => (
                      <option key={tz} value={tz}>
                        {tz}
                      </option>
                    ))}
                  </select>
                </div>
                <div className="task-field">
                  <label htmlFor="pref-max-notifs">Max Notifications / Hour</label>
                  <input
                    id="pref-max-notifs"
                    type="number"
                    min={1}
                    max={120}
                    value={prefs.max_notifications_per_hour ?? 10}
                    disabled={prefsBusy}
                    onChange={e =>
                      void handleUpdatePreferences({
                        max_notifications_per_hour: Math.max(1, Math.min(120, Number(e.target.value) || 10)),
                      })
                    }
                  />
                </div>
                <div className="task-field">
                  <label htmlFor="pref-quiet-start">Quiet Hours Start (0-23)</label>
                  <input
                    id="pref-quiet-start"
                    type="number"
                    min={0}
                    max={23}
                    value={prefs.quiet_hours_start}
                    disabled={prefsBusy}
                    onChange={e =>
                      void handleUpdatePreferences({
                        quiet_hours_start: Math.max(0, Math.min(23, Number(e.target.value) || 0)),
                      })
                    }
                  />
                </div>
                <div className="task-field">
                  <label htmlFor="pref-quiet-end">Quiet Hours End (0-23)</label>
                  <input
                    id="pref-quiet-end"
                    type="number"
                    min={0}
                    max={23}
                    value={prefs.quiet_hours_end}
                    disabled={prefsBusy}
                    onChange={e =>
                      void handleUpdatePreferences({
                        quiet_hours_end: Math.max(0, Math.min(23, Number(e.target.value) || 0)),
                      })
                    }
                  />
                </div>
              </div>

              <div className="detail-info-box" style={{ marginTop: "14px" }}>
                <strong>Browser Notification Permission ({prefs.browser_permission_state})</strong>
                <small>
                  OS and browser notifications remain strictly gated by explicit user permission.
                </small>
                <div style={{ marginTop: "8px" }}>
                  <button
                    type="button"
                    className="secondary-button tiny-btn"
                    onClick={() => void handleRequestBrowserPermission()}
                    disabled={prefsBusy}
                  >
                    <Bell size={13} /> Request Browser Notification Permission
                  </button>
                </div>
              </div>
            </div>

            <div className="feature-panel">
              <div className="panel-section-head">
                <h3>Actionable Notification Center ({unreadNotifs} unread)</h3>
                {unreadNotifs > 0 && (
                  <button type="button" className="secondary-button tiny-btn" onClick={() => void handleMarkAllRead()}>
                    Mark All Read
                  </button>
                )}
              </div>
              {notifications.length === 0 ? (
                <p className="muted-note">
                  No notifications queued. Scheduled reminders and workflow alerts appear here with quick Snooze, Complete, and Cancel actions.
                </p>
              ) : (
                <div className="notifications-list">
                  {notifications.map(n => (
                    <div key={n.id} className={`notification-row ${n.read_at ? "read" : "unread"}`}>
                      <div>
                        <strong>{n.title}</strong>
                        <p>{n.body}</p>
                        <small className="muted-note">
                          {n.notification_type} · Priority: {(n.priority || "normal").toUpperCase()} ·{" "}
                          {formatNotificationDeliveryStatus(n.delivery_status)} ·{" "}
                          {formatRelativeActivity(n.created_at)}
                        </small>
                        {n.last_error && (
                          <small className="muted-note" style={{ display: "block", color: "#f87171" }}>
                            Channel note: {n.last_error}
                          </small>
                        )}
                      </div>
                      <div className="detail-action-bar">
                        {n.target_type === "reminder" && n.target_id && !n.read_at && (
                          <>
                            <button
                              type="button"
                              className="secondary-button tiny-btn"
                              onClick={() =>
                                void handleNotificationAction(n.id, "snooze", { snooze_minutes: 15 })
                              }
                            >
                              Snooze 15m
                            </button>
                            <button
                              type="button"
                              className="primary-button tiny-btn"
                              style={{ marginTop: 0 }}
                              onClick={() => void handleNotificationAction(n.id, "complete")}
                            >
                              Complete
                            </button>
                          </>
                        )}
                        {!n.read_at && (
                          <button
                            type="button"
                            className="secondary-button tiny-btn"
                            onClick={() => void handleMarkNotificationRead(n.id)}
                          >
                            Dismiss
                          </button>
                        )}
                        {n.delivery_status !== "cancelled" && !n.read_at && (
                          <button
                            type="button"
                            className="danger-button tiny-btn"
                            onClick={() => void handleNotificationAction(n.id, "cancel")}
                          >
                            Cancel
                          </button>
                        )}
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>

          {/* Transparent Data & Privacy Explanation */}
          {privacyInfo && (
            <div className="feature-panel">
              <div className="panel-section-head">
                <div>
                  <span className="eyebrow">USER CONTROL &amp; PRIVACY TRANSPARENCY</span>
                  <h3>What Local Data Powers Proactive Assistance</h3>
                </div>
                <ShieldCheck size={16} />
              </div>
              <div className="proactive-two-col">
                <div>
                  <h4>Local Workspace Data Used (Opt-In Controlled)</h4>
                  <ul className="plain-data-list">
                    {privacyInfo.local_data_sources_used.map(src => (
                      <li key={src.source}>
                        <div>
                          <strong>{src.source}</strong>
                          <small className="muted-note" style={{ display: "block" }}>
                            {src.purpose}
                          </small>
                        </div>
                        <span>{src.enabled ? "Enabled" : "Disabled"}</span>
                      </li>
                    ))}
                  </ul>
                </div>
                <div>
                  <h4>Strictly Never Monitored</h4>
                  <ul className="plain-data-list">
                    {privacyInfo.strictly_never_monitored.map(item => (
                      <li key={item}>
                        <span>{item}</span>
                        <span>Blocked</span>
                      </li>
                    ))}
                  </ul>
                </div>
              </div>
            </div>
          )}
        </div>
      )}
    </section>
  );
}
