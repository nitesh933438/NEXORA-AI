package com.nexora.ai.data.models

import com.google.gson.annotations.SerializedName

data class SmartReminderDto(
    val id: String,
    val title: String,
    val notes: String = "",
    @SerializedName("due_at_utc") val dueAtUtc: String,
    @SerializedName("due_at_local") val dueAtLocal: String,
    @SerializedName("next_fire_at_utc") val nextFireAtUtc: String,
    @SerializedName("next_fire_at_local") val nextFireAtLocal: String,
    @SerializedName("local_time_spec") val localTimeSpec: String,
    val timezone: String,
    @SerializedName("recurrence_type") val recurrenceType: String,
    val priority: String = "normal",
    val status: String = "active",
    @SerializedName("snooze_count") val snoozeCount: Int = 0,
    @SerializedName("confirmed_by_user") val confirmedByUser: Boolean = true
)

data class ReminderListResponse(
    val reminders: List<SmartReminderDto> = emptyList()
)

data class ReminderParseRequestDto(
    val text: String,
    val timezone: String = "UTC"
)

data class ReminderDraftPreviewDto(
    val title: String,
    @SerializedName("original_text") val originalText: String,
    @SerializedName("explicit_intent") val explicitIntent: Boolean = true,
    @SerializedName("requires_confirmation") val requiresConfirmation: Boolean = true,
    @SerializedName("due_at_utc") val dueAtUtc: String,
    @SerializedName("due_at_local") val dueAtLocal: String,
    @SerializedName("local_time_spec") val localTimeSpec: String,
    val timezone: String,
    @SerializedName("recurrence_type") val recurrenceType: String,
    val priority: String = "normal",
    @SerializedName("dst_adjusted") val dstAdjusted: Boolean = false,
    @SerializedName("dst_transition") val dstTransition: String = "none"
)

data class ReminderCreateRequestDto(
    val title: String,
    @SerializedName("due_at_utc") val dueAtUtc: String? = null,
    @SerializedName("local_time_spec") val localTimeSpec: String? = null,
    val timezone: String = "UTC",
    @SerializedName("recurrence_type") val recurrenceType: String = "once",
    val priority: String = "normal",
    val notes: String = "",
    val confirmed: Boolean = true
)

data class ReminderSnoozeRequestDto(
    @SerializedName("snooze_minutes") val snoozeMinutes: Int = 15
)

data class ContextualWorkflowDto(
    val id: String,
    val name: String,
    val description: String = "",
    @SerializedName("natural_language_prompt") val naturalLanguagePrompt: String = "",
    @SerializedName("trigger_type") val triggerType: String,
    @SerializedName("action_type") val actionType: String,
    val timezone: String = "UTC",
    val status: String = "pending_confirmation",
    @SerializedName("confirmed_by_user") val confirmedByUser: Boolean = false,
    @SerializedName("next_run_at_utc") val nextRunAtUtc: String? = null,
    @SerializedName("run_count") val runCount: Int = 0,
    @SerializedName("failure_count") val failureCount: Int = 0
)

data class ContextualWorkflowListResponse(
    val workflows: List<ContextualWorkflowDto> = emptyList()
)

data class ContextualWorkflowCreateRequestDto(
    @SerializedName("natural_language_prompt") val naturalLanguagePrompt: String,
    val timezone: String = "UTC",
    val confirmed: Boolean = false
)

data class NotificationActionRequestDto(
    val action: String,
    val params: Map<String, Any>? = null
)
