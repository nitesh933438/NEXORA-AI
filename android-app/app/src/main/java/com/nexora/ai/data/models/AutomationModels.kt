package com.nexora.ai.data.models

import com.google.gson.annotations.SerializedName

data class SchedulerStatusDto(
    @SerializedName("daemon_running") val running: Boolean = false,
    @SerializedName("paused") val paused: Boolean = false,
    @SerializedName("leader_lock_held") val isLeader: Boolean = false,
    @SerializedName("worker_id") val instanceId: String? = null,
    @SerializedName("last_tick_utc") val lastTickUtc: String? = null,
    @SerializedName("enabled_jobs_count") val enabledJobsCount: Int = 0,
    @SerializedName("recorded_slots_count") val recordedSlotsCount: Int = 0,
    @SerializedName("last_error") val lastError: String? = null
)

data class AutomationJobDto(
    @SerializedName("job_id") val jobId: String,
    @SerializedName("name") val name: String,
    @SerializedName("description") val description: String = "",
    @SerializedName("workflow_type") val workflowType: String,
    @SerializedName("schedule_cron") val scheduleCron: String? = null,
    @SerializedName("schedule_interval_minutes") val scheduleIntervalMinutes: Int = 60,
    @SerializedName("schedule_type") val scheduleType: String = "interval",
    @SerializedName("timezone") val timezone: String = "UTC",
    @SerializedName("run_at_utc") val runAtUtc: String? = null,
    @SerializedName("misfire_policy") val misfirePolicy: String = "skip_expired",
    @SerializedName("enabled") val enabled: Boolean = true,
    @SerializedName("requires_approval") val requiresApproval: Boolean = false,
    @SerializedName("last_run_at_utc") val lastRunAtUtc: String? = null,
    @SerializedName("last_run_status") val lastRunStatus: String? = null,
    @SerializedName("last_run_duration_ms") val lastRunDurationMs: Int? = null,
    @SerializedName("next_run_at_utc") val nextRunAtUtc: String? = null,
    @SerializedName("consecutive_failures") val consecutiveFailures: Int = 0,
    @SerializedName("last_error_at_utc") val lastErrorAtUtc: String? = null,
    @SerializedName("created_at_utc") val createdAtUtc: String? = null,
    @SerializedName("updated_at_utc") val updatedAtUtc: String? = null
)

data class AutomationRunDto(
    @SerializedName("run_id") val runId: String,
    @SerializedName("job_id") val jobId: String,
    @SerializedName("workflow_type") val workflowType: String,
    @SerializedName("triggered_by") val triggeredBy: String,
    @SerializedName("status") val status: String,
    @SerializedName("started_at_utc") val startedAtUtc: String,
    @SerializedName("finished_at_utc") val finishedAtUtc: String? = null,
    @SerializedName("duration_ms") val durationMs: Int? = null,
    @SerializedName("output_summary") val outputSummary: String? = null,
    @SerializedName("error_message") val errorMessage: String? = null
)

data class PlanStepDto(
    @SerializedName("step_id") val stepId: String,
    @SerializedName("step_type") val stepType: String,
    @SerializedName("title") val title: String = "",
    @SerializedName("description") val description: String = "",
    @SerializedName("target_platform") val targetPlatform: String = "backend",
    @SerializedName("params") val params: Map<String, Any?> = emptyMap(),
    @SerializedName("depends_on") val dependsOn: List<String> = emptyList(),
    @SerializedName("required_scopes") val requiredScopes: List<String> = emptyList(),
    @SerializedName("requires_approval") val requiresApproval: Boolean = false,
    @SerializedName("timeout_seconds") val timeoutSeconds: Double = 20.0,
    @SerializedName("max_retries") val maxRetries: Int = 1
)

data class ClarificationQuestionDto(
    @SerializedName("field") val key: String,
    @SerializedName("question") val question: String,
    @SerializedName("placeholder") val placeholder: String? = null,
    @SerializedName("required") val required: Boolean = true,
    @SerializedName("options") val options: List<String>? = null
)

data class ServerApprovalDto(
    @SerializedName("approval_id") val approvalId: String,
    @SerializedName("subject_type") val subjectType: String,
    @SerializedName("subject_id") val subjectId: String,
    @SerializedName("action_summary") val actionSummary: String,
    @SerializedName("canonical_payload") val canonicalPayload: Map<String, Any?> = emptyMap(),
    @SerializedName("params_hash") val paramsHash: String,
    @SerializedName("required_scopes") val requiredScopes: List<String> = emptyList(),
    @SerializedName("status") val status: String,
    @SerializedName("expired") val expired: Boolean = false,
    @SerializedName("requested_by") val requestedBy: String? = null,
    @SerializedName("decided_by") val decidedBy: String? = null,
    @SerializedName("consumed_by") val consumedBy: String? = null,
    @SerializedName("execution_count") val executionCount: Int = 0,
    @SerializedName("created_at_utc") val createdAtUtc: String? = null,
    @SerializedName("expires_at_utc") val expiresAtUtc: String? = null,
    @SerializedName("decided_at_utc") val decidedAtUtc: String? = null,
    @SerializedName("consumed_at_utc") val consumedAtUtc: String? = null,
    @SerializedName("decision_reason") val decisionReason: String? = null,
    @SerializedName("companion_can_approve") val companionCanApprove: Boolean = false
)

