package com.nexora.ai.data.api

import com.nexora.ai.data.models.*
import retrofit2.Response
import retrofit2.http.*

interface AutomationApiService {
    @POST("mobile/companion/device-state")
    suspend fun reportDeviceState(
        @Body request: DeviceStateRequest
    ): Response<DeviceStateDto>

    @GET("mobile/companion/automation/overview")
    suspend fun getAutomationOverview(): Response<CompanionAutomationOverview>

    @POST("mobile/companion/automation/plans")
    suspend fun createPlan(
        @Body request: CompanionPlanCreateRequest
    ): Response<AutomationPlanDto>

    @POST("mobile/companion/automation/plans/{plan_id}/clarify")
    suspend fun clarifyPlan(
        @Path("plan_id") planId: String,
        @Body request: CompanionPlanClarifyRequest
    ): Response<AutomationPlanDto>

    @POST("mobile/companion/automation/plans/{plan_id}/execute")
    suspend fun executePlan(
        @Path("plan_id") planId: String,
        @Body request: CompanionPlanExecuteRequest = CompanionPlanExecuteRequest()
    ): Response<AutomationPlanRunDto>

    @POST("mobile/companion/automation/plans/{plan_id}/cancel")
    suspend fun cancelPlan(
        @Path("plan_id") planId: String
    ): Response<AutomationPlanDto>

    @POST("mobile/companion/automation/approvals/{approval_id}/decision")
    suspend fun decideApproval(
        @Path("approval_id") approvalId: String,
        @Body request: CompanionApprovalDecisionRequest
    ): Response<ServerApprovalDto>

    @POST("mobile/companion/automation/jobs/{job_id}/toggle")
    suspend fun toggleJob(
        @Path("job_id") jobId: String,
        @Body request: CompanionJobToggleRequest
    ): Response<AutomationJobDto>

    @POST("mobile/companion/automation/jobs/{job_id}/trigger")
    suspend fun triggerJob(
        @Path("job_id") jobId: String
    ): Response<AutomationRunDto>
}
