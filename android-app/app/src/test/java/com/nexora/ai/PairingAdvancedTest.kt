package com.nexora.ai

import com.google.gson.Gson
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
import com.nexora.ai.data.repository.PairingApiException
import com.nexora.ai.data.repository.PairingRepository
import com.nexora.ai.pairing.PairingState
import com.nexora.ai.pairing.PairingViewModel
import com.nexora.ai.security.SecureStorage
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.runBlocking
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
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNotSame
import org.junit.Assert.assertNull
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.mockito.ArgumentMatchers.anyString
import org.mockito.Mockito.mock
import org.mockito.Mockito.never
import org.mockito.Mockito.verify
import retrofit2.Response
import java.io.BufferedReader
import java.io.InputStreamReader
import java.net.InetAddress
import java.net.ServerSocket
import java.nio.charset.StandardCharsets
import java.util.concurrent.Executors

private fun <T> unsupportedPairingResponse(): Response<T> = Response.error(501, "".toResponseBody("text/plain".toMediaType()))

@OptIn(ExperimentalCoroutinesApi::class)
class PairingAdvancedTest {

    private val testDispatcher = StandardTestDispatcher()

    @Before
    fun setUp() {
        Dispatchers.setMain(testDispatcher)
    }

    @After
    fun tearDown() {
        Dispatchers.resetMain()
    }

    @Test
    fun testValidQrUriParsingAndOriginNormalization() {
        val standard = PairingViewModel.parsePairingQrPayload(
            rawContent = "nexora://pair?v=1&cid=pair_abc12345&t=tok_secret123456&origin=https%3A%2F%2Fapi.nexora.ai",
            configuredBaseUrl = "https://api.nexora.ai/"
        )
        assertNotNull(standard)
        assertEquals("1", standard?.version)
        assertEquals("pair_abc12345", standard?.challengeId)
        assertEquals("tok_secret123456", standard?.pairingToken)
        assertEquals("https://api.nexora.ai", standard?.origin)

        val defaultPortNormalized = PairingViewModel.parsePairingQrPayload(
            rawContent = "nexora://pair?v=1&cid=pair_abc12345&t=tok_secret123456&origin=https%3A%2F%2Fapi.nexora.ai%3A443",
            configuredBaseUrl = "https://api.nexora.ai/"
        )
        assertNotNull(defaultPortNormalized)
        assertEquals("https://api.nexora.ai", defaultPortNormalized?.origin)

        val customOrigin = PairingViewModel.parsePairingQrPayload(
            rawContent = "nexora://pair?v=1&cid=pair_lan_999&t=tok_lan_abcdef12&origin=http%3A%2F%2F192.168.1.25%3A8000",
            configuredBaseUrl = "http://192.168.1.25:8000/api/"
        )
        assertNotNull(customOrigin)
        assertEquals("http://192.168.1.25:8000", customOrigin?.origin)
    }

    @Test
    fun testMaliciousAndMalformedQrUrisRejectedWithoutMutatingBaseUrl() {
        val apiClient = ApiClient { null }
        val initialBaseUrl = apiClient.baseUrl
        val secureStorage = mock(SecureStorage::class.java)

        val invalidPayloads = listOf(
            "https://malicious.com?token=12345678",
            "javascript:alert(1)",
            "nexora://pairing?v=1&cid=pair_123456&t=tok_secret1234&origin=https%3A%2F%2Fapi.nexora.ai",
            "nexora://pair?v=2&cid=pair_123456&t=tok_secret1234&origin=https%3A%2F%2Fapi.nexora.ai",
            "nexora://pair?v=1&t=tok_secret1234&origin=https%3A%2F%2Fapi.nexora.ai",
            "nexora://pair?v=1&cid=pair_123456&origin=https%3A%2F%2Fapi.nexora.ai",
            "nexora://pair?v=1&cid=pair_123456&t=tok_secret1234",
            "nexora://pair?v=1&cid=pair_123456&cid=pair_999999&t=tok_secret1234&origin=https%3A%2F%2Fapi.nexora.ai",
            "nexora://pair?v=1&cid=pair_123456&t=tok_secret1234&origin=https%3A%2F%2Fapi.nexora.ai&extra=1",
            "nexora://pair?v=1&cid=pair_123456&t=tok_%ZZinvalid&origin=https%3A%2F%2Fapi.nexora.ai",
            "nexora://pair?v=1&cid=pair_123456&t=short&origin=https%3A%2F%2Fapi.nexora.ai",
            "nexora://pair?v=1&cid=bad\$id&t=tok_secret1234&origin=https%3A%2F%2Fapi.nexora.ai",
            "nexora://user@pair?v=1&cid=pair_123456&t=tok_secret1234&origin=https%3A%2F%2Fapi.nexora.ai",
            "nexora://pair/subpath?v=1&cid=pair_123456&t=tok_secret1234&origin=https%3A%2F%2Fapi.nexora.ai",
            "nexora://pair?v=1&cid=pair_123456&t=tok_secret1234&origin=https%3A%2F%2Fapi.nexora.ai#frag",
            "nexora://pair?v=1&cid=pair_123456&t=tok_secret1234&origin=https%3A%2F%2Fevil.attacker.example"
        )

        for (payload in invalidPayloads) {
            assertNull("Expected null for invalid QR payload: $payload", PairingViewModel.parsePairingQrPayload(payload, initialBaseUrl))
            val viewModel = PairingViewModel(apiClient, secureStorage)
            viewModel.onQrScanned(payload)
            assertTrue("Expected Error state for payload: $payload", viewModel.state is PairingState.Error)
            assertEquals("QR rejection must never mutate configured ApiClient baseUrl", initialBaseUrl, apiClient.baseUrl)
        }
    }

