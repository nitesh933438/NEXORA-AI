package com.nexora.ai

import com.nexora.ai.data.api.ApiClient
import com.nexora.ai.data.api.PairingApiService
import com.nexora.ai.data.models.ChallengeStatusResponse
import com.nexora.ai.data.models.ClaimRequest
import com.nexora.ai.data.models.ClaimResponse
import com.nexora.ai.data.models.DisconnectDeviceResponse
import com.nexora.ai.data.models.MobileVoiceCommandCancelResponse
import com.nexora.ai.data.models.MobileVoiceCommandConfirmRequest
import com.nexora.ai.data.models.MobileVoiceCommandConfirmResponse
import com.nexora.ai.data.models.MobileVoiceCommandRequest
import com.nexora.ai.data.models.MobileVoiceCommandResponse
import com.nexora.ai.data.models.RedeemRequest
import com.nexora.ai.data.models.RedeemResponse
import com.nexora.ai.data.repository.PairingRepository
import com.nexora.ai.pairing.PairingState
import com.nexora.ai.pairing.PairingViewModel
import com.nexora.ai.security.SecureStorage
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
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
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.mockito.Mockito.`when`
import org.mockito.Mockito.mock
import org.mockito.Mockito.never
import org.mockito.Mockito.verify
import retrofit2.Response
import java.io.IOException

private class FakePairingApiService : PairingApiService {
    val claimRequests = mutableListOf<ClaimRequest>()
    val pollCalls = mutableListOf<Pair<String, String>>()
    val redeemRequests = mutableListOf<RedeemRequest>()
    val disconnectHeaders = mutableListOf<String>()

    var claimHandler: suspend (ClaimRequest) -> Response<ClaimResponse> = { req ->
        Response.success(
            ClaimResponse(
                challengeId = req.challengeId,
                status = "claimed_awaiting_approval",
                deviceName = req.deviceName,
                platform = req.platform,
                pollSecret = "ps_secret_123456",
                claimSecret = "cs_secret_123456",
                serverOrigin = req.serverOrigin
            )
        )
    }

    var pollHandler: suspend (String, String) -> Response<ChallengeStatusResponse> = { cid, _ ->
        Response.success(
            ChallengeStatusResponse(
                challengeId = cid,
                status = "claimed_awaiting_approval",
                deviceName = "Pixel 8 Pro",
                claimingPlatform = "android"
            )
        )
    }

    var redeemHandler: suspend (RedeemRequest) -> Response<RedeemResponse> = { req ->
        Response.success(
            RedeemResponse(
                accessToken = "nxr_dev_real42.credential_secret",
                deviceId = "dev_real_42",
                deviceName = "Pixel 8 Pro",
                platform = "android",
                status = "redeemed",
                serverOrigin = req.serverOrigin
            )
        )
    }

    var disconnectHandler: suspend (String) -> Response<DisconnectDeviceResponse> = { _ ->
        Response.success(
            DisconnectDeviceResponse(
                disconnected = true,
                revoked = true,
                alreadyRevoked = false,
                deviceId = "dev_real_42",
                revokedAt = "2026-12-08T12:00:00Z"
            )
        )
    }

    override suspend fun claimChallenge(request: ClaimRequest): Response<ClaimResponse> {
        claimRequests.add(request)
        return claimHandler(request)
    }

    override suspend fun getChallengeStatus(
        challengeId: String,
        pollSecret: String
    ): Response<ChallengeStatusResponse> {
        pollCalls.add(challengeId to pollSecret)
        return pollHandler(challengeId, pollSecret)
    }

    override suspend fun redeemChallenge(request: RedeemRequest): Response<RedeemResponse> {
        redeemRequests.add(request)
        return redeemHandler(request)
    }

    override suspend fun disconnectDevice(authorization: String): Response<DisconnectDeviceResponse> {
        disconnectHeaders.add(authorization)
        return disconnectHandler(authorization)
    }


    override suspend fun submitVoiceCommand(request: MobileVoiceCommandRequest): Response<MobileVoiceCommandResponse> {
        return Response.success(MobileVoiceCommandResponse(
            commandId = "cmd_test",
            requestId = request.requestId,
            deviceId = request.deviceId ?: "dev_test",
            intentType = "test",
            actionCategory = "read_only",
            requiredScope = "assistant.read",
            confirmationRequired = false,
            status = "completed",
            summary = "Test voice command"
        ))
    }

