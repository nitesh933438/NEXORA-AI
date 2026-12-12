package com.nexora.ai.voice

import android.content.Context
import android.content.Intent
import android.media.AudioAttributes
import android.media.AudioFocusRequest
import android.media.AudioManager
import android.os.Build
import android.os.Bundle
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import android.speech.tts.TextToSpeech
import android.speech.tts.UtteranceProgressListener
import com.nexora.ai.data.api.PairingApiService
import com.nexora.ai.data.models.MobileVoiceCommandCancelResponse
import com.nexora.ai.data.models.MobileVoiceCommandConfirmRequest
import com.nexora.ai.data.models.MobileVoiceCommandConfirmResponse
import com.nexora.ai.data.models.MobileVoiceCommandRequest
import com.nexora.ai.data.models.MobileVoiceCommandResponse
import java.io.IOException
import java.util.Locale
import java.util.UUID

sealed class SpeechRecognitionEvent {
    object ReadyForSpeech : SpeechRecognitionEvent()
    object BeginningOfSpeech : SpeechRecognitionEvent()
    data class PartialResult(val text: String) : SpeechRecognitionEvent()
    data class FinalResult(val text: String, val confidence: Float?) : SpeechRecognitionEvent()
    data class Error(
        val code: Int,
        val message: String,
        val isNetworkError: Boolean = false,
        val isPermissionError: Boolean = false,
        val isNoSpeechOrMatch: Boolean = false
    ) : SpeechRecognitionEvent()
}

interface SpeechRecognizerAdapter {
    fun isAvailable(): Boolean
    fun startListening(localeTag: String, silenceTimeoutMs: Long, listener: (SpeechRecognitionEvent) -> Unit)
    fun stopListening()
    fun cancel()
    fun destroy()
}

interface TtsAdapter {
    fun speak(
        text: String,
        localeTag: String,
        speechRate: Float,
        volume: Float,
        onStarted: () -> Unit,
        onDone: () -> Unit,
        onError: (String) -> Unit
    )
    fun stop()
    fun shutdown()
}

interface AudioFocusAdapter {
    fun requestFocus(forSpeechOutput: Boolean): Boolean
    fun abandonFocus()
}

sealed class VoiceGatewayResult<out T> {
    data class Success<T>(val data: T) : VoiceGatewayResult<T>()
    data class Failure(val httpCode: Int?, val message: String, val isNetworkError: Boolean = false) :
        VoiceGatewayResult<Nothing>()
}

interface VoiceCommandGateway {
    suspend fun submitCommand(
        commandText: String,
        requestId: String = "and_${UUID.randomUUID()}"
    ): VoiceGatewayResult<MobileVoiceCommandResponse>

    suspend fun confirmCommand(
        commandId: String,
        paramsHash: String?
    ): VoiceGatewayResult<MobileVoiceCommandConfirmResponse>

    suspend fun cancelCommand(commandId: String): VoiceGatewayResult<MobileVoiceCommandCancelResponse>
}

class AndroidSpeechRecognizerAdapter(private val context: Context) : SpeechRecognizerAdapter {
    private var recognizer: SpeechRecognizer? = null

    override fun isAvailable(): Boolean = SpeechRecognizer.isRecognitionAvailable(context)