    @Test
    fun testGsonWireContractMatchesBackendModelsWithoutDeviceType() {
        val gson = Gson()
        val claimJson = gson.toJson(
            ClaimRequest(
                challengeId = "pair_abc12345",
                pairingToken = "tok_secret123456",
                deviceName = "Pixel 8 Pro",
                platform = "android",
                serverOrigin = "https://api.nexora.ai"
            )
        )
        assertTrue(claimJson.contains("\"challenge_id\":\"pair_abc12345\""))
        assertTrue(claimJson.contains("\"pairing_token\":\"tok_secret123456\""))
        assertTrue(claimJson.contains("\"device_name\":\"Pixel 8 Pro\""))
        assertTrue(claimJson.contains("\"platform\":\"android\""))
        assertTrue(claimJson.contains("\"server_origin\":\"https://api.nexora.ai\""))
        assertFalse(claimJson.contains("device_type"))

        val redeemJson = gson.toJson(
            RedeemRequest(
                challengeId = "pair_abc12345",
                pairingToken = "tok_secret123456",
                claimSecret = "cs_secret_123456",
                serverOrigin = "https://api.nexora.ai"
            )
        )
        assertTrue(redeemJson.contains("\"challenge_id\":\"pair_abc12345\""))
        assertTrue(redeemJson.contains("\"pairing_token\":\"tok_secret123456\""))
        assertTrue(redeemJson.contains("\"claim_secret\":\"cs_secret_123456\""))
        assertTrue(redeemJson.contains("\"server_origin\":\"https://api.nexora.ai\""))

        val statusObj = gson.fromJson(
            """{"challenge_id":"pair_abc12345","status":"claimed_awaiting_approval","claiming_device_name":"Pixel 8","claiming_platform":"android"}""",
            ChallengeStatusResponse::class.java
        )
        assertEquals("claimed_awaiting_approval", statusObj.status)
        assertEquals("Pixel 8", statusObj.deviceName)
        assertEquals("android", statusObj.claimingPlatform)

        val redeemObj = gson.fromJson(
            """{"device_id":"dev_real_100","device_credential":"nxr_dev_100.secret","device_name":"Pixel 8","platform":"android","status":"redeemed"}""",
            RedeemResponse::class.java
        )
        assertEquals("dev_real_100", redeemObj.deviceId)
        assertEquals("nxr_dev_100.secret", redeemObj.accessToken)
    }

