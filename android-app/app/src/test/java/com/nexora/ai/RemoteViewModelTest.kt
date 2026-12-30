package com.nexora.ai

import android.content.Context
import com.google.gson.Gson
import com.nexora.ai.data.api.ApiClient
import com.nexora.ai.remote.*
import com.nexora.ai.security.SecureStorage
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.advanceTimeBy
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.ResponseBody.Companion.toResponseBody
import org.junit.After
import org.junit.Assert.*
import org.junit.Before
import org.junit.Test
import org.mockito.Mockito.`when`
import org.mockito.Mockito.mock
import org.webrtc.EglBase
import org.webrtc.PeerConnection
import org.webrtc.VideoTrack
import retrofit2.Response
import java.io.IOException

private fun <T> unsupportedRemoteResponse(): Response<T> = Response.error(501, "".toResponseBody("text/plain".toMediaType()))

private class FakeRemoteApiService : RemoteApiService {
    var serverEmergencyStopped: Boolean = false
    var listSessionsHandler: suspend () -> Response<RemoteSessionsListResponse> = {
        Response.success(RemoteSessionsListResponse(deviceId = "dev_1", emergencyStopped = serverEmergencyStopped, sessions = emptyList()))
    }
    var joinSessionHandler: suspend (String, JoinSessionRequest) -> Response<RemoteSessionSummary> = { sid, _ ->
        Response.success(
            RemoteSessionSummary(
                sessionId = sid,
                deviceId = "dev_1",
                status = "active",
                mode = "view_only",
                viewOnly = true,
                iceConfig = IceConfigDto(
                    iceServers = listOf(IceServerDto(urls = listOf("stun:stun.nexora.local:3478"))),
                    usesPublicStun = false,
                    usesTurn = false,
                    privacyNotice = "Local host-only ICE mode."
                )
            )
        )
    }
    val pollSeqHistory = mutableListOf<Int>()
    var pollSignalsHandler: suspend (String, Int) -> Response<SignalsPollResponse> = { sid, seq ->
        Response.success(
            SignalsPollResponse(
                session = RemoteSessionSummary(sessionId = sid, status = "active", mode = "view_only"),
                offerSdp = null,
                pcIceCandidates = emptyList()
            )
        )
    }
    var submitAnswerRequests = mutableListOf<Pair<String, SignalAnswerRequest>>()
    var submitAnswerHandler: suspend (String, SignalAnswerRequest) -> Response<SignalAnswerResponse> = { sid, req ->
        Response.success(SignalAnswerResponse(ok = true, sessionId = sid, messageId = req.messageId, status = "active"))
    }
    var sendIceRequests = mutableListOf<Pair<String, IceCandidateRequest>>()
    var sendIceHandler: suspend (String, IceCandidateRequest) -> Response<IceSubmitResponse> = { sid, _ ->
        Response.success(IceSubmitResponse(ok = true, sessionId = sid, seq = 1))
    }
    var disconnectCalls = mutableListOf<String>()
    var disconnectHandler: suspend (String) -> Response<RemoteSessionSummary> = { sid ->
        Response.success(RemoteSessionSummary(sessionId = sid, status = "ended", mode = "view_only"))
    }
    var emergencyStopCalls = mutableListOf<EmergencyStopRequest>()
    var emergencyStopHandler: suspend (EmergencyStopRequest) -> Response<EmergencyStopResponse> = { req ->
        serverEmergencyStopped = true
        Response.success(EmergencyStopResponse(emergencyStopped = true, terminatedSessions = 1, reason = req.reason))
    }

    override suspend fun listSessions(): Response<RemoteSessionsListResponse> = listSessionsHandler()

    override suspend fun joinSession(sessionId: String, request: JoinSessionRequest): Response<RemoteSessionSummary> =
        joinSessionHandler(sessionId, request)

    override suspend fun pollSignals(sessionId: String, sinceIceSeq: Int): Response<SignalsPollResponse> {
        pollSeqHistory.add(sinceIceSeq)
        return pollSignalsHandler(sessionId, sinceIceSeq)
    }

    override suspend fun submitAnswer(sessionId: String, request: SignalAnswerRequest): Response<SignalAnswerResponse> {
        submitAnswerRequests.add(sessionId to request)
        return submitAnswerHandler(sessionId, request)
    }

    override suspend fun sendIceCandidate(sessionId: String, request: IceCandidateRequest): Response<IceSubmitResponse> {
        sendIceRequests.add(sessionId to request)
        return sendIceHandler(sessionId, request)
    }

    override suspend fun disconnectSession(sessionId: String): Response<RemoteSessionSummary> {
        disconnectCalls.add(sessionId)
        return disconnectHandler(sessionId)
    }