data class AutomationPlanDto(
    @SerializedName("plan_id") val planId: String,
    @SerializedName("goal") val goal: String,
    @SerializedName("summary") val summary: String = "",
    @SerializedName("status") val status: String,
    @SerializedName("steps") val steps: List<PlanStepDto> = emptyList(),
    @SerializedName("clarification_questions") val clarificationQuestions: List<ClarificationQuestionDto> = emptyList(),
    @SerializedName("clarifications") val clarifications: Map<String, Any?> = emptyMap(),
    @SerializedName("required_permissions") val requiredPermissions: List<String> = emptyList(),
    @SerializedName("requires_approval") val requiresApproval: Boolean = false,
    @SerializedName("approval_id") val approvalId: String? = null,
    @SerializedName("approval") val approval: ServerApprovalDto? = null,
    @SerializedName("params_hash") val paramsHash: String? = null,
    @SerializedName("planner_source") val plannerSource: String? = null,
    @SerializedName("created_by") val createdBy: String? = null,
    @SerializedName("created_at_utc") val createdAtUtc: String? = null,
    @SerializedName("updated_at_utc") val updatedAtUtc: String? = null
)

data class StepExecutionDto(
    @SerializedName("step_id") val stepId: String,
    @SerializedName("step_order") val stepOrder: Int = 0,
    @SerializedName("step_type") val stepType: String,
    @SerializedName("target_platform") val targetPlatform: String = "backend",
    @SerializedName("status") val status: String,
    @SerializedName("attempts") val attempts: Int = 0,
    @SerializedName("output_summary") val outputSummary: String? = null,
    @SerializedName("error_message") val errorMessage: String? = null,
    @SerializedName("started_at_utc") val startedAtUtc: String? = null,
    @SerializedName("finished_at_utc") val finishedAtUtc: String? = null,
    @SerializedName("duration_ms") val durationMs: Int? = null
)

data class AutomationPlanRunDto(
    @SerializedName("plan_run_id") val planRunId: String,
    @SerializedName("plan_id") val planId: String,
    @SerializedName("approval_id") val approvalId: String? = null,
    @SerializedName("idempotency_key") val idempotencyKey: String? = null,
    @SerializedName("triggered_by") val triggeredBy: String = "manual",
    @SerializedName("status") val status: String,
    @SerializedName("total_steps") val totalSteps: Int = 0,
    @SerializedName("completed_steps") val completedSteps: Int = 0,
    @SerializedName("current_step_id") val currentStepId: String? = null,
    @SerializedName("output_summary") val outputSummary: String? = null,
    @SerializedName("error_message") val errorMessage: String? = null,
    @SerializedName("started_at_utc") val startedAtUtc: String? = null,
    @SerializedName("finished_at_utc") val finishedAtUtc: String? = null,
    @SerializedName("duration_ms") val durationMs: Int? = null,
    @SerializedName("steps") val steps: List<StepExecutionDto> = emptyList()
)

data class DeviceStateDto(
    @SerializedName("device_id") val deviceId: String,
    @SerializedName("platform") val platform: String = "android",
    @SerializedName("notifications_permitted") val notificationsPermitted: Boolean = false,
    @SerializedName("battery_saver_active") val batterySaverActive: Boolean = false,
    @SerializedName("network_type") val networkType: String = "wifi",
    @SerializedName("app_in_foreground") val appInForeground: Boolean = true,
    @SerializedName("reported_at_utc") val reportedAtUtc: String? = null,
    @SerializedName("emergency_stopped") val emergencyStopped: Boolean = false
)

data class CompanionAutomationOverview(
    @SerializedName("device_id") val deviceId: String,
    @SerializedName("device_name") val deviceName: String,
    @SerializedName("permission_scopes") val permissionScopes: List<String> = emptyList(),
    @SerializedName("emergency_stopped") val emergencyStopped: Boolean = false,
    @SerializedName("scheduler") val scheduler: SchedulerStatusDto = SchedulerStatusDto(),
    @SerializedName("jobs") val jobs: List<AutomationJobDto> = emptyList(),
    @SerializedName("recent_runs") val recentRuns: List<AutomationRunDto> = emptyList(),
    @SerializedName("pending_approvals") val pendingApprovals: List<ServerApprovalDto> = emptyList(),
    @SerializedName("plans") val plans: List<AutomationPlanDto> = emptyList(),
    @SerializedName("plan_runs") val planRuns: List<AutomationPlanRunDto> = emptyList(),
    @SerializedName("device_state") val deviceState: Map<String, Any?>? = null,
    @SerializedName("server_time_utc") val serverTimeUtc: String? = null
)

data class DeviceStateRequest(
    @SerializedName("notifications_permitted") val notificationsPermitted: Boolean,
    @SerializedName("battery_saver_active") val batterySaverActive: Boolean,
    @SerializedName("network_type") val networkType: String,
    @SerializedName("app_in_foreground") val appInForeground: Boolean
)

data class CompanionPlanCreateRequest(
    @SerializedName("goal") val goal: String,
    @SerializedName("clarifications") val clarifications: Map<String, Any?>? = null
)

data class CompanionPlanClarifyRequest(
    @SerializedName("clarifications") val clarifications: Map<String, Any?>
)

data class CompanionPlanExecuteRequest(
    @SerializedName("approval_id") val approvalId: String? = null,
    @SerializedName("expected_params_hash") val expectedParamsHash: String? = null,
    @SerializedName("idempotency_key") val idempotencyKey: String? = null
)

data class CompanionApprovalDecisionRequest(
    @SerializedName("decision") val decision: String,
    @SerializedName("expected_params_hash") val expectedParamsHash: String? = null,
    @SerializedName("reason") val reason: String = ""
)

data class CompanionJobToggleRequest(
    @SerializedName("enabled") val enabled: Boolean
)
