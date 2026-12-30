package com.nexora.ai

import com.nexora.ai.data.models.CompanionActionDecisionRequest
import com.nexora.ai.data.models.CompanionActionDecisionResponse
import com.nexora.ai.data.models.CompanionDesktopActionStatusResponse
import com.nexora.ai.data.models.CompanionPendingApprovalDto
import com.nexora.ai.data.models.CompanionToolExecutionDto
import com.nexora.ai.data.models.MobileConverseRequest
import com.nexora.ai.data.models.MobileConverseResponse
import com.nexora.ai.data.models.MobileVoiceCommandCancelResponse
import com.nexora.ai.data.models.MobileVoiceCommandConfirmResponse
import com.nexora.ai.data.models.MobileVoiceCommandResponse
import com.nexora.ai.voice.*
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import org.junit.After
import org.junit.Assert.*
import org.junit.Before
import org.junit.Test

@OptIn(ExperimentalCoroutinesApi::class)
class VoiceViewModelTest {

    private val testDispatcher = StandardTestDispatcher()

    private class FakeSpeechAdapter(var available: Boolean = true) : SpeechRecognizerAdapter {
        var startedCount = 0
        var lastLocale: String? = null
        var stopped = false
        var cancelled = false
        var destroyed = false
        var listener: ((SpeechRecognitionEvent) -> Unit)? = null

        override fun isAvailable(): Boolean = available
        override fun startListening(
            localeTag: String,
            silenceTimeoutMs: Long,
            listener: (SpeechRecognitionEvent) -> Unit
        ) {
            startedCount += 1
            lastLocale = localeTag
            this.listener = listener
        }
        override fun stopListening() { stopped = true }
        override fun cancel() { cancelled = true }
        override fun destroy() { destroyed = true }
    }

    private class FakeTtsAdapter : TtsAdapter {
        var spokenText: String? = null
        var lastLocaleTag: String? = null
        var lastRate: Float? = null
        var lastVolume: Float? = null
        var stopCount = 0
        var shutdownCalled = false
        var activeOnDone: (() -> Unit)? = null

        override fun speak(
            text: String,
            localeTag: String,
            speechRate: Float,
            volume: Float,
            onStarted: () -> Unit,
            onDone: () -> Unit,
            onError: (String) -> Unit
        ) {
            spokenText = text
            lastLocaleTag = localeTag
            lastRate = speechRate
            lastVolume = volume
            activeOnDone = onDone
            onStarted()
        }
        override fun stop() { stopCount += 1 }
        override fun shutdown() { shutdownCalled = true }
    }

    private class FakeAudioFocusAdapter : AudioFocusAdapter {
        var focusCount = 0
        var abandonCount = 0
        override fun requestFocus(forSpeechOutput: Boolean): Boolean {
            focusCount += 1
            return true
        }
        override fun abandonFocus() {
            abandonCount += 1
        }
    }

    private class FakeGateway : VoiceCommandGateway {
        var nextSubmit: VoiceGatewayResult<MobileVoiceCommandResponse> = VoiceGatewayResult.Success(
            MobileVoiceCommandResponse(
                commandId = "cmd_1",
                requestId = "req_1",
                deviceId = "dev_1",
                intentType = "GET_DAILY_BRIEFING",
                actionCategory = "read_only",
                requiredScope = "read_only",
                confirmationRequired = false,
                status = "executed",
                summary = "Daily Briefing ready",
                result = mapOf("message" to "Aaj aapke 2 zaroori kaam hain.")
            )
        )
        var lastCancelledId: String? = null

        override suspend fun submitCommand(
            commandText: String,
            requestId: String
        ): VoiceGatewayResult<MobileVoiceCommandResponse> = nextSubmit

        override suspend fun confirmCommand(
            commandId: String,
            paramsHash: String?
        ): VoiceGatewayResult<MobileVoiceCommandConfirmResponse> = VoiceGatewayResult.Success(
            MobileVoiceCommandConfirmResponse(
                commandId = commandId,
                requestId = "req_1",
                deviceId = "dev_1",
                intentType = "CREATE_TASK",
                status = "executed",
                result = mapOf("message" to "Task created successfully.")
            )
        )

