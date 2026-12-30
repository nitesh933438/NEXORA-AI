package com.nexora.ai.data.models

import com.google.gson.annotations.SerializedName

data class PairingQrPayload(
    val version: String,
    val challengeId: String,
    val pairingToken: String,
    val origin: String
)

data class ClaimRequest(
    @SerializedName("challenge_id") val challengeId: String,
    @SerializedName("pairing_token") val pairingToken: String,
    @SerializedName("device_name") val deviceName: String,
    @SerializedName("platform") val platform: String = "android",
    @SerializedName("server_origin") val serverOrigin: String? = null
)

data class ClaimResponse(
    @SerializedName("challenge_id") val challengeId: String,
    @SerializedName("status") val status: String,
    @SerializedName("device_name") val deviceName: String? = null,
    @SerializedName("platform") val platform: String? = null,
    @SerializedName("poll_secret") val pollSecret: String? = null,
    @SerializedName("claim_secret") val claimSecret: String? = null,
    @SerializedName("server_origin") val serverOrigin: String? = null,
    @SerializedName("expires_at_utc") val expiresAtUtc: String? = null,
    @SerializedName("message") val message: String? = null
)

data class ChallengeStatusResponse(
    @SerializedName("challenge_id") val challengeId: String,
    @SerializedName("status") val status: String,
    @SerializedName("server_origin") val serverOrigin: String? = null,
    @SerializedName(value = "claiming_device_name", alternate = ["device_name"]) val deviceName: String? = null,
    @SerializedName("claiming_platform") val claimingPlatform: String? = null,
    @SerializedName("approved_scopes") val approvedScopes: List<String>? = null,
    @SerializedName("expires_at_utc") val expiresAtUtc: String? = null
)

data class RedeemRequest(
    @SerializedName("challenge_id") val challengeId: String,
    @SerializedName("pairing_token") val pairingToken: String,
    @SerializedName("claim_secret") val claimSecret: String,
    @SerializedName("server_origin") val serverOrigin: String? = null
)

data class RedeemResponse(
    @SerializedName(value = "device_credential", alternate = ["access_token"]) val accessToken: String,
    @SerializedName("device_id") val deviceId: String,
    @SerializedName("device_name") val deviceName: String? = null,
    @SerializedName("platform") val platform: String? = null,
    @SerializedName("permission_scopes") val permissionScopes: List<String>? = null,
    @SerializedName("status") val status: String? = null,
    @SerializedName("expires_at_utc") val expiresAtUtc: String? = null,
    @SerializedName("server_origin") val serverOrigin: String? = null,
    @SerializedName(value = "token_id", alternate = ["paired_via_challenge_id"]) val tokenId: String? = null
)

data class DisconnectDeviceResponse(
    @SerializedName("disconnected") val disconnected: Boolean = false,
    @SerializedName("revoked") val revoked: Boolean = false,
    @SerializedName("already_revoked") val alreadyRevoked: Boolean = false,
    @SerializedName("device_id") val deviceId: String? = null,
    @SerializedName("revoked_at") val revokedAt: String? = null
)

data class MobileVoiceCommandRequest(
    @SerializedName("command_text") val commandText: String,
    @SerializedName("request_id") val requestId: String,
    @SerializedName("device_id") val deviceId: String? = null
)

data class MobileVoiceCommandConfirmRequest(
    @SerializedName("expected_params_hash") val expectedParamsHash: String? = null
)

data class MobileVoiceCommandResponse(
    @SerializedName("command_id") val commandId: String,
    @SerializedName("request_id") val requestId: String,
    @SerializedName("device_id") val deviceId: String,
    @SerializedName("intent_type") val intentType: String,
    @SerializedName("action_category") val actionCategory: String,
    @SerializedName("required_scope") val requiredScope: String,
    @SerializedName("confirmation_required") val confirmationRequired: Boolean = false,
    @SerializedName("status") val status: String,
    @SerializedName("summary") val summary: String,
    @SerializedName("params_hash") val paramsHash: String? = null,
    @SerializedName("linked_action_id") val linkedActionId: String? = null,
    @SerializedName("result") val result: Map<String, Any?>? = null
)

