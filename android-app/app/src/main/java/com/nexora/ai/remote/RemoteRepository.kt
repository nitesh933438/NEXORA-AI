package com.nexora.ai.remote

import com.nexora.ai.NexoraApplication
import com.nexora.ai.data.api.ApiClient
import com.nexora.ai.security.SecureStorage
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import retrofit2.Response
import java.io.IOException

enum class RemoteErrorKind {
    UNPAIRED,
    UNAUTHORIZED,
    FORBIDDEN,
    NOT_FOUND,
    CONFLICT,
    EXPIRED,
    EMERGENCY_STOPPED,
    RATE_LIMITED,
    NETWORK,
    UNKNOWN
}

class RemoteApiException(
    val httpCode: Int?,
    val kind: RemoteErrorKind,
    override val message: String
) : Exception(message)

class RemoteRepository(
    private val apiClient: ApiClient,
    private val secureStorage: SecureStorage,
    private val apiServiceProvider: (() -> RemoteApiService)? = null,
    private val ioDispatcher: CoroutineDispatcher = Dispatchers.IO
) {
    private val api: RemoteApiService
        get() = apiServiceProvider?.invoke() ?: apiClient.retrofit.create(RemoteApiService::class.java)

    fun hasPairedCredential(): Boolean {
        return !secureStorage.getToken(NexoraApplication.KEY_AUTH_TOKEN).isNullOrBlank()
    }

    private fun requirePairedCredential(): Result<Unit> {
        return if (hasPairedCredential()) {
            Result.success(Unit)
        } else {
            Result.failure(
                RemoteApiException(
                    httpCode = null,
                    kind = RemoteErrorKind.UNPAIRED,
                    message = "Device is not paired. Complete QR pairing before viewing your PC screen."
                )
            )
        }
    }

    suspend fun listSessions(): Result<RemoteSessionsListResponse> = withContext(ioDispatcher) {
        requirePairedCredential().onFailure { return@withContext Result.failure(it) }
        executeCall("list sessions") { api.listSessions() }
    }

    suspend fun joinSession(
        sessionId: String,
        sessionAuthToken: String? = null
    ): Result<RemoteSessionSummary> = withContext(ioDispatcher) {
        requirePairedCredential().onFailure { return@withContext Result.failure(it) }
        val cleanToken = sessionAuthToken?.trim()?.takeIf { it.isNotEmpty() }
        executeCall("join remote session") {
            api.joinSession(sessionId, JoinSessionRequest(sessionAuthToken = cleanToken))
        }
    }

    suspend fun pollSignals(
        sessionId: String,
        sinceIceSeq: Int
    ): Result<SignalsPollResponse> = withContext(ioDispatcher) {
        requirePairedCredential().onFailure { return@withContext Result.failure(it) }
        executeCall("poll signaling state") {
            api.pollSignals(sessionId, sinceIceSeq)
        }
    }

    suspend fun submitAnswer(
        sessionId: String,
        sdpAnswer: String,
        type: String,
        messageId: String
    ): Result<SignalAnswerResponse> = withContext(ioDispatcher) {
        requirePairedCredential().onFailure { return@withContext Result.failure(it) }
        executeCall("submit SDP answer") {
            api.submitAnswer(sessionId, SignalAnswerRequest(sdp = sdpAnswer, type = type, messageId = messageId))
        }
    }

    suspend fun sendIceCandidate(
        sessionId: String,
        sdpMid: String?,
        sdpMlineIndex: Int?,
        candidate: String,
        messageId: String
    ): Result<IceSubmitResponse> = withContext(ioDispatcher) {
        requirePairedCredential().onFailure { return@withContext Result.failure(it) }
        val cleanCandidate = candidate.trim()
        if (cleanCandidate.isEmpty()) {
            return@withContext Result.success(IceSubmitResponse(ok = true, sessionId = sessionId, seq = null))
        }
        executeCall("send ICE candidate") {
            api.sendIceCandidate(
                sessionId,
                IceCandidateRequest(
                    candidate = cleanCandidate,
                    sdpMid = sdpMid,
                    sdpMLineIndex = sdpMlineIndex,
                    messageId = messageId
                )
            )
        }
    }

    suspend fun requestRemoteControl(
        sessionId: String,
        note: String = "Requested mouse and keyboard control from Android companion."
    ): Result<RemoteSessionSummary> = withContext(ioDispatcher) {
        requirePairedCredential().onFailure { return@withContext Result.failure(it) }
        executeCall("request remote control") {
            api.requestRemoteControl(sessionId, RequestControlBody(note = note.trim().take(180)))
        }
    }

    suspend fun submitRemoteInput(
        sessionId: String,
        eventId: String,
        capabilityId: String?,
        kind: String,
        inputEvent: Map<String, Any>
    ): Result<RemoteInputResponse> = withContext(ioDispatcher) {
        requirePairedCredential().onFailure { return@withContext Result.failure(it) }
        executeCall("send remote input") {
            api.submitRemoteInput(
                sessionId,
                RemoteInputSubmitRequest(
                    eventId = eventId,
                    capabilityId = capabilityId,
                    kind = kind,
                    inputEvent = inputEvent
                )
            )
        }
    }

    suspend fun getConnectivityStatus(): Result<ConnectivityStatusResponse> = withContext(ioDispatcher) {
        requirePairedCredential().onFailure { return@withContext Result.failure(it) }
        executeCall("get connectivity status") {
            api.getConnectivityStatus()
        }
    }

    suspend fun disconnect(sessionId: String): Result<RemoteSessionSummary> = withContext(ioDispatcher) {
        requirePairedCredential().onFailure { return@withContext Result.failure(it) }
        executeCall("disconnect remote session") {
            api.disconnectSession(sessionId)
        }
    }

    suspend fun emergencyStop(reason: String = DEFAULT_EMERGENCY_STOP_REASON): Result<EmergencyStopResponse> =
        withContext(ioDispatcher) {
            requirePairedCredential().onFailure { return@withContext Result.failure(it) }
            val cleanReason = reason.trim().ifEmpty { DEFAULT_EMERGENCY_STOP_REASON }.take(180)
            executeCall("trigger Emergency Stop") {
                api.emergencyStop(EmergencyStopRequest(reason = cleanReason))
            }
        }

    private suspend fun <T> executeCall(
        operationName: String,
        block: suspend () -> Response<T>
    ): Result<T> {
        return try {
            val response = block()
            val body = response.body()
            if (response.isSuccessful && body != null) {
                Result.success(body)
            } else {
                Result.failure(mapHttpError(response.code(), operationName))
            }
        } catch (e: CancellationException) {
            throw e
        } catch (_: IOException) {
            Result.failure(
                RemoteApiException(
                    httpCode = null,
                    kind = RemoteErrorKind.NETWORK,
                    message = "Network connection failed while trying to $operationName."
                )
            )
        } catch (_: Exception) {
            Result.failure(
                RemoteApiException(
                    httpCode = null,
                    kind = RemoteErrorKind.UNKNOWN,
                    message = "Unexpected error while trying to $operationName."
                )
            )
        }
    }

    private fun mapHttpError(code: Int, operationName: String): RemoteApiException {
        return when (code) {
            401 -> RemoteApiException(
                httpCode = 401,
                kind = RemoteErrorKind.UNAUTHORIZED,
                message = "Device credential is invalid, expired, or revoked. Please re-pair your device."
            )
            403 -> RemoteApiException(
                httpCode = 403,
                kind = RemoteErrorKind.FORBIDDEN,
                message = when (operationName) {
                    "trigger Emergency Stop" ->
                        "Permission denied (HTTP 403): This paired device lacks the required 'app_operations' scope for Emergency Stop."
                    "send remote input" ->
                        "Remote input blocked (HTTP 403): Local PC consent has not been granted or has been revoked."
                    else ->
                        "Access denied (HTTP 403): This device is not authorized to $operationName."
                }
            )
            404 -> RemoteApiException(
                httpCode = 404,
                kind = RemoteErrorKind.NOT_FOUND,
                message = "Remote screen-sharing session was not found."
            )
            409 -> RemoteApiException(
                httpCode = 409,
                kind = RemoteErrorKind.CONFLICT,
                message = "Session is already joined, ended, or cannot accept this request."
            )
            410 -> RemoteApiException(
                httpCode = 410,
                kind = RemoteErrorKind.EXPIRED,
                message = "Remote screen-sharing session has expired."
            )
            423 -> RemoteApiException(
                httpCode = 423,
                kind = RemoteErrorKind.EMERGENCY_STOPPED,
                message = "Emergency Stop is active. Remote viewing is locked until reset on the PC."
            )
            429 -> RemoteApiException(
                httpCode = 429,
                kind = RemoteErrorKind.RATE_LIMITED,
                message = "Too many signaling requests. Please wait a moment and try again."
            )
            else -> RemoteApiException(
                httpCode = code,
                kind = RemoteErrorKind.UNKNOWN,
                message = "Failed to $operationName (HTTP $code)."
            )
        }
    }

    companion object {
        const val DEFAULT_EMERGENCY_STOP_REASON = "Emergency stop triggered from Android companion."
    }
}