    override suspend fun confirmVoiceCommand(commandId: String, request: MobileVoiceCommandConfirmRequest): Response<MobileVoiceCommandConfirmResponse> {
        return Response.success(MobileVoiceCommandConfirmResponse(commandId, "req_test", "dev_test", "test", "confirmed"))
    }

    override suspend fun cancelVoiceCommand(commandId: String): Response<MobileVoiceCommandCancelResponse> {
        return Response.success(MobileVoiceCommandCancelResponse(commandId, "dev_test", "cancelled"))
    }

    override suspend fun converseUnified(request: com.nexora.ai.data.models.MobileConverseRequest) = unsupportedPairingResponse<com.nexora.ai.data.models.MobileConverseResponse>()
    override suspend fun converseUnifiedStream(request: com.nexora.ai.data.models.MobileConverseRequest) = unsupportedPairingResponse<okhttp3.ResponseBody>()
    override suspend fun getCompanionActionStatus(actionId: String) = unsupportedPairingResponse<com.nexora.ai.data.models.CompanionDesktopActionStatusResponse>()
    override suspend fun decideCompanionAction(request: com.nexora.ai.data.models.CompanionActionDecisionRequest) = unsupportedPairingResponse<com.nexora.ai.data.models.CompanionActionDecisionResponse>()
    override suspend fun listCompanionMemories(query: String?, category: String?, limit: Int) = unsupportedPairingResponse<com.nexora.ai.data.models.CompanionMemoryListResponse>()
    override suspend fun createCompanionMemory(request: com.nexora.ai.data.models.CompanionMemoryCreateRequest) = unsupportedPairingResponse<com.nexora.ai.data.models.CompanionMemoryDto>()
    override suspend fun deleteCompanionMemory(memoryId: String) = unsupportedPairingResponse<Map<String, Any?>>()
    override suspend fun getCompanionPreferences() = unsupportedPairingResponse<com.nexora.ai.data.models.CompanionPreferencesDto>()
    override suspend fun updateCompanionPreferences(request: com.nexora.ai.data.models.CompanionPreferencesPatchRequest) = unsupportedPairingResponse<com.nexora.ai.data.models.CompanionPreferencesDto>()
    override suspend fun enqueueOfflineAction(request: com.nexora.ai.data.models.OfflineQueueEnqueueRequest) = unsupportedPairingResponse<Map<String, Any?>>()
    override suspend fun replayOfflineQueue(limit: Int) = unsupportedPairingResponse<com.nexora.ai.data.models.OfflineQueueReplayResponse>()
    override suspend fun getCrossDeviceOverview() = unsupportedPairingResponse<com.nexora.ai.data.models.CrossDeviceOverviewResponse>()
}

private fun <T> unsupportedPairingResponse(): Response<T> = Response.error(501, "".toResponseBody("text/plain".toMediaType()))

@OptIn(ExperimentalCoroutinesApi::class)
class PairingViewModelTest {

    private val testDispatcher = StandardTestDispatcher()
    private lateinit var apiClient: ApiClient
    private lateinit var secureStorage: SecureStorage
    private lateinit var fakeApi: FakePairingApiService

    @Before
    fun setUp() {
        Dispatchers.setMain(testDispatcher)
        apiClient = ApiClient { null }
        secureStorage = mock(SecureStorage::class.java)
        fakeApi = FakePairingApiService()
    }

    @After
    fun tearDown() {
        Dispatchers.resetMain()
    }

    private fun createViewModel(pollMs: Long = 3000L): PairingViewModel {
        val repo = PairingRepository(
            apiClient = apiClient,
            secureStorage = secureStorage,
            apiServiceProvider = { fakeApi },
            ioDispatcher = testDispatcher
        )
        return PairingViewModel(
            apiClient = apiClient,
            secureStorage = secureStorage,
            repository = repo,
            pollIntervalMs = pollMs
        )
    }

    private fun <T> errorResponse(code: Int): Response<T> {
        return Response.error(
            code,
            """{"detail":"pairing_error"}""".toResponseBody("application/json".toMediaType())
        )
    }

    @Test
    fun testInitialStateIsIdleWhenNoStoredCredentials() {
        val viewModel = createViewModel()
        assertEquals(PairingState.Idle, viewModel.state)
    }

    @Test
    fun testInitialStateUsesStoredRealDeviceIdAndNeverPlaceholder() {
        `when`(secureStorage.getToken(NexoraApplication.KEY_AUTH_TOKEN)).thenReturn("nxr_dev_99.secret")
        `when`(secureStorage.getToken(NexoraApplication.KEY_DEVICE_ID)).thenReturn("dev_real_99")

        val viewModel = createViewModel()
        assertTrue(viewModel.state is PairingState.Connected)
        val connected = viewModel.state as PairingState.Connected
        assertEquals("dev_real_99", connected.deviceId)
        assertNotEquals("paired_device", connected.deviceId)
    }