    override suspend fun emergencyStop(request: EmergencyStopRequest): Response<EmergencyStopResponse> {
        emergencyStopCalls.add(request)
        return emergencyStopHandler(request)
    }

    override suspend fun requestRemoteControl(sessionId: String, request: RequestControlBody): Response<RemoteSessionSummary> = unsupportedRemoteResponse()
    override suspend fun submitRemoteInput(sessionId: String, request: RemoteInputSubmitRequest): Response<RemoteInputResponse> = unsupportedRemoteResponse()
    override suspend fun registerPushToken(request: PushTokenRegisterRequest): Response<PushTokenRegisterResponse> = unsupportedRemoteResponse()
    override suspend fun getConnectivityStatus(): Response<ConnectivityStatusResponse> = unsupportedRemoteResponse()
}

private class FakePeerSession(
    val callbacks: RemotePeerSessionCallbacks
) : RemotePeerSession {
    var createdIceConfig: IceConfigDto? = null
    var createCount = 0
    var closeCount = 0
    var receivedOfferSdp: String? = null
    val addedRemoteIce = mutableListOf<Triple<String, String?, Int?>>()

    override fun getEglContext(): EglBase.Context? = null

    override fun createPeerConnection(iceConfig: IceConfigDto?): Boolean {
        createCount++
        createdIceConfig = iceConfig
        return true
    }

    override fun setRemoteOfferAndCreateAnswer(
        offerSdp: String,
        onAnswerCreated: (sdp: String, type: String) -> Unit,
        onFailure: (String) -> Unit
    ) {
        receivedOfferSdp = offerSdp
        onAnswerCreated("v=0\r\no=- 1 1 IN IP4 127.0.0.1\r\ns=-\r\nt=0 0\r\nm=video 9 UDP/TLS/RTP/SAVPF 96\r\n", "answer")
    }

    override fun addRemoteIceCandidate(candidate: String, sdpMid: String?, sdpMLineIndex: Int?) {
        addedRemoteIce.add(Triple(candidate, sdpMid, sdpMLineIndex))
    }

    override fun close() {
        closeCount++
    }
}

@OptIn(ExperimentalCoroutinesApi::class)
class RemoteViewModelTest {

    private val testDispatcher = StandardTestDispatcher()
    private lateinit var context: Context
    private lateinit var apiClient: ApiClient
    private lateinit var secureStorage: SecureStorage
    private lateinit var fakeApi: FakeRemoteApiService
    private val createdPeerSessions = mutableListOf<FakePeerSession>()

    @Before
    fun setUp() {
        Dispatchers.setMain(testDispatcher)
        context = mock(Context::class.java)
        `when`(context.applicationContext).thenReturn(context)
        apiClient = ApiClient(tokenProvider = { "nxr_dev_dev1.secret" }, isDebug = false)
        secureStorage = mock(SecureStorage::class.java)
        `when`(secureStorage.getToken(NexoraApplication.KEY_AUTH_TOKEN)).thenReturn("nxr_dev_dev1.secret")
        fakeApi = FakeRemoteApiService()
        createdPeerSessions.clear()
    }

    @After
    fun tearDown() {
        Dispatchers.resetMain()
    }

    private fun createViewModel(
        pollMs: Long = 1000L,
        recoveryMs: Long = RemoteViewModel.DISCONNECT_RECOVERY_TIMEOUT_MS
    ): RemoteViewModel {
        val repo = RemoteRepository(
            apiClient = apiClient,
            secureStorage = secureStorage,
            apiServiceProvider = { fakeApi },
            ioDispatcher = testDispatcher
        )
        return RemoteViewModel(
            context = context,
            apiClient = apiClient,
            secureStorage = secureStorage,
            repository = repo,
            peerSessionFactory = { callbacks ->
                FakePeerSession(callbacks).also { createdPeerSessions.add(it) }
            },
            pollIntervalMs = pollMs,
            disconnectRecoveryTimeoutMs = recoveryMs
        )
    }

    private fun <T> errorResponse(code: Int): Response<T> {
        return Response.error(
            code,
            """{"detail":"error"}""".toResponseBody("application/json".toMediaType())
        )
    }

    @Test
    fun testInitialRemoteStateIsIdleAndHasNoHardcodedSession() {
        val viewModel = createViewModel()
        assertEquals(RemoteState.Idle, viewModel.state)
        assertNull(viewModel.currentSessionId)
    }

