package com.nexora.ai.data.api

import com.nexora.ai.data.models.*
import retrofit2.http.*

interface ProactiveApiService {

    @GET("mobile/companion/reminders")
    suspend fun listReminders(
        @Header("X-Nexora-Device-Token") deviceToken: String,
        @Query("status") status: String? = null,
        @Query("include_completed") includeCompleted: Boolean = true
    ): ReminderListResponse

    @POST("mobile/companion/reminders/parse")
    suspend fun parseReminder(
        @Header("X-Nexora-Device-Token") deviceToken: String,
        @Body request: ReminderParseRequestDto
    ): ReminderDraftPreviewDto

    @POST("mobile/companion/reminders")
    suspend fun createReminder(
        @Header("X-Nexora-Device-Token") deviceToken: String,
        @Body request: ReminderCreateRequestDto
    ): SmartReminderDto

    @POST("mobile/companion/reminders/{reminderId}/snooze")
    suspend fun snoozeReminder(
        @Header("X-Nexora-Device-Token") deviceToken: String,
        @Path("reminderId") reminderId: String,
        @Body request: ReminderSnoozeRequestDto
    ): SmartReminderDto

    @POST("mobile/companion/reminders/{reminderId}/complete")
    suspend fun completeReminder(
        @Header("X-Nexora-Device-Token") deviceToken: String,
        @Path("reminderId") reminderId: String
    ): SmartReminderDto

    @DELETE("mobile/companion/reminders/{reminderId}")
    suspend fun deleteReminder(
        @Header("X-Nexora-Device-Token") deviceToken: String,
        @Path("reminderId") reminderId: String
    ): Map<String, Any>

    @GET("mobile/companion/contextual-workflows")
    suspend fun listContextualWorkflows(
        @Header("X-Nexora-Device-Token") deviceToken: String,
        @Query("status") status: String? = null
    ): ContextualWorkflowListResponse

    @POST("mobile/companion/contextual-workflows")
    suspend fun createContextualWorkflow(
        @Header("X-Nexora-Device-Token") deviceToken: String,
        @Body request: ContextualWorkflowCreateRequestDto
    ): ContextualWorkflowDto

    @POST("mobile/companion/contextual-workflows/{workflowId}/confirm")
    suspend fun confirmContextualWorkflow(
        @Header("X-Nexora-Device-Token") deviceToken: String,
        @Path("workflowId") workflowId: String
    ): ContextualWorkflowDto

    @POST("mobile/companion/notifications/{notificationId}/action")
    suspend fun executeNotificationAction(
        @Header("X-Nexora-Device-Token") deviceToken: String,
        @Path("notificationId") notificationId: String,
        @Body request: NotificationActionRequestDto
    ): Map<String, Any>
}