        override suspend fun cancelCommand(commandId: String): VoiceGatewayResult<MobileVoiceCommandCancelResponse> {
            lastCancelledId = commandId
            return VoiceGatewayResult.Success(
                MobileVoiceCommandCancelResponse(commandId = commandId, deviceId = "dev_1", status = "cancelled")
            )
        }
    }

    private class FakeUnifiedGateway : VoiceCommandGateway {
        override val supportsUnifiedConverse: Boolean = true
        var lastRequest: MobileConverseRequest? = null
        var lastDecisionRequest: CompanionActionDecisionRequest? = null
        var streamCancelled = false
        var suspendGate: CompletableDeferred<Unit>? = null
        var eventsToEmit: List<CompanionStreamEvent> = emptyList()
        var nextStreamResult: VoiceGatewayResult<MobileConverseResponse> = VoiceGatewayResult.Success(
            MobileConverseResponse(
                conversationId = "conv_1",
                reply = "Aapka PC online hai aur 2 tasks pending hain.",
                toolExecutions = listOf(
                    CompanionToolExecutionDto(
                        tool = "get_pc_status",
                        label = "Check PC Status",
                        status = "executed",
                        ok = true,
                        verified = true,
                        summary = "PC connected"
                    )
                )
            )
        )
        var nextDecisionResult: VoiceGatewayResult<CompanionActionDecisionResponse> = VoiceGatewayResult.Success(
            CompanionActionDecisionResponse(approvalType = "automation_plan", status = "approved")
        )
        var nextActionStatus: VoiceGatewayResult<CompanionDesktopActionStatusResponse> = VoiceGatewayResult.Success(
            CompanionDesktopActionStatusResponse(actionId = "act_1", actionType = "launch_app", lifecycleState = "executed")
        )

        override suspend fun submitCommand(
            commandText: String,
            requestId: String
        ): VoiceGatewayResult<MobileVoiceCommandResponse> = error("Legacy path unused")

        override suspend fun confirmCommand(
            commandId: String,
            paramsHash: String?
        ): VoiceGatewayResult<MobileVoiceCommandConfirmResponse> = error("Legacy path unused")

        override suspend fun cancelCommand(commandId: String): VoiceGatewayResult<MobileVoiceCommandCancelResponse> =
            error("Legacy path unused")

        override suspend fun streamConverse(
            request: MobileConverseRequest,
            onEvent: suspend (CompanionStreamEvent) -> Unit
        ): VoiceGatewayResult<MobileConverseResponse> {
            lastRequest = request
            for (ev in eventsToEmit) {
                onEvent(ev)
            }
            suspendGate?.let { gate ->
                try {
                    gate.await()
                } catch (e: kotlinx.coroutines.CancellationException) {
                    streamCancelled = true
                    throw e
                }
            }
            return nextStreamResult
        }

        override suspend fun decideApproval(
            request: CompanionActionDecisionRequest
        ): VoiceGatewayResult<CompanionActionDecisionResponse> {
            lastDecisionRequest = request
            return nextDecisionResult
        }

        override suspend fun getDesktopActionStatus(
            actionId: String
        ): VoiceGatewayResult<CompanionDesktopActionStatusResponse> = nextActionStatus
    }

    @Before
    fun setup() {
        Dispatchers.setMain(testDispatcher)
    }

    @After
    fun tearDown() {
        Dispatchers.resetMain()
    }

    @Test
    fun `detects Hindi English and Hinglish accurately and selects matching TTS locale`() {
        assertEquals("hi", VoiceLanguageDetector.detectLanguage("आज की ब्रीफिंग बताओ"))
        assertEquals("hinglish", VoiceLanguageDetector.detectLanguage("Aaj ki briefing batao"))
        assertEquals("en", VoiceLanguageDetector.detectLanguage("Open system status"))

        assertEquals("hi-IN", VoiceLanguageDetector.resolveTtsLocaleTag("नमस्ते, आज 2 टास्क हैं", VoiceLanguageMode.AUTO))
        assertEquals("en-IN", VoiceLanguageDetector.resolveTtsLocaleTag("Aaj aapke 2 tasks hain", VoiceLanguageMode.AUTO))
        assertEquals("en-US", VoiceLanguageDetector.resolveTtsLocaleTag("Task created", VoiceLanguageMode.ENGLISH))
    }