    @Test
    fun testJoinSerializationNestedIceConfigArrayAndString() {
        val gson = Gson()
        val json = """
            {
              "session_id": "rsess_123",
              "device_id": "dev_1",
              "status": "active",
              "mode": "view_only",
              "view_only": true,
              "ice_config": {
                "iceServers": [
                  { "urls": ["turn:turn.nexora.local:3478"], "username": "u1", "credential": "c1" },
                  { "urls": "stun:stun.nexora.local:3478" }
                ],
                "uses_public_stun": true,
                "uses_turn": true,
                "privacy_notice": "Using configured TURN relay."
              }
            }
        """.trimIndent()
        val parsed = gson.fromJson(json, RemoteSessionSummary::class.java)
        assertEquals("rsess_123", parsed.sessionId)
        assertEquals("active", parsed.status)
        assertNotNull(parsed.iceConfig)
        assertEquals(2, parsed.iceConfig!!.iceServers.size)
        assertEquals(listOf("turn:turn.nexora.local:3478"), parsed.iceConfig!!.iceServers[0].urls)
        assertEquals("u1", parsed.iceConfig!!.iceServers[0].username)
        assertEquals("c1", parsed.iceConfig!!.iceServers[0].credential)
        assertEquals(listOf("stun:stun.nexora.local:3478"), parsed.iceConfig!!.iceServers[1].urls)
    }

    @Test
    fun testSignalsPollDeserializationSupportsCamelAndSnakeIceFields() {
        val gson = Gson()
        val json = """
            {
              "session": { "session_id": "rsess_abc", "status": "active", "mode": "view_only" },
              "offer_sdp": { "type": "offer", "sdp": "v=0\r\no=- 1 1 IN IP4 127.0.0.1\r\ns=-\r\nm=video 9 UDP/TLS/RTP/SAVPF 96\r\n", "message_id": "pc_off_1" },
              "pc_ice_candidates": [
                { "candidate": "candidate:1 1 UDP 1 127.0.0.1 9000 typ host", "sdpMid": "0", "sdpMLineIndex": 0, "seq": 1 },
                { "candidate": "candidate:2 1 UDP 1 127.0.0.1 9001 typ host", "sdp_mid": "1", "sdp_mline_index": 1, "seq": 2 }
              ]
            }
        """.trimIndent()
        val poll = gson.fromJson(json, SignalsPollResponse::class.java)
        assertEquals("offer", poll.offerSdp?.type)
        assertEquals(2, poll.pcIceCandidates.size)
        assertEquals("0", poll.pcIceCandidates[0].sdpMid)
        assertEquals(0, poll.pcIceCandidates[0].sdpMLineIndex)
        assertEquals(1, poll.pcIceCandidates[0].seq)
        assertEquals("1", poll.pcIceCandidates[1].sdpMid)
        assertEquals(1, poll.pcIceCandidates[1].sdpMLineIndex)
        assertEquals(2, poll.pcIceCandidates[1].seq)
    }

    @Test
    fun testSignalOfferAnswerAndIncrementalIcePollingProgression() = runTest {
        var pollCount = 0
        fakeApi.pollSignalsHandler = { sid, sinceSeq ->
            pollCount++
            when (pollCount) {
                1 -> Response.success(
                    SignalsPollResponse(
                        session = RemoteSessionSummary(sessionId = sid, status = "active", mode = "view_only"),
                        offerSdp = SdpDto(type = "offer", sdp = "v=0\r\no=- 1 1 IN IP4 127.0.0.1\r\ns=-\r\nm=video 9 UDP/TLS/RTP/SAVPF 96\r\n"),
                        pcIceCandidates = listOf(
                            IceCandidateDto(candidate = "candidate:1 1 UDP 1 10.0.0.2 5000 typ host", sdpMid = "0", sdpMLineIndex = 0, seq = 1)
                        )
                    )
                )
                2 -> Response.success(
                    SignalsPollResponse(
                        session = RemoteSessionSummary(sessionId = sid, status = "active", mode = "view_only"),
                        offerSdp = null,
                        pcIceCandidates = listOf(
                            IceCandidateDto(candidate = "candidate:2 1 UDP 1 10.0.0.2 5001 typ host", sdpMid = "0", sdpMLineIndex = 0, seq = 2)
                        )
                    )
                )
                else -> Response.success(
                    SignalsPollResponse(
                        session = RemoteSessionSummary(sessionId = sid, status = "ended", endReason = "Finished"),
                        offerSdp = null,
                        pcIceCandidates = emptyList()
                    )
                )
            }
        }

        val viewModel = createViewModel(pollMs = 500L)
        viewModel.startViewing("rsess_live")
        advanceUntilIdle()

        assertEquals(listOf(0, 1, 2), fakeApi.pollSeqHistory)
        assertEquals(1, fakeApi.submitAnswerRequests.size)
        assertEquals("answer", fakeApi.submitAnswerRequests[0].second.type)
        assertEquals(1, createdPeerSessions.size)
        assertEquals(2, createdPeerSessions[0].addedRemoteIce.size)
        assertTrue(viewModel.state is RemoteState.Disconnected)
        assertEquals(1, createdPeerSessions[0].closeCount)
    }

