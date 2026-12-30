package com.nexora.ai.remote

import retrofit2.Response
import retrofit2.http.Body
import retrofit2.http.GET
import retrofit2.http.POST
import retrofit2.http.Path
import retrofit2.http.Query

interface RemoteApiService {
    @GET("remote/companion/sessions")
    suspend fun listSessions(): Response<RemoteSessionsListResponse>

    @POST("remote/companion/sessions/{session_id}/join")
    suspend fun joinSession(
        @Path("session_id") sessionId: String,
        @Body request: JoinSessionRequest = JoinSessionRequest()
    ): Response<RemoteSessionSummary>

    @GET("remote/companion/sessions/{session_id}/signals")
    suspend fun pollSignals(
        @Path("session_id") sessionId: String,
        @Query("since_ice_seq") sinceIceSeq: Int = 0
    ): Response<SignalsPollResponse>

    @POST("remote/companion/sessions/{session_id}/answer")
    suspend fun submitAnswer(
        @Path("session_id") sessionId: String,
        @Body request: SignalAnswerRequest
    ): Response<SignalAnswerResponse>

    @POST("remote/companion/sessions/{session_id}/ice")
    suspend fun sendIceCandidate(
        @Path("session_id") sessionId: String,
        @Body request: IceCandidateRequest
    ): Response<IceSubmitResponse>

    @POST("remote/companion/sessions/{session_id}/request-control")
    suspend fun requestRemoteControl(
        @Path("session_id") sessionId: String,
        @Body request: RequestControlBody = RequestControlBody()
    ): Response<RemoteSessionSummary>

    @POST("remote/companion/sessions/{session_id}/input")
    suspend fun submitRemoteInput(
        @Path("session_id") sessionId: String,
        @Body request: RemoteInputSubmitRequest
    ): Response<RemoteInputResponse>

    @POST("remote/companion/sessions/{session_id}/disconnect")
    suspend fun disconnectSession(
        @Path("session_id") sessionId: String
    ): Response<RemoteSessionSummary>

    @POST("remote/companion/emergency-stop")
    suspend fun emergencyStop(
        @Body request: EmergencyStopRequest = EmergencyStopRequest()
    ): Response<EmergencyStopResponse>

    @POST("mobile/companion/push-token")
    suspend fun registerPushToken(
        @Body request: PushTokenRegisterRequest
    ): Response<PushTokenRegisterResponse>

    @GET("connectivity/status")
    suspend fun getConnectivityStatus(): Response<ConnectivityStatusResponse>
}
