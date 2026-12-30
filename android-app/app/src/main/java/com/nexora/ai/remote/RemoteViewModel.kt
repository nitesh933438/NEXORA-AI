package com.nexora.ai.remote

import android.content.Context
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.lifecycle.ViewModel
import androidx.lifecycle.ViewModelProvider
import androidx.lifecycle.viewModelScope
import com.nexora.ai.NexoraApplication
import com.nexora.ai.data.api.ApiClient
import com.nexora.ai.security.SecureStorage
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import org.webrtc.EglBase
import org.webrtc.PeerConnection
import org.webrtc.VideoTrack
import java.util.UUID

sealed class RemoteState {
    object Idle : RemoteState()
    object Joining : RemoteState()
    data class Connecting(val statusLabel: String = "Connecting...") : RemoteState()
    data class Connected(
        val session: RemoteSessionSummary,
        val videoTrack: VideoTrack?,
        val privacyNotice: String? = null
    ) : RemoteState()
    data class Disconnected(val reason: String) : RemoteState()
    data class Error(
        val message: String,
        val requiresRepairing: Boolean = false
    ) : RemoteState()
}

fun interface RemotePeerSessionFactory {
    fun create(callbacks: RemotePeerSessionCallbacks): RemotePeerSession
}

class RemoteViewModel(
    private val context: Context,
    private val apiClient: ApiClient,
    private val secureStorage: SecureStorage,
    private val repository: RemoteRepository = RemoteRepository(apiClient, secureStorage),
    private val peerSessionFactory: RemotePeerSessionFactory = RemotePeerSessionFactory { callbacks ->
        WebRtcClient(context.applicationContext, callbacks)
    },
    private val pollIntervalMs: Long = SIGNAL_POLL_INTERVAL_MS,
    private val disconnectRecoveryTimeoutMs: Long = DISCONNECT_RECOVERY_TIMEOUT_MS
) : ViewModel() {

    var state: RemoteState by mutableStateOf(RemoteState.Idle)
        private set

    var currentSessionId: String? by mutableStateOf(null)
        private set

    var sessions: List<RemoteSessionSummary> by mutableStateOf(emptyList())
        private set

    var isLoadingSessions: Boolean by mutableStateOf(false)
        private set

    var sessionsError: String? by mutableStateOf(null)
        private set

    var emergencyStopped: Boolean by mutableStateOf(false)
        private set

    var hasPairedCredential: Boolean by mutableStateOf(repository.hasPairedCredential())
        private set

    var showEmergencyStopDialog: Boolean by mutableStateOf(false)
        private set

    var isEmergencyStopInFlight: Boolean by mutableStateOf(false)
        private set

    var emergencyStopError: String? by mutableStateOf(null)
        private set

    var activePrivacyNotice: String? by mutableStateOf(null)
        private set

    var dataChannelOpen: Boolean by mutableStateOf(false)
        private set

    var isRequestingControl: Boolean by mutableStateOf(false)
        private set

    var controlFeedback: String? by mutableStateOf(null)
        private set

    var lastCursorXNorm: Float by mutableStateOf(0.5f)
        private set

    var lastCursorYNorm: Float by mutableStateOf(0.5f)
        private set

    private var peerSession: RemotePeerSession? = null
    private var signalPollJob: Job? = null
    private var recoveryJob: Job? = null
    private var sessionTokenCounter = 0L
    private var activeSessionSummary: RemoteSessionSummary? = null
    private var attachedVideoTrack: VideoTrack? = null
    private var peerConnected: Boolean = false
    private var offerAppliedForActiveSession: Boolean = false
    private var lastPcIceSeq: Int = 0
    private var lastMoveDispatchedMs: Long = 0L

    fun getEglContext(): EglBase.Context? = peerSession?.getEglContext()

    fun refreshSessions() {
        hasPairedCredential = repository.hasPairedCredential()
        if (!hasPairedCredential) {
            sessions = emptyList()
            sessionsError = "This device is not paired yet. Pair via QR code first."
            return
        }

        isLoadingSessions = true
        sessionsError = null
        viewModelScope.launch {
            val result = repository.listSessions()
            isLoadingSessions = false
            result.fold(
                onSuccess = { resp ->
                    emergencyStopped = resp.emergencyStopped
                    sessions = resp.sessions
                    sessionsError = null
                },
                onFailure = { err ->
                    val remoteErr = err as? RemoteApiException
                    sessionsError = err.message ?: "Failed to load remote sessions."
                    if (remoteErr?.kind == RemoteErrorKind.UNAUTHORIZED) {
                        hasPairedCredential = false
                    }
                }
            )
        }
    }

    fun startViewing(sessionId: String, sessionAuthToken: String? = null) {
        val cleanSessionId = sessionId.trim()
        if (cleanSessionId.isEmpty()) {
            state = RemoteState.Error("Select a valid remote session to view.")
            return
        }

        hasPairedCredential = repository.hasPairedCredential()
        if (!hasPairedCredential) {
            state = RemoteState.Error(
                message = "Device is not paired. Complete QR pairing before viewing your PC screen.",
                requiresRepairing = true
            )
            return
        }

        // Prevent duplicate concurrent sessions or re-joining the same active session
        if (currentSessionId == cleanSessionId &&
            (state is RemoteState.Joining || state is RemoteState.Connecting || state is RemoteState.Connected)
        ) {
            return
        }

        // Cleanly tear down any prior WebRTC session/polling before starting a new one
        tearDownLocalSession()

        val attemptToken = ++sessionTokenCounter
        currentSessionId = cleanSessionId
        state = RemoteState.Joining

        viewModelScope.launch {
            val joinResult = repository.joinSession(cleanSessionId, sessionAuthToken)
            if (attemptToken != sessionTokenCounter) return@launch

            joinResult.fold(
                onSuccess = { joinedSession ->
                    activeSessionSummary = joinedSession
                    activePrivacyNotice = joinedSession.iceConfig?.privacyNotice
                    emergencyStopped = joinedSession.emergencyStopped
                    if (joinedSession.emergencyStopped || joinedSession.status == "emergency_stopped") {
                        sessionTokenCounter++
                        tearDownLocalSession()
                        state = RemoteState.Disconnected("Emergency Stop is active. Remote viewing is locked.")
                        return@fold
                    }

                    val initialized = initWebRtc(attemptToken, cleanSessionId, joinedSession.iceConfig)
                    if (!initialized) {
                        sessionTokenCounter++
                        tearDownLocalSession()
                        state = RemoteState.Error("Failed to initialize WebRTC PeerConnection.")
                        return@fold
                    }

                    state = RemoteState.Connecting("Joined session. Waiting for PC screen offer...")
                    startSignalPolling(attemptToken, cleanSessionId)
                },
                onFailure = { err ->
                    val remoteErr = err as? RemoteApiException
                    sessionTokenCounter++
                    tearDownLocalSession()
                    if (remoteErr?.kind == RemoteErrorKind.EMERGENCY_STOPPED) {
                        emergencyStopped = true
                    }
                    state = RemoteState.Error(
                        message = err.message ?: "Failed to join remote session.",
                        requiresRepairing = remoteErr?.kind == RemoteErrorKind.UNAUTHORIZED ||
                            remoteErr?.kind == RemoteErrorKind.UNPAIRED
                    )
                }
            )
        }
    }

    private fun initWebRtc(
        attemptToken: Long,
        sessionId: String,
        iceConfig: IceConfigDto?
    ): Boolean {
        val created = peerSessionFactory.create(object : RemotePeerSessionCallbacks {
            override fun onLocalIceCandidate(candidate: String, sdpMid: String?, sdpMLineIndex: Int) {
                if (candidate.isBlank()) return
                viewModelScope.launch {
                    if (attemptToken != sessionTokenCounter) return@launch
                    val messageId = "mobice_${UUID.randomUUID()}"
                    repository.sendIceCandidate(
                        sessionId = sessionId,
                        sdpMid = sdpMid,
                        sdpMlineIndex = sdpMLineIndex,
                        candidate = candidate,
                        messageId = messageId
                    )
                }
            }

            override fun onPeerConnectionStateChanged(state: PeerConnection.PeerConnectionState) {
                viewModelScope.launch {
                    if (attemptToken != sessionTokenCounter) return@launch
                    when (state) {
                        PeerConnection.PeerConnectionState.CONNECTED -> {
                            cancelRecoveryWindow()
                            peerConnected = true
                            evaluateConnectedState()
                        }
                        PeerConnection.PeerConnectionState.DISCONNECTED -> {
                            handleTransientPeerDisconnect(attemptToken)
                        }
                        PeerConnection.PeerConnectionState.FAILED,
                        PeerConnection.PeerConnectionState.CLOSED -> {
                            peerConnected = false
                            if (this@RemoteViewModel.state is RemoteState.Connected ||
                                this@RemoteViewModel.state is RemoteState.Connecting
                            ) {
                                sessionTokenCounter++
                                tearDownLocalSession()
                                this@RemoteViewModel.state = RemoteState.Disconnected("WebRTC connection closed.")
                            }
                        }
                        else -> {}
                    }
                }
            }

            override fun onIceConnectionStateChanged(state: PeerConnection.IceConnectionState) {
                viewModelScope.launch {
                    if (attemptToken != sessionTokenCounter) return@launch
                    when (state) {
                        PeerConnection.IceConnectionState.CONNECTED,
                        PeerConnection.IceConnectionState.COMPLETED -> {
                            cancelRecoveryWindow()
                            peerConnected = true
                            evaluateConnectedState()
                        }
                        PeerConnection.IceConnectionState.FAILED,
                        PeerConnection.IceConnectionState.CLOSED -> {
                            peerConnected = false
                            if (this@RemoteViewModel.state is RemoteState.Connected ||
                                this@RemoteViewModel.state is RemoteState.Connecting
                            ) {
                                sessionTokenCounter++
                                tearDownLocalSession()
                                this@RemoteViewModel.state = RemoteState.Disconnected("ICE connection lost.")
                            }
                        }
                        else -> {}
                    }
                }
            }

            override fun onRemoteVideoTrack(videoTrack: VideoTrack) {
                viewModelScope.launch {
                    if (attemptToken != sessionTokenCounter) return@launch
                    attachedVideoTrack = videoTrack
                    evaluateConnectedState()
                }
            }

            override fun onDataChannelStateChanged(isOpen: Boolean) {
                viewModelScope.launch {
                    if (attemptToken != sessionTokenCounter) return@launch
                    dataChannelOpen = isOpen
                }
            }

            override fun onPeerError(message: String) {
                viewModelScope.launch {
                    if (attemptToken != sessionTokenCounter) return@launch
                    sessionTokenCounter++
                    tearDownLocalSession()
                    this@RemoteViewModel.state = RemoteState.Error(message)
                }
            }
        })

        peerSession = created
        return created.createPeerConnection(iceConfig)
    }

    private fun startSignalPolling(attemptToken: Long, sessionId: String) {
        signalPollJob?.cancel()
        signalPollJob = viewModelScope.launch {
            while (isActive && attemptToken == sessionTokenCounter) {
                val pollResult = repository.pollSignals(sessionId, lastPcIceSeq)
                if (!isActive || attemptToken != sessionTokenCounter) break

                var shouldStopPolling = false
                pollResult.fold(
                    onSuccess = { resp ->
                        val updatedSession = resp.session
                        if (updatedSession != null) {
                            activeSessionSummary = updatedSession
                            if (updatedSession.iceConfig?.privacyNotice != null) {
                                activePrivacyNotice = updatedSession.iceConfig.privacyNotice
                            }
                            if (updatedSession.emergencyStopped || updatedSession.status == "emergency_stopped") {
                                emergencyStopped = true
                                sessionTokenCounter++
                                tearDownLocalSession()
                                state = RemoteState.Disconnected(
                                    updatedSession.endReason ?: "Emergency Stop activated by PC owner."
                                )
                                shouldStopPolling = true
                                return@fold
                            }
                            if (updatedSession.status != "awaiting_mobile" && updatedSession.status != "active") {
                                sessionTokenCounter++
                                tearDownLocalSession()
                                state = RemoteState.Disconnected(
                                    updatedSession.endReason ?: "Remote session ${updatedSession.status}."
                                )
                                shouldStopPolling = true
                                return@fold
                            }
                            evaluateConnectedState()
                        }

                        val offer = resp.offerSdp
                        if (offer != null && offer.sdp.isNotBlank() && !offerAppliedForActiveSession) {
                            offerAppliedForActiveSession = true
                            if (state is RemoteState.Connecting) {
                                state = RemoteState.Connecting("Received PC offer. Negotiating WebRTC stream...")
                            }
                            peerSession?.setRemoteOfferAndCreateAnswer(
                                offerSdp = offer.sdp,
                                onAnswerCreated = { answerSdp, answerType ->
                                    viewModelScope.launch {
                                        if (attemptToken != sessionTokenCounter) return@launch
                                        val messageId = "mobans_${UUID.randomUUID()}"
                                        val ansResult = repository.submitAnswer(
                                            sessionId = sessionId,
                                            sdpAnswer = answerSdp,
                                            type = answerType,
                                            messageId = messageId
                                        )
                                        ansResult.onFailure { err ->
                                            if (attemptToken == sessionTokenCounter) {
                                                sessionTokenCounter++
                                                tearDownLocalSession()
                                                state = RemoteState.Error(
                                                    err.message ?: "Failed to submit WebRTC answer."
                                                )
                                            }
                                        }
                                    }
                                },
                                onFailure = { errMsg ->
                                    viewModelScope.launch {
                                        if (attemptToken == sessionTokenCounter) {
                                            sessionTokenCounter++
                                            tearDownLocalSession()
                                            state = RemoteState.Error(errMsg)
                                        }
                                    }
                                }
                            )
                        }

                        if (resp.pcIceCandidates.isNotEmpty()) {
                            for (ice in resp.pcIceCandidates) {
                                if (ice.seq > lastPcIceSeq) {
                                    lastPcIceSeq = ice.seq
                                }
                                if (ice.candidate.isNotBlank()) {
                                    peerSession?.addRemoteIceCandidate(
                                        candidate = ice.candidate,
                                        sdpMid = ice.sdpMid,
                                        sdpMLineIndex = ice.sdpMLineIndex
                                    )
                                }
                            }
                        }
                    },
                    onFailure = { err ->
                        val remoteErr = err as? RemoteApiException
                        when (remoteErr?.kind) {
                            RemoteErrorKind.UNAUTHORIZED,
                            RemoteErrorKind.FORBIDDEN,
                            RemoteErrorKind.NOT_FOUND,
                            RemoteErrorKind.EXPIRED,
                            RemoteErrorKind.EMERGENCY_STOPPED -> {
                                if (remoteErr.kind == RemoteErrorKind.EMERGENCY_STOPPED) {
                                    emergencyStopped = true
                                }
                                sessionTokenCounter++
                                tearDownLocalSession()
                                state = RemoteState.Error(
                                    message = err.message ?: "Remote session terminated.",
                                    requiresRepairing = remoteErr.kind == RemoteErrorKind.UNAUTHORIZED
                                )
                                shouldStopPolling = true
                            }
                            else -> {
                                // Transient network error: keep polling while session active
                            }
                        }
                    }
                )

                if (shouldStopPolling) break
                delay(pollIntervalMs)
            }
        }
    }

    private fun handleTransientPeerDisconnect(attemptToken: Long) {
        if (state !is RemoteState.Connected && state !is RemoteState.Connecting) return
        peerConnected = false
        state = RemoteState.Connecting("Connection interrupted. Attempting WebRTC recovery...")
        if (recoveryJob?.isActive == true) {
            return
        }
        recoveryJob = viewModelScope.launch {
            val selfJob = coroutineContext[Job]
            delay(disconnectRecoveryTimeoutMs)
            if (!isActive || attemptToken != sessionTokenCounter) return@launch
            if (!peerConnected) {
                val timedOutSessionId = currentSessionId
                val terminalToken = ++sessionTokenCounter
                if (recoveryJob === selfJob) {
                    recoveryJob = null
                }
                tearDownLocalSession(cancelRecovery = false)
                state = RemoteState.Disconnected("WebRTC connection lost after recovery window.")
                if (!timedOutSessionId.isNullOrBlank()) {
                    viewModelScope.launch {
                        val res = repository.disconnect(timedOutSessionId)
                        if (terminalToken == sessionTokenCounter && state is RemoteState.Disconnected) {
                            res.fold(
                                onSuccess = {
                                    state = RemoteState.Disconnected(
                                        "WebRTC connection lost after recovery window. Session disconnected."
                                    )
                                },
                                onFailure = { err ->
                                    val remoteErr = err as? RemoteApiException
                                    state = if (remoteErr?.kind == RemoteErrorKind.NOT_FOUND ||
                                        remoteErr?.kind == RemoteErrorKind.EXPIRED
                                    ) {
                                        RemoteState.Disconnected(
                                            "WebRTC connection lost after recovery window. Session already ended."
                                        )
                                    } else {
                                        RemoteState.Disconnected(
                                            "WebRTC connection lost after recovery window. Server disconnect reported: ${err.message ?: "network error"}"
                                        )
                                    }
                                }
                            )
                        }
                    }
                }
            }
        }
    }

    private fun cancelRecoveryWindow() {
        recoveryJob?.cancel()
        recoveryJob = null
    }

    private fun evaluateConnectedState() {
        val sess = activeSessionSummary
        val track = attachedVideoTrack
        if (sess != null && sess.status == "active" && peerConnected && track != null) {
            state = RemoteState.Connected(
                session = sess,
                videoTrack = track,
                privacyNotice = activePrivacyNotice
            )
        } else if (state is RemoteState.Connecting && peerConnected && track == null) {
            state = RemoteState.Connecting("Peer connected. Waiting for PC video stream...")
        }
    }

    fun stopViewing() {
        val sid = currentSessionId
        val wasActive = state is RemoteState.Joining ||
            state is RemoteState.Connecting ||
            state is RemoteState.Connected
        sessionTokenCounter++
        tearDownLocalSession()
        currentSessionId = null
        if (!sid.isNullOrBlank() && wasActive) {
            state = RemoteState.Disconnected("Disconnecting from remote screen view...")
            viewModelScope.launch {
                val res = repository.disconnect(sid)
                res.fold(
                    onSuccess = {
                        state = RemoteState.Disconnected("Disconnected from remote screen view.")
                    },
                    onFailure = { err ->
                        val remoteErr = err as? RemoteApiException
                        state = if (remoteErr?.kind == RemoteErrorKind.NOT_FOUND ||
                            remoteErr?.kind == RemoteErrorKind.EXPIRED
                        ) {
                            RemoteState.Disconnected("Session already ended.")
                        } else {
                            RemoteState.Disconnected(
                                "Local viewer closed. Server disconnect reported: ${err.message ?: "network error"}"
                            )
                        }
                    }
                )
            }
        } else {
            state = RemoteState.Disconnected("Disconnected.")
        }
    }

    internal fun notifyDisconnectIfActiveNonBlocking() {
        val sid = currentSessionId
        val wasActive = state is RemoteState.Joining ||
            state is RemoteState.Connecting ||
            state is RemoteState.Connected
        if (!sid.isNullOrBlank() && wasActive) {
            kotlinx.coroutines.CoroutineScope(kotlinx.coroutines.SupervisorJob() + kotlinx.coroutines.Dispatchers.IO).launch {
                repository.disconnect(sid)
            }
        }
    }

    fun requestEmergencyStop() {
        emergencyStopError = null
        showEmergencyStopDialog = true
    }

    fun dismissEmergencyStopDialog() {
        if (!isEmergencyStopInFlight) {
            showEmergencyStopDialog = false
        }
    }

    fun confirmEmergencyStop(reason: String = RemoteRepository.DEFAULT_EMERGENCY_STOP_REASON) {
        if (isEmergencyStopInFlight) return
        isEmergencyStopInFlight = true
        emergencyStopError = null

        viewModelScope.launch {
            val result = repository.emergencyStop(reason)
            isEmergencyStopInFlight = false
            result.fold(
                onSuccess = { resp ->
                    showEmergencyStopDialog = false
                    emergencyStopped = resp.emergencyStopped
                    sessionTokenCounter++
                    tearDownLocalSession()
                    state = RemoteState.Disconnected(
                        "Emergency Stop confirmed globally. ${resp.terminatedSessions} session(s) terminated and desktop agent locked."
                    )
                    refreshSessions()
                },
                onFailure = { err ->
                    // Do NOT close or claim global stop succeeded if server rejected (e.g., HTTP 403 missing app_operations scope)!
                    showEmergencyStopDialog = false
                    emergencyStopError = err.message ?: "Emergency Stop failed on server."
                }
            )
        }
    }

    fun clearEmergencyStopError() {
        emergencyStopError = null
    }

    fun resetToIdle() {
        sessionTokenCounter++
        tearDownLocalSession()
        state = RemoteState.Idle
        refreshSessions()
    }

    fun requestRemoteControl(note: String = "Requested remote mouse and keyboard control from Android.") {
        val sid = currentSessionId ?: return
        if (emergencyStopped || isRequestingControl) return
        val sess = activeSessionSummary ?: return
        if (sess.remoteControlEnabled) return

        isRequestingControl = true
        controlFeedback = null
        viewModelScope.launch {
            val res = repository.requestRemoteControl(sid, note)
            isRequestingControl = false
            res.fold(
                onSuccess = { updated ->
                    activeSessionSummary = updated
                    evaluateConnectedState()
                    controlFeedback = "Remote control requested. Approve the prompt on your Windows PC."
                },
                onFailure = { err ->
                    controlFeedback = err.message ?: "Failed to request remote control."
                }
            )
        }
    }

    fun sendNormalizedMouseEvent(
        action: String,
        xNorm: Float,
        yNorm: Float,
        button: String = "left",
        deltaY: Int = 0
    ) {
        val sid = currentSessionId ?: return
        val sess = activeSessionSummary ?: return
        if (emergencyStopped || !sess.remoteControlEnabled || !sess.allowMouse) return

        val clampedX = xNorm.coerceIn(0f, 1f)
        val clampedY = yNorm.coerceIn(0f, 1f)
        lastCursorXNorm = clampedX
        lastCursorYNorm = clampedY

        if (action == "move") {
            val nowMs = System.currentTimeMillis()
            if (nowMs - lastMoveDispatchedMs < 55L) return
            lastMoveDispatchedMs = nowMs
        }

        val inputMap = mutableMapOf<String, Any>(
            "kind" to "mouse",
            "action" to action,
            "x_norm" to clampedX.toDouble(),
            "y_norm" to clampedY.toDouble()
        )
        if (action == "click" || action == "double_click") {
            inputMap["button"] = button
        }
        if (action == "scroll" && deltaY != 0) {
            inputMap["delta_y"] = deltaY.coerceIn(-10, 10)
        }

        val eventId = "mobin_${UUID.randomUUID()}"
        viewModelScope.launch {
            val res = repository.submitRemoteInput(
                sessionId = sid,
                eventId = eventId,
                capabilityId = sess.capabilityId,
                kind = "mouse",
                inputEvent = inputMap
            )
            res.onFailure { err ->
                controlFeedback = err.message
            }
        }
    }

    fun sendKeyPress(key: String, modifiers: List<String> = emptyList()) {
        val sid = currentSessionId ?: return
        val sess = activeSessionSummary ?: return
        if (emergencyStopped || !sess.remoteControlEnabled || !sess.allowKeyboard) return

        val inputMap = mutableMapOf<String, Any>(
            "kind" to "keyboard",
            "action" to "key_press",
            "key" to key,
            "modifiers" to modifiers
        )
        val eventId = "mobin_${UUID.randomUUID()}"
        viewModelScope.launch {
            val res = repository.submitRemoteInput(
                sessionId = sid,
                eventId = eventId,
                capabilityId = sess.capabilityId,
                kind = "keyboard",
                inputEvent = inputMap
            )
            res.onFailure { err ->
                controlFeedback = err.message
            }
        }
    }

    fun sendTypedText(rawText: String, onSent: () -> Unit = {}) {
        val sid = currentSessionId ?: return
        val sess = activeSessionSummary ?: return
        if (emergencyStopped || !sess.remoteControlEnabled || !sess.allowKeyboard) return
        val text = rawText.trimEnd('\r', '\n')
        if (text.isEmpty()) return

        val inputMap = mapOf<String, Any>(
            "kind" to "keyboard",
            "action" to "type_text",
            "text" to text.take(80)
        )
        val eventId = "mobin_${UUID.randomUUID()}"
        viewModelScope.launch {
            val res = repository.submitRemoteInput(
                sessionId = sid,
                eventId = eventId,
                capabilityId = sess.capabilityId,
                kind = "keyboard",
                inputEvent = inputMap
            )
            res.fold(
                onSuccess = {
                    controlFeedback = null
                    onSent()
                },
                onFailure = { err ->
                    controlFeedback = err.message ?: "Failed to type remote text."
                }
            )
        }
    }

    fun clearControlFeedback() {
        controlFeedback = null
    }

    private fun tearDownLocalSession(cancelRecovery: Boolean = true) {
        if (cancelRecovery) {
            cancelRecoveryWindow()
        }
        signalPollJob?.cancel()
        signalPollJob = null
        peerSession?.close()
        peerSession = null
        currentSessionId = null
        attachedVideoTrack = null
        peerConnected = false
        dataChannelOpen = false
        isRequestingControl = false
        controlFeedback = null
        offerAppliedForActiveSession = false
        lastPcIceSeq = 0
        activeSessionSummary = null
        activePrivacyNotice = null
    }

    override fun onCleared() {
        super.onCleared()
        notifyDisconnectIfActiveNonBlocking()
        sessionTokenCounter++
        tearDownLocalSession()
    }

    companion object {
        const val SIGNAL_POLL_INTERVAL_MS = 1200L
        const val DISCONNECT_RECOVERY_TIMEOUT_MS = 8000L
    }
}

class RemoteViewModelFactory(
    private val context: Context,
    private val apiClient: ApiClient,
    private val secureStorage: SecureStorage
) : ViewModelProvider.Factory {
    @Suppress("UNCHECKED_CAST")
    override fun <T : ViewModel> create(modelClass: Class<T>): T {
        if (modelClass.isAssignableFrom(RemoteViewModel::class.java)) {
            return RemoteViewModel(
                context = context.applicationContext,
                apiClient = apiClient,
                secureStorage = secureStorage
            ) as T
        }
        throw IllegalArgumentException("Unknown ViewModel class: ${modelClass.name}")
    }
}