    @Test
    fun testConnectedStateRequiresActiveSessionPeerConnectedAndVideoTrack() = runTest {
        fakeApi.pollSignalsHandler = { sid, _ ->
            Response.success(
                SignalsPollResponse(
                    session = RemoteSessionSummary(sessionId = sid, status = "active", mode = "view_only"),
                    offerSdp = null,
                    pcIceCandidates = emptyList()
                )
            )
        }
        val viewModel = createViewModel(pollMs = 5000L)
        viewModel.startViewing("rsess_gate")
        runCurrent()

        assertTrue(viewModel.state is RemoteState.Connecting)
        val fakePeer = createdPeerSessions[0]

        // Peer connected alone without VideoTrack must remain Connecting
        fakePeer.callbacks.onPeerConnectionStateChanged(PeerConnection.PeerConnectionState.CONNECTED)
        runCurrent()
        assertTrue(viewModel.state is RemoteState.Connecting)

        // Attaching VideoTrack transitions to Connected
        val mockTrack = mock(VideoTrack::class.java)
        fakePeer.callbacks.onRemoteVideoTrack(mockTrack)
        runCurrent()
        assertTrue(viewModel.state is RemoteState.Connected)
        assertSame(mockTrack, (viewModel.state as RemoteState.Connected).videoTrack)

        viewModel.stopViewing()
        advanceUntilIdle()
    }

    @Test
    fun testIceCandidateBufferingAndDeduplication() {
        val buffer = IceCandidateBuffer()
        assertFalse(buffer.isRemoteDescriptionSet())

        // Arrives before remote SDP offer is applied
        assertNull(buffer.enqueueOrReady("candidate:1 1 UDP 1 127.0.0.1 9000 typ host", "0", 0))
        assertNull(buffer.enqueueOrReady("candidate:1 1 UDP 1 127.0.0.1 9000 typ host", "0", 0)) // duplicate
        assertNull(buffer.enqueueOrReady("candidate:2 1 UDP 1 127.0.0.1 9001 typ host", "0", 0))
        assertNull(buffer.enqueueOrReady("   ", "0", 0)) // empty filtered
        assertEquals(2, buffer.pendingCount())

        val drained = buffer.markRemoteDescriptionSet()
        assertEquals(2, drained.size)
        assertEquals("candidate:1 1 UDP 1 127.0.0.1 9000 typ host", drained[0].candidate)
        assertEquals("candidate:2 1 UDP 1 127.0.0.1 9001 typ host", drained[1].candidate)
        assertEquals(0, buffer.pendingCount())

        // Duplicate after remote description is still suppressed; new one returns immediately
        assertNull(buffer.enqueueOrReady("candidate:1 1 UDP 1 127.0.0.1 9000 typ host", "0", 0))
        val ready = buffer.enqueueOrReady("candidate:3 1 UDP 1 127.0.0.1 9002 typ host", "0", 0)
        assertNotNull(ready)
        assertEquals("candidate:3 1 UDP 1 127.0.0.1 9002 typ host", ready?.candidate)
    }

    @Test
    fun testUnauthorizedTokenTriggersRepairingError() = runTest {
        fakeApi.joinSessionHandler = { _, _ -> errorResponse(401) }
        val viewModel = createViewModel()
        viewModel.startViewing("rsess_unauth")
        advanceUntilIdle()

        assertTrue(viewModel.state is RemoteState.Error)
        val err = viewModel.state as RemoteState.Error
        assertTrue(err.requiresRepairing)
    }

    @Test
    fun testMissingStoredCredentialBlocksBeforeNetworkCall() = runTest {
        `when`(secureStorage.getToken(NexoraApplication.KEY_AUTH_TOKEN)).thenReturn(null)
        val viewModel = createViewModel()
        viewModel.startViewing("rsess_no_token")
        advanceUntilIdle()

        assertTrue(viewModel.state is RemoteState.Error)
        assertTrue((viewModel.state as RemoteState.Error).requiresRepairing)
        assertEquals(0, createdPeerSessions.size)
    }

    @Test
    fun testEmergencyStopRequiresConfirmationAndHandles403FailureHonestly() = runTest {
        fakeApi.emergencyStopHandler = { errorResponse(403) }
        val viewModel = createViewModel()

        viewModel.requestEmergencyStop()
        assertTrue(viewModel.showEmergencyStopDialog)
        assertEquals(0, fakeApi.emergencyStopCalls.size)

        viewModel.confirmEmergencyStop("Security check")
        advanceUntilIdle()

        assertFalse(viewModel.showEmergencyStopDialog)
        assertFalse(viewModel.emergencyStopped)
        assertNotNull(viewModel.emergencyStopError)
        assertTrue(viewModel.emergencyStopError!!.contains("403"))
    }