    @Test
    fun `rejects empty input filler noise and TTS speaker echo`() {
        assertFalse(VoiceTranscriptSanitizer.sanitize("").accepted)
        assertFalse(VoiceTranscriptSanitizer.sanitize("   uh hmm ").accepted)
        assertFalse(VoiceTranscriptSanitizer.sanitize("!", 0.9f).accepted)
        val echo = VoiceTranscriptSanitizer.sanitize(
            rawTranscript = "Your daily briefing has 2 tasks due today",
            confidence = 0.85f,
            lastAssistantSpoken = "Your daily briefing has 2 tasks due today.",
            suppressEcho = true
        )
        assertFalse(echo.accepted)
        assertEquals("tts_echo", echo.reason)
        assertTrue(VoiceTranscriptSanitizer.sanitize("naya task banao cloud audit").accepted)
    }

    @Test
    fun `permission denial blocks listening and abandons audio focus`() {
        val speech = FakeSpeechAdapter()
        val tts = FakeTtsAdapter()
        val focus = FakeAudioFocusAdapter()
        val vm = VoiceViewModel(speech, tts, focus, FakeGateway(), isInitiallyPaired = true)

        vm.updateMicPermission(false)
        assertFalse(vm.startListening())
        assertEquals(0, speech.startedCount)
        assertEquals(VoiceSessionState.ERROR, vm.uiState.value.sessionState)
        assertFalse(vm.uiState.value.audioFocusHeld)
    }

    @Test
    fun `barge in stops TTS immediately and transitions cleanly to listening`() {
        val speech = FakeSpeechAdapter()
        val tts = FakeTtsAdapter()
        val focus = FakeAudioFocusAdapter()
        val vm = VoiceViewModel(speech, tts, focus, FakeGateway(), isInitiallyPaired = true)

        vm.updateMicPermission(true)
        vm.speakResponse("Here is your detailed briefing summary.", "en")
        assertTrue(vm.uiState.value.isSpeaking)

        assertTrue(vm.interruptAndListen())
        assertTrue(tts.stopCount >= 1)
        assertFalse(vm.uiState.value.isSpeaking)
        assertTrue(vm.uiState.value.isListening)
        assertEquals(VoiceSessionState.LISTENING, vm.uiState.value.sessionState)
    }

    @Test
    fun `background lifecycle pauses audio cancels recognition and stops TTS`() {
        val speech = FakeSpeechAdapter()
        val tts = FakeTtsAdapter()
        val focus = FakeAudioFocusAdapter()
        val vm = VoiceViewModel(speech, tts, focus, FakeGateway(), isInitiallyPaired = true)

        vm.updateMicPermission(true)
        vm.startListening()
        assertTrue(vm.uiState.value.isListening)

        vm.onAppBackgrounded()
        assertTrue(speech.cancelled)
        assertTrue(tts.stopCount >= 1)
        assertTrue(focus.abandonCount >= 1)
        assertEquals(VoiceSessionState.PAUSED, vm.uiState.value.sessionState)
        assertFalse(vm.uiState.value.isListening)
        assertFalse(vm.startListening())
    }