    override fun startListening(
        localeTag: String,
        silenceTimeoutMs: Long,
        listener: (SpeechRecognitionEvent) -> Unit
    ) {
        if (!isAvailable()) {
            listener(
                SpeechRecognitionEvent.Error(
                    code = SpeechRecognizer.ERROR_CLIENT,
                    message = "Speech recognition service is unavailable on this device."
                )
            )
            return
        }

        destroy()
        val instance = SpeechRecognizer.createSpeechRecognizer(context)
        recognizer = instance

        instance.setRecognitionListener(object : RecognitionListener {
            override fun onReadyForSpeech(params: Bundle?) {
                listener(SpeechRecognitionEvent.ReadyForSpeech)
            }

            override fun onBeginningOfSpeech() {
                listener(SpeechRecognitionEvent.BeginningOfSpeech)
            }

            override fun onRmsChanged(rmsdB: Float) = Unit
            override fun onBufferReceived(buffer: ByteArray?) = Unit
            override fun onEndOfSpeech() = Unit

            override fun onError(error: Int) {
                val msg = when (error) {
                    SpeechRecognizer.ERROR_INSUFFICIENT_PERMISSIONS ->
                        "Microphone permission is required for voice input."
                    SpeechRecognizer.ERROR_NETWORK, SpeechRecognizer.ERROR_NETWORK_TIMEOUT ->
                        "Speech recognition network timeout."
                    SpeechRecognizer.ERROR_NO_MATCH ->
                        "Did not catch any clear speech."
                    SpeechRecognizer.ERROR_SPEECH_TIMEOUT ->
                        "No speech detected before timeout."
                    SpeechRecognizer.ERROR_AUDIO ->
                        "Microphone audio capture error."
                    else -> "Speech recognition error ($error)."
                }
                listener(
                    SpeechRecognitionEvent.Error(
                        code = error,
                        message = msg,
                        isNetworkError = error == SpeechRecognizer.ERROR_NETWORK ||
                            error == SpeechRecognizer.ERROR_NETWORK_TIMEOUT,
                        isPermissionError = error == SpeechRecognizer.ERROR_INSUFFICIENT_PERMISSIONS,
                        isNoSpeechOrMatch = error == SpeechRecognizer.ERROR_NO_MATCH ||
                            error == SpeechRecognizer.ERROR_SPEECH_TIMEOUT
                    )
                )
            }

            override fun onResults(results: Bundle?) {
                val matches = results?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)
                val scores = results?.getFloatArray(SpeechRecognizer.CONFIDENCE_SCORES)
                val bestText = matches?.firstOrNull().orEmpty()
                val bestConfidence = scores?.firstOrNull()
                listener(SpeechRecognitionEvent.FinalResult(bestText, bestConfidence))
            }

            override fun onPartialResults(partialResults: Bundle?) {
                val partial = partialResults
                    ?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)
                    ?.firstOrNull()
                    .orEmpty()
                if (partial.isNotBlank()) {
                    listener(SpeechRecognitionEvent.PartialResult(partial))
                }
            }

            override fun onEvent(eventType: Int, params: Bundle?) = Unit
        })

        val intent = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
            putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
            putExtra(RecognizerIntent.EXTRA_LANGUAGE, localeTag)
            putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true)
            putExtra(RecognizerIntent.EXTRA_SPEECH_INPUT_COMPLETE_SILENCE_LENGTH_MILLIS, silenceTimeoutMs)
        }
        instance.startListening(intent)
    }

    override fun stopListening() {
        recognizer?.stopListening()
    }

    override fun cancel() {
        recognizer?.cancel()
    }

    override fun destroy() {
        recognizer?.destroy()
        recognizer = null
    }
}

class AndroidTtsAdapter(context: Context) : TtsAdapter {
    private var tts: TextToSpeech? = null
    private var ready: Boolean = false
    private var pendingAction: (() -> Unit)? = null

    init {
        tts = TextToSpeech(context.applicationContext) { status ->
            ready = status == TextToSpeech.SUCCESS
            if (ready) {
                pendingAction?.invoke()
                pendingAction = null
            }
        }
    }

    override fun speak(
        text: String,
        localeTag: String,
        speechRate: Float,
        volume: Float,
        onStarted: () -> Unit,
        onDone: () -> Unit,
        onError: (String) -> Unit
    ) {
        val clean = text.trim()
        if (clean.isEmpty()) {
            onDone()
            return
        }

        val executeSpeak: () -> Unit = {
            val engine = tts
            if (engine == null || !ready) {
                onError("Text-to-Speech engine not ready.")
            } else {
                val locale = when (localeTag) {
                    "hi-IN" -> Locale("hi", "IN")
                    "en-IN" -> Locale("en", "IN")
                    else -> Locale.US
                }
                engine.language = locale
                engine.setSpeechRate(speechRate.coerceIn(0.5f, 2.0f))

                val utteranceId = "nexora_tts_${System.currentTimeMillis()}"
                engine.setOnUtteranceProgressListener(object : UtteranceProgressListener() {
                    override fun onStart(id: String?) {
                        onStarted()
                    }

                    override fun onDone(id: String?) {
                        onDone()
                    }

                    @Deprecated("Deprecated in Java")
                    override fun onError(id: String?) {
                        onError("TTS playback interrupted or failed.")
                    }
                })

                val params = Bundle().apply {
                    putFloat(TextToSpeech.Engine.KEY_PARAM_VOLUME, volume.coerceIn(0.0f, 1.0f))
                }
                engine.speak(clean, TextToSpeech.QUEUE_FLUSH, params, utteranceId)
            }
            Unit
        }

        if (ready) {
            executeSpeak()
        } else {
            pendingAction = executeSpeak
        }
    }

    override fun stop() {
        pendingAction = null
        tts?.stop()
    }

    override fun shutdown() {
        pendingAction = null
        tts?.stop()
        tts?.shutdown()
        tts = null
        ready = false
    }
}