    @Test
    fun testDisconnectAndEmergencyStopUseSeparateEndpoints() = runTest {
        fakeApi.pollSignalsHandler = { sid, _ ->
            Response.success(SignalsPollResponse(session = RemoteSessionSummary(sessionId = sid, status = "active")))
        }
        val viewModel = createViewModel(pollMs = 5000L)
        viewModel.startViewing("rsess_sep")
        runCurrent()

        viewModel.stopViewing()
        advanceUntilIdle()
        assertEquals(listOf("rsess_sep"), fakeApi.disconnectCalls)
        assertEquals(0, fakeApi.emergencyStopCalls.size)

        viewModel.requestEmergencyStop()
        viewModel.confirmEmergencyStop("Manual stop")
        advanceUntilIdle()
        assertEquals(1, fakeApi.emergencyStopCalls.size)
        assertTrue(viewModel.emergencyStopped)
        assertTrue(viewModel.state is RemoteState.Disconnected)
    }

    @Test
    fun testDuplicateSessionPreventionAndViewModelCleanup() = runTest {
        fakeApi.pollSignalsHandler = { sid, _ ->
            Response.success(SignalsPollResponse(session = RemoteSessionSummary(sessionId = sid, status = "active")))
        }
        val viewModel = createViewModel(pollMs = 5000L)
        viewModel.startViewing("rsess_dup")
        runCurrent()
        // Duplicate join of same active session is ignored
        viewModel.startViewing("rsess_dup")
        runCurrent()
        assertEquals(1, createdPeerSessions.size)
        assertEquals(0, createdPeerSessions[0].closeCount)

        // Starting a different session cleanly closes prior PeerSession
        viewModel.startViewing("rsess_next")
        runCurrent()
        assertEquals(2, createdPeerSessions.size)
        assertEquals(1, createdPeerSessions[0].closeCount)

        // ViewModel cleanup closes active PeerSession cleanly
        val method = RemoteViewModel::class.java.getDeclaredMethod("onCleared")
        method.isAccessible = true
        method.invoke(viewModel)
        assertEquals(1, createdPeerSessions[1].closeCount)
    }

    @Test
    fun testApiClientReleaseDefaultsAndBaseUrlRebuild() {
        val client = ApiClient { "tok" }
        val r1 = client.retrofit
        assertEquals("https://api.nexora.ai/", r1.baseUrl().toString())
        client.updateBaseUrl("https://desktop.nexora.internal:8443/v1")
        val r2 = client.retrofit
        assertEquals("https://desktop.nexora.internal:8443/v1/", r2.baseUrl().toString())
        assertNotSame(r1, r2)
    }

    @Test
    fun testConfirmedEmergencyStopClearsCurrentSessionIdAndActiveState() = runTest {
        fakeApi.pollSignalsHandler = { sid, _ ->
            Response.success(SignalsPollResponse(session = RemoteSessionSummary(sessionId = sid, status = "active", mode = "view_only")))
        }
        val viewModel = createViewModel(pollMs = 60_000L)
        viewModel.startViewing("rsess_estop_clear")
        runCurrent()

        assertEquals("rsess_estop_clear", viewModel.currentSessionId)
        assertEquals(1, createdPeerSessions.size)
        assertEquals(0, createdPeerSessions[0].closeCount)

        viewModel.requestEmergencyStop()
        viewModel.confirmEmergencyStop("Confirmed lockdown")
        runCurrent()

        assertNull(viewModel.currentSessionId)
        assertTrue(viewModel.emergencyStopped)
        assertNull(viewModel.activePrivacyNotice)
        assertEquals(1, createdPeerSessions[0].closeCount)
        assertTrue(viewModel.state is RemoteState.Disconnected)
        assertNull(viewModel.emergencyStopError)
    }

    @Test
    fun testEmergencyStopFailurePreservesActiveSessionAndCurrentSessionId() = runTest {
        fakeApi.pollSignalsHandler = { sid, _ ->
            Response.success(SignalsPollResponse(session = RemoteSessionSummary(sessionId = sid, status = "active", mode = "view_only")))
        }
        fakeApi.emergencyStopHandler = { errorResponse(403) }
        val viewModel = createViewModel(pollMs = 60_000L)
        viewModel.startViewing("rsess_estop_403")
        runCurrent()

        assertEquals("rsess_estop_403", viewModel.currentSessionId)
        viewModel.requestEmergencyStop()
        viewModel.confirmEmergencyStop("Attempted stop")
        runCurrent()

        assertEquals("rsess_estop_403", viewModel.currentSessionId)
        assertFalse(viewModel.emergencyStopped)
        assertEquals(0, createdPeerSessions[0].closeCount)
        assertTrue(viewModel.emergencyStopError?.contains("403") == true)

        viewModel.stopViewing()
        advanceUntilIdle()
    }

