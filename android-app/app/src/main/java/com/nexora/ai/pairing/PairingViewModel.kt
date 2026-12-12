package com.nexora.ai.pairing

import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.nexora.ai.data.api.ApiClient
import com.nexora.ai.data.models.PairingQrPayload
import com.nexora.ai.data.repository.PairingApiException
import com.nexora.ai.data.repository.PairingRepository
import com.nexora.ai.data.repository.UnpairResult
import com.nexora.ai.security.SecureStorage
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import java.net.URI
import java.net.URISyntaxException
import java.net.URLDecoder
import java.nio.charset.StandardCharsets
import java.util.Locale

sealed class PairingState {
    object Idle : PairingState()
    object Scanning : PairingState()
    data class ClaimedPendingApproval(val challengeId: String, val deviceName: String) : PairingState()
    object ApprovedRedeeming : PairingState()
    data class Connected(val deviceId: String) : PairingState()
    data class Unpairing(val deviceId: String) : PairingState()
    data class PendingRevocation(
        val deviceId: String,
        val message: String,
        val httpCode: Int? = null
    ) : PairingState()
    data class Expired(val message: String) : PairingState()
    data class Rejected(val message: String) : PairingState()
    data class Error(val message: String) : PairingState()
}

class PairingViewModel(
    private val apiClient: ApiClient,
    private val secureStorage: SecureStorage,
    private val repository: PairingRepository = PairingRepository(apiClient, secureStorage),
    private val pollIntervalMs: Long = DEFAULT_POLL_INTERVAL_MS
) : ViewModel() {

    var state: PairingState by mutableStateOf(PairingState.Idle)
        private set

    var customBaseUrl: String by mutableStateOf(apiClient.baseUrl)
        private set

    private val attemptLock = Any()
    private var isClaimInFlight: Boolean = false
    private var isUnpairInFlight: Boolean = false
    private var pairingAttemptCounter: Long = 0L
    private var pollJob: Job? = null

    init {
        val existingToken = repository.getStoredToken()?.trim()
        val existingDeviceId = repository.getStoredDeviceId()?.trim()
        val pendingRevocationDeviceId = repository.getPendingRevocationDeviceId()
        if (!pendingRevocationDeviceId.isNullOrEmpty() && !existingToken.isNullOrEmpty()) {
            state = PairingState.PendingRevocation(
                deviceId = existingDeviceId?.ifEmpty { pendingRevocationDeviceId } ?: pendingRevocationDeviceId,
                message = "Server-side revocation is still pending. Reconnect to your PC and retry revocation, or clear local credentials manually."
            )
        } else if (!existingToken.isNullOrEmpty() && !existingDeviceId.isNullOrEmpty()) {
            state = PairingState.Connected(existingDeviceId)
        } else {
            if (!existingToken.isNullOrEmpty() || !existingDeviceId.isNullOrEmpty() || !pendingRevocationDeviceId.isNullOrEmpty()) {
                repository.clearLocalCredentialsOnly()
            }
            state = PairingState.Idle
        }
    }

    fun updateBaseUrl(url: String): Boolean {
        val updated = apiClient.updateBaseUrl(url)
        if (updated) {
            customBaseUrl = apiClient.baseUrl
        } else {
            state = PairingState.Error(
                "Invalid backend URL. Use HTTPS, or an approved localhost development URL."
            )
        }
        return updated
    }

    fun startScanning() {
        pollJob?.cancel()
        pollJob = null
        synchronized(attemptLock) {
            pairingAttemptCounter++
            isClaimInFlight = false
            isUnpairInFlight = false
        }
        state = PairingState.Scanning
    }

    fun cancelPairing() {
        pollJob?.cancel()
        pollJob = null
        synchronized(attemptLock) {
            pairingAttemptCounter++
            isClaimInFlight = false
            isUnpairInFlight = false
        }
        state = PairingState.Idle
    }

    fun reportScannerError(message: String) {
        pollJob?.cancel()
        pollJob = null
        synchronized(attemptLock) {
            pairingAttemptCounter++
            isClaimInFlight = false
            isUnpairInFlight = false
        }
        state = PairingState.Error(message)
    }

    fun unpairDevice() {
        pollJob?.cancel()
        pollJob = null
        val attemptToken: Long
        val activeDeviceId = when (val s = state) {
            is PairingState.Connected -> s.deviceId
            is PairingState.PendingRevocation -> s.deviceId
            else -> repository.getStoredDeviceId()?.trim()
                ?: repository.getPendingRevocationDeviceId()
                ?: ""
        }
        synchronized(attemptLock) {
            if (isUnpairInFlight) return
            isUnpairInFlight = true
            isClaimInFlight = false
            attemptToken = ++pairingAttemptCounter
        }
        state = PairingState.Unpairing(activeDeviceId)

        viewModelScope.launch {
            val result = try {
                repository.revokeAndUnpair()
            } finally {
                synchronized(attemptLock) {
                    if (attemptToken == pairingAttemptCounter) {
                        isUnpairInFlight = false
                    }
                }
            }
            if (attemptToken != pairingAttemptCounter) return@launch
            state = when (result) {
                is UnpairResult.RevokedConfirmed -> PairingState.Idle
                is UnpairResult.PendingServerRevocation -> PairingState.PendingRevocation(
                    deviceId = result.deviceId.ifBlank { activeDeviceId },
                    message = result.reason,
                    httpCode = result.httpCode
                )
            }
        }
    }

    fun retryPendingRevocation() {
        unpairDevice()
    }

    fun forceClearLocalCredentialsOnly() {
        pollJob?.cancel()
        pollJob = null
        synchronized(attemptLock) {
            pairingAttemptCounter++
            isClaimInFlight = false
            isUnpairInFlight = false
        }
        repository.clearLocalCredentialsOnly()
        state = PairingState.Idle
    }

    fun onQrScanned(rawQrContent: String, deviceName: String = DEFAULT_DEVICE_NAME) {
        val parsedQr = parsePairingQrPayload(rawQrContent, apiClient.baseUrl)
        if (parsedQr == null) {
            synchronized(attemptLock) {
                if (!isClaimInFlight && (state is PairingState.Idle || state is PairingState.Scanning)) {
                    state = PairingState.Error("Invalid or untrusted pairing QR code.")
                }
            }
            return
        }
        val attemptToken: Long
        synchronized(attemptLock) {
            if (isClaimInFlight) return
            if (state !is PairingState.Idle && state !is PairingState.Scanning) return
            isClaimInFlight = true
            attemptToken = ++pairingAttemptCounter
            state = PairingState.Scanning
        }

        val cleanDeviceName = sanitizeDeviceName(deviceName)
        viewModelScope.launch {
            val claimResult = repository.claim(
                challengeId = parsedQr.challengeId,
                pairingToken = parsedQr.pairingToken,
                deviceName = cleanDeviceName,
                serverOrigin = parsedQr.origin
            )
            val shouldProceed = synchronized(attemptLock) {
                if (attemptToken != pairingAttemptCounter) {
                    false
                } else {
                    isClaimInFlight = false
                    true
                }
            }
            if (!shouldProceed) return@launch

            claimResult.fold(
                onSuccess = { claimResp ->
                    when (claimResp.status) {
                        STATUS_CLAIMED_AWAITING_APPROVAL -> {
                            val pollSecret = claimResp.pollSecret?.trim()
                            val claimSecret = claimResp.claimSecret?.trim()
                            val responseChallengeId = claimResp.challengeId.trim()
                            if (!pollSecret.isNullOrEmpty() &&
                                !claimSecret.isNullOrEmpty() &&
                                responseChallengeId == parsedQr.challengeId
                            ) {
                                state = PairingState.ClaimedPendingApproval(
                                    challengeId = parsedQr.challengeId,
                                    deviceName = cleanDeviceName
                                )
                                startPollingApproval(
                                    attemptToken = attemptToken,
                                    challengeId = parsedQr.challengeId,
                                    pollSecret = pollSecret,
                                    pairingToken = parsedQr.pairingToken,
                                    claimSecret = claimSecret,
                                    serverOrigin = parsedQr.origin
                                )
                            } else {
                                state = PairingState.Error("Server response omitted required pairing secrets.")
                            }
                        }
                        STATUS_EXPIRED -> state = PairingState.Expired("Pairing challenge has expired.")
                        STATUS_REJECTED -> state = PairingState.Rejected("Pairing request was rejected by desktop.")
                        STATUS_CANCELLED -> state = PairingState.Rejected("Pairing challenge was cancelled on desktop.")
                        STATUS_REDEEMED -> state = PairingState.Error("Pairing challenge has already been redeemed.")
                        STATUS_LOCKED_ATTEMPTS -> state = PairingState.Error("Pairing challenge is locked after too many invalid attempts.")
                        else -> state = PairingState.Error("Unexpected pairing status returned by server.")
                    }
                },
                onFailure = { err ->
                    val apiErr = err as? PairingApiException
                    state = when (apiErr?.httpCode) {
                        410 -> PairingState.Expired(apiErr.message)
                        else -> PairingState.Error(err.message ?: "Failed to claim pairing challenge.")
                    }
                }
            )
        }
    }

    private fun startPollingApproval(
        attemptToken: Long,
        challengeId: String,
        pollSecret: String,
        pairingToken: String,
        claimSecret: String,
        serverOrigin: String
    ) {
        pollJob?.cancel()
        pollJob = viewModelScope.launch {
            while (isActive && attemptToken == pairingAttemptCounter) {
                delay(pollIntervalMs)
                if (!isActive || attemptToken != pairingAttemptCounter) break

                val statusResult = repository.pollStatus(challengeId, pollSecret)
                if (!isActive || attemptToken != pairingAttemptCounter) break

                var shouldStopPolling = false
                statusResult.fold(
                    onSuccess = { statusResp ->
                        when (statusResp.status) {
                            STATUS_CLAIMED_AWAITING_APPROVAL,
                            STATUS_PENDING -> {
                                // Still waiting for explicit primary desktop approval
                            }
                            STATUS_APPROVED -> {
                                shouldStopPolling = true
                                redeemChallenge(
                                    attemptToken = attemptToken,
                                    challengeId = challengeId,
                                    pairingToken = pairingToken,
                                    claimSecret = claimSecret,
                                    serverOrigin = serverOrigin
                                )
                            }
                            STATUS_REJECTED -> {
                                shouldStopPolling = true
                                state = PairingState.Rejected("Pairing was rejected on the desktop app.")
                            }
                            STATUS_CANCELLED -> {
                                shouldStopPolling = true
                                state = PairingState.Rejected("Pairing challenge was cancelled on the desktop app.")
                            }
                            STATUS_EXPIRED -> {
                                shouldStopPolling = true
                                state = PairingState.Expired("Pairing challenge expired.")
                            }
                            STATUS_LOCKED_ATTEMPTS -> {
                                shouldStopPolling = true
                                state = PairingState.Error("Pairing challenge is locked after repeated invalid attempts.")
                            }
                            STATUS_REDEEMED -> {
                                shouldStopPolling = true
                                state = PairingState.Error("Pairing challenge has already been redeemed. Generate a new QR code.")
                            }
                            else -> {
                                shouldStopPolling = true
                                state = PairingState.Error("Unsupported pairing approval status returned by server.")
                            }
                        }
                    },
                    onFailure = { err ->
                        val apiErr = err as? PairingApiException
                        when (apiErr?.httpCode) {
                            410 -> {
                                shouldStopPolling = true
                                state = PairingState.Expired(apiErr.message)
                            }
                            401, 403, 404, 423 -> {
                                shouldStopPolling = true
                                state = PairingState.Error(apiErr.message)
                            }
                            else -> {
                                // Transient network error or 429; continue polling
                            }
                        }
                    }
                )
                if (shouldStopPolling) break
            }
        }
    }

    private fun redeemChallenge(
        attemptToken: Long,
        challengeId: String,
        pairingToken: String,
        claimSecret: String,
        serverOrigin: String
    ) {
        if (attemptToken != pairingAttemptCounter) return
        state = PairingState.ApprovedRedeeming
        viewModelScope.launch {
            val redeemResult = repository.redeem(
                challengeId = challengeId,
                pairingToken = pairingToken,
                claimSecret = claimSecret,
                serverOrigin = serverOrigin
            )
            if (attemptToken != pairingAttemptCounter) return@launch
            redeemResult.fold(
                onSuccess = { redeemResp ->
                    state = PairingState.Connected(redeemResp.deviceId)
                },
                onFailure = { err ->
                    val apiErr = err as? PairingApiException
                    state = when (apiErr?.httpCode) {
                        410 -> PairingState.Expired(apiErr.message)
                        else -> PairingState.Error(err.message ?: "Failed to redeem pairing credentials.")
                    }
                }
            )
        }
    }

    override fun onCleared() {
        super.onCleared()
        pollJob?.cancel()
        pollJob = null
        synchronized(attemptLock) {
            pairingAttemptCounter++
            isClaimInFlight = false
        }
    }

    companion object {
        const val DEFAULT_POLL_INTERVAL_MS = 3000L
        const val DEFAULT_DEVICE_NAME = "Android Companion"
        private const val MAX_QR_LENGTH = 1024
        private const val MAX_ORIGIN_LENGTH = 200
        private val CHALLENGE_ID_REGEX = Regex("^[A-Za-z0-9_-]{4,80}$")
        private val PAIRING_TOKEN_REGEX = Regex("^[A-Za-z0-9_-]{8,256}$")
        private val ALLOWED_QUERY_KEYS = setOf("v", "cid", "t", "origin")

        const val STATUS_PENDING = "pending"
        const val STATUS_CLAIMED_AWAITING_APPROVAL = "claimed_awaiting_approval"
        const val STATUS_APPROVED = "approved"
        const val STATUS_REJECTED = "rejected"
        const val STATUS_CANCELLED = "cancelled"
        const val STATUS_EXPIRED = "expired"
        const val STATUS_REDEEMED = "redeemed"
        const val STATUS_LOCKED_ATTEMPTS = "locked_attempts"

        internal fun sanitizeDeviceName(rawName: String): String {
            val cleaned = rawName
                .trim()
                .replace(Regex("[\\r\\n\\t\\u0000-\\u001F\\u007F]+"), " ")
                .replace(Regex("\\s+"), " ")
                .trim()
            return if (cleaned.length < 2) DEFAULT_DEVICE_NAME else cleaned.take(80)
        }

        internal fun parsePairingQrPayload(
            rawContent: String,
            configuredBaseUrl: String
        ): PairingQrPayload? {
            val trimmed = rawContent.trim()
            if (trimmed.isEmpty() || trimmed.length > MAX_QR_LENGTH) return null

            val uri = try {
                URI(trimmed)
            } catch (_: URISyntaxException) {
                return null
            }

            if (uri.scheme != "nexora" || uri.host != "pair") return null
            if (uri.port != -1 || uri.rawUserInfo != null || uri.rawFragment != null) return null
            if (!uri.rawPath.isNullOrEmpty()) return null

            val rawQuery = uri.rawQuery ?: return null
            if (rawQuery.isEmpty()) return null

            val params = LinkedHashMap<String, String>(4)
            val segments = rawQuery.split('&')
            for (segment in segments) {
                if (segment.isEmpty()) return null
                val eqIndex = segment.indexOf('=')
                if (eqIndex <= 0 || eqIndex == segment.length - 1) return null

                val rawKey = segment.substring(0, eqIndex)
                val rawValue = segment.substring(eqIndex + 1)
                val key = decodeQueryComponentStrict(rawKey) ?: return null
                val value = decodeQueryComponentStrict(rawValue) ?: return null

                if (key !in ALLOWED_QUERY_KEYS) return null
                if (params.containsKey(key)) return null
                params[key] = value
            }

            if (params.size != ALLOWED_QUERY_KEYS.size) return null

            val version = params["v"] ?: return null
            val challengeId = params["cid"] ?: return null
            val pairingToken = params["t"] ?: return null
            val rawOrigin = params["origin"] ?: return null

            if (version != "1") return null
            if (!CHALLENGE_ID_REGEX.matches(challengeId)) return null
            if (!PAIRING_TOKEN_REGEX.matches(pairingToken)) return null
            if (rawOrigin.length > MAX_ORIGIN_LENGTH) return null

            val normalizedQrOrigin = normalizeHttpOrigin(rawOrigin, allowPath = false) ?: return null
            val normalizedConfiguredOrigin = normalizeHttpOrigin(configuredBaseUrl, allowPath = true) ?: return null
            if (normalizedQrOrigin != normalizedConfiguredOrigin) return null

            return PairingQrPayload(
                version = version,
                challengeId = challengeId,
                pairingToken = pairingToken,
                origin = normalizedQrOrigin
            )
        }

        internal fun normalizeHttpOrigin(rawOrigin: String, allowPath: Boolean): String? {
            val cleaned = rawOrigin.trim().trimEnd('/')
            if (cleaned.isEmpty()) return null

            val uri = try {
                URI(cleaned)
            } catch (_: URISyntaxException) {
                return null
            }

            val scheme = uri.scheme?.lowercase(Locale.ROOT) ?: return null
            if (scheme != "http" && scheme != "https") return null
            if (uri.rawUserInfo != null || uri.rawQuery != null || uri.rawFragment != null) return null

            val host = uri.host?.lowercase(Locale.ROOT) ?: return null
            if (host.isEmpty()) return null

            if (!allowPath && !uri.rawPath.isNullOrEmpty()) return null

            val port = uri.port
            if (port < -1 || port == 0 || port > 65535) return null

            val isDefaultPort = (scheme == "http" && port == 80) || (scheme == "https" && port == 443)
            return if (port == -1 || isDefaultPort) {
                "$scheme://$host"
            } else {
                "$scheme://$host:$port"
            }
        }

        private fun decodeQueryComponentStrict(raw: String): String? {
            var i = 0
            while (i < raw.length) {
                if (raw[i] == '%') {
                    if (i + 2 >= raw.length) return null
                    if (!isHexDigit(raw[i + 1]) || !isHexDigit(raw[i + 2])) return null
                    i += 3
                } else {
                    i++
                }
            }
            return try {
                URLDecoder.decode(raw.replace("+", "%2B"), StandardCharsets.UTF_8.name())
            } catch (_: IllegalArgumentException) {
                null
            }
        }

        private fun isHexDigit(ch: Char): Boolean {
            return (ch in '0'..'9') || (ch in 'a'..'f') || (ch in 'A'..'F')
        }
    }
}

class PairingViewModelFactory(
    private val context: android.content.Context
) : androidx.lifecycle.ViewModelProvider.Factory {
    @Suppress("UNCHECKED_CAST")
    override fun <T : ViewModel> create(modelClass: Class<T>): T {
        if (modelClass.isAssignableFrom(PairingViewModel::class.java)) {
            val (apiClient, secureStorage) = com.nexora.ai.NexoraApplication.resolveDependencies(context)
            return PairingViewModel(apiClient, secureStorage) as T
        }
        throw IllegalArgumentException("Unknown ViewModel class: ${modelClass.name}")
    }
}