    @Test
    fun testInitialStateClearsOrphanTokenWhenDeviceIdMissing() {
        `when`(secureStorage.getToken(NexoraApplication.KEY_AUTH_TOKEN)).thenReturn("nxr_dev_orphan.secret")
        `when`(secureStorage.getToken(NexoraApplication.KEY_DEVICE_ID)).thenReturn(null)

        val viewModel = createViewModel()
        assertEquals(PairingState.Idle, viewModel.state)
        verify(secureStorage).clearToken(NexoraApplication.KEY_AUTH_TOKEN)
        verify(secureStorage).clearToken(NexoraApplication.KEY_DEVICE_ID)
    }

    @Test
    fun testInvalidQrPayloadTriggersError() {
        val viewModel = createViewModel()
        viewModel.onQrScanned("malformed_invalid_qr")
        assertTrue(viewModel.state is PairingState.Error)
    }

    @Test
    fun testFullBackendPairingLifecycleClaimPollApproveRedeemConnected() = runTest {
        var pollCount = 0
        fakeApi.pollHandler = { cid, _ ->
            pollCount++
            val nextStatus = if (pollCount == 1) "claimed_awaiting_approval" else "approved"
            Response.success(
                ChallengeStatusResponse(
                    challengeId = cid,
                    status = nextStatus,
                    deviceName = "Pixel 8 Pro",
                    claimingPlatform = "android"
                )
            )
        }

        val viewModel = createViewModel(pollMs = 1000L)
        viewModel.startScanning()
        assertEquals(PairingState.Scanning, viewModel.state)

        val qr = "nexora://pair?v=1&cid=pair_abc12345&t=tok_secret123456&origin=https%3A%2F%2Fapi.nexora.ai"
        viewModel.onQrScanned(qr, deviceName = "Pixel\n 8\tPro")
        runCurrent()

        // Exact ClaimRequest backend contract
        assertEquals(1, fakeApi.claimRequests.size)
        val claimReq = fakeApi.claimRequests[0]
        assertEquals("pair_abc12345", claimReq.challengeId)
        assertEquals("tok_secret123456", claimReq.pairingToken)
        assertEquals("Pixel 8 Pro", claimReq.deviceName)
        assertEquals("android", claimReq.platform)
        assertEquals("https://api.nexora.ai", claimReq.serverOrigin)

        // Awaits approval cleanly without secrets exposed in UI state
        assertEquals(
            PairingState.ClaimedPendingApproval(challengeId = "pair_abc12345", deviceName = "Pixel 8 Pro"),
            viewModel.state
        )

        // First poll returns claimed_awaiting_approval -> still waiting, no redeem
        advanceTimeBy(1000L)
        runCurrent()
        assertEquals(1, fakeApi.pollCalls.size)
        assertEquals("pair_abc12345" to "ps_secret_123456", fakeApi.pollCalls[0])
        assertTrue(viewModel.state is PairingState.ClaimedPendingApproval)
        assertEquals(0, fakeApi.redeemRequests.size)

        // Second poll returns approved -> redeems with exact RedeemRequest -> Connected(dev_real_42)
        advanceTimeBy(1000L)
        advanceUntilIdle()

        assertEquals(2, fakeApi.pollCalls.size)
        assertEquals(1, fakeApi.redeemRequests.size)
        val redeemReq = fakeApi.redeemRequests[0]
        assertEquals("pair_abc12345", redeemReq.challengeId)
        assertEquals("tok_secret123456", redeemReq.pairingToken)
        assertEquals("cs_secret_123456", redeemReq.claimSecret)
        assertEquals("https://api.nexora.ai", redeemReq.serverOrigin)

        assertEquals(PairingState.Connected("dev_real_42"), viewModel.state)
        verify(secureStorage).saveToken(NexoraApplication.KEY_AUTH_TOKEN, "nxr_dev_real42.credential_secret")
        verify(secureStorage).saveToken(NexoraApplication.KEY_DEVICE_ID, "dev_real_42")
    }