    @Test
    fun testTransientPeerDisconnectRecoversWithinWindowWithoutTeardown() = runTest {
        fakeApi.pollSignalsHandler = { sid, _ ->
            Response.success(SignalsPollResponse(session = RemoteSessionSummary(sessionId = sid, status = "active", mode = "view_only")))
        }
        val viewModel = createViewModel(pollMs = 60_000L, recoveryMs = 8000L)
        viewModel.startViewing("rsess_rec_ok")
        runCurrent()

        val fakePeer = createdPeerSessions[0]
        val mockTrack = mock(VideoTrack::class.java)
        fakePeer.callbacks.onRemoteVideoTrack(mockTrack)
        fakePeer.callbacks.onPeerConnectionStateChanged(PeerConnection.PeerConnectionState.CONNECTED)
        runCurrent()
        assertTrue(viewModel.state is RemoteState.Connected)

        // Transient disconnect moves to Connecting recovery without closing PeerConnection
        fakePeer.callbacks.onPeerConnectionStateChanged(PeerConnection.PeerConnectionState.DISCONNECTED)
        runCurrent()
        assertTrue(viewModel.state is RemoteState.Connecting)
        assertEquals(0, fakePeer.closeCount)
        assertTrue(fakeApi.disconnectCalls.isEmpty())

        // Reconnect inside recovery window cancels timer and restores Connected
        advanceTimeBy(4000L)
        runCurrent()
        fakePeer.callbacks.onPeerConnectionStateChanged(PeerConnection.PeerConnectionState.CONNECTED)
        runCurrent()
        assertTrue(viewModel.state is RemoteState.Connected)
        assertSame(mockTrack, (viewModel.state as RemoteState.Connected).videoTrack)

        // Advancing well past original timeout does not tear down after recovery
        advanceTimeBy(10_000L)
        runCurrent()
        assertTrue(viewModel.state is RemoteState.Connected)
        assertEquals(0, fakePeer.closeCount)
        assertTrue(fakeApi.disconnectCalls.isEmpty())

        viewModel.stopViewing()
        advanceUntilIdle()
    }

    @Test
    fun testPeerDisconnectRecoveryTimeoutTearsDownAndCompletesDisconnectWithoutSelfCancellation() = runTest {
        val disconnectStarted = CompletableDeferred<String>()
        val disconnectGate = CompletableDeferred<Unit>()
        val disconnectCompleted = CompletableDeferred<Unit>()
        fakeApi.pollSignalsHandler = { sid, _ ->
            Response.success(SignalsPollResponse(session = RemoteSessionSummary(sessionId = sid, status = "active", mode = "view_only")))
        }
        fakeApi.disconnectHandler = { sid ->
            disconnectStarted.complete(sid)
            disconnectGate.await()
            disconnectCompleted.complete(Unit)
            Response.success(RemoteSessionSummary(sessionId = sid, status = "ended", mode = "view_only"))
        }
        val viewModel = createViewModel(pollMs = 60_000L, recoveryMs = 8000L)
        viewModel.startViewing("rsess_rec_timeout")
        runCurrent()

        val fakePeer = createdPeerSessions[0]
        val mockTrack = mock(VideoTrack::class.java)
        fakePeer.callbacks.onRemoteVideoTrack(mockTrack)
        fakePeer.callbacks.onPeerConnectionStateChanged(PeerConnection.PeerConnectionState.CONNECTED)
        runCurrent()
        assertTrue(viewModel.state is RemoteState.Connected)

        fakePeer.callbacks.onPeerConnectionStateChanged(PeerConnection.PeerConnectionState.DISCONNECTED)
        runCurrent()
        assertTrue(viewModel.state is RemoteState.Connecting)
        assertEquals(0, fakePeer.closeCount)

        // Repeated DISCONNECTED before expiry does not tear down early or reset timer
        advanceTimeBy(4000L)
        runCurrent()
        fakePeer.callbacks.onPeerConnectionStateChanged(PeerConnection.PeerConnectionState.DISCONNECTED)
        runCurrent()
        assertEquals(0, fakePeer.closeCount)
        assertTrue(viewModel.state is RemoteState.Connecting)

        // Crossing 8000ms tears down local session, transitions to Disconnected immediately,
        // and launches sibling disconnect coroutine without self-cancelling
        advanceTimeBy(4001L)
        runCurrent()
        assertEquals(1, fakePeer.closeCount)
        assertNull(viewModel.currentSessionId)
        assertTrue(viewModel.state is RemoteState.Disconnected)
        assertTrue(disconnectStarted.isCompleted)
        assertEquals("rsess_rec_timeout", disconnectStarted.await())
        assertFalse(disconnectCompleted.isCompleted)

        // Release disconnect gate and confirm sibling coroutine completes deterministically
        disconnectGate.complete(Unit)
        runCurrent()
        assertTrue(disconnectCompleted.isCompleted)
        assertEquals(listOf("rsess_rec_timeout"), fakeApi.disconnectCalls)
        assertTrue(viewModel.state is RemoteState.Disconnected)
        assertTrue((viewModel.state as RemoteState.Disconnected).reason.contains("Session disconnected"))
        advanceUntilIdle()
    }

