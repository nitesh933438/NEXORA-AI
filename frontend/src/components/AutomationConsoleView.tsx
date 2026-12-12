import React, { useState, useEffect, useCallback } from 'react';
import {
  Play,
  Pause,
  Plus,
  RefreshCw,
  Search,
  CheckCircle2,
  AlertCircle,
  Clock,
  ShieldAlert,
  ShieldCheck,
  Trash2,
  Edit2,
  X,
  StopCircle,
  FileText,
  Activity,
  Layers,
  Sparkles,
  Globe,
  HelpCircle,
} from 'lucide-react';

export interface AutomationJob {
  job_id: string;
  name: string;
  description: string;
  workflow_type: string;
  schedule_cron: string | null;
  schedule_interval_minutes: number;
  schedule_type: 'interval' | 'cron' | 'once' | string;
  timezone: string;
  run_at_utc: string | null;
  misfire_policy: string;
  enabled: boolean;
  requires_approval: boolean;
  last_run_at_utc: string | null;
  last_run_status: string | null;
  last_run_duration_ms: number | null;
  next_run_at_utc: string | null;
  consecutive_failures?: number;
  created_at_utc: string;
  updated_at_utc: string;
  is_running?: boolean;
}

export interface AutomationRun {
  run_id: string;
  job_id: string;
  workflow_type: string;
  triggered_by: string;
  status: 'running' | 'succeeded' | 'failed' | 'cancelled';
  started_at_utc: string;
  finished_at_utc: string | null;
  duration_ms: number | null;
  output_summary: string | null;
  output_details: Record<string, any>;
  error_message: string | null;
}

export interface ServerApproval {
  approval_id: string;
  subject_type: string;
  subject_id: string;
  action_summary: string;
  canonical_payload: Record<string, any>;
  params_hash: string;
  required_scopes: string[];
  status: 'pending' | 'approved' | 'rejected' | 'cancelled' | 'expired' | 'consumed';
  expired: boolean;
  expires_at_utc: string;
}

export interface PlanStep {
  step_id: string;
  title: string;
  step_type: string;
  target_platform: string;
  params: Record<string, any>;
  depends_on: string[];
  requires_approval: boolean;
}

export interface ClarificationQuestion {
  field: string;
  question: string;
  placeholder?: string;
  options?: string[];
}

export interface AutomationPlan {
  plan_id: string;
  goal: string;
  summary: string;
  detected_language: string;
  status: string;
  steps: PlanStep[];
  clarification_questions: ClarificationQuestion[];
  required_permissions: string[];
  requires_approval: boolean;
  approval_id: string | null;
  approval: ServerApproval | null;
  params_hash: string | null;
  created_at_utc: string;
}

export interface PlanStepExecution {
  step_id: string;
  step_order: number;
  step_type: string;
  target_platform: string;
  status: string;
  attempts: number;
  output_summary: string | null;
  error_message: string | null;
  duration_ms: number | null;
}

export interface AutomationPlanRun {
  plan_run_id: string;
  plan_id: string;
  status: string;
  total_steps: number;
  completed_steps: number;
  current_step_id: string | null;
  output_summary: string | null;
  error_message: string | null;
  started_at_utc: string;
  finished_at_utc: string | null;
  duration_ms: number | null;
  steps: PlanStepExecution[];
}

export interface SchedulerStatus {
  daemon_running: boolean;
  paused: boolean;
  last_tick_utc: string | null;
  enabled_jobs_count: number;
}

interface AutomationConsoleViewProps {
  baseApi: string;
  authToken?: string | null;
}

const COMMON_TIMEZONES = [
  'UTC',
  'Asia/Kolkata',
  'America/New_York',
  'America/Los_Angeles',
  'Europe/London',
  'Europe/Berlin',
  'Asia/Tokyo',
  'Australia/Sydney',
];