    @Test
    fun testDuplicateScanSuppressionWhileClaimIsInFlight() = runTest {
        val claimGate = CompletableDeferred<Response<ClaimResponse>>()
        var claimCallCount = 0
        var pollStatusCount = 0

        val fakeApi = object : PairingApiService {
            override suspend fun claimChallenge(request: ClaimRequest): Response<ClaimResponse> {
                claimCallCount++
                return claimGate.await()
            }

            override suspend fun getChallengeStatus(challengeId: String, pollSecret: String): Response<ChallengeStatusResponse> {
                pollStatusCount++
                return Response.success(ChallengeStatusResponse(challengeId = challengeId, status = "approved"))
            }

            override suspend fun redeemChallenge(request: RedeemRequest): Response<RedeemResponse> {
                return Response.success(RedeemResponse(accessToken = "nxr_dev_dup.secret", deviceId = "dev_dup_1"))
            }

            override suspend fun disconnectDevice(authorization: String): Response<DisconnectDeviceResponse> {
                return Response.success(DisconnectDeviceResponse(disconnected = true, revoked = true, deviceId = "dev_dup_1"))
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

        val apiClient = ApiClient { null }
        val secureStorage = mock(SecureStorage::class.java)
        val repository = PairingRepository(apiClient, secureStorage, ioDispatcher = testDispatcher, apiServiceProvider = { fakeApi })
        val viewModel = PairingViewModel(apiClient, secureStorage, repository, pollIntervalMs = 500L)

        val qr = "nexora://pair?v=1&cid=pair_dup_1234&t=tok_secret123456&origin=https%3A%2F%2Fapi.nexora.ai"
        viewModel.startScanning()
        repeat(5) {
            viewModel.onQrScanned(qr)
        }
        runCurrent()

        assertEquals(1, claimCallCount)
        assertEquals(PairingState.Scanning, viewModel.state)

        claimGate.complete(
            Response.success(
                ClaimResponse(
                    challengeId = "pair_dup_1234",
                    status = "claimed_awaiting_approval",
                    pollSecret = "ps_dup_123",
                    claimSecret = "cs_dup_123"
                )
            )
        )
        runCurrent()
        assertTrue(viewModel.state is PairingState.ClaimedPendingApproval)

        advanceTimeBy(500L)
        advanceUntilIdle()
        assertEquals(1, pollStatusCount)
        assertEquals(PairingState.Connected("dev_dup_1"), viewModel.state)
    }

    @Test
    fun testStaleClaimResponseAfterCancelCannotOverwriteNewPairingAttempt() = runTest {
        val firstClaimGate = CompletableDeferred<Response<ClaimResponse>>()
        var callNum = 0

        val fakeApi = object : PairingApiService {
            override suspend fun claimChallenge(request: ClaimRequest): Response<ClaimResponse> {
                callNum++
                return if (callNum == 1) {
                    firstClaimGate.await()
                } else {
                    Response.success(
                        ClaimResponse(
                            challengeId = request.challengeId,
                            status = "claimed_awaiting_approval",
                            pollSecret = "ps_second",
                            claimSecret = "cs_second"
                        )
                    )
                }
            }

            override suspend fun getChallengeStatus(challengeId: String, pollSecret: String): Response<ChallengeStatusResponse> {
                return Response.success(ChallengeStatusResponse(challengeId = challengeId, status = "approved"))
            }

            override suspend fun redeemChallenge(request: RedeemRequest): Response<RedeemResponse> {
                return Response.success(RedeemResponse(accessToken = "nxr_dev_second.secret", deviceId = "dev_second"))
            }

            override suspend fun disconnectDevice(authorization: String): Response<DisconnectDeviceResponse> {
                return Response.success(DisconnectDeviceResponse(disconnected = true, revoked = true, deviceId = "dev_second"))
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

        val apiClient = ApiClient { null }
        val secureStorage = mock(SecureStorage::class.java)
        val repository = PairingRepository(apiClient, secureStorage, ioDispatcher = testDispatcher, apiServiceProvider = { fakeApi })
        val viewModel = PairingViewModel(apiClient, secureStorage, repository, pollIntervalMs = 500L)

        viewModel.startScanning()
        viewModel.onQrScanned("nexora://pair?v=1&cid=pair_first_1111&t=tok_first123456&origin=https%3A%2F%2Fapi.nexora.ai")
        runCurrent()

        // Cancel first attempt and begin a fresh scan
        viewModel.cancelPairing()
        assertEquals(PairingState.Idle, viewModel.state)
        viewModel.startScanning()
        viewModel.onQrScanned("nexora://pair?v=1&cid=pair_second_2222&t=tok_second123456&origin=https%3A%2F%2Fapi.nexora.ai")
        runCurrent()

        assertEquals(
            PairingState.ClaimedPendingApproval(challengeId = "pair_second_2222", deviceName = PairingViewModel.DEFAULT_DEVICE_NAME),
            viewModel.state
        )

        // Late/stale failure or success for attempt 1 resolves now; must be ignored
        firstClaimGate.complete(Response.error(410, """{"detail":"expired"}""".toResponseBody("application/json".toMediaType())))
        runCurrent()
        assertTrue(viewModel.state is PairingState.ClaimedPendingApproval)

        advanceTimeBy(500L)
        advanceUntilIdle()
        assertEquals(PairingState.Connected("dev_second"), viewModel.state)
    }

    @Test
    fun testStateTransitionsTerminal() {
        val expiredState = PairingState.Expired("Challenge expired")
        val rejectedState = PairingState.Rejected("Rejected by user")
        val errorState = PairingState.Error("Network error")

        assertEquals("Challenge expired", expiredState.message)
        assertEquals("Rejected by user", rejectedState.message)
        assertEquals("Network error", errorState.message)
    }

    @Test
    fun testPairingRepositoryRefreshesServiceWhenBaseUrlChangesAfterPriorUse() = runBlocking {
        val apiClient = ApiClient { null }
        val secureStorage = mock(SecureStorage::class.java)
        val repository = PairingRepository(apiClient, secureStorage)

        val initialService1 = repository.currentApiService()
        val initialService2 = repository.currentApiService()
        assertSame(initialService1, initialService2)

        apiClient.updateBaseUrl("https://desktop-updated.nexora.internal:8443/api")
        val updatedService1 = repository.currentApiService()
        val updatedService2 = repository.currentApiService()
        assertNotSame(initialService1, updatedService1)
        assertSame(updatedService1, updatedService2)

        val executor = Executors.newFixedThreadPool(2)
        val serverA = ServerSocket(0, 1, InetAddress.getByName("localhost")).apply { soTimeout = 5000 }
        val serverB = ServerSocket(0, 1, InetAddress.getByName("localhost")).apply { soTimeout = 5000 }
        var serverACount = 0
        var serverBCount = 0
        try {
            val futureA = executor.submit {
                serverA.accept().use { sock ->
                    serverACount++
                    val reader = BufferedReader(InputStreamReader(sock.getInputStream()))
                    while (true) {
                        val line = reader.readLine() ?: break
                        if (line.isEmpty()) break
                    }
                    val body = """{"challenge_id":"ch_a","status":"claimed_awaiting_approval","poll_secret":"ps_a","claim_secret":"cs_a"}"""
                    val resp = "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: ${body.length}\r\nConnection: close\r\n\r\n$body"
                    sock.getOutputStream().write(resp.toByteArray(StandardCharsets.UTF_8))
                }
            }
            val futureB = executor.submit {
                serverB.accept().use { sock ->
                    serverBCount++
                    val reader = BufferedReader(InputStreamReader(sock.getInputStream()))
                    while (true) {
                        val line = reader.readLine() ?: break
                        if (line.isEmpty()) break
                    }
                    val body = """{"challenge_id":"ch_b","status":"claimed_awaiting_approval","poll_secret":"ps_b","claim_secret":"cs_b"}"""
                    val resp = "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: ${body.length}\r\nConnection: close\r\n\r\n$body"
                    sock.getOutputStream().write(resp.toByteArray(StandardCharsets.UTF_8))
                }
            }

            assertTrue(apiClient.updateBaseUrl("http://localhost:${serverA.localPort}"))
            val resA = repository.claim("ch_a", "tok_12345678", "Pixel")
            assertTrue(resA.isSuccess)
            assertEquals("ch_a", resA.getOrNull()?.challengeId)

            assertTrue(apiClient.updateBaseUrl("http://localhost:${serverB.localPort}"))
            val resB = repository.claim("ch_b", "tok_12345678", "Pixel")
            assertTrue(resB.isSuccess)
            assertEquals("ch_b", resB.getOrNull()?.challengeId)

            futureA.get()
            futureB.get()
            assertEquals(1, serverACount)
            assertEquals(1, serverBCount)
        } finally {
            serverA.close()
            serverB.close()
            executor.shutdownNow()
        }
    }

    @Test
    fun testPairingRepositoryMapsHttpErrorsSafelyWithoutLeakingRawErrorBody() = runBlocking {
        val sensitiveLeak = "INTERNAL_STACK_TRACE_nxr_secret_leak_999"
        val fakeApi = object : PairingApiService {
            override suspend fun claimChallenge(request: ClaimRequest): Response<ClaimResponse> =
                Response.error(401, """{"detail":"$sensitiveLeak"}""".toResponseBody("application/json".toMediaType()))

            override suspend fun getChallengeStatus(
                challengeId: String,
                pollSecret: String
            ): Response<ChallengeStatusResponse> =
                Response.error(410, """{"detail":"$sensitiveLeak"}""".toResponseBody("application/json".toMediaType()))

            override suspend fun redeemChallenge(request: RedeemRequest): Response<RedeemResponse> =
                Response.error(403, """{"detail":"$sensitiveLeak"}""".toResponseBody("application/json".toMediaType()))

            override suspend fun disconnectDevice(authorization: String): Response<DisconnectDeviceResponse> =
                Response.error(401, """{"detail":"$sensitiveLeak"}""".toResponseBody("application/json".toMediaType()))
        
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

        val apiClient = ApiClient { null }
        val secureStorage = mock(SecureStorage::class.java)
        val repository = PairingRepository(apiClient, secureStorage) { fakeApi }

        val claimErr = repository.claim("ch_1", "tok_12345678", "Pixel").exceptionOrNull() as? PairingApiException
        assertEquals(401, claimErr?.httpCode)
        assertTrue(claimErr?.message?.contains("401") == true)
        assertFalse(claimErr?.message?.contains(sensitiveLeak) == true)

        val pollErr = repository.pollStatus("ch_1", "ps_1").exceptionOrNull() as? PairingApiException
        assertEquals(410, pollErr?.httpCode)
        assertTrue(pollErr?.message?.contains("410") == true)
        assertFalse(pollErr?.message?.contains(sensitiveLeak) == true)

        val redeemErr = repository.redeem("ch_1", "tok_12345678", "cs_12345678").exceptionOrNull() as? PairingApiException
        assertEquals(403, redeemErr?.httpCode)
        assertTrue(redeemErr?.message?.contains("403") == true)
        assertFalse(redeemErr?.message?.contains(sensitiveLeak) == true)

        verify(secureStorage, never()).saveToken(anyString(), anyString())
    }

    @Test
    fun testPairingRepositoryRejectsIncompleteRedeemPayloadWithoutSaving() = runBlocking {
        val fakeApi = object : PairingApiService {
            override suspend fun claimChallenge(request: ClaimRequest): Response<ClaimResponse> =
                Response.error(500, "".toResponseBody("application/json".toMediaType()))

            override suspend fun getChallengeStatus(challengeId: String, pollSecret: String): Response<ChallengeStatusResponse> =
                Response.error(500, "".toResponseBody("application/json".toMediaType()))

            override suspend fun redeemChallenge(request: RedeemRequest): Response<RedeemResponse> =
                Response.success(RedeemResponse(accessToken = "   ", deviceId = "dev_1"))

            override suspend fun disconnectDevice(authorization: String): Response<DisconnectDeviceResponse> =
                Response.error(500, "".toResponseBody("application/json".toMediaType()))
        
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

        val apiClient = ApiClient { null }
        val secureStorage = mock(SecureStorage::class.java)
        val repository = PairingRepository(apiClient, secureStorage) { fakeApi }

        val res = repository.redeem("ch_1", "tok_12345678", "cs_12345678")
        assertTrue(res.isFailure)
        verify(secureStorage, never()).saveToken(anyString(), anyString())
    }

    @Test
    fun testPairingRepositoryPropagatesCancellationException() = runBlocking {
        val fakeApi = object : PairingApiService {
            override suspend fun claimChallenge(request: ClaimRequest): Response<ClaimResponse> {
                throw CancellationException("Pairing claim cancelled")
            }

            override suspend fun getChallengeStatus(
                challengeId: String,
                pollSecret: String
            ): Response<ChallengeStatusResponse> {
                throw CancellationException("Pairing poll cancelled")
            }

            override suspend fun redeemChallenge(request: RedeemRequest): Response<RedeemResponse> {
                throw CancellationException("Pairing redeem cancelled")
            }

            override suspend fun disconnectDevice(authorization: String): Response<DisconnectDeviceResponse> {
                throw CancellationException("Disconnect cancelled")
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

        val apiClient = ApiClient { null }
        val secureStorage = mock(SecureStorage::class.java)
        val repository = PairingRepository(apiClient, secureStorage) { fakeApi }

        var claimCancelled = false
        try {
            repository.claim("ch_1", "tok_12345678", "Pixel")
        } catch (_: CancellationException) {
            claimCancelled = true
        }
        assertTrue(claimCancelled)

        var pollCancelled = false
        try {
            repository.pollStatus("ch_1", "ps_1")
        } catch (_: CancellationException) {
            pollCancelled = true
        }
        assertTrue(pollCancelled)

        var redeemCancelled = false
        try {
            repository.redeem("ch_1", "tok_12345678", "cs_12345678")
        } catch (_: CancellationException) {
            redeemCancelled = true
        }
        assertTrue(redeemCancelled)
    }
}