data class MobileVoiceCommandConfirmResponse(
    @SerializedName("command_id") val commandId: String,
    @SerializedName("request_id") val requestId: String,
    @SerializedName("device_id") val deviceId: String,
    @SerializedName("intent_type") val intentType: String,
    @SerializedName("status") val status: String,
    @SerializedName("linked_action_id") val linkedActionId: String? = null,
    @SerializedName("result") val result: Map<String, Any?>? = null
)

data class MobileVoiceCommandCancelResponse(
    @SerializedName("command_id") val commandId: String,
    @SerializedName("device_id") val deviceId: String,
    @SerializedName("status") val status: String
)

data class MobileConverseRequest(
    @SerializedName("message") val message: String,
    @SerializedName("conversation_id") val conversationId: String? = null,
    @SerializedName("request_id") val requestId: String? = null,
    @SerializedName("input_mode") val inputMode: String = "text",
    @SerializedName("preferred_language") val preferredLanguage: String? = null,
    @SerializedName("timezone") val timezone: String = "UTC",
    @SerializedName("device_id") val deviceId: String? = null,
    @SerializedName("model") val model: String? = null,
    @SerializedName("research_mode") val researchMode: Boolean = false
)

data class CompanionToolExecutionDto(
    @SerializedName("call_id") val callId: String? = null,
    @SerializedName("tool") val tool: String = "",
    @SerializedName("label") val label: String? = null,
    @SerializedName("status") val status: String = "",
    @SerializedName("ok") val ok: Boolean = false,
    @SerializedName("verified") val verified: Boolean = false,
    @SerializedName("approval_required") val approvalRequired: Boolean = false,
    @SerializedName("duration_ms") val durationMs: Long? = null,
    @SerializedName("summary") val summary: String? = null,
    @SerializedName("artifacts") val artifacts: Map<String, Any?> = emptyMap()
)

data class CompanionPendingApprovalDto(
    @SerializedName("approval_type") val approvalType: String = "",
    @SerializedName("target_id") val targetId: String = "",
    @SerializedName("action_id") val actionId: String? = null,
    @SerializedName("approval_id") val approvalId: String? = null,
    @SerializedName("plan_id") val planId: String? = null,
    @SerializedName("action_type") val actionType: String? = null,
    @SerializedName("params_hash") val paramsHash: String? = null,
    @SerializedName("expires_at_utc") val expiresAtUtc: String? = null,
    @SerializedName("summary") val summary: String = "",
    @SerializedName("can_companion_approve") val canCompanionApprove: Boolean = false,
    @SerializedName("requires_primary_pc_approval") val requiresPrimaryPcApproval: Boolean = true,
    @SerializedName("resolved_status") val resolvedStatus: String? = null
)

data class CompanionClarificationQuestionDto(
    @SerializedName("field") val field: String? = null,
    @SerializedName("question") val question: String = ""
)

data class MobileConverseResponse(
    @SerializedName("conversation_id") val conversationId: String = "",
    @SerializedName("message_id") val messageId: String? = null,
    @SerializedName("reply") val reply: String = "",
    @SerializedName("request_id") val requestId: String? = null,
    @SerializedName("device_id") val deviceId: String? = null,
    @SerializedName("input_mode") val inputMode: String? = null,
    @SerializedName("model") val model: String? = null,
    @SerializedName("provider") val provider: String? = null,
    @SerializedName("tool_executions") val toolExecutions: List<CompanionToolExecutionDto> = emptyList(),
    @SerializedName("pending_approvals") val pendingApprovals: List<CompanionPendingApprovalDto> = emptyList(),
    @SerializedName("needs_clarification") val needsClarification: Boolean = false,
    @SerializedName("clarification_questions") val clarificationQuestions: List<CompanionClarificationQuestionDto> = emptyList(),
    @SerializedName("emergency_stopped") val emergencyStopped: Boolean = false
)

data class CompanionActionDecisionRequest(
    @SerializedName("approval_type") val approvalType: String,
    @SerializedName("target_id") val targetId: String,
    @SerializedName("decision") val decision: String,
    @SerializedName("expected_params_hash") val expectedParamsHash: String? = null,
    @SerializedName("reason") val reason: String = "",
    @SerializedName("execute_plan") val executePlan: Boolean = true
)

