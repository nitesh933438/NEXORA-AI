package com.nexora.ai.voice

import androidx.lifecycle.DefaultLifecycleObserver
import androidx.lifecycle.LifecycleOwner
import androidx.lifecycle.ViewModel
import androidx.lifecycle.ViewModelProvider
import androidx.lifecycle.viewModelScope
import com.nexora.ai.data.models.CompanionActionDecisionRequest
import com.nexora.ai.data.models.CompanionPendingApprovalDto
import com.nexora.ai.data.models.CompanionToolExecutionDto
import com.nexora.ai.data.models.MobileConverseRequest
import com.nexora.ai.data.models.MobileConverseResponse
import com.nexora.ai.data.models.MobileVoiceCommandResponse
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import java.util.TimeZone
import java.util.UUID

class VoiceViewModel(
    private val speechAdapter: SpeechRecognizerAdapter,
    private val ttsAdapter: TtsAdapter,
    private val audioFocusAdapter: AudioFocusAdapter,
    private val commandGateway: VoiceCommandGateway,
    isInitiallyPaired: Boolean = false
) : ViewModel(), DefaultLifecycleObserver {

    private val _uiState = MutableStateFlow(VoiceUiState(isPaired = isInitiallyPaired))
    val uiState: StateFlow<VoiceUiState> = _uiState.asStateFlow()

    private val maxNetworkRetries = 2
    private var appInBackground = false
    private var activeConverseJob: Job? = null

    fun updatePairingStatus(paired: Boolean) {
        _uiState.update { it.copy(isPaired = paired) }
    }

    fun updateMicPermission(granted: Boolean) {
        _uiState.update { state ->
            state.copy(
                micPermissionGranted = granted,
                sessionState = if (!granted && state.isListening) VoiceSessionState.ERROR else state.sessionState,
                isListening = if (!granted) false else state.isListening,
                errorMessage = if (!granted) "Microphone permission denied. Grant audio access to use voice." else null
            )
        }
        if (!granted) {
            speechAdapter.cancel()
            audioFocusAdapter.abandonFocus()
            _uiState.update { it.copy(audioFocusHeld = false) }
        }
    }

    fun updateSettings(transform: (VoiceSettings) -> VoiceSettings) {
        _uiState.update { it.copy(settings = transform(it.settings)) }
    }

    fun startListening(pushToTalk: Boolean = false): Boolean {
        val current = _uiState.value
        if (current.sessionState == VoiceSessionState.EMERGENCY_LOCKED) {
            _uiState.update { it.copy(errorMessage = "Emergency Stop is active. Voice input is locked.") }
            return false
        }
        if (appInBackground) {
            return false
        }
        if (!current.micPermissionGranted) {
            _uiState.update {
                it.copy(
                    sessionState = VoiceSessionState.ERROR,
                    errorMessage = "Microphone permission required before starting voice capture."
                )
            }
            return false
        }
        if (!speechAdapter.isAvailable()) {
            _uiState.update {
                it.copy(
                    sessionState = VoiceSessionState.ERROR,
                    errorMessage = "Speech recognition service unavailable on this device."
                )
            }
            return false
        }

        // Barge-in safety: immediately stop TTS before capturing user speech
        if (current.isSpeaking) {
            ttsAdapter.stop()
        }

        val focusGranted = audioFocusAdapter.requestFocus(forSpeechOutput = false)
        val localeTag = VoiceLanguageDetector.recognitionLocaleForMode(
            current.settings.languageMode,
            current.detectedLanguage
        )

        _uiState.update {
            it.copy(
                sessionState = VoiceSessionState.LISTENING,
                isListening = true,
                isSpeaking = false,
                isPushToTalkActive = pushToTalk,
                audioFocusHeld = focusGranted,
                partialTranscript = "",
                errorMessage = null,
                statusMessage = "Listening ($localeTag)…"
            )
        }

        speechAdapter.startListening(
            localeTag = localeTag,
            silenceTimeoutMs = current.settings.silenceTimeoutMs
        ) { event ->
            handleSpeechEvent(event)
        }
        return true
    }

    fun stopListening() {
        speechAdapter.stopListening()
        _uiState.update {
            it.copy(
                isListening = false,
                isPushToTalkActive = false,
                sessionState = if (it.sessionState == VoiceSessionState.LISTENING) {
                    VoiceSessionState.RECOGNIZING
                } else {
                    it.sessionState
                }
            )
        }
    }

    fun interruptAndListen(): Boolean {
        activeConverseJob?.cancel()
        activeConverseJob = null
        finalizeStreamingPlaceholderOnCancel()
        ttsAdapter.stop()
        audioFocusAdapter.abandonFocus()
        _uiState.update {
            it.copy(
                isSpeaking = false,
                isStreamingReply = false,
                thinkingMessage = null,
                audioFocusHeld = false,
                sessionState = VoiceSessionState.INTERRUPTED,
                statusMessage = "Speech interrupted by user."
            )
        }
        return startListening(pushToTalk = false)
    }

    fun stopAllAudio() {
        activeConverseJob?.cancel()
        activeConverseJob = null
        finalizeStreamingPlaceholderOnCancel()
        speechAdapter.cancel()
        ttsAdapter.stop()
        audioFocusAdapter.abandonFocus()
        _uiState.update {
            it.copy(
                sessionState = if (it.sessionState == VoiceSessionState.EMERGENCY_LOCKED) {
                    VoiceSessionState.EMERGENCY_LOCKED
                } else {
                    VoiceSessionState.IDLE
                },
                isListening = false,
                isSpeaking = false,
                isStreamingReply = false,
                thinkingMessage = null,
                isPushToTalkActive = false,
                audioFocusHeld = false,
                partialTranscript = "",
                statusMessage = "All microphone capture, stream, and speech output stopped."
            )
        }
    }

    fun cancelStreamingReply() {
        activeConverseJob?.cancel()
        activeConverseJob = null
        finalizeStreamingPlaceholderOnCancel()
        _uiState.update {
            it.copy(
                isStreamingReply = false,
                thinkingMessage = null,
                sessionState = if (it.sessionState == VoiceSessionState.PROCESSING) {
                    VoiceSessionState.IDLE
                } else {
                    it.sessionState
                },
                statusMessage = "Response generation cancelled."
            )
        }
    }

    override fun onStop(owner: LifecycleOwner) {
        onAppBackgrounded()
    }

    fun onAppBackgrounded() {
        appInBackground = true
        activeConverseJob?.cancel()
        activeConverseJob = null
        finalizeStreamingPlaceholderOnCancel()
        speechAdapter.cancel()
        ttsAdapter.stop()
        audioFocusAdapter.abandonFocus()
        _uiState.update {
            it.copy(
                sessionState = VoiceSessionState.PAUSED,
                isListening = false,
                isSpeaking = false,
                isStreamingReply = false,
                thinkingMessage = null,
                isPushToTalkActive = false,
                audioFocusHeld = false,
                statusMessage = "Voice paused while app is in background."
            )
        }
    }

    fun onAppForegrounded() {
        appInBackground = false
        _uiState.update { state ->
            if (state.sessionState == VoiceSessionState.PAUSED) {
                state.copy(
                    sessionState = VoiceSessionState.IDLE,
                    statusMessage = "Ready. Tap Listen or hold Push-to-Talk to speak."
                )
            } else {
                state
            }
        }
    }

    private fun handleSpeechEvent(event: SpeechRecognitionEvent) {
        when (event) {
            SpeechRecognitionEvent.ReadyForSpeech -> {
                _uiState.update { it.copy(statusMessage = "Microphone active. Speak now…") }
            }

            SpeechRecognitionEvent.BeginningOfSpeech -> {
                _uiState.update {
                    it.copy(
                        sessionState = VoiceSessionState.RECOGNIZING,
                        statusMessage = "Hearing speech…"
                    )
                }
            }

            is SpeechRecognitionEvent.PartialResult -> {
                val detected = VoiceLanguageDetector.detectLanguage(event.text)
                _uiState.update {
                    it.copy(
                        partialTranscript = event.text,
                        detectedLanguage = detected
                    )
                }
            }

            is SpeechRecognitionEvent.FinalResult -> {
                processRecognizedSpeech(event.text, event.confidence)
            }

            is SpeechRecognitionEvent.Error -> {
                handleSpeechError(event)
            }
        }
    }

    private fun handleSpeechError(event: SpeechRecognitionEvent.Error) {
        audioFocusAdapter.abandonFocus()
        if (event.isPermissionError) {
            updateMicPermission(false)
            return
        }
        if (event.isNetworkError) {
            val nextRetries = _uiState.value.networkRetriesUsed + 1
            _uiState.update {
                it.copy(
                    isListening = false,
                    isPushToTalkActive = false,
                    audioFocusHeld = false,
                    networkRetriesUsed = nextRetries,
                    sessionState = VoiceSessionState.ERROR,
                    errorMessage = if (nextRetries <= maxNetworkRetries) {
                        "Speech network interrupted (retry $nextRetries/$maxNetworkRetries available)."
                    } else {
                        "Speech network unavailable after $maxNetworkRetries attempts. Check connection."
                    },
                    statusMessage = "Voice capture paused due to network error."
                )
            }
            return
        }
        if (event.isNoSpeechOrMatch) {
            _uiState.update {
                it.copy(
                    isListening = false,
                    isPushToTalkActive = false,
                    audioFocusHeld = false,
                    sessionState = VoiceSessionState.IDLE,
                    partialTranscript = "",
                    statusMessage = "No clear speech detected. Tap Listen to try again."
                )
            }
            return
        }
        _uiState.update {
            it.copy(
                isListening = false,
                isPushToTalkActive = false,
                audioFocusHeld = false,
                sessionState = VoiceSessionState.ERROR,
                errorMessage = event.message
            )
        }
    }

    fun sendTextMessage(rawText: String) {
        val cleanText = rawText.replace(Regex("\\s+"), " ").trim()
        if (cleanText.isEmpty()) return
        if (_uiState.value.sessionState == VoiceSessionState.EMERGENCY_LOCKED) {
            _uiState.update { it.copy(errorMessage = "Emergency Stop is active. Conversation is locked.") }
            return
        }
        if (_uiState.value.isSpeaking) {
            ttsAdapter.stop()
            audioFocusAdapter.abandonFocus()
        }
        val detectedLang = VoiceLanguageDetector.detectLanguage(cleanText)
        _uiState.update {
            it.copy(
                isListening = false,
                isSpeaking = false,
                isPushToTalkActive = false,
                audioFocusHeld = false,
                partialTranscript = "",
                finalTranscript = cleanText,
                detectedLanguage = detectedLang,
                lastInputMode = "text",
                networkRetriesUsed = 0,
                sessionState = VoiceSessionState.PROCESSING,
                errorMessage = null,
                statusMessage = "Sending message ($detectedLang)…"
            )
        }
        if (!_uiState.value.isPaired) {
            val reply = when (detectedLang) {
                "hi" -> "डिवाइस पेयर नहीं है। पहले पेयरिंग स्क्रीन से डेस्कटॉप से कनेक्ट करें।"
                "hinglish" -> "Device abhi paired nahi hai. Pehle Desktop se pair karein."
                else -> "Companion is not paired yet. Pair with your Desktop agent to chat with NEXORA."
            }
            appendLocalNotPairedTurn(cleanText, reply, "text", detectedLang)
            return
        }
        dispatchAuthenticatedTurn(cleanText, detectedLang, inputMode = "text")
    }

    fun processRecognizedSpeech(rawText: String, confidence: Float? = null) {
        val current = _uiState.value
        val filtered = VoiceTranscriptSanitizer.sanitize(
            rawTranscript = rawText,
            confidence = confidence,
            lastAssistantSpoken = current.lastAssistantResponse,
            suppressEcho = current.isSpeaking
        )
        audioFocusAdapter.abandonFocus()

        if (!filtered.accepted) {
            _uiState.update {
                it.copy(
                    isListening = false,
                    isPushToTalkActive = false,
                    audioFocusHeld = false,
                    partialTranscript = "",
                    sessionState = VoiceSessionState.IDLE,
                    statusMessage = when (filtered.reason) {
                        "empty", "noise", "filler_noise" -> "Ignored background noise / empty input."
                        "tts_echo" -> "Ignored assistant speaker echo."
                        else -> "Speech unclear (${filtered.reason}). Please repeat."
                    }
                )
            }
            return
        }

        val cleanText = filtered.cleanTranscript
        val detectedLang = VoiceLanguageDetector.detectLanguage(cleanText)

        _uiState.update {
            it.copy(
                isListening = false,
                isPushToTalkActive = false,
                audioFocusHeld = false,
                partialTranscript = "",
                finalTranscript = cleanText,
                detectedLanguage = detectedLang,
                lastInputMode = "voice",
                networkRetriesUsed = 0,
                sessionState = VoiceSessionState.PROCESSING,
                errorMessage = null,
                statusMessage = "Understanding request ($detectedLang)…"
            )
        }

        if (!_uiState.value.isPaired) {
            val reply = when (detectedLang) {
                "hi" -> "डिवाइस पेयर नहीं है। पहले पेयरिंग स्क्रीन से डेस्कटॉप से कनेक्ट करें।"
                "hinglish" -> "Device abhi paired nahi hai. Pehle Desktop se pair karein."
                else -> "Companion is not paired yet. Pair with your Desktop agent to run commands."
            }
            appendLocalNotPairedTurn(cleanText, reply, "voice", detectedLang)
            return
        }

        dispatchAuthenticatedTurn(cleanText, detectedLang, inputMode = "voice")
    }

    private fun appendLocalNotPairedTurn(
        userText: String,
        reply: String,
        inputMode: String,
        detectedLang: String
    ) {
        val userMsg = CompanionChatMessage(
            id = "u_${UUID.randomUUID()}",
            role = "user",
            text = userText,
            inputMode = inputMode
        )
        val assistantMsg = CompanionChatMessage(
            id = "a_${UUID.randomUUID()}",
            role = "assistant",
            text = reply,
            inputMode = inputMode
        )
        _uiState.update {
            it.copy(
                sessionState = VoiceSessionState.IDLE,
                lastAssistantResponse = reply,
                statusMessage = reply,
                chatMessages = it.chatMessages + userMsg + assistantMsg
            )
        }
        if (_uiState.value.settings.autoSpeak) {
            speakResponse(reply, detectedLang)
        }
    }

    private fun dispatchAuthenticatedTurn(
        cleanText: String,
        detectedLang: String,
        inputMode: String
    ) {
        if (!commandGateway.supportsUnifiedConverse) {
            activeConverseJob?.cancel()
            activeConverseJob = viewModelScope.launch {
                when (val res = commandGateway.submitCommand(cleanText)) {
                    is VoiceGatewayResult.Success -> {
                        handleCommandResponse(res.data, detectedLang)
                    }

                    is VoiceGatewayResult.Failure -> {
                        if (res.httpCode == 423) {
                            _uiState.update {
                                it.copy(
                                    sessionState = VoiceSessionState.EMERGENCY_LOCKED,
                                    errorMessage = res.message,
                                    statusMessage = "Emergency Stop active."
                                )
                            }
                        } else {
                            _uiState.update {
                                it.copy(
                                    sessionState = VoiceSessionState.ERROR,
                                    errorMessage = res.message,
                                    statusMessage = "Command could not be completed."
                                )
                            }
                        }
                    }
                }
            }
            return
        }

        val userMsgId = "u_${UUID.randomUUID()}"
        val assistantMsgId = "a_${UUID.randomUUID()}"
        val currentConvId = _uiState.value.conversationId
        val reqId = "and_${UUID.randomUUID()}"
        val userMsg = CompanionChatMessage(
            id = userMsgId,
            role = "user",
            text = cleanText,
            inputMode = inputMode
        )
        val placeholderAssistant = CompanionChatMessage(
            id = assistantMsgId,
            role = "assistant",
            text = "",
            inputMode = inputMode,
            isStreaming = true
        )

        activeConverseJob?.cancel()
        _uiState.update {
            it.copy(
                isStreamingReply = true,
                thinkingMessage = "Connecting to NEXORA AI brain…",
                chatMessages = it.chatMessages + userMsg + placeholderAssistant
            )
        }

        val request = MobileConverseRequest(
            message = cleanText,
            conversationId = currentConvId,
            requestId = reqId,
            inputMode = inputMode,
            preferredLanguage = detectedLang,
            timezone = TimeZone.getDefault().id ?: "UTC"
        )

        activeConverseJob = viewModelScope.launch {
            try {
                val res = commandGateway.streamConverse(request) { event ->
                    handleUnifiedStreamEvent(assistantMsgId, event)
                }
                when (res) {
                    is VoiceGatewayResult.Success -> {
                        finalizeUnifiedTurn(assistantMsgId, res.data, detectedLang)
                    }

                    is VoiceGatewayResult.Failure -> {
                        handleUnifiedFailure(assistantMsgId, res)
                    }
                }
            } catch (_: CancellationException) {
                finalizeStreamingPlaceholderOnCancel()
            }
        }
    }

    private fun handleUnifiedStreamEvent(assistantMsgId: String, event: CompanionStreamEvent) {
        when (event) {
            is CompanionStreamEvent.Started -> {
                if (event.conversationId.isNotBlank()) {
                    _uiState.update { it.copy(conversationId = event.conversationId) }
                }
            }

            is CompanionStreamEvent.AgentStatus -> {
                _uiState.update {
                    it.copy(
                        thinkingMessage = event.message,
                        statusMessage = event.message
                    )
                }
            }

            is CompanionStreamEvent.ToolStarted -> {
                val label = event.label.ifBlank { event.tool }
                _uiState.update {
                    it.copy(
                        thinkingMessage = "Running $label…",
                        statusMessage = "Running $label…"
                    )
                }
            }

            is CompanionStreamEvent.ToolCompleted -> {
                _uiState.update { state ->
                    state.copy(
                        chatMessages = state.chatMessages.map { msg ->
                            if (msg.id == assistantMsgId) {
                                msg.copy(toolExecutions = msg.toolExecutions + event.execution)
                            } else {
                                msg
                            }
                        }
                    )
                }
            }

            is CompanionStreamEvent.ToolFailed -> {
                _uiState.update {
                    it.copy(thinkingMessage = "Tool ${event.tool} failed: ${event.error}")
                }
            }

            is CompanionStreamEvent.ApprovalRequired -> {
                _uiState.update { state ->
                    val filtered = state.pendingApprovals.filterNot {
                        it.approvalType == event.approval.approvalType && it.targetId == event.approval.targetId
                    }
                    state.copy(pendingApprovals = filtered + event.approval)
                }
            }

            is CompanionStreamEvent.TextChunk -> {
                _uiState.update { state ->
                    state.copy(
                        thinkingMessage = null,
                        chatMessages = state.chatMessages.map { msg ->
                            if (msg.id == assistantMsgId) {
                                msg.copy(text = msg.text + event.text)
                            } else {
                                msg
                            }
                        }
                    )
                }
            }

            is CompanionStreamEvent.Done, is CompanionStreamEvent.Failed -> Unit
        }
    }

    private fun finalizeUnifiedTurn(
        assistantMsgId: String,
        response: MobileConverseResponse,
        detectedLang: String
    ) {
        val finalReply = response.reply.trim()
        _uiState.update { state ->
            var nextApprovals = state.pendingApprovals
            for (card in response.pendingApprovals) {
                nextApprovals = nextApprovals.filterNot {
                    it.approvalType == card.approvalType && it.targetId == card.targetId
                } + card
            }
            val updatedMessages = state.chatMessages.map { msg ->
                if (msg.id == assistantMsgId) {
                    val effectiveTools: List<CompanionToolExecutionDto> =
                        if (response.toolExecutions.isNotEmpty()) response.toolExecutions else msg.toolExecutions
                    msg.copy(
                        text = finalReply.ifEmpty { msg.text },
                        isStreaming = false,
                        toolExecutions = effectiveTools,
                        clarificationQuestions = response.clarificationQuestions
                    )
                } else {
                    msg
                }
            }
            val nextSessionState = if (response.emergencyStopped) {
                VoiceSessionState.EMERGENCY_LOCKED
            } else {
                VoiceSessionState.IDLE
            }
            state.copy(
                conversationId = response.conversationId.ifBlank { state.conversationId },
                isStreamingReply = false,
                thinkingMessage = null,
                sessionState = nextSessionState,
                lastAssistantResponse = finalReply,
                statusMessage = if (response.needsClarification) {
                    "Clarification needed."
                } else {
                    "Ready."
                },
                errorMessage = null,
                chatMessages = updatedMessages,
                pendingApprovals = nextApprovals
            )
        }
        if (finalReply.isNotEmpty() && _uiState.value.settings.autoSpeak) {
            speakResponse(finalReply, detectedLang)
        }
    }

    private fun handleUnifiedFailure(
        assistantMsgId: String,
        failure: VoiceGatewayResult.Failure
    ) {
        _uiState.update { state ->
            val updatedMessages = state.chatMessages.filterNot {
                it.id == assistantMsgId && it.text.isBlank()
            }.map { msg ->
                if (msg.id == assistantMsgId) msg.copy(isStreaming = false) else msg
            }
            if (failure.httpCode == 423) {
                state.copy(
                    isStreamingReply = false,
                    thinkingMessage = null,
                    sessionState = VoiceSessionState.EMERGENCY_LOCKED,
                    errorMessage = failure.message,
                    statusMessage = "Emergency Stop active.",
                    chatMessages = updatedMessages
                )
            } else {
                state.copy(
                    isStreamingReply = false,
                    thinkingMessage = null,
                    sessionState = VoiceSessionState.ERROR,
                    errorMessage = failure.message,
                    statusMessage = "Assistant request failed.",
                    chatMessages = updatedMessages
                )
            }
        }
    }

    private fun finalizeStreamingPlaceholderOnCancel() {
        _uiState.update { state ->
            val cleaned = state.chatMessages.mapNotNull { msg ->
                if (msg.role == "assistant" && msg.isStreaming) {
                    if (msg.text.isBlank()) null else msg.copy(isStreaming = false)
                } else {
                    msg
                }
            }
            state.copy(chatMessages = cleaned)
        }
    }

    fun resolveApproval(approval: CompanionPendingApprovalDto, decision: String) {
        if (_uiState.value.sessionState == VoiceSessionState.EMERGENCY_LOCKED) {
            _uiState.update { it.copy(errorMessage = "Emergency Stop is active. Approval decisions are locked.") }
            return
        }
        _uiState.update { it.copy(errorMessage = null, statusMessage = "Updating approval (${decision})…") }
        viewModelScope.launch {
            val res = commandGateway.decideApproval(
                CompanionActionDecisionRequest(
                    approvalType = approval.approvalType,
                    targetId = approval.targetId,
                    decision = decision,
                    expectedParamsHash = approval.paramsHash,
                    executePlan = true
                )
            )
            when (res) {
                is VoiceGatewayResult.Success -> {
                    val statusLabel = res.data.status.ifBlank { decision }
                    val msgText = "Approval '${approval.summary}' updated: $statusLabel."
                    _uiState.update { state ->
                        state.copy(
                            statusMessage = msgText,
                            pendingApprovals = state.pendingApprovals.map { card ->
                                if (card.approvalType == approval.approvalType && card.targetId == approval.targetId) {
                                    card.copy(resolvedStatus = statusLabel)
                                } else {
                                    card
                                }
                            },
                            chatMessages = state.chatMessages + CompanionChatMessage(
                                id = "sys_${UUID.randomUUID()}",
                                role = "assistant",
                                text = msgText,
                                inputMode = "system"
                            )
                        )
                    }
                }

                is VoiceGatewayResult.Failure -> {
                    _uiState.update { state ->
                        state.copy(
                            sessionState = if (res.httpCode == 423) {
                                VoiceSessionState.EMERGENCY_LOCKED
                            } else {
                                state.sessionState
                            },
                            errorMessage = res.message
                        )
                    }
                }
            }
        }
    }

    fun refreshDesktopActionStatus(approval: CompanionPendingApprovalDto) {
        val actionId = approval.actionId ?: approval.targetId
        if (actionId.isBlank()) return
        viewModelScope.launch {
            when (val res = commandGateway.getDesktopActionStatus(actionId)) {
                is VoiceGatewayResult.Success -> {
                    val lifecycle = res.data.lifecycleState.ifBlank { res.data.status ?: "updated" }
                    _uiState.update { state ->
                        state.copy(
                            statusMessage = "Desktop action '$actionId': $lifecycle",
                            pendingApprovals = state.pendingApprovals.map { card ->
                                if (card.approvalType == approval.approvalType && card.targetId == approval.targetId) {
                                    card.copy(resolvedStatus = lifecycle)
                                } else {
                                    card
                                }
                            }
                        )
                    }
                }

                is VoiceGatewayResult.Failure -> {
                    _uiState.update { it.copy(errorMessage = res.message) }
                }
            }
        }
    }

    fun clearConversation() {
        activeConverseJob?.cancel()
        activeConverseJob = null
        _uiState.update {
            it.copy(
                conversationId = null,
                chatMessages = emptyList(),
                pendingApprovals = emptyList(),
                isStreamingReply = false,
                thinkingMessage = null,
                lastAssistantResponse = "",
                errorMessage = null,
                statusMessage = "New conversation started."
            )
        }
    }

    private fun handleCommandResponse(response: MobileVoiceCommandResponse, detectedLang: String) {
        if (response.confirmationRequired || response.status == "awaiting_confirmation") {
            val prompt = when (detectedLang) {
                "hi" -> "क्या मैं यह क्रिया करूँ: ${response.summary}? कृपया पुष्टि करें।"
                "hinglish" -> "Confirm karein: ${response.summary}?"
                else -> "Confirmation required: ${response.summary}. Please confirm or cancel."
            }
            _uiState.update {
                it.copy(
                    sessionState = VoiceSessionState.IDLE,
                    lastAssistantResponse = prompt,
                    pendingConfirmation = PendingVoiceConfirmation(
                        commandId = response.commandId,
                        intentType = response.intentType,
                        summary = response.summary,
                        requiredScope = response.requiredScope,
                        paramsHash = response.paramsHash
                    ),
                    statusMessage = prompt
                )
            }
            if (_uiState.value.settings.autoSpeak) {
                speakResponse(prompt, detectedLang)
            }
            return
        }

        val reply = response.result?.get("message")?.toString()
            ?: response.summary
        _uiState.update {
            it.copy(
                sessionState = VoiceSessionState.IDLE,
                lastAssistantResponse = reply,
                statusMessage = reply
            )
        }
        if (_uiState.value.settings.autoSpeak) {
            speakResponse(reply, detectedLang)
        }
    }

    fun confirmPendingAction() {
        val pending = _uiState.value.pendingConfirmation ?: return
        _uiState.update {
            it.copy(
                pendingConfirmation = null,
                sessionState = VoiceSessionState.PROCESSING,
                statusMessage = "Executing confirmed action…"
            )
        }
        viewModelScope.launch {
            when (val res = commandGateway.confirmCommand(pending.commandId, pending.paramsHash)) {
                is VoiceGatewayResult.Success -> {
                    val reply = res.data.result?.get("message")?.toString() ?: "Action completed."
                    val lang = _uiState.value.detectedLanguage
                    _uiState.update {
                        it.copy(
                            sessionState = VoiceSessionState.IDLE,
                            lastAssistantResponse = reply,
                            statusMessage = reply
                        )
                    }
                    if (_uiState.value.settings.autoSpeak) {
                        speakResponse(reply, lang)
                    }
                }

                is VoiceGatewayResult.Failure -> {
                    _uiState.update {
                        it.copy(
                            sessionState = if (res.httpCode == 423) {
                                VoiceSessionState.EMERGENCY_LOCKED
                            } else {
                                VoiceSessionState.ERROR
                            },
                            errorMessage = res.message
                        )
                    }
                }
            }
        }
    }

    fun cancelPendingAction() {
        val pending = _uiState.value.pendingConfirmation ?: return
        _uiState.update { it.copy(pendingConfirmation = null, statusMessage = "Action cancelled.") }
        viewModelScope.launch {
            commandGateway.cancelCommand(pending.commandId)
        }
    }

    fun speakResponse(text: String, detectedLang: String = _uiState.value.detectedLanguage) {
        if (_uiState.value.sessionState == VoiceSessionState.EMERGENCY_LOCKED || appInBackground) {
            return
        }
        val settings = _uiState.value.settings
        val localeTag = VoiceLanguageDetector.resolveTtsLocaleTag(text, settings.languageMode)
        val focusGranted = audioFocusAdapter.requestFocus(forSpeechOutput = true)
        _uiState.update {
            it.copy(
                sessionState = VoiceSessionState.SPEAKING,
                isSpeaking = true,
                audioFocusHeld = focusGranted
            )
        }
        ttsAdapter.speak(
            text = text,
            localeTag = localeTag,
            speechRate = settings.speechRate,
            volume = settings.volume,
            onStarted = {
                _uiState.update { it.copy(isSpeaking = true, sessionState = VoiceSessionState.SPEAKING) }
            },
            onDone = {
                audioFocusAdapter.abandonFocus()
                val shouldLoop = _uiState.value.settings.handsFree &&
                    !appInBackground &&
                    _uiState.value.sessionState != VoiceSessionState.EMERGENCY_LOCKED &&
                    _uiState.value.pendingConfirmation == null &&
                    _uiState.value.pendingApprovals.none { it.resolvedStatus == null }
                _uiState.update {
                    it.copy(
                        isSpeaking = false,
                        audioFocusHeld = false,
                        sessionState = VoiceSessionState.IDLE,
                        detectedLanguage = detectedLang
                    )
                }
                if (shouldLoop) {
                    startListening(pushToTalk = false)
                }
            },
            onError = { errMsg ->
                audioFocusAdapter.abandonFocus()
                _uiState.update {
                    it.copy(
                        isSpeaking = false,
                        audioFocusHeld = false,
                        sessionState = VoiceSessionState.IDLE,
                        errorMessage = errMsg
                    )
                }
            }
        )
    }

    override fun onCleared() {
        activeConverseJob?.cancel()
        activeConverseJob = null
        speechAdapter.destroy()
        ttsAdapter.shutdown()
        audioFocusAdapter.abandonFocus()
        super.onCleared()
    }

    class Factory(
        private val speechAdapter: SpeechRecognizerAdapter,
        private val ttsAdapter: TtsAdapter,
        private val audioFocusAdapter: AudioFocusAdapter,
        private val commandGateway: VoiceCommandGateway,
        private val isInitiallyPaired: Boolean
    ) : ViewModelProvider.Factory {
        @Suppress("UNCHECKED_CAST")
        override fun <T : ViewModel> create(modelClass: Class<T>): T {
            return VoiceViewModel(
                speechAdapter = speechAdapter,
                ttsAdapter = ttsAdapter,
                audioFocusAdapter = audioFocusAdapter,
                commandGateway = commandGateway,
                isInitiallyPaired = isInitiallyPaired
            ) as T
        }
    }
}