    @Test
    fun testPeerDisconnectRecoveryTimeoutHandlesDisconnectFailureHonestly() = runTest {
        fakeApi.pollSignalsHandler = { sid, _ ->
            Response.success(SignalsPollResponse(session = RemoteSessionSummary(sessionId = sid, status = "active", mode = "view_only")))
        }
        fakeApi.disconnectHandler = { errorResponse(500) }
        val viewModel = createViewModel(pollMs = 60_000L, recoveryMs = 8000L)
        viewModel.startViewing("rsess_rec_500")
        runCurrent()

        val fakePeer = createdPeerSessions[0]
        fakePeer.callbacks.onRemoteVideoTrack(mock(VideoTrack::class.java))
        fakePeer.callbacks.onPeerConnectionStateChanged(PeerConnection.PeerConnectionState.CONNECTED)
        runCurrent()

        fakePeer.callbacks.onPeerConnectionStateChanged(PeerConnection.PeerConnectionState.DISCONNECTED)
        advanceTimeBy(8001L)
        runCurrent()

        assertEquals(1, fakePeer.closeCount)
        assertNull(viewModel.currentSessionId)
        assertTrue(viewModel.state is RemoteState.Disconnected)
        val reason = (viewModel.state as RemoteState.Disconnected).reason
        assertTrue(reason.contains("Server disconnect reported"))
        assertFalse(reason.contains("Session disconnected"))
        advanceUntilIdle()
    }

    @Test
    fun testPeerFailedDuringRecoveryTearsDownImmediately() = runTest {
        fakeApi.pollSignalsHandler = { sid, _ ->
            Response.success(SignalsPollResponse(session = RemoteSessionSummary(sessionId = sid, status = "active", mode = "view_only")))
        }
        val viewModel = createViewModel(pollMs = 60_000L, recoveryMs = 8000L)
        viewModel.startViewing("rsess_rec_fail")
        runCurrent()

        val fakePeer = createdPeerSessions[0]
        val mockTrack = mock(VideoTrack::class.java)
        fakePeer.callbacks.onRemoteVideoTrack(mockTrack)
        fakePeer.callbacks.onPeerConnectionStateChanged(PeerConnection.PeerConnectionState.CONNECTED)
        runCurrent()
        assertTrue(viewModel.state is RemoteState.Connected)

        fakePeer.callbacks.onPeerConnectionStateChanged(PeerConnection.PeerConnectionState.DISCONNECTED)
        runCurrent()
        assertTrue(viewModel.state is RemoteState.Connecting)

        advanceTimeBy(1000L)
        runCurrent()
        fakePeer.callbacks.onPeerConnectionStateChanged(PeerConnection.PeerConnectionState.FAILED)
        runCurrent()

        assertEquals(1, fakePeer.closeCount)
        assertNull(viewModel.currentSessionId)
        assertTrue(viewModel.state is RemoteState.Disconnected)
        advanceUntilIdle()
    }

    @Test
    fun testStalePollingTerminationInvalidatesQueuedCallbacks() = runTest {
        var pollNum = 0
        fakeApi.pollSignalsHandler = { sid, _ ->
            pollNum++
            if (pollNum == 1) {
                Response.success(SignalsPollResponse(session = RemoteSessionSummary(sessionId = sid, status = "active", mode = "view_only")))
            } else {
                Response.success(SignalsPollResponse(session = RemoteSessionSummary(sessionId = sid, status = "ended", endReason = "PC ended session.")))
            }
        }
        val viewModel = createViewModel(pollMs = 1000L)
        viewModel.startViewing("rsess_poll_end")
        runCurrent()
        val stalePeer = createdPeerSessions[0]

        advanceTimeBy(1000L)
        runCurrent()

        assertTrue(viewModel.state is RemoteState.Disconnected)
        assertEquals("PC ended session.", (viewModel.state as RemoteState.Disconnected).reason)
        assertNull(viewModel.currentSessionId)

        // Late callbacks dispatched from WebRTC threads after poll termination must be ignored
        stalePeer.callbacks.onPeerError("Stale peer error from prior session")
        stalePeer.callbacks.onPeerConnectionStateChanged(PeerConnection.PeerConnectionState.FAILED)
        runCurrent()

        assertTrue(viewModel.state is RemoteState.Disconnected)
        assertEquals("PC ended session.", (viewModel.state as RemoteState.Disconnected).reason)
        assertNull(viewModel.currentSessionId)
    }