export const AutomationConsoleView: React.FC<AutomationConsoleViewProps> = ({
  baseApi,
  authToken,
}) => {
  const [jobs, setJobs] = useState<AutomationJob[]>([]);
  const [runs, setRuns] = useState<AutomationRun[]>([]);
  const [plans, setPlans] = useState<AutomationPlan[]>([]);
  const [planRuns, setPlanRuns] = useState<AutomationPlanRun[]>([]);
  const [scheduler, setScheduler] = useState<SchedulerStatus | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<{ type: 'ok' | 'error'; message: string } | null>(null);

  const [activeTab, setActiveTab] = useState<'jobs' | 'planner' | 'history'>('jobs');
  const [searchQuery, setSearchQuery] = useState<string>('');
  const [statusFilter, setStatusFilter] = useState<'all' | 'enabled' | 'approval'>('all');

  // Task Planner UI states
  const [goalInput, setGoalInput] = useState<string>('');
  const [selectedPlan, setSelectedPlan] = useState<AutomationPlan | null>(null);
  const [clarificationAnswers, setClarificationAnswers] = useState<Record<string, string>>({});

  // Modal states
  const [createModalOpen, setCreateModalOpen] = useState<boolean>(false);
  const [editingJob, setEditingJob] = useState<AutomationJob | null>(null);
  const [selectedRunDetails, setSelectedRunDetails] = useState<AutomationRun | null>(null);
  const [pendingJobApproval, setPendingJobApproval] = useState<{
    job: AutomationJob;
    approval: ServerApproval;
  } | null>(null);

  // Job form states
  const [formName, setFormName] = useState<string>('');
  const [formDesc, setFormDesc] = useState<string>('');
  const [formWorkflow, setFormWorkflow] = useState<string>('system_health_check');
  const [formScheduleType, setFormScheduleType] = useState<'interval' | 'cron' | 'once'>('interval');
  const [formInterval, setFormInterval] = useState<number>(60);
  const [formCron, setFormCron] = useState<string>('0 * * * *');
  const [formTimezone, setFormTimezone] = useState<string>('UTC');
  const [formRunAtUtc, setFormRunAtUtc] = useState<string>('');
  const [formMisfirePolicy, setFormMisfirePolicy] = useState<'skip_expired' | 'coalesce_once'>('skip_expired');
  const [formEnabled, setFormEnabled] = useState<boolean>(true);
  const [formRequiresApproval, setFormRequiresApproval] = useState<boolean>(false);
  const [actionBusy, setActionBusy] = useState<boolean>(false);

  const getHeaders = useCallback((): HeadersInit => {
    const h: Record<string, string> = {
      'Content-Type': 'application/json',
    };
    if (authToken) {
      h['Authorization'] = `Bearer ${authToken}`;
    }
    return h;
  }, [authToken]);

  const loadAutomations = useCallback(async () => {
    setError(null);
    try {
      const [jobsRes, runsRes, plansRes, planRunsRes, schedRes] = await Promise.all([
        fetch(`${baseApi}/automation/jobs`, { headers: getHeaders(), credentials: 'include' }),
        fetch(`${baseApi}/automation/runs?limit=40`, { headers: getHeaders(), credentials: 'include' }),
        fetch(`${baseApi}/automation/plans?limit=15`, { headers: getHeaders(), credentials: 'include' }),
        fetch(`${baseApi}/automation/plan-runs?limit=15`, { headers: getHeaders(), credentials: 'include' }),
        fetch(`${baseApi}/automation/scheduler/status`, { headers: getHeaders(), credentials: 'include' }),
      ]);

      if (!jobsRes.ok) throw new Error(`Failed to load jobs: HTTP ${jobsRes.status}`);
      if (!runsRes.ok) throw new Error(`Failed to load history: HTTP ${runsRes.status}`);

      const jobsData = await jobsRes.json();
      const runsData = await runsRes.json();
      setJobs(jobsData.jobs || []);
      setRuns(runsData.runs || []);

      if (plansRes.ok) {
        const plansData = await plansRes.json();
        const loadedPlans: AutomationPlan[] = plansData.plans || [];
        setPlans(loadedPlans);
        if (selectedPlan) {
          const refreshed = loadedPlans.find((p) => p.plan_id === selectedPlan.plan_id);
          if (refreshed) setSelectedPlan(refreshed);
        }
      }
      if (planRunsRes.ok) {
        const prData = await planRunsRes.json();
        setPlanRuns(prData.plan_runs || []);
      }
      if (schedRes.ok) {
        setScheduler(await schedRes.json());
      }
    } catch (err: any) {
      setError(err?.message || 'Failed to load automation data.');
    } finally {
      setLoading(false);
    }
  }, [baseApi, getHeaders, selectedPlan]);

  useEffect(() => {
    void loadAutomations();
    const hasRunning = planRuns.some((r) => r.status === 'running') || jobs.some((j) => j.is_running);
    const timer = setInterval(() => {
      void loadAutomations();
    }, hasRunning ? 2500 : 12000);
    return () => clearInterval(timer);
  }, [loadAutomations, planRuns, jobs]);

  const handleToggleSchedulerPause = async () => {
    if (!scheduler) return;
    setActionBusy(true);
    setFeedback(null);
    try {
      const endpoint = scheduler.paused ? 'resume' : 'pause';
      const res = await fetch(`${baseApi}/automation/scheduler/${endpoint}`, {
        method: 'POST',
        headers: getHeaders(),
        credentials: 'include',
      });
      if (!res.ok) throw new Error(`Failed to ${endpoint} scheduler`);
      setScheduler(await res.json());
      setFeedback({
        type: 'ok',
        message: scheduler.paused ? 'Background automation scheduler resumed.' : 'Background automation scheduler paused.',
      });
    } catch (err: any) {
      setFeedback({ type: 'error', message: err?.message || 'Could not update scheduler state.' });
    } finally {
      setActionBusy(false);
    }
  };

  // Multi-Step Planner Actions
  const handleCreatePlan = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!goalInput.trim()) return;
    setActionBusy(true);
    setFeedback(null);
    try {
      const res = await fetch(`${baseApi}/automation/plans`, {
        method: 'POST',
        headers: getHeaders(),
        credentials: 'include',
        body: JSON.stringify({ goal: goalInput.trim() }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || `Failed to create plan: HTTP ${res.status}`);
      setSelectedPlan(data);
      setClarificationAnswers({});
      setGoalInput('');
      setActiveTab('planner');
      await loadAutomations();
    } catch (err: any) {
      setFeedback({ type: 'error', message: err?.message || 'Task planning failed.' });
    } finally {
      setActionBusy(false);
    }
  };

  const handleSubmitClarifications = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedPlan) return;
    setActionBusy(true);
    setFeedback(null);
    try {
      const res = await fetch(
        `${baseApi}/automation/plans/${encodeURIComponent(selectedPlan.plan_id)}/clarify`,
        {
          method: 'POST',
          headers: getHeaders(),
          credentials: 'include',
          body: JSON.stringify({ clarifications: clarificationAnswers }),
        }
      );
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || `Clarification failed: HTTP ${res.status}`);
      setSelectedPlan(data);
      setClarificationAnswers({});
      await loadAutomations();
    } catch (err: any) {
      setFeedback({ type: 'error', message: err?.message || 'Failed to apply clarifications.' });
    } finally {
      setActionBusy(false);
    }
  };

  const handleDecidePlanApproval = async (decision: 'approve' | 'reject') => {
    if (!selectedPlan?.approval) return;
    setActionBusy(true);
    setFeedback(null);
    try {
      const endpoint = decision === 'approve' ? 'approve' : 'reject';
      const payload =
        decision === 'approve'
          ? { expected_params_hash: selectedPlan.approval.params_hash }
          : { reason: 'Rejected in Automation Console.' };
      const res = await fetch(
        `${baseApi}/automation/approvals/${encodeURIComponent(selectedPlan.approval.approval_id)}/${endpoint}`,
        {
          method: 'POST',
          headers: getHeaders(),
          credentials: 'include',
          body: JSON.stringify(payload),
        }
      );
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || `Approval ${decision} failed.`);
      setFeedback({
        type: decision === 'approve' ? 'ok' : 'error',
        message:
          decision === 'approve'
            ? 'Server approval granted and cryptographically bound to exact step parameters.'
            : 'Plan execution approval rejected.',
      });
      await loadAutomations();
    } catch (err: any) {
      setFeedback({ type: 'error', message: err?.message || 'Approval update failed.' });
    } finally {
      setActionBusy(false);
    }
  };

  const handleExecutePlan = async () => {
    if (!selectedPlan) return;
    setActionBusy(true);
    setFeedback(null);
    try {
      const idempKey = `web_${selectedPlan.plan_id}_${Date.now()}`;
      const res = await fetch(
        `${baseApi}/automation/plans/${encodeURIComponent(selectedPlan.plan_id)}/execute`,
        {
          method: 'POST',
          headers: getHeaders(),
          credentials: 'include',
          body: JSON.stringify({
            approval_id: selectedPlan.approval_id,
            expected_params_hash: selectedPlan.params_hash,
            idempotency_key: idempKey,
          }),
        }
      );
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || `Execution failed: HTTP ${res.status}`);
      setFeedback({
        type: data.status === 'completed' ? 'ok' : 'error',
        message: data.output_summary || `Plan run status: ${data.status}`,
      });
      await loadAutomations();
    } catch (err: any) {
      setFeedback({ type: 'error', message: err?.message || 'Plan execution failed.' });
    } finally {
      setActionBusy(false);
    }
  };

  const handleCancelPlan = async (planId: string) => {
    setActionBusy(true);
    try {
      const res = await fetch(`${baseApi}/automation/plans/${encodeURIComponent(planId)}/cancel`, {
        method: 'POST',
        headers: getHeaders(),
        credentials: 'include',
      });
      if (!res.ok) throw new Error('Failed to cancel plan');
      setFeedback({ type: 'ok', message: 'Automation plan cancelled.' });
      await loadAutomations();
    } catch (err: any) {
      setFeedback({ type: 'error', message: err?.message || 'Cancel failed.' });
    } finally {
      setActionBusy(false);
    }
  };

  // Job CRUD & Server-Approved Run Handlers
  const handleCreateJob = async (e: React.FormEvent) => {
    e.preventDefault();
    setActionBusy(true);
    setFeedback(null);
    try {
      const res = await fetch(`${baseApi}/automation/jobs`, {
        method: 'POST',
        headers: getHeaders(),
        credentials: 'include',
        body: JSON.stringify({
          name: formName,
          description: formDesc,
          workflow_type: formWorkflow,
          schedule_type: formScheduleType,
          schedule_cron: formCron,
          schedule_interval_minutes: Number(formInterval),
          timezone: formTimezone,
          run_at_utc: formScheduleType === 'once' ? formRunAtUtc : null,
          misfire_policy: formMisfirePolicy,
          enabled: formEnabled,
          requires_approval: formRequiresApproval,
        }),
      });
      if (!res.ok) {
        const errJson = await res.json().catch(() => ({}));
        throw new Error(errJson.detail || `Failed to create job: HTTP ${res.status}`);
      }
      setFeedback({ type: 'ok', message: `Automation '${formName}' created (${formTimezone}).` });
      setCreateModalOpen(false);
      resetForm();
      await loadAutomations();
    } catch (err: any) {
      setFeedback({ type: 'error', message: err?.message || 'Failed to create job.' });
    } finally {
      setActionBusy(false);
    }
  };

  const handleUpdateJob = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!editingJob) return;
    setActionBusy(true);
    setFeedback(null);
    try {
      const res = await fetch(`${baseApi}/automation/jobs/${encodeURIComponent(editingJob.job_id)}`, {
        method: 'PATCH',
        headers: getHeaders(),
        credentials: 'include',
        body: JSON.stringify({
          name: formName,
          description: formDesc,
          schedule_type: formScheduleType,
          schedule_cron: formCron,
          schedule_interval_minutes: Number(formInterval),
          timezone: formTimezone,
          run_at_utc: formScheduleType === 'once' ? formRunAtUtc : null,
          misfire_policy: formMisfirePolicy,
          enabled: formEnabled,
          requires_approval: formRequiresApproval,
        }),
      });
      if (!res.ok) {
        const errJson = await res.json().catch(() => ({}));
        throw new Error(errJson.detail || `Failed to update job: HTTP ${res.status}`);
      }
      setFeedback({ type: 'ok', message: `Job '${formName}' updated cleanly.` });
      setEditingJob(null);
      resetForm();
      await loadAutomations();
    } catch (err: any) {
      setFeedback({ type: 'error', message: err?.message || 'Failed to update job.' });
    } finally {
      setActionBusy(false);
    }
  };

  const handleDeleteJob = async (job: AutomationJob) => {
    if (!confirm(`Are you sure you want to delete '${job.name}'?`)) return;
    setActionBusy(true);
    setFeedback(null);
    try {
      const res = await fetch(`${baseApi}/automation/jobs/${encodeURIComponent(job.job_id)}`, {
        method: 'DELETE',
        headers: getHeaders(),
        credentials: 'include',
      });
      if (!res.ok) {
        const errJson = await res.json().catch(() => ({}));
        throw new Error(errJson.detail || `Failed to delete job: HTTP ${res.status}`);
      }
      setFeedback({ type: 'ok', message: `Job '${job.name}' deleted.` });
      await loadAutomations();
    } catch (err: any) {
      setFeedback({ type: 'error', message: err?.message || 'Failed to delete job.' });
    } finally {
      setActionBusy(false);
    }
  };

  const handleToggleJobEnabled = async (job: AutomationJob) => {
    setActionBusy(true);
    try {
      const res = await fetch(`${baseApi}/automation/jobs/${encodeURIComponent(job.job_id)}`, {
        method: 'PATCH',
        headers: getHeaders(),
        credentials: 'include',
        body: JSON.stringify({ enabled: !job.enabled }),
      });
      if (!res.ok) throw new Error('Toggle failed');
      await loadAutomations();
    } catch (err: any) {
      setFeedback({ type: 'error', message: err?.message || 'Could not toggle job state.' });
    } finally {
      setActionBusy(false);
    }
  };

  const initiateJobRun = async (job: AutomationJob) => {
    if (job.requires_approval) {
      setActionBusy(true);
      setFeedback(null);
      try {
        const reqRes = await fetch(
          `${baseApi}/automation/jobs/${encodeURIComponent(job.job_id)}/request-approval`,
          {
            method: 'POST',
            headers: getHeaders(),
            credentials: 'include',
          }
        );
        const aprData = await reqRes.json().catch(() => ({}));
        if (!reqRes.ok) throw new Error(aprData.detail || 'Could not issue server approval.');
        setPendingJobApproval({ job, approval: aprData });
      } catch (err: any) {
        setFeedback({ type: 'error', message: err?.message || 'Approval request failed.' });
      } finally {
        setActionBusy(false);
      }
      return;
    }

    setActionBusy(true);
    setFeedback(null);
    try {
      const res = await fetch(`${baseApi}/automation/jobs/${encodeURIComponent(job.job_id)}/run`, {
        method: 'POST',
        headers: getHeaders(),
        credentials: 'include',
        body: JSON.stringify({ triggered_by: 'manual' }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || `Execution failed: HTTP ${res.status}`);
      setFeedback({
        type: data.status === 'succeeded' ? 'ok' : 'error',
        message: `Run finished: ${data.output_summary || data.status}`,
      });
      await loadAutomations();
    } catch (err: any) {
      setFeedback({ type: 'error', message: err?.message || 'Execution failed.' });
    } finally {
      setActionBusy(false);
    }
  };

  const authorizeAndRunGatedJob = async () => {
    if (!pendingJobApproval) return;
    const { job, approval } = pendingJobApproval;
    setActionBusy(true);
    setFeedback(null);
    try {
      const approveRes = await fetch(
        `${baseApi}/automation/approvals/${encodeURIComponent(approval.approval_id)}/approve`,
        {
          method: 'POST',
          headers: getHeaders(),
          credentials: 'include',
          body: JSON.stringify({ expected_params_hash: approval.params_hash }),
        }
      );
      const approved = await approveRes.json().catch(() => ({}));
      if (!approveRes.ok) throw new Error(approved.detail || 'Server approval failed.');

      const runRes = await fetch(`${baseApi}/automation/jobs/${encodeURIComponent(job.job_id)}/run`, {
        method: 'POST',
        headers: getHeaders(),
        credentials: 'include',
        body: JSON.stringify({
          approval_id: approval.approval_id,
          approval_token: approved.approval_token,
          expected_params_hash: approval.params_hash,
          triggered_by: 'manual',
        }),
      });
      const runData = await runRes.json().catch(() => ({}));
      if (!runRes.ok) throw new Error(runData.detail || 'Gated job execution failed.');

      setFeedback({
        type: runData.status === 'succeeded' ? 'ok' : 'error',
        message: `Authorized run finished: ${runData.output_summary || runData.status}`,
      });
      setPendingJobApproval(null);
      await loadAutomations();
    } catch (err: any) {
      setFeedback({ type: 'error', message: err?.message || 'Authorized execution failed.' });
    } finally {
      setActionBusy(false);
    }
  };

  const handleCancelRun = async (run: AutomationRun) => {
    setActionBusy(true);
    try {
      const res = await fetch(`${baseApi}/automation/runs/${encodeURIComponent(run.run_id)}/cancel`, {
        method: 'POST',
        headers: getHeaders(),
        credentials: 'include',
      });
      if (!res.ok) throw new Error('Cancel failed');
      setFeedback({ type: 'ok', message: `Run '${run.run_id}' cancelled.` });
      await loadAutomations();
    } catch (err: any) {
      setFeedback({ type: 'error', message: err?.message || 'Failed to cancel run.' });
    } finally {
      setActionBusy(false);
    }
  };

  const openEditModal = (job: AutomationJob) => {
    setEditingJob(job);
    setFormName(job.name);
    setFormDesc(job.description);
    setFormWorkflow(job.workflow_type);
    setFormScheduleType((job.schedule_type as any) || 'interval');
    setFormCron(job.schedule_cron || '0 * * * *');
    setFormInterval(job.schedule_interval_minutes);
    setFormTimezone(job.timezone || 'UTC');
    setFormRunAtUtc(job.run_at_utc || '');
    setFormMisfirePolicy((job.misfire_policy as any) || 'skip_expired');
    setFormEnabled(job.enabled);
    setFormRequiresApproval(job.requires_approval);
  };

  const resetForm = () => {
    setFormName('');
    setFormDesc('');
    setFormWorkflow('system_health_check');
    setFormScheduleType('interval');
    setFormCron('0 * * * *');
    setFormInterval(60);
    setFormTimezone('UTC');
    setFormRunAtUtc('');
    setFormMisfirePolicy('skip_expired');
    setFormEnabled(true);
    setFormRequiresApproval(false);
  };

  const filteredJobs = jobs.filter((job) => {
    const matchesSearch =
      job.name.toLowerCase().includes(searchQuery.toLowerCase()) ||
      job.description.toLowerCase().includes(searchQuery.toLowerCase()) ||
      job.workflow_type.toLowerCase().includes(searchQuery.toLowerCase());
    if (!matchesSearch) return false;
    if (statusFilter === 'enabled') return job.enabled;
    if (statusFilter === 'approval') return job.requires_approval;
    return true;
  });

  const totalJobs = jobs.length;
  const enabledJobs = jobs.filter((j) => j.enabled).length;
  const pendingApprovalCount = plans.filter((p) => p.status === 'awaiting_approval').length;
  const totalRuns = runs.length;
  const latestPlanRun = selectedPlan
    ? planRuns.find((pr) => pr.plan_id === selectedPlan.plan_id) || null
    : planRuns[0] || null;

  return (
    <div className="automation-console-page">
      {/* Top Header */}
      <div className="welcome-row">
        <div>
          <div className="eyebrow">
            <Activity size={15} /> PROACTIVE AGENT &amp; AUTONOMOUS PLANNER
          </div>
          <h1>Automation Console</h1>
          <p className="page-description">
            Plan multi-step tasks, enforce cryptographic parameter-bound approvals, and manage timezone-aware workflows.
          </p>
        </div>
        <div className="automation-header-actions">
          {scheduler && (
            <button
              type="button"
              className="action-btn-sm action-btn-secondary"
              onClick={() => void handleToggleSchedulerPause()}
              disabled={actionBusy}
              title={scheduler.paused ? 'Resume background scheduler' : 'Pause background scheduler'}
            >
              {scheduler.paused ? <Play size={14} color="#34d399" /> : <Pause size={14} color="#fbbf24" />}
              {scheduler.paused ? 'Resume Scheduler' : 'Pause Scheduler'}
            </button>
          )}
          <button
            type="button"
            className="action-btn-sm action-btn-secondary"
            onClick={() => void loadAutomations()}
            disabled={loading || actionBusy}
            title="Refresh automations"
          >
            <RefreshCw size={14} className={loading ? 'animate-spin' : ''} /> Refresh
          </button>
          <button
            type="button"
            className="action-btn-sm action-btn-primary"
            onClick={() => {
              resetForm();
              setCreateModalOpen(true);
            }}
          >
            <Plus size={14} /> New Automation
          </button>
        </div>
      </div>

      {feedback && (
        <div
          className="history-error"
          style={{
            background: feedback.type === 'ok' ? 'rgba(16, 185, 129, 0.15)' : 'rgba(239, 68, 68, 0.15)',
            borderColor: feedback.type === 'ok' ? '#10b981' : '#ef4444',
            color: feedback.type === 'ok' ? '#6ee7b7' : '#fca5a5',
          }}
        >
          <span>
            {feedback.type === 'ok' ? <CheckCircle2 size={16} /> : <AlertCircle size={16} />}
            {feedback.message}
          </span>
          <button type="button" onClick={() => setFeedback(null)} className="icon-button">
            <X size={14} />
          </button>
        </div>
      )}

      {error && (
        <div className="history-error">
          <span>
            <AlertCircle size={16} /> {error}
          </span>
          <button type="button" onClick={() => setError(null)} className="icon-button">
            <X size={14} />
          </button>
        </div>
      )}

      {/* Metric summary strip */}
      <div className="automation-summary-strip">
        <div className="automation-stat-card">
          <span className="automation-stat-label">Scheduled Workflows</span>
          <strong className="automation-stat-value">
            {enabledJobs}/{totalJobs}
          </strong>
        </div>
        <div className="automation-stat-card">
          <span className="automation-stat-label">Scheduler State</span>
          <strong
            className="automation-stat-value"
            style={{ color: scheduler?.paused ? '#fbbf24' : scheduler?.daemon_running ? '#34d399' : '#8fa2c1' }}
          >
            {scheduler?.paused ? 'Paused' : scheduler?.daemon_running ? 'Active' : 'Idle'}
          </strong>
        </div>
        <div className="automation-stat-card">
          <span className="automation-stat-label">Pending Consent</span>
          <strong className="automation-stat-value" style={{ color: pendingApprovalCount > 0 ? '#fbbf24' : '#818cf8' }}>
            {pendingApprovalCount}
          </strong>
        </div>
        <div className="automation-stat-card">
          <span className="automation-stat-label">Execution Logs</span>
          <strong className="automation-stat-value">{totalRuns}</strong>
        </div>
      </div>

      {/* Navigation bar */}
      <div className="automation-controls-bar">
        <div className="automation-tabs-group">
          <button
            type="button"
            className={`automation-tab-btn ${activeTab === 'jobs' ? 'active' : ''}`}
            onClick={() => setActiveTab('jobs')}
          >
            <Layers size={14} style={{ display: 'inline', marginRight: 6 }} /> Workflows ({totalJobs})
          </button>
          <button
            type="button"
            className={`automation-tab-btn ${activeTab === 'planner' ? 'active' : ''}`}
            onClick={() => setActiveTab('planner')}
          >
            <Sparkles size={14} style={{ display: 'inline', marginRight: 6 }} /> AI Task Planner ({plans.length})
          </button>
          <button
            type="button"
            className={`automation-tab-btn ${activeTab === 'history' ? 'active' : ''}`}
            onClick={() => setActiveTab('history')}
          >
            <Clock size={14} style={{ display: 'inline', marginRight: 6 }} /> Execution History ({totalRuns})
          </button>
        </div>

        {activeTab === 'jobs' && (
          <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
            <div className="automation-search-box">
              <Search size={15} color="#8fa2c1" />
              <input
                type="text"
                placeholder="Search workflows..."
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
              />
              {searchQuery && (
                <button type="button" onClick={() => setSearchQuery('')} className="icon-button">
                  <X size={12} />
                </button>
              )}
            </div>
            <div className="automation-tabs-group">
              <button
                type="button"
                className={`automation-tab-btn ${statusFilter === 'all' ? 'active' : ''}`}
                onClick={() => setStatusFilter('all')}
              >
                All
              </button>
              <button
                type="button"
                className={`automation-tab-btn ${statusFilter === 'enabled' ? 'active' : ''}`}
                onClick={() => setStatusFilter('enabled')}
              >
                Enabled
              </button>
              <button
                type="button"
                className={`automation-tab-btn ${statusFilter === 'approval' ? 'active' : ''}`}
                onClick={() => setStatusFilter('approval')}
              >
                Gated
              </button>
            </div>
          </div>
        )}
      </div>

      {/* Main Content Area */}
      {activeTab === 'planner' ? (
        <div style={{ display: 'grid', gap: 18 }}>
          {/* NL Goal Planner Box */}
          <form onSubmit={handleCreatePlan} className="automation-job-card" style={{ padding: 18 }}>
            <h3 className="automation-job-title" style={{ marginBottom: 6 }}>
              Multi-Step Task Planner (English / Hindi / Hinglish)
            </h3>
            <p className="automation-job-desc" style={{ marginBottom: 12 }}>
              Describe a goal. NEXORA generates a schema-validated, dependency-ordered plan with explicit consent checks.
            </p>
            <div style={{ display: 'flex', gap: 10 }}>
              <input
                type="text"
                value={goalInput}
                onChange={(e) => setGoalInput(e.target.value)}
                placeholder="e.g. Run system health check and daily briefing, or create note summary.md"
                style={{
                  flex: 1,
                  padding: '10px 14px',
                  borderRadius: 8,
                  background: '#0a101f',
                  border: '1px solid #263857',
                  color: '#e8efff',
                }}
              />
              <button type="submit" className="action-btn-sm action-btn-primary" disabled={actionBusy || !goalInput.trim()}>
                <Sparkles size={14} /> Plan Task
              </button>
            </div>
          </form>

          {/* Selected Plan Inspection / Clarification / Approval / Progress */}
          {selectedPlan && (
            <div className="automation-job-card" style={{ padding: 20, display: 'grid', gap: 14 }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: 12 }}>
                <div>
                  <h3 className="automation-job-title">{selectedPlan.goal}</h3>
                  <p className="automation-job-desc">{selectedPlan.summary}</p>
                </div>
                <span className={`status-badge ${selectedPlan.status}`}>{selectedPlan.status}</span>
              </div>

              {/* Clarification Prompt Flow */}
              {selectedPlan.status === 'needs_clarification' && selectedPlan.clarification_questions.length > 0 && (
                <form
                  onSubmit={handleSubmitClarifications}
                  style={{
                    padding: 14,
                    borderRadius: 8,
                    background: 'rgba(245, 158, 11, 0.08)',
                    border: '1px solid rgba(245, 158, 11, 0.35)',
                    display: 'grid',
                    gap: 10,
                  }}
                >
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8, color: '#fbbf24', fontWeight: 600 }}>
                    <HelpCircle size={16} /> Clarification Required Before Execution
                  </div>
                  {selectedPlan.clarification_questions.map((q) => (
                    <div key={q.field}>
                      <label style={{ display: 'block', fontSize: 12, marginBottom: 4, color: '#e2e8f0' }}>
                        {q.question}
                      </label>
                      {q.options && q.options.length > 0 ? (
                        <select
                          value={clarificationAnswers[q.field] || ''}
                          onChange={(e) =>
                            setClarificationAnswers((prev) => ({ ...prev, [q.field]: e.target.value }))
                          }
                          required
                          style={{
                            width: '100%',
                            padding: '8px 10px',
                            borderRadius: 6,
                            background: '#0a101f',
                            border: '1px solid #263857',
                            color: '#e8efff',
                          }}
                        >
                          <option value="">Select an option...</option>
                          {q.options.map((opt) => (
                            <option key={opt} value={opt}>
                              {opt}
                            </option>
                          ))}
                        </select>
                      ) : (
                        <input
                          type="text"
                          required
                          placeholder={q.placeholder || ''}
                          value={clarificationAnswers[q.field] || ''}
                          onChange={(e) =>
                            setClarificationAnswers((prev) => ({ ...prev, [q.field]: e.target.value }))
                          }
                          style={{
                            width: '100%',
                            padding: '8px 10px',
                            borderRadius: 6,
                            background: '#0a101f',
                            border: '1px solid #263857',
                            color: '#e8efff',
                          }}
                        />
                      )}
                    </div>
                  ))}
                  <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
                    <button
                      type="button"
                      className="action-btn-sm action-btn-secondary"
                      onClick={() => void handleCancelPlan(selectedPlan.plan_id)}
                    >
                      Cancel Plan
                    </button>
                    <button type="submit" className="action-btn-sm action-btn-primary" disabled={actionBusy}>
                      Submit Details
                    </button>
                  </div>
                </form>
              )}

              {/* Structured Steps DAG */}
              {selectedPlan.steps.length > 0 && (
                <div style={{ display: 'grid', gap: 8 }}>
                  {selectedPlan.steps.map((step, i) => (
                    <div
                      key={step.step_id}
                      style={{
                        padding: 10,
                        borderRadius: 8,
                        background: '#0b1222',
                        border: '1px solid #1e2d48',
                        display: 'flex',
                        justifyContent: 'space-between',
                        alignItems: 'center',
                        gap: 10,
                      }}
                    >
                      <div>
                        <div style={{ fontSize: 13, fontWeight: 600 }}>
                          {i + 1}. {step.title}{' '}
                          <code style={{ fontSize: 11, color: '#93c5fd' }}>({step.step_type})</code>
                        </div>
                        <div style={{ fontSize: 11, color: '#8fa2c1', marginTop: 2 }}>
                          Platform: {step.target_platform}
                          {step.depends_on.length > 0 ? ` • Depends on: ${step.depends_on.join(', ')}` : ''}
                          {Object.keys(step.params).length > 0 ? ` • Params: ${JSON.stringify(step.params)}` : ''}
                        </div>
                      </div>
                      {step.requires_approval && (
                        <span className="status-badge approval">
                          <ShieldAlert size={11} /> Gated
                        </span>
                      )}
                    </div>
                  ))}
                </div>
              )}

              {/* Cryptographic Server Approval Banner */}
              {selectedPlan.approval && selectedPlan.approval.status === 'pending' && (
                <div
                  style={{
                    padding: 14,
                    borderRadius: 8,
                    background: 'rgba(251, 191, 36, 0.08)',
                    border: '1px solid rgba(251, 191, 36, 0.35)',
                    display: 'grid',
                    gap: 8,
                  }}
                >
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8, color: '#fbbf24', fontWeight: 600 }}>
                    <ShieldAlert size={16} /> Server-Side Approval Required
                  </div>
                  <div style={{ fontSize: 12, color: '#d1d5db' }}>
                    {selectedPlan.approval.action_summary}
                  </div>
                  <div style={{ fontSize: 11, color: '#94a3b8', display: 'flex', flexWrap: 'wrap', gap: 12 }}>
                    <span>Scopes: {selectedPlan.approval.required_scopes.join(', ')}</span>
                    <span>Param Digest: <code>{selectedPlan.approval.params_hash.slice(0, 16)}...</code></span>
                    <span>Expires: {new Date(selectedPlan.approval.expires_at_utc).toLocaleTimeString()}</span>
                  </div>
                  <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
                    <button
                      type="button"
                      className="action-btn-sm action-btn-secondary"
                      onClick={() => void handleDecidePlanApproval('reject')}
                      disabled={actionBusy}
                    >
                      Deny / Reject
                    </button>
                    <button
                      type="button"
                      className="action-btn-sm action-btn-primary"
                      onClick={() => void handleDecidePlanApproval('approve')}
                      disabled={actionBusy}
                    >
                      <ShieldCheck size={14} /> Approve Action Parameters
                    </button>
                  </div>
                </div>
              )}

              {/* Execute / Cancel Controls */}
              <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 10 }}>
                {selectedPlan.status === 'running' && (
                  <button
                    type="button"
                    className="action-btn-sm action-btn-danger"
                    onClick={() => void handleCancelPlan(selectedPlan.plan_id)}
                    disabled={actionBusy}
                  >
                    <StopCircle size={14} /> Cancel Running Plan
                  </button>
                )}
                {(selectedPlan.status === 'ready' || selectedPlan.status === 'approved') && (
                  <button
                    type="button"
                    className="action-btn-sm action-btn-primary"
                    onClick={() => void handleExecutePlan()}
                    disabled={actionBusy}
                  >
                    <Play size={14} /> Execute Approved Plan
                  </button>
                )}
              </div>

              {/* Live Step Execution Progress */}
              {latestPlanRun && latestPlanRun.plan_id === selectedPlan.plan_id && (
                <div style={{ borderTop: '1px solid #1e2d48', paddingTop: 12, display: 'grid', gap: 8 }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 12 }}>
                    <strong>
                      Execution Progress: {latestPlanRun.completed_steps}/{latestPlanRun.total_steps} steps
                    </strong>
                    <span className={`status-badge ${latestPlanRun.status}`}>{latestPlanRun.status}</span>
                  </div>
                  {latestPlanRun.steps.map((se) => (
                    <div
                      key={se.step_id}
                      style={{ fontSize: 12, display: 'flex', justifyContent: 'space-between', color: '#cbd5e1' }}
                    >
                      <span>
                        {se.step_order + 1}. {se.step_id} ({se.step_type})
                      </span>
                      <span>
                        {se.status}
                        {se.error_message ? ` — ${se.error_message}` : se.output_summary ? ` — ${se.output_summary}` : ''}
                      </span>
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}

          {/* Recent Plans List */}
          <div className="automation-jobs-grid">
            {plans.map((p) => (
              <div
                key={p.plan_id}
                className="automation-job-card"
                style={{ cursor: 'pointer', borderColor: selectedPlan?.plan_id === p.plan_id ? '#818cf8' : undefined }}
                onClick={() => setSelectedPlan(p)}
              >
                <div className="automation-job-header">
                  <div className="automation-job-meta">
                    <h3 className="automation-job-title">{p.goal}</h3>
                    <p className="automation-job-desc">{p.summary}</p>
                  </div>
                  <span className={`status-badge ${p.status}`}>{p.status}</span>
                </div>
                <div className="automation-job-badges">
                  <span className="meta-unboxed-tag">{p.steps.length} step(s)</span>
                  <span className="meta-unboxed-tag">Lang: {p.detected_language}</span>
                  {p.requires_approval && (
                    <span className="status-badge approval">
                      <ShieldAlert size={11} /> Consent Required
                    </span>
                  )}
                </div>
              </div>
            ))}
          </div>
        </div>
      ) : activeTab === 'jobs' ? (
        <div className="automation-jobs-grid">
          {filteredJobs.length === 0 ? (
            <div className="chat-empty" style={{ gridColumn: '1 / -1', padding: 40 }}>
              <Layers size={36} />
              <h2>No automation jobs match your filter</h2>
              <p>Create a new workflow or change your search criteria above.</p>
            </div>
          ) : (
            filteredJobs.map((job) => (
              <div key={job.job_id} className="automation-job-card">
                <div className="automation-job-header">
                  <div className="automation-job-meta">
                    <h3 className="automation-job-title">{job.name}</h3>
                    <p className="automation-job-desc">{job.description}</p>
                  </div>
                  <button
                    type="button"
                    className="icon-button"
                    title={job.enabled ? 'Pause automation' : 'Enable automation'}
                    onClick={() => void handleToggleJobEnabled(job)}
                    disabled={actionBusy}
                  >
                    {job.enabled ? <Pause size={17} color="#34d399" /> : <Play size={17} color="#8fa2c1" />}
                  </button>
                </div>

                <div className="automation-job-badges">
                  <span className="meta-unboxed-tag">
                    <code>{job.workflow_type}</code>
                  </span>
                  <span className="meta-unboxed-tag">
                    <Clock size={12} />{' '}
                    {job.schedule_type === 'cron'
                      ? `Cron: ${job.schedule_cron}`
                      : job.schedule_type === 'once'
                      ? 'One-shot'
                      : `Every ${job.schedule_interval_minutes}m`}
                  </span>
                  <span className="meta-unboxed-tag">
                    <Globe size={12} /> {job.timezone || 'UTC'}
                  </span>
                  {job.requires_approval && (
                    <span className="status-badge approval">
                      <ShieldAlert size={12} /> Server Approval Required
                    </span>
                  )}
                  {job.last_run_status && (
                    <span className={`status-badge ${job.last_run_status}`}>
                      {job.last_run_status === 'succeeded' && <CheckCircle2 size={12} />}
                      {job.last_run_status === 'failed' && <AlertCircle size={12} />}
                      {job.last_run_status === 'running' && <Activity size={12} />}
                      Last: {job.last_run_status}
                      {job.last_run_duration_ms ? ` (${job.last_run_duration_ms}ms)` : ''}
                    </span>
                  )}
                </div>

                <div className="automation-job-footer">
                  <div className="meta-unboxed-tag" style={{ fontSize: 10 }}>
                    {job.next_run_at_utc ? (
                      <span>Next: {new Date(job.next_run_at_utc).toLocaleTimeString()}</span>
                    ) : (
                      <span>Paused</span>
                    )}
                  </div>
                  <div className="automation-card-actions">
                    <button
                      type="button"
                      className="action-btn-sm action-btn-secondary"
                      onClick={() => openEditModal(job)}
                      disabled={actionBusy}
                      title="Edit job"
                    >
                      <Edit2 size={13} /> Edit
                    </button>
                    <button
                      type="button"
                      className="action-btn-sm action-btn-primary"
                      onClick={() => void initiateJobRun(job)}
                      disabled={actionBusy || job.is_running}
                      title="Run immediately"
                    >
                      <Play size={13} /> {job.is_running ? 'Running...' : 'Run Now'}
                    </button>
                    <button
                      type="button"
                      className="icon-button delete-icon"
                      onClick={() => void handleDeleteJob(job)}
                      disabled={actionBusy || job.is_running}
                      title="Delete job"
                    >
                      <Trash2 size={14} />
                    </button>
                  </div>
                </div>
              </div>
            ))
          )}
        </div>
      ) : (
        <div className="automation-table-container">
          <table className="automation-data-table">
            <thead>
              <tr>
                <th>Run ID</th>
                <th>Workflow</th>
                <th>Triggered By</th>
                <th>Status</th>
                <th>Started (UTC)</th>
                <th>Duration</th>
                <th>Output Summary</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>
              {runs.length === 0 ? (
                <tr>
                  <td colSpan={8} style={{ textAlign: 'center', padding: 32, color: '#8fa2c1' }}>
                    No execution history recorded yet. Click &quot;Run Now&quot; on any workflow to execute.
                  </td>
                </tr>
              ) : (
                runs.map((run) => (
                  <tr key={run.run_id}>
                    <td>
                      <code>{run.run_id.slice(0, 14)}</code>
                    </td>
                    <td>
                      <strong>{run.workflow_type}</strong>
                    </td>
                    <td>{run.triggered_by}</td>
                    <td>
                      <span className={`status-badge ${run.status}`}>{run.status}</span>
                    </td>
                    <td className="tabular-nums">{new Date(run.started_at_utc).toLocaleTimeString()}</td>
                    <td className="tabular-nums">{run.duration_ms ? `${run.duration_ms}ms` : '—'}</td>
                    <td style={{ maxWidth: 300, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                      {run.error_message ? (
                        <span style={{ color: '#f87171' }}>{run.error_message}</span>
                      ) : (
                        run.output_summary || 'Completed'
                      )}
                    </td>
                    <td>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                        <button
                          type="button"
                          className="action-btn-sm action-btn-secondary"
                          onClick={() => setSelectedRunDetails(run)}
                          title="View output details"
                        >
                          <FileText size={12} /> Details
                        </button>
                        {run.status === 'running' && (
                          <button
                            type="button"
                            className="action-btn-sm action-btn-danger"
                            onClick={() => void handleCancelRun(run)}
                            title="Cancel in-progress run"
                          >
                            <StopCircle size={12} /> Cancel
                          </button>
                        )}
                      </div>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      )}

      {/* Create / Edit Modal */}
      {(createModalOpen || editingJob) && (
        <div className="mobile-overlay" style={{ display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
          <div className="feature-panel" style={{ width: 540, maxWidth: '92vw', padding: 24, zIndex: 100 }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 16 }}>
              <h2 style={{ margin: 0, fontSize: 18 }}>
                {editingJob ? 'Edit Automation Workflow' : 'Create New Automation'}
              </h2>
              <button
                type="button"
                className="icon-button"
                onClick={() => {
                  setCreateModalOpen(false);
                  setEditingJob(null);
                }}
              >
                <X size={18} />
              </button>
            </div>

            <form onSubmit={editingJob ? handleUpdateJob : handleCreateJob} style={{ display: 'grid', gap: 12 }}>
              <div>
                <label style={{ display: 'block', fontSize: 12, marginBottom: 4, color: '#8fa2c1' }}>Workflow Name</label>
                <input
                  type="text"
                  required
                  value={formName}
                  onChange={(e) => setFormName(e.target.value)}
                  placeholder="e.g., Morning Health Prober"
                  style={{ width: '100%', padding: '8px 12px', borderRadius: 8, background: '#0a101f', border: '1px solid #263857', color: '#e8efff' }}
                />
              </div>

              <div>
                <label style={{ display: 'block', fontSize: 12, marginBottom: 4, color: '#8fa2c1' }}>Description</label>
                <textarea
                  value={formDesc}
                  onChange={(e) => setFormDesc(e.target.value)}
                  rows={2}
                  style={{ width: '100%', padding: '8px 12px', borderRadius: 8, background: '#0a101f', border: '1px solid #263857', color: '#e8efff' }}
                />
              </div>

              {!editingJob && (
                <div>
                  <label style={{ display: 'block', fontSize: 12, marginBottom: 4, color: '#8fa2c1' }}>Workflow Action</label>
                  <select
                    value={formWorkflow}
                    onChange={(e) => setFormWorkflow(e.target.value)}
                    style={{ width: '100%', padding: '8px 12px', borderRadius: 8, background: '#0a101f', border: '1px solid #263857', color: '#e8efff' }}
                  >
                    <option value="system_health_check">System &amp; Security Health Check</option>
                    <option value="daily_briefing">Morning Intelligence Briefing</option>
                    <option value="task_followup">Task Velocity &amp; Milestone Audit</option>
                    <option value="memory_digest">Conversational Memory Digest</option>
                    <option value="workspace_sync">Approved Desktop Workspace Sync</option>
                  </select>
                </div>
              )}

              <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 10 }}>
                <div>
                  <label style={{ display: 'block', fontSize: 12, marginBottom: 4, color: '#8fa2c1' }}>Schedule Type</label>
                  <select
                    value={formScheduleType}
                    onChange={(e) => setFormScheduleType(e.target.value as any)}
                    style={{ width: '100%', padding: '8px 12px', borderRadius: 8, background: '#0a101f', border: '1px solid #263857', color: '#e8efff' }}
                  >
                    <option value="interval">Interval</option>
                    <option value="cron">Cron (5-field)</option>
                    <option value="once">One-Shot</option>
                  </select>
                </div>

                <div>
                  <label style={{ display: 'block', fontSize: 12, marginBottom: 4, color: '#8fa2c1' }}>IANA Timezone</label>
                  <select
                    value={formTimezone}
                    onChange={(e) => setFormTimezone(e.target.value)}
                    style={{ width: '100%', padding: '8px 12px', borderRadius: 8, background: '#0a101f', border: '1px solid #263857', color: '#e8efff' }}
                  >
                    {COMMON_TIMEZONES.map((tz) => (
                      <option key={tz} value={tz}>
                        {tz}
                      </option>
                    ))}
                  </select>
                </div>
              </div>

              {formScheduleType === 'interval' ? (
                <div>
                  <label style={{ display: 'block', fontSize: 12, marginBottom: 4, color: '#8fa2c1' }}>Execution Interval (minutes)</label>
                  <input
                    type="number"
                    min={1}
                    max={43200}
                    value={formInterval}
                    onChange={(e) => setFormInterval(Number(e.target.value))}
                    style={{ width: '100%', padding: '8px 12px', borderRadius: 8, background: '#0a101f', border: '1px solid #263857', color: '#e8efff' }}
                  />
                </div>
              ) : formScheduleType === 'cron' ? (
                <div>
                  <label style={{ display: 'block', fontSize: 12, marginBottom: 4, color: '#8fa2c1' }}>Cron Expression (min hour dom mon dow)</label>
                  <input
                    type="text"
                    value={formCron}
                    onChange={(e) => setFormCron(e.target.value)}
                    placeholder="0 8 * * 1-5"
                    style={{ width: '100%', padding: '8px 12px', borderRadius: 8, background: '#0a101f', border: '1px solid #263857', color: '#e8efff' }}
                  />
                </div>
              ) : (
                <div>
                  <label style={{ display: 'block', fontSize: 12, marginBottom: 4, color: '#8fa2c1' }}>Run At (UTC ISO timestamp)</label>
                  <input
                    type="text"
                    value={formRunAtUtc}
                    onChange={(e) => setFormRunAtUtc(e.target.value)}
                    placeholder="2026-12-09T08:00:00Z"
                    style={{ width: '100%', padding: '8px 12px', borderRadius: 8, background: '#0a101f', border: '1px solid #263857', color: '#e8efff' }}
                  />
                </div>
              )}

              <div>
                <label style={{ display: 'block', fontSize: 12, marginBottom: 4, color: '#8fa2c1' }}>Misfire Recovery Policy</label>
                <select
                  value={formMisfirePolicy}
                  onChange={(e) => setFormMisfirePolicy(e.target.value as any)}
                  style={{ width: '100%', padding: '8px 12px', borderRadius: 8, background: '#0a101f', border: '1px solid #263857', color: '#e8efff' }}
                >
                  <option value="skip_expired">Skip Expired Windows (No Burst Catch-Up)</option>
                  <option value="coalesce_once">Coalesce Once Within Recovery</option>
                </select>
              </div>

              <div style={{ display: 'flex', flexDirection: 'column', gap: 8, marginTop: 4 }}>
                <label style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 13, cursor: 'pointer' }}>
                  <input type="checkbox" checked={formEnabled} onChange={(e) => setFormEnabled(e.target.checked)} />
                  Enable automated recurring schedule
                </label>

                <label style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 13, cursor: 'pointer' }}>
                  <input type="checkbox" checked={formRequiresApproval} onChange={(e) => setFormRequiresApproval(e.target.checked)} />
                  Require parameter-bound server approval before execution
                </label>
              </div>

              <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 10, marginTop: 10 }}>
                <button
                  type="button"
                  className="action-btn-sm action-btn-secondary"
                  onClick={() => {
                    setCreateModalOpen(false);
                    setEditingJob(null);
                  }}
                >
                  Cancel
                </button>
                <button type="submit" className="action-btn-sm action-btn-primary" disabled={actionBusy}>
                  {editingJob ? 'Save Changes' : 'Create Automation'}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* Server-Side Parameter-Bound Human Approval Confirmation Dialog */}
      {pendingJobApproval && (
        <div className="mobile-overlay" style={{ display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
          <div className="feature-panel" style={{ width: 490, maxWidth: '92vw', padding: 24, zIndex: 100 }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 12, color: '#fbbf24', marginBottom: 12 }}>
              <ShieldAlert size={28} />
              <h2 style={{ margin: 0, fontSize: 17, color: '#fef3c7' }}>Parameter-Bound Approval Required</h2>
            </div>
            <p style={{ fontSize: 13, color: '#d1d5db', lineHeight: 1.5 }}>
              {pendingJobApproval.approval.action_summary}
            </p>
            <div className="dev-log-viewer" style={{ fontSize: 11, marginBottom: 12, padding: 10 }}>
              <div>Approval ID: <code>{pendingJobApproval.approval.approval_id}</code></div>
              <div>Scopes: <code>{pendingJobApproval.approval.required_scopes.join(', ')}</code></div>
              <div>Param Hash: <code>{pendingJobApproval.approval.params_hash.slice(0, 24)}...</code></div>
              <div>Expires: {new Date(pendingJobApproval.approval.expires_at_utc).toLocaleTimeString()}</div>
            </div>
            <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 10, marginTop: 16 }}>
              <button
                type="button"
                className="action-btn-sm action-btn-secondary"
                onClick={() => setPendingJobApproval(null)}
                disabled={actionBusy}
              >
                Deny / Cancel
              </button>
              <button
                type="button"
                className="action-btn-sm action-btn-primary"
                onClick={() => void authorizeAndRunGatedJob()}
                disabled={actionBusy}
              >
                Authorize &amp; Execute
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Run Details Modal */}
      {selectedRunDetails && (
        <div className="mobile-overlay" style={{ display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
          <div className="feature-panel" style={{ width: 620, maxWidth: '92vw', padding: 24, zIndex: 100 }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 14 }}>
              <h2 style={{ margin: 0, fontSize: 16 }}>Run Details — {selectedRunDetails.run_id}</h2>
              <button type="button" className="icon-button" onClick={() => setSelectedRunDetails(null)}>
                <X size={18} />
              </button>
            </div>
            <div style={{ display: 'flex', gap: 10, marginBottom: 14 }}>
              <span className={`status-badge ${selectedRunDetails.status}`}>{selectedRunDetails.status}</span>
              <span className="meta-unboxed-tag">Workflow: {selectedRunDetails.workflow_type}</span>
              <span className="meta-unboxed-tag">Duration: {selectedRunDetails.duration_ms || 0}ms</span>
            </div>
            <div className="dev-log-viewer" style={{ maxHeight: 340 }}>
              <pre style={{ margin: 0, whiteSpace: 'pre-wrap', wordBreak: 'break-word' }}>
                {JSON.stringify(selectedRunDetails.output_details, null, 2)}
              </pre>
            </div>
            <div style={{ display: 'flex', justifyContent: 'flex-end', marginTop: 14 }}>
              <button
                type="button"
                className="action-btn-sm action-btn-secondary"
                onClick={() => setSelectedRunDetails(null)}
              >
                Close
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
