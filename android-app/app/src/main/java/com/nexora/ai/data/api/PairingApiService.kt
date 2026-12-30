package com.nexora.ai.data.api

import com.nexora.ai.data.models.*
import okhttp3.ResponseBody
import retrofit2.Response
import retrofit2.http.*

interface PairingApiService {
    @POST("mobile/pairing/claim")
    suspend fun claimChallenge(@Body request: ClaimRequest): Response<ClaimResponse>

    @GET("mobile/pairing/challenges/{challenge_id}")
    suspend fun getChallengeStatus(
        @Path("challenge_id") challengeId: String,
        @Header("x-nexora-pairing-poll") pollSecret: String
    ): Response<ChallengeStatusResponse>

    @POST("mobile/pairing/redeem")
    suspend fun redeemChallenge(@Body request: RedeemRequest): Response<RedeemResponse>

    @POST("mobile/companion/disconnect")
    suspend fun disconnectDevice(
        @Header("Authorization") authorization: String
    ): Response<DisconnectDeviceResponse>

    @POST("mobile/companion/voice-command")
    suspend fun submitVoiceCommand(
        @Body request: MobileVoiceCommandRequest
    ): Response<MobileVoiceCommandResponse>

    @POST("mobile/companion/voice-command/{command_id}/confirm")
    suspend fun confirmVoiceCommand(
        @Path("command_id") commandId: String,
        @Body request: MobileVoiceCommandConfirmRequest = MobileVoiceCommandConfirmRequest()
    ): Response<MobileVoiceCommandConfirmResponse>

    @POST("mobile/companion/voice-command/{command_id}/cancel")
    suspend fun cancelVoiceCommand(
        @Path("command_id") commandId: String
    ): Response<MobileVoiceCommandCancelResponse>

    @POST("mobile/companion/converse")
    suspend fun converseUnified(
        @Body request: MobileConverseRequest
    ): Response<MobileConverseResponse>

    @Streaming
    @Headers("Accept: text/event-stream")
    @POST("mobile/companion/converse/stream")
    suspend fun converseUnifiedStream(
        @Body request: MobileConverseRequest
    ): Response<ResponseBody>

    @GET("mobile/companion/actions/{action_id}")
    suspend fun getCompanionActionStatus(
        @Path("action_id") actionId: String
    ): Response<CompanionDesktopActionStatusResponse>

    @POST("mobile/companion/actions/decision")
    suspend fun decideCompanionAction(
        @Body request: CompanionActionDecisionRequest
    ): Response<CompanionActionDecisionResponse>

    @GET("mobile/companion/memories")
    suspend fun listCompanionMemories(
        @Query("q") query: String? = null,
        @Query("category") category: String? = null,
        @Query("limit") limit: Int = 30
    ): Response<CompanionMemoryListResponse>

    @POST("mobile/companion/memories")
    suspend fun createCompanionMemory(
        @Body request: CompanionMemoryCreateRequest
    ): Response<CompanionMemoryDto>

    @DELETE("mobile/companion/memories/{memory_id}")
    suspend fun deleteCompanionMemory(
        @Path("memory_id") memoryId: String
    ): Response<Map<String, Any?>>

    @GET("mobile/companion/preferences")
    suspend fun getCompanionPreferences(): Response<CompanionPreferencesDto>

    @PATCH("mobile/companion/preferences")
    suspend fun updateCompanionPreferences(
        @Body request: CompanionPreferencesPatchRequest
    ): Response<CompanionPreferencesDto>

    @POST("cross-device/offline-queue")
    suspend fun enqueueOfflineAction(
        @Body request: OfflineQueueEnqueueRequest
    ): Response<Map<String, Any?>>

    @POST("cross-device/offline-queue/replay")
    suspend fun replayOfflineQueue(
        @Query("limit") limit: Int = 50
    ): Response<OfflineQueueReplayResponse>

    @GET("cross-device/overview")
    suspend fun getCrossDeviceOverview(): Response<CrossDeviceOverviewResponse>
}


