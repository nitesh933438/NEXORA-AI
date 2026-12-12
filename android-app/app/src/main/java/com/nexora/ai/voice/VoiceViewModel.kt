package com.nexora.ai.voice

import androidx.lifecycle.DefaultLifecycleObserver
import androidx.lifecycle.LifecycleOwner
import androidx.lifecycle.ViewModel
import androidx.lifecycle.ViewModelProvider
import androidx.lifecycle.viewModelScope
import com.nexora.ai.data.models.MobileVoiceCommandResponse
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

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
        ttsAdapter.stop()
        audioFocusAdapter.abandonFocus()
        _uiState.update {
            it.copy(
                isSpeaking = false,
                audioFocusHeld = false,
                sessionState = VoiceSessionState.INTERRUPTED,
                statusMessage = "Speech interrupted by user."
            )
        }
        return startListening(pushToTalk = false)
    }

    fun stopAllAudio() {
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
                isPushToTalkActive = false,
                audioFocusHeld = false,
                partialTranscript = "",
                statusMessage = "All microphone capture and speech output stopped."
            )
        }
    }

    override fun onStop(owner: LifecycleOwner) {
        onAppBackgrounded()
    }

    fun onAppBackgrounded() {
        appInBackground = true
        speechAdapter.cancel()
        ttsAdapter.stop()
        audioFocusAdapter.abandonFocus()
        _uiState.update {
            it.copy(
                sessionState = VoiceSessionState.PAUSED,
                isListening = false,
                isSpeaking = false,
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
                networkRetriesUsed = 0,
                sessionState = VoiceSessionState.PROCESSING,
                errorMessage = null,
                statusMessage = "Understanding command ($detectedLang)…"
            )
        }

        if (!_uiState.value.isPaired) {
            val reply = when (detectedLang) {
                "hi" -> "डिवाइस पेयर नहीं है। पहले पेयरिंग स्क्रीन से डेस्कटॉप से कनेक्ट करें।"
                "hinglish" -> "Device abhi paired nahi hai. Pehle Desktop se pair karein."
                else -> "Companion is not paired yet. Pair with your Desktop agent to run commands."
            }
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
            return
        }

        viewModelScope.launch {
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
                    _uiState.value.pendingConfirmation == null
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