    @Test
    fun `mutating voice command enters confirmation gate and executes only after confirm`() = runTest {
        val speech = FakeSpeechAdapter()
        val tts = FakeTtsAdapter()
        val focus = FakeAudioFocusAdapter()
        val gateway = FakeGateway()
        gateway.nextSubmit = VoiceGatewayResult.Success(
            MobileVoiceCommandResponse(
                commandId = "cmd_mut_1",
                requestId = "req_mut_1",
                deviceId = "dev_1",
                intentType = "CREATE_TASK",
                actionCategory = "mutating_confirmation_required",
                requiredScope = "app_operations",
                confirmationRequired = true,
                status = "awaiting_confirmation",
                summary = "Create task 'Audit backup'",
                paramsHash = "hash123"
            )
        )
        val vm = VoiceViewModel(speech, tts, focus, gateway, isInitiallyPaired = true)
        vm.updateMicPermission(true)
        vm.processRecognizedSpeech("naya task banao Audit backup", 0.92f)
        advanceUntilIdle()

        assertNotNull(vm.uiState.value.pendingConfirmation)
        assertEquals("CREATE_TASK", vm.uiState.value.pendingConfirmation?.intentType)

        vm.confirmPendingAction()
        advanceUntilIdle()
        assertNull(vm.uiState.value.pendingConfirmation)
        assertEquals("Task created successfully.", vm.uiState.value.lastAssistantResponse)
    }

    @Test
    fun `network error updates retry count cleanly without crashing`() {
        val speech = FakeSpeechAdapter()
        val tts = FakeTtsAdapter()
        val focus = FakeAudioFocusAdapter()
        val vm = VoiceViewModel(speech, tts, focus, FakeGateway(), isInitiallyPaired = true)
        vm.updateMicPermission(true)
        vm.startListening()

        speech.listener?.invoke(
            SpeechRecognitionEvent.Error(
                code = 2,
                message = "Speech network timeout",
                isNetworkError = true
            )
        )

        assertEquals(1, vm.uiState.value.networkRetriesUsed)
        assertEquals(VoiceSessionState.ERROR, vm.uiState.value.sessionState)
        assertFalse(vm.uiState.value.audioFocusHeld)
    }

    @Test
    fun `http 423 locks voice assistant into emergency lock state`() = runTest {
        val speech = FakeSpeechAdapter()
        val tts = FakeTtsAdapter()
        val focus = FakeAudioFocusAdapter()
        val gateway = FakeGateway()
        gateway.nextSubmit = VoiceGatewayResult.Failure(423, "Emergency Stop is active.")
        val vm = VoiceViewModel(speech, tts, focus, gateway, isInitiallyPaired = true)
        vm.updateMicPermission(true)
        vm.processRecognizedSpeech("check system status", 0.95f)
        advanceUntilIdle()

        assertEquals(VoiceSessionState.EMERGENCY_LOCKED, vm.uiState.value.sessionState)
        assertFalse(vm.startListening())
    }

    @Test
    fun `unified voice turn routes through AI brain and populates chat tools and TTS`() = runTest {
        val speech = FakeSpeechAdapter()
        val tts = FakeTtsAdapter()
        val focus = FakeAudioFocusAdapter()
        val gateway = FakeUnifiedGateway()
        gateway.eventsToEmit = listOf(
            CompanionStreamEvent.Started("conv_unified_1", "req_u1"),
            CompanionStreamEvent.ToolStarted("tc_1", "get_pc_status", "Checking PC Status"),
            CompanionStreamEvent.TextChunk("Aapka PC "),
            CompanionStreamEvent.TextChunk("online hai.")
        )
        gateway.nextStreamResult = VoiceGatewayResult.Success(
            MobileConverseResponse(
                conversationId = "conv_unified_1",
                reply = "Aapka PC online hai aur sab theek hai.",
                toolExecutions = listOf(
                    CompanionToolExecutionDto(
                        callId = "tc_1",
                        tool = "get_pc_status",
                        label = "Check PC Status",
                        status = "executed",
                        ok = true,
                        verified = true,
                        summary = "Desktop bridge connected"
                    )
                )
            )
        )

        val vm = VoiceViewModel(speech, tts, focus, gateway, isInitiallyPaired = true)
        vm.updateMicPermission(true)
        vm.processRecognizedSpeech("Jarvis, mera PC status batao", 0.95f)
        advanceUntilIdle()

        assertEquals("voice", gateway.lastRequest?.inputMode)
        assertEquals("hinglish", gateway.lastRequest?.preferredLanguage)
        assertEquals("conv_unified_1", vm.uiState.value.conversationId)
        assertEquals(2, vm.uiState.value.chatMessages.size)
        val assistantMsg = vm.uiState.value.chatMessages.last()
        assertEquals("Aapka PC online hai aur sab theek hai.", assistantMsg.text)
        assertTrue(assistantMsg.toolExecutions.first().verified)
        assertEquals("Aapka PC online hai aur sab theek hai.", tts.spokenText)
    }

