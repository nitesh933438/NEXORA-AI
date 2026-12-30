package com.nexora.ai.voice

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

/**
 * Pluggable offline wake-word detector interface so native Porcupine / TFLite engines can be plugged
 * in cleanly while preserving strict Emergency Stop, mic handoff, and opt-in privacy guarantees.
 */
interface WakeWordEngine {
    val engineName: String
    val requiresBundledModelAsset: Boolean
    fun isReady(): Boolean
    fun start(onDetected: (wakePhrase: String) -> Unit, onError: (String) -> Unit): Boolean
    fun stop()
}

data class WakeWordUiStatus(
    val optInEnabled: Boolean = false,
    val monitoring: Boolean = false,
    val engineName: String = "Explicit Opt-In Gate (Bundled Offline Model Not Included)",
    val statusNote: String = "Disabled by default for microphone privacy. Tap Listen or Hold-to-Talk to speak."
)

/**
 * Coordinates wake-word opt-in gating and safe audio handoff before Android SpeechRecognizer runs.
 * - Never auto-enables background mic capture.
 * - Immediately releases audio capture when Emergency Stop or background pause fires.
 */
class WakeWordController(
    private val engine: WakeWordEngine? = null
) {
    private val _status = MutableStateFlow(
        WakeWordUiStatus(
            optInEnabled = false,
            monitoring = false,
            engineName = engine?.engineName ?: "Opt-In Foreground Gate (Push-to-Talk / Native Keyword Hook)",
            statusNote = if (engine?.isReady() == true) {
                "Offline wake-word engine ready (explicit opt-in required)."
            } else {
                "Disabled by default. Requires explicit opt-in and visible microphone notification."
            }
        )
    )
    val status: StateFlow<WakeWordUiStatus> = _status.asStateFlow()

    fun setOptInEnabled(
        enabled: Boolean,
        hasMicPermission: Boolean,
        isEmergencyLocked: Boolean,
        onWakeDetected: (String) -> Unit
    ) {
        if (!enabled || isEmergencyLocked) {
            stopMonitoring(
                reason = if (isEmergencyLocked) {
                    "Wake-word disabled while Emergency Stop is active."
                } else {
                    "Disabled by user."
                }
            )
            _status.value = _status.value.copy(optInEnabled = false)
            return
        }
        if (!hasMicPermission) {
            _status.value = _status.value.copy(
                optInEnabled = false,
                monitoring = false,
                statusNote = "Grant Microphone permission before enabling hands-free wake mode."
            )
            return
        }

        if (engine != null && engine.isReady()) {
            val started = engine.start(
                onDetected = { phrase ->
                    // Release wake-word engine microphone BEFORE starting SpeechRecognizer
                    engine.stop()
                    _status.value = _status.value.copy(
                        monitoring = false,
                        statusNote = "Wake phrase '$phrase' detected — handing mic to recognizer."
                    )
                    onWakeDetected(phrase)
                },
                onError = { msg ->
                    _status.value = _status.value.copy(
                        monitoring = false,
                        statusNote = msg
                    )
                }
            )
            _status.value = _status.value.copy(
                optInEnabled = true,
                monitoring = started,
                statusNote = if (started) {
                    "Hands-free opt-in active with visible mic privacy indicator."
                } else {
                    "Unable to start wake-word audio engine."
                }
            )
        } else {
            // Honest status when no binary wake-word model asset (.ppn/.tflite) is bundled
            _status.value = _status.value.copy(
                optInEnabled = true,
                monitoring = false,
                statusNote = "Hands-free preference enabled. No offline .ppn/.tflite keyword binary bundled; foreground Listen & Barge-In remain active."
            )
        }
    }

    fun pauseForActiveCommandCapture() {
        engine?.stop()
        _status.value = _status.value.copy(monitoring = false)
    }

    fun stopMonitoring(reason: String = "Stopped.") {
        engine?.stop()
        _status.value = _status.value.copy(
            monitoring = false,
            statusNote = reason
        )
    }
}