data class CompanionActionDecisionResponse(
    @SerializedName("approval_type") val approvalType: String = "",
    @SerializedName("status") val status: String = "",
    @SerializedName("record") val record: Map<String, Any?>? = null,
    @SerializedName("approval") val approval: Map<String, Any?>? = null,
    @SerializedName("execution") val execution: Map<String, Any?>? = null,
    @SerializedName("command") val command: Map<String, Any?>? = null
)

data class CompanionDesktopActionStatusResponse(
    @SerializedName("action_id") val actionId: String = "",
    @SerializedName("action_type") val actionType: String = "",
    @SerializedName("lifecycle_state") val lifecycleState: String = "",
    @SerializedName("status") val status: String? = null,
    @SerializedName("result") val result: Map<String, Any?>? = null,
    @SerializedName("error") val error: String? = null,
    @SerializedName("summary") val summary: String? = null
)

data class CompanionMemoryDto(
    @SerializedName("id") val id: String = "",
    @SerializedName("content") val content: String = "",
    @SerializedName("summary") val summary: String? = null,
    @SerializedName("category") val category: String = "saved_facts",
    @SerializedName("scope") val scope: String = "global",
    @SerializedName("status") val status: String = "active",
    @SerializedName("updated_at") val updatedAt: String? = null
)

data class CompanionMemoryListResponse(
    @SerializedName("memories") val memories: List<CompanionMemoryDto> = emptyList(),
    @SerializedName("count") val count: Int = 0,
    @SerializedName("retrieval_mode") val retrievalMode: String = "list"
)

data class CompanionMemoryCreateRequest(
    @SerializedName("content") val content: String,
    @SerializedName("category") val category: String = "user_preferences",
    @SerializedName("scope") val scope: String = "global"
)

data class CompanionPreferencesDto(
    @SerializedName("proactive_enabled") val proactiveEnabled: Boolean = true,
    @SerializedName("reminders_enabled") val remindersEnabled: Boolean = true,
    @SerializedName("suggest_pending_tasks") val suggestPendingTasks: Boolean = true,
    @SerializedName("suggest_upcoming_reminders") val suggestUpcomingReminders: Boolean = true,
    @SerializedName("suggest_repeated_workflows") val suggestRepeatedWorkflows: Boolean = true,
    @SerializedName("desktop_notifications_enabled") val desktopNotificationsEnabled: Boolean = false,
    @SerializedName("android_notifications_enabled") val androidNotificationsEnabled: Boolean = true,
    @SerializedName("quiet_hours_start") val quietHoursStart: Int = 22,
    @SerializedName("quiet_hours_end") val quietHoursEnd: Int = 7,
    @SerializedName("timezone") val timezone: String = "UTC",
    @SerializedName("updated_at") val updatedAt: String? = null
)

data class CompanionPreferencesPatchRequest(
    @SerializedName("proactive_enabled") val proactiveEnabled: Boolean? = null,
    @SerializedName("reminders_enabled") val remindersEnabled: Boolean? = null,
    @SerializedName("android_notifications_enabled") val androidNotificationsEnabled: Boolean? = null,
    @SerializedName("desktop_notifications_enabled") val desktopNotificationsEnabled: Boolean? = null
)

data class OfflineQueueEnqueueRequest(
    @SerializedName("domain") val domain: String,
    @SerializedName("action_type") val actionType: String,
    @SerializedName("payload") val payload: Map<String, Any?>,
    @SerializedName("idempotency_key") val idempotencyKey: String
)

data class OfflineQueueReplayResponse(
    @SerializedName("replayed_count") val replayedCount: Int = 0,
    @SerializedName("failed_count") val failedCount: Int = 0,
    @SerializedName("processed_at_utc") val processedAtUtc: String? = null
)

data class CrossDeviceOverviewResponse(
    @SerializedName("paired_devices_count") val pairedDevicesCount: Int = 0,
    @SerializedName("sync_domains") val syncDomains: Map<String, Any?> = emptyMap(),
    @SerializedName("offline_queue") val offlineQueue: Map<String, Int> = emptyMap(),
    @SerializedName("checked_at_utc") val checkedAtUtc: String? = null
)