    @Test
    fun testStaleHttp403PollingTerminationInvalidatesQueuedCallbacks() = runTest {
        var pollNum = 0
        fakeApi.pollSignalsHandler = { sid, _ ->
            pollNum++
            if (pollNum == 1) {
                Response.success(SignalsPollResponse(session = RemoteSessionSummary(sessionId = sid, status = "active", mode = "view_only")))
            } else {
                createdPeerSessions[0].callbacks.onPeerConnectionStateChanged(PeerConnection.PeerConnectionState.DISCONNECTED)
                errorResponse(403)
            }
        }
        val viewModel = createViewModel(pollMs = 1000L)
        viewModel.startViewing("rsess_poll_403")
        runCurrent()

        advanceTimeBy(1000L)
        runCurrent()

        assertTrue(viewModel.state is RemoteState.Error)
        assertNull(viewModel.currentSessionId)
        assertEquals(1, createdPeerSessions[0].closeCount)
    }

    @Test
    fun testOldSessionTimeoutAndInFlightDisconnectCannotAffectNewSession() = runTest {
        val disconnectGate = CompletableDeferred<Unit>()
        fakeApi.pollSignalsHandler = { sid, _ ->
            Response.success(SignalsPollResponse(session = RemoteSessionSummary(sessionId = sid, status = "active", mode = "view_only")))
        }
        fakeApi.disconnectHandler = { sid ->
            disconnectGate.await()
            Response.success(RemoteSessionSummary(sessionId = sid, status = "ended", mode = "view_only"))
        }
        val viewModel = createViewModel(pollMs = 60_000L, recoveryMs = 8000L)
        viewModel.startViewing("rsess_old")
        runCurrent()

        val oldPeer = createdPeerSessions[0]
        oldPeer.callbacks.onRemoteVideoTrack(mock(VideoTrack::class.java))
        oldPeer.callbacks.onPeerConnectionStateChanged(PeerConnection.PeerConnectionState.CONNECTED)
        runCurrent()

        // Start recovery timeout for old session, then fire timeout
        oldPeer.callbacks.onPeerConnectionStateChanged(PeerConnection.PeerConnectionState.DISCONNECTED)
        advanceTimeBy(8001L)
        runCurrent()
        assertTrue(viewModel.state is RemoteState.Disconnected)

        // Start a brand-new session while old session's disconnect HTTP call is still suspended
        viewModel.startViewing("rsess_new")
        runCurrent()
        assertEquals("rsess_new", viewModel.currentSessionId)
        assertTrue(viewModel.state is RemoteState.Connecting)

        // Old session's disconnect completes later and must NOT overwrite rsess_new state
        disconnectGate.complete(Unit)
        runCurrent()
        assertEquals("rsess_new", viewModel.currentSessionId)
        assertTrue(viewModel.state is RemoteState.Connecting)
        assertEquals(0, createdPeerSessions[1].closeCount)

        viewModel.stopViewing()
        advanceUntilIdle()
    }

    @Test
    fun testRemoteRepositoryPropagatesCancellationExceptionAndPreservesErrorMapping() = runTest {
        val suspendedGate = CompletableDeferred<Unit>()
        val repo = RemoteRepository(
            apiClient = apiClient,
            secureStorage = secureStorage,
            apiServiceProvider = { fakeApi },
            ioDispatcher = testDispatcher
        )

        fakeApi.disconnectHandler = {
            suspendedGate.await()
            Response.success(RemoteSessionSummary(sessionId = "s", status = "ended"))
        }
        val job = launch {
            repo.disconnect("rsess_cancel")
        }
        runCurrent()
        job.cancel()
        advanceUntilIdle()
        assertTrue(job.isCancelled)

        var caughtCancellation = false
        fakeApi.disconnectHandler = { throw CancellationException("Coroutine cancelled") }
        try {
            repo.disconnect("rsess_direct_cancel")
        } catch (_: CancellationException) {
            caughtCancellation = true
        }
        assertTrue(caughtCancellation)

        fakeApi.disconnectHandler = { throw IOException("Socket closed") }
        val networkErr = repo.disconnect("rsess_io").exceptionOrNull() as? RemoteApiException
        assertEquals(RemoteErrorKind.NETWORK, networkErr?.kind)

        fakeApi.disconnectHandler = { errorResponse(403) }
        val forbiddenErr = repo.disconnect("rsess_403").exceptionOrNull() as? RemoteApiException
        assertEquals(RemoteErrorKind.FORBIDDEN, forbiddenErr?.kind)
    }
}