class AndroidAudioFocusAdapter(context: Context) : AudioFocusAdapter {
    private val audioManager = context.getSystemService(Context.AUDIO_SERVICE) as AudioManager
    private var focusRequest: AudioFocusRequest? = null

    override fun requestFocus(forSpeechOutput: Boolean): Boolean {
        return if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val usage = if (forSpeechOutput) {
                AudioAttributes.USAGE_ASSISTANT
            } else {
                AudioAttributes.USAGE_VOICE_COMMUNICATION
            }
            val attrs = AudioAttributes.Builder()
                .setUsage(usage)
                .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
                .build()
            val req = AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT_MAY_DUCK)
                .setAudioAttributes(attrs)
                .setAcceptsDelayedFocusGain(false)
                .build()
            focusRequest = req
            audioManager.requestAudioFocus(req) == AudioManager.AUDIOFOCUS_REQUEST_GRANTED
        } else {
            @Suppress("DEPRECATION")
            audioManager.requestAudioFocus(
                null,
                AudioManager.STREAM_MUSIC,
                AudioManager.AUDIOFOCUS_GAIN_TRANSIENT_MAY_DUCK
            ) == AudioManager.AUDIOFOCUS_REQUEST_GRANTED
        }
    }

    override fun abandonFocus() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            focusRequest?.let { audioManager.abandonAudioFocusRequest(it) }
            focusRequest = null
        } else {
            @Suppress("DEPRECATION")
            audioManager.abandonAudioFocus(null)
        }
    }
}

class PairingVoiceCommandGateway(
    private val apiServiceProvider: () -> PairingApiService
) : VoiceCommandGateway {

    override suspend fun submitCommand(
        commandText: String,
        requestId: String
    ): VoiceGatewayResult<MobileVoiceCommandResponse> {
        return try {
            val resp = apiServiceProvider().submitVoiceCommand(
                MobileVoiceCommandRequest(
                    commandText = commandText,
                    requestId = requestId
                )
            )
            val body = resp.body()
            if (resp.isSuccessful && body != null) {
                VoiceGatewayResult.Success(body)
            } else {
                VoiceGatewayResult.Failure(resp.code(), mapHttpMessage(resp.code()))
            }
        } catch (_: IOException) {
            VoiceGatewayResult.Failure(
                httpCode = null,
                message = "Network connection lost while contacting NEXORA backend.",
                isNetworkError = true
            )
        } catch (e: Exception) {
            VoiceGatewayResult.Failure(null, e.message ?: "Unexpected voice command error.")
        }
    }

    override suspend fun confirmCommand(
        commandId: String,
        paramsHash: String?
    ): VoiceGatewayResult<MobileVoiceCommandConfirmResponse> {
        return try {
            val resp = apiServiceProvider().confirmVoiceCommand(
                commandId = commandId,
                request = MobileVoiceCommandConfirmRequest(expectedParamsHash = paramsHash)
            )
            val body = resp.body()
            if (resp.isSuccessful && body != null) {
                VoiceGatewayResult.Success(body)
            } else {
                VoiceGatewayResult.Failure(resp.code(), mapHttpMessage(resp.code()))
            }
        } catch (_: IOException) {
            VoiceGatewayResult.Failure(
                httpCode = null,
                message = "Network connection lost during confirmation.",
                isNetworkError = true
            )
        } catch (e: Exception) {
            VoiceGatewayResult.Failure(null, e.message ?: "Failed to confirm voice action.")
        }
    }

    override suspend fun cancelCommand(commandId: String): VoiceGatewayResult<MobileVoiceCommandCancelResponse> {
        return try {
            val resp = apiServiceProvider().cancelVoiceCommand(commandId)
            val body = resp.body()
            if (resp.isSuccessful && body != null) {
                VoiceGatewayResult.Success(body)
            } else {
                VoiceGatewayResult.Failure(resp.code(), mapHttpMessage(resp.code()))
            }
        } catch (_: IOException) {
            VoiceGatewayResult.Failure(null, "Network connection lost while cancelling action.", isNetworkError = true)
        } catch (e: Exception) {
            VoiceGatewayResult.Failure(null, e.message ?: "Failed to cancel voice action.")
        }
    }

    private fun mapHttpMessage(code: Int): String = when (code) {
        401 -> "Device credential missing or expired. Re-pair your Android companion."
        403 -> "Paired device lacks required permission scope."
        423 -> "Emergency Stop is active. Voice actions are locked."
        429 -> "Rate limit reached. Please wait a moment."
        else -> "Command rejected by backend (HTTP $code)."
    }
}
