package com.nexora.ai.data.repository

import com.nexora.ai.NexoraApplication
import com.nexora.ai.data.api.ApiClient
import com.nexora.ai.data.api.PairingApiService
import com.nexora.ai.data.models.*
import com.nexora.ai.security.SecureStorage
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import retrofit2.Response
import retrofit2.Retrofit
import java.io.IOException

class PairingApiException(
    val httpCode: Int?,
    override val message: String
) : Exception(message)

class PairingRepository(
    private val apiClient: ApiClient,
    private val secureStorage: SecureStorage,
    private val ioDispatcher: CoroutineDispatcher = Dispatchers.IO,
    private val apiServiceProvider: (() -> PairingApiService)? = null
) {
    private val serviceLock = Any()

    @Volatile
    private var cachedRetrofit: Retrofit? = null

    @Volatile
    private var cachedService: PairingApiService? = null

    internal fun currentApiService(): PairingApiService {
        apiServiceProvider?.let { return it.invoke() }

        val currentRetrofit = apiClient.retrofit
        val existing = cachedService
        if (cachedRetrofit === currentRetrofit && existing != null) {
            return existing
        }
        return synchronized(serviceLock) {
            val recheckRetrofit = apiClient.retrofit
            val recheckService = cachedService
            if (cachedRetrofit === recheckRetrofit && recheckService != null) {
                recheckService
            } else {
                val created = recheckRetrofit.create(PairingApiService::class.java)
                cachedRetrofit = recheckRetrofit
                cachedService = created
                created
            }
        }
    }

    suspend fun claim(
        challengeId: String,
        pairingToken: String,
        deviceName: String,
        serverOrigin: String? = null
    ): Result<ClaimResponse> = withContext(ioDispatcher) {
        executeCall("claim pairing challenge") {
            currentApiService().claimChallenge(
                ClaimRequest(
                    challengeId = challengeId,
                    pairingToken = pairingToken,
                    deviceName = deviceName,
                    platform = "android",
                    serverOrigin = serverOrigin
                )
            )
        }
    }

    suspend fun pollStatus(challengeId: String, pollSecret: String): Result<ChallengeStatusResponse> = withContext(ioDispatcher) {
        executeCall("check pairing approval status") {
            currentApiService().getChallengeStatus(challengeId, pollSecret)
        }
    }

    suspend fun redeem(
        challengeId: String,
        pairingToken: String,
        claimSecret: String,
        serverOrigin: String? = null
    ): Result<RedeemResponse> = withContext(ioDispatcher) {
        executeCall("redeem pairing credentials") {
            currentApiService().redeemChallenge(
                RedeemRequest(
                    challengeId = challengeId,
                    pairingToken = pairingToken,
                    claimSecret = claimSecret,
                    serverOrigin = serverOrigin
                )
            )
        }.fold(
            onSuccess = { body ->
                val cleanToken = body.accessToken.trim()
                val cleanDeviceId = body.deviceId.trim()
                if (cleanToken.isEmpty() || cleanDeviceId.isEmpty()) {
                    Result.failure(
                        PairingApiException(
                            httpCode = null,
                            message = "Server returned incomplete pairing credentials."
                        )
                    )
                } else {
                    secureStorage.saveToken(NexoraApplication.KEY_AUTH_TOKEN, cleanToken)
                    secureStorage.saveToken(NexoraApplication.KEY_DEVICE_ID, cleanDeviceId)
                    secureStorage.clearToken(NexoraApplication.KEY_PENDING_REVOCATION_DEVICE_ID)
                    Result.success(body)
                }
            },
            onFailure = { err -> Result.failure(err) }
        )
    }

    fun getStoredToken(): String? = secureStorage.getToken(NexoraApplication.KEY_AUTH_TOKEN)

    fun getStoredDeviceId(): String? = secureStorage.getToken(NexoraApplication.KEY_DEVICE_ID)

    fun getPendingRevocationDeviceId(): String? =
        secureStorage.getToken(NexoraApplication.KEY_PENDING_REVOCATION_DEVICE_ID)?.trim()?.ifEmpty { null }

    fun clearLocalCredentialsOnly() {
        secureStorage.clearToken(NexoraApplication.KEY_AUTH_TOKEN)
        secureStorage.clearToken(NexoraApplication.KEY_DEVICE_ID)
        secureStorage.clearToken(NexoraApplication.KEY_PENDING_REVOCATION_DEVICE_ID)
    }

    fun unpair() {
        clearLocalCredentialsOnly()
    }

    suspend fun revokeAndUnpair(): UnpairResult = withContext(ioDispatcher) {
        val rawToken = secureStorage.getToken(NexoraApplication.KEY_AUTH_TOKEN)?.trim()
        val storedDeviceId = secureStorage.getToken(NexoraApplication.KEY_DEVICE_ID)?.trim()
            ?: getPendingRevocationDeviceId()
            ?: ""

        if (rawToken.isNullOrEmpty()) {
            clearLocalCredentialsOnly()
            return@withContext UnpairResult.RevokedConfirmed(
                deviceId = storedDeviceId,
                alreadyRevoked = true
            )
        }

        val disconnectResult = executeCall("revoke device credential on server") {
            currentApiService().disconnectDevice("Bearer $rawToken")
        }

        disconnectResult.fold(
            onSuccess = { body ->
                if (body.disconnected || body.revoked) {
                    clearLocalCredentialsOnly()
                    UnpairResult.RevokedConfirmed(
                        deviceId = body.deviceId?.trim()?.ifEmpty { storedDeviceId } ?: storedDeviceId,
                        alreadyRevoked = body.alreadyRevoked
                    )
                } else {
                    markPendingRevocation(storedDeviceId)
                    UnpairResult.PendingServerRevocation(
                        deviceId = storedDeviceId,
                        reason = "Server did not confirm device revocation. Retry when connected to your PC.",
                        httpCode = null
                    )
                }
            },
            onFailure = { err ->
                markPendingRevocation(storedDeviceId)
                val apiErr = err as? PairingApiException
                val reason = when (apiErr?.httpCode) {
                    401 -> "Server rejected this device credential (HTTP 401). It may already be revoked or rotated on your PC. Retry or clear local credentials."
                    403 -> "Server denied revocation request (HTTP 403). Verify server origin and retry."
                    429 -> "Too many revocation requests (HTTP 429). Wait a moment and retry."
                    null -> "Could not reach your PC to confirm server-side revocation. Local credentials are held in a pending-revocation state until confirmed."
                    else -> "Server failed to confirm revocation (HTTP ${apiErr.httpCode}). Retry when your PC is reachable."
                }
                UnpairResult.PendingServerRevocation(
                    deviceId = storedDeviceId,
                    reason = reason,
                    httpCode = apiErr?.httpCode
                )
            }
        )
    }

    private fun markPendingRevocation(deviceId: String) {
        val marker = deviceId.ifBlank { "pending_device" }
        secureStorage.saveToken(NexoraApplication.KEY_PENDING_REVOCATION_DEVICE_ID, marker)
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
                PairingApiException(
                    httpCode = null,
                    message = "Network error while trying to $operationName. Verify your connection and server URL."
                )
            )
        } catch (_: Exception) {
            Result.failure(
                PairingApiException(
                    httpCode = null,
                    message = "Unexpected error while trying to $operationName."
                )
            )
        }
    }

    private fun mapHttpError(code: Int, operationName: String): PairingApiException {
        val message = when (code) {
            400 -> "Invalid pairing request (HTTP 400). Verify the QR code and try again."
            401 -> "Pairing verification failed (HTTP 401). Generate a fresh QR code on your desktop."
            403 -> "Pairing action is not permitted or not yet approved (HTTP 403)."
            404 -> "Pairing challenge was not found (HTTP 404). Generate a new QR code."
            409 -> "Pairing challenge has already been claimed or redeemed (HTTP 409)."
            410 -> "Pairing challenge has expired (HTTP 410). Generate a new QR code."
            423 -> "Pairing challenge is locked after repeated invalid attempts (HTTP 423)."
            429 -> "Too many pairing requests (HTTP 429). Wait a moment and try again."
            else -> "Failed to $operationName (HTTP $code)."
        }
        return PairingApiException(httpCode = code, message = message)
    }
}

sealed class UnpairResult {
    data class RevokedConfirmed(
        val deviceId: String,
        val alreadyRevoked: Boolean
    ) : UnpairResult()

    data class PendingServerRevocation(
        val deviceId: String,
        val reason: String,
        val httpCode: Int?
    ) : UnpairResult()
}