    @Test
    fun testTerminalAndUnexpectedPollStatusesNeverTriggerRedeemOrFakeConnected() = runTest {
        val cases = listOf(
            "rejected" to PairingState.Rejected::class.java,
            "cancelled" to PairingState.Rejected::class.java,
            "expired" to PairingState.Expired::class.java,
            "locked_attempts" to PairingState.Error::class.java,
            "redeemed" to PairingState.Error::class.java,
            "unexpected_unknown_status" to PairingState.Error::class.java
        )

        val qr = "nexora://pair?v=1&cid=pair_status_test&t=tok_secret123456&origin=https%3A%2F%2Fapi.nexora.ai"
        for ((status, expectedClass) in cases) {
            fakeApi = FakePairingApiService().apply {
                pollHandler = { cid, _ ->
                    Response.success(ChallengeStatusResponse(challengeId = cid, status = status))
                }
            }
            val viewModel = createViewModel(pollMs = 500L)
            viewModel.startScanning()
            viewModel.onQrScanned(qr)
            runCurrent()
            assertTrue(viewModel.state is PairingState.ClaimedPendingApproval)

            advanceTimeBy(500L)
            advanceUntilIdle()

            assertTrue("Expected ${expectedClass.simpleName} for status=$status but got ${viewModel.state}", expectedClass.isInstance(viewModel.state))
            assertFalse("Status $status must never transition to Connected", viewModel.state is PairingState.Connected)
            assertEquals("Status $status must never call redeem", 0, fakeApi.redeemRequests.size)
        }
    }

    @Test
    fun testPollHttp410ExpiresAnd429RetriesUntilApproved() = runTest {
        val qr = "nexora://pair?v=1&cid=pair_http_poll&t=tok_secret123456&origin=https%3A%2F%2Fapi.nexora.ai"

        // Case 1: HTTP 410 on poll moves to Expired and stops
        fakeApi.pollHandler = { _, _ -> errorResponse(410) }
        val vm410 = createViewModel(pollMs = 500L)
        vm410.startScanning()
        vm410.onQrScanned(qr)
        runCurrent()
        advanceTimeBy(500L)
        advanceUntilIdle()
        assertTrue(vm410.state is PairingState.Expired)
        assertEquals(1, fakeApi.pollCalls.size)

        // Case 2: HTTP 429 retries on next tick and succeeds when approved
        fakeApi = FakePairingApiService()
        var attempt = 0
        fakeApi.pollHandler = { cid, _ ->
            attempt++
            if (attempt == 1) {
                errorResponse(429)
            } else {
                Response.success(ChallengeStatusResponse(challengeId = cid, status = "approved"))
            }
        }
        val vm429 = createViewModel(pollMs = 500L)
        vm429.startScanning()
        vm429.onQrScanned(qr)
        runCurrent()
        advanceTimeBy(500L)
        runCurrent()
        assertTrue(vm429.state is PairingState.ClaimedPendingApproval)

        advanceTimeBy(500L)
        advanceUntilIdle()
        assertEquals(PairingState.Connected("dev_real_42"), vm429.state)
    }

    @Test
    fun testUnpairRevokesOnServerBeforeClearingLocalCredentials() = runTest {
        val rawToken = "nxr_dev_real42.secret_value_123"
        `when`(secureStorage.getToken(NexoraApplication.KEY_AUTH_TOKEN)).thenReturn(rawToken)
        `when`(secureStorage.getToken(NexoraApplication.KEY_DEVICE_ID)).thenReturn("dev_real_42")

        var serverCalledBeforeLocalClear = false
        fakeApi.disconnectHandler = { authHeader ->
            assertEquals("Bearer $rawToken", authHeader)
            verify(secureStorage, never()).clearToken(NexoraApplication.KEY_AUTH_TOKEN)
            verify(secureStorage, never()).clearToken(NexoraApplication.KEY_DEVICE_ID)
            serverCalledBeforeLocalClear = true
            Response.success(
                DisconnectDeviceResponse(
                    disconnected = true,
                    revoked = true,
                    alreadyRevoked = false,
                    deviceId = "dev_real_42"
                )
            )
        }

        val viewModel = createViewModel()
        assertEquals(PairingState.Connected("dev_real_42"), viewModel.state)

        viewModel.unpairDevice()
        assertTrue(viewModel.state is PairingState.Unpairing)
        advanceUntilIdle()

        assertTrue(serverCalledBeforeLocalClear)
        assertEquals(1, fakeApi.disconnectHeaders.size)
        assertEquals("Bearer $rawToken", fakeApi.disconnectHeaders[0])
        assertEquals(PairingState.Idle, viewModel.state)
        verify(secureStorage).clearToken(NexoraApplication.KEY_AUTH_TOKEN)
        verify(secureStorage).clearToken(NexoraApplication.KEY_DEVICE_ID)
        verify(secureStorage).clearToken(NexoraApplication.KEY_PENDING_REVOCATION_DEVICE_ID)
    }

