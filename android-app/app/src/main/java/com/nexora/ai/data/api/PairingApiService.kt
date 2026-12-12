package com.nexora.ai.data.api

import com.nexora.ai.data.models.*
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
}