    @Test
    fun `sendTextMessage queues desktop approval card and refreshes status cleanly`() = runTest {
        val speech = FakeSpeechAdapter()
        val tts = FakeTtsAdapter()
        val focus = FakeAudioFocusAdapter()
        val gateway = FakeUnifiedGateway()
        val approvalCard = CompanionPendingApprovalDto(
            approvalType = "desktop_action",
            targetId = "act_chrome_1",
            actionId = "act_chrome_1",
            actionType = "launch_app",
            paramsHash = "sha_abc",
            summary = "Launch Google Chrome",
            canCompanionApprove = false,
            requiresPrimaryPcApproval = true
        )
        gateway.eventsToEmit = listOf(
            CompanionStreamEvent.ApprovalRequired(approvalCard)
        )
        gateway.nextStreamResult = VoiceGatewayResult.Success(
            MobileConverseResponse(
                conversationId = "conv_chrome",
                reply = "Chrome kholne ka request Primary PC approval ke liye queue kar diya hai.",
                pendingApprovals = listOf(approvalCard)
            )
        )

        val vm = VoiceViewModel(speech, tts, focus, gateway, isInitiallyPaired = true)
        vm.sendTextMessage("Chrome kholo aur YouTube open karo")
        advanceUntilIdle()

        assertEquals("text", gateway.lastRequest?.inputMode)
        assertEquals(1, vm.uiState.value.pendingApprovals.size)
        assertTrue(vm.uiState.value.pendingApprovals.first().requiresPrimaryPcApproval)

        vm.refreshDesktopActionStatus(approvalCard)
        advanceUntilIdle()
        assertEquals("executed", vm.uiState.value.pendingApprovals.first().resolvedStatus)
    }

    @Test
    fun `interruptAndListen cancels active unified SSE stream and starts listening`() = runTest {
        val speech = FakeSpeechAdapter()
        val tts = FakeTtsAdapter()
        val focus = FakeAudioFocusAdapter()
        val gateway = FakeUnifiedGateway()
        gateway.suspendGate = CompletableDeferred()

        val vm = VoiceViewModel(speech, tts, focus, gateway, isInitiallyPaired = true)
        vm.updateMicPermission(true)
        vm.sendTextMessage("Aaj ka weather aur tasks batao")
        testScheduler.runCurrent()

        assertTrue(vm.uiState.value.isStreamingReply)
        assertTrue(vm.interruptAndListen())
        testScheduler.advanceUntilIdle()

        assertTrue(gateway.streamCancelled)
        assertFalse(vm.uiState.value.isStreamingReply)
        assertTrue(vm.uiState.value.isListening)
    }

    @Test
    fun `parseCompanionSseEvent parses approval_required and chunk frames accurately`() {
        val approvalEv = PairingVoiceCommandGateway.parseCompanionSseEvent(
            "approval_required",
            """{"approval_type":"desktop_action","action_id":"act_99","action_type":"launch_app","params_hash":"ph1","summary":"Launch Chrome","can_companion_approve":false,"requires_primary_pc_approval":true}"""
        )
        assertTrue(approvalEv is CompanionStreamEvent.ApprovalRequired)
        val app = (approvalEv as CompanionStreamEvent.ApprovalRequired).approval
        assertEquals("act_99", app.targetId)
        assertFalse(app.canCompanionApprove)
        assertTrue(app.requiresPrimaryPcApproval)

        val chunkEv = PairingVoiceCommandGateway.parseCompanionSseEvent(
            "chunk",
            """{"delta":"Namaste! "}"""
        )
        assertEquals(CompanionStreamEvent.TextChunk("Namaste! "), chunkEv)
    }
}