    @Test
    fun testUnpairNetworkFailureEntersPendingRevocationAndNeverClaimsSuccess() = runTest {
        val rawToken = "nxr_dev_netfail.top_secret_token"
        `when`(secureStorage.getToken(NexoraApplication.KEY_AUTH_TOKEN)).thenReturn(rawToken)
        `when`(secureStorage.getToken(NexoraApplication.KEY_DEVICE_ID)).thenReturn("dev_netfail")

        fakeApi.disconnectHandler = { _ -> throw IOException("PC unreachable") }

        val viewModel = createViewModel()
        viewModel.unpairDevice()
        advanceUntilIdle()

        assertTrue(viewModel.state is PairingState.PendingRevocation)
        val pending = viewModel.state as PairingState.PendingRevocation
        assertEquals("dev_netfail", pending.deviceId)
        assertFalse("UI message must never leak device token", pending.message.contains(rawToken))
        verify(secureStorage, never()).clearToken(NexoraApplication.KEY_AUTH_TOKEN)
        verify(secureStorage).saveToken(NexoraApplication.KEY_PENDING_REVOCATION_DEVICE_ID, "dev_netfail")

        // Retry succeeds once PC is reachable (idempotent already_revoked=true)
        fakeApi.disconnectHandler = { _ ->
            Response.success(
                DisconnectDeviceResponse(
                    disconnected = true,
                    revoked = true,
                    alreadyRevoked = true,
                    deviceId = "dev_netfail"
                )
            )
        }
        viewModel.retryPendingRevocation()
        advanceUntilIdle()

        assertEquals(2, fakeApi.disconnectHeaders.size)
        assertEquals(PairingState.Idle, viewModel.state)
        verify(secureStorage).clearToken(NexoraApplication.KEY_AUTH_TOKEN)
        verify(secureStorage).clearToken(NexoraApplication.KEY_DEVICE_ID)
        verify(secureStorage).clearToken(NexoraApplication.KEY_PENDING_REVOCATION_DEVICE_ID)
    }

    @Test
    fun testUnpairUnauthorizedRetainsPendingStateAndAllowsExplicitLocalClear() = runTest {
        val rawToken = "nxr_dev_401.stale_secret"
        `when`(secureStorage.getToken(NexoraApplication.KEY_AUTH_TOKEN)).thenReturn(rawToken)
        `when`(secureStorage.getToken(NexoraApplication.KEY_DEVICE_ID)).thenReturn("dev_401")
        fakeApi.disconnectHandler = { _ -> errorResponse(401) }

        val viewModel = createViewModel()
        viewModel.unpairDevice()
        advanceUntilIdle()

        assertTrue(viewModel.state is PairingState.PendingRevocation)
        val pending = viewModel.state as PairingState.PendingRevocation
        assertEquals(401, pending.httpCode)
        assertFalse(pending.message.contains(rawToken))
        verify(secureStorage, never()).clearToken(NexoraApplication.KEY_AUTH_TOKEN)

        // User explicitly chooses Clear Local Credentials Only
        viewModel.forceClearLocalCredentialsOnly()
        assertEquals(PairingState.Idle, viewModel.state)
        verify(secureStorage).clearToken(NexoraApplication.KEY_AUTH_TOKEN)
        verify(secureStorage).clearToken(NexoraApplication.KEY_DEVICE_ID)
        verify(secureStorage).clearToken(NexoraApplication.KEY_PENDING_REVOCATION_DEVICE_ID)
    }

    @Test
    fun testInitialStateRestoresPendingRevocationAcrossRestart() {
        `when`(secureStorage.getToken(NexoraApplication.KEY_AUTH_TOKEN)).thenReturn("nxr_dev_restart.secret")
        `when`(secureStorage.getToken(NexoraApplication.KEY_DEVICE_ID)).thenReturn("dev_restart")
        `when`(secureStorage.getToken(NexoraApplication.KEY_PENDING_REVOCATION_DEVICE_ID)).thenReturn("dev_restart")

        val viewModel = createViewModel()
        assertTrue(viewModel.state is PairingState.PendingRevocation)
        val pending = viewModel.state as PairingState.PendingRevocation
        assertEquals("dev_restart", pending.deviceId)
    }
}
