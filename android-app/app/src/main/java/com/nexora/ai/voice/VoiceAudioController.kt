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
import com.google.gson.Gson
import com.google.gson.JsonParser
import com.nexora.ai.data.api.PairingApiService
import com.nexora.ai.data.models.CompanionActionDecisionRequest
import com.nexora.ai.data.models.CompanionActionDecisionResponse
import com.nexora.ai.data.models.CompanionClarificationQuestionDto
import com.nexora.ai.data.models.CompanionDesktopActionStatusResponse
import com.nexora.ai.data.models.CompanionPendingApprovalDto
import com.nexora.ai.data.models.CompanionToolExecutionDto
import com.nexora.ai.data.models.MobileConverseRequest
import com.nexora.ai.data.models.MobileConverseResponse
import com.nexora.ai.data.models.MobileVoiceCommandCancelResponse
import com.nexora.ai.data.models.MobileVoiceCommandConfirmRequest
import com.nexora.ai.data.models.MobileVoiceCommandConfirmResponse
import com.nexora.ai.data.models.MobileVoiceCommandRequest
import com.nexora.ai.data.models.MobileVoiceCommandResponse
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.withContext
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

sealed class CompanionStreamEvent {
    data class Started(val conversationId: String, val requestId: String?) : CompanionStreamEvent()
    data class AgentStatus(val message: String, val phase: String? = null) : CompanionStreamEvent()
    data class ToolStarted(val callId: String?, val tool: String, val label: String) : CompanionStreamEvent()
    data class ToolCompleted(val execution: CompanionToolExecutionDto) : CompanionStreamEvent()
    data class ToolFailed(val tool: String, val error: String) : CompanionStreamEvent()
    data class ApprovalRequired(val approval: CompanionPendingApprovalDto) : CompanionStreamEvent()
    data class TextChunk(val text: String) : CompanionStreamEvent()
    data class Done(val response: MobileConverseResponse) : CompanionStreamEvent()
    data class Failed(val httpCode: Int?, val message: String, val isNetworkError: Boolean = false) : CompanionStreamEvent()
}

interface VoiceCommandGateway {
    val supportsUnifiedConverse: Boolean
        get() = false

    suspend fun submitCommand(
        commandText: String,
        requestId: String = "and_${UUID.randomUUID()}"
    ): VoiceGatewayResult<MobileVoiceCommandResponse>

    suspend fun confirmCommand(
        commandId: String,
        paramsHash: String?
    ): VoiceGatewayResult<MobileVoiceCommandConfirmResponse>

    suspend fun cancelCommand(commandId: String): VoiceGatewayResult<MobileVoiceCommandCancelResponse>

    suspend fun converse(
        request: MobileConverseRequest
    ): VoiceGatewayResult<MobileConverseResponse> =
        VoiceGatewayResult.Failure(501, "Unified converse is not supported by this gateway.")

    suspend fun streamConverse(
        request: MobileConverseRequest,
        onEvent: suspend (CompanionStreamEvent) -> Unit
    ): VoiceGatewayResult<MobileConverseResponse> = converse(request)

    suspend fun decideApproval(
        request: CompanionActionDecisionRequest
    ): VoiceGatewayResult<CompanionActionDecisionResponse> =
        VoiceGatewayResult.Failure(501, "Unified approval decisions are not supported by this gateway.")

    suspend fun getDesktopActionStatus(
        actionId: String
    ): VoiceGatewayResult<CompanionDesktopActionStatusResponse> =
        VoiceGatewayResult.Failure(501, "Desktop action status polling is not supported by this gateway.")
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

    private val gson = Gson()

    override val supportsUnifiedConverse: Boolean = true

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
                VoiceGatewayResult.Failure(resp.code(), extractErrorDetail(resp.errorBody()?.string(), resp.code()))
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
                VoiceGatewayResult.Failure(resp.code(), extractErrorDetail(resp.errorBody()?.string(), resp.code()))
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
                VoiceGatewayResult.Failure(resp.code(), extractErrorDetail(resp.errorBody()?.string(), resp.code()))
            }
        } catch (_: IOException) {
            VoiceGatewayResult.Failure(null, "Network connection lost while cancelling action.", isNetworkError = true)
        } catch (e: Exception) {
            VoiceGatewayResult.Failure(null, e.message ?: "Failed to cancel voice action.")
        }
    }

    override suspend fun converse(
        request: MobileConverseRequest
    ): VoiceGatewayResult<MobileConverseResponse> {
        return try {
            val resp = apiServiceProvider().converseUnified(request)
            val body = resp.body()
            if (resp.isSuccessful && body != null) {
                VoiceGatewayResult.Success(body)
            } else {
                VoiceGatewayResult.Failure(resp.code(), extractErrorDetail(resp.errorBody()?.string(), resp.code()))
            }
        } catch (ce: CancellationException) {
            throw ce
        } catch (_: IOException) {
            VoiceGatewayResult.Failure(
                httpCode = null,
                message = "Network connection lost while contacting NEXORA AI brain.",
                isNetworkError = true
            )
        } catch (e: Exception) {
            VoiceGatewayResult.Failure(null, e.message ?: "Unexpected conversation error.")
        }
    }

    override suspend fun streamConverse(
        request: MobileConverseRequest,
        onEvent: suspend (CompanionStreamEvent) -> Unit
    ): VoiceGatewayResult<MobileConverseResponse> {
        return try {
            val resp = apiServiceProvider().converseUnifiedStream(request)
            if (!resp.isSuccessful) {
                val detail = extractErrorDetail(resp.errorBody()?.string(), resp.code())
                return VoiceGatewayResult.Failure(resp.code(), detail)
            }
            val body = resp.body()
                ?: return VoiceGatewayResult.Failure(502, "Empty streaming response from NEXORA backend.")

            var doneResponse: MobileConverseResponse? = null
            var streamFailure: VoiceGatewayResult.Failure? = null

            withContext(Dispatchers.IO) {
                body.use { responseBody ->
                    val source = responseBody.source()
                    var currentEvent = ""
                    val dataBuilder = StringBuilder()

                    suspend fun dispatchBufferedFrame() {
                        if (currentEvent.isEmpty() && dataBuilder.isEmpty()) return
                        val rawData = dataBuilder.toString().trim()
                        val evName = currentEvent.ifEmpty { "message" }
                        currentEvent = ""
                        dataBuilder.setLength(0)

                        val parsed = parseCompanionSseEvent(evName, rawData, gson) ?: return
                        onEvent(parsed)
                        when (parsed) {
                            is CompanionStreamEvent.Done -> doneResponse = parsed.response
                            is CompanionStreamEvent.Failed -> {
                                streamFailure = VoiceGatewayResult.Failure(parsed.httpCode, parsed.message, parsed.isNetworkError)
                            }
                            else -> Unit
                        }
                    }

                    while (!source.exhausted()) {
                        currentCoroutineContext().ensureActive()
                        val line = source.readUtf8Line() ?: break
                        val trimmed = line.trimEnd('\r')
                        if (trimmed.isEmpty()) {
                            dispatchBufferedFrame()
                            if (doneResponse != null || streamFailure != null) break
                        } else if (trimmed.startsWith("event:")) {
                            currentEvent = trimmed.removePrefix("event:").trim()
                        } else if (trimmed.startsWith("data:")) {
                            if (dataBuilder.isNotEmpty()) dataBuilder.append('\n')
                            dataBuilder.append(trimmed.removePrefix("data:").trim())
                        }
                    }
                    if (doneResponse == null && streamFailure == null) {
                        dispatchBufferedFrame()
                    }
                }
            }

            doneResponse?.let { VoiceGatewayResult.Success(it) }
                ?: streamFailure
                ?: VoiceGatewayResult.Failure(502, "AI stream closed before finishing.")
        } catch (ce: CancellationException) {
            throw ce
        } catch (_: IOException) {
            VoiceGatewayResult.Failure(
                httpCode = null,
                message = "Streaming connection interrupted while contacting NEXORA backend.",
                isNetworkError = true
            )
        } catch (e: Exception) {
            VoiceGatewayResult.Failure(null, e.message ?: "Unexpected streaming error.")
        }
    }

    override suspend fun decideApproval(
        request: CompanionActionDecisionRequest
    ): VoiceGatewayResult<CompanionActionDecisionResponse> {
        return try {
            val resp = apiServiceProvider().decideCompanionAction(request)
            val body = resp.body()
            if (resp.isSuccessful && body != null) {
                VoiceGatewayResult.Success(body)
            } else {
                VoiceGatewayResult.Failure(resp.code(), extractErrorDetail(resp.errorBody()?.string(), resp.code()))
            }
        } catch (_: IOException) {
            VoiceGatewayResult.Failure(null, "Network connection lost while updating approval.", isNetworkError = true)
        } catch (e: Exception) {
            VoiceGatewayResult.Failure(null, e.message ?: "Failed to update approval.")
        }
    }

    override suspend fun getDesktopActionStatus(
        actionId: String
    ): VoiceGatewayResult<CompanionDesktopActionStatusResponse> {
        return try {
            val resp = apiServiceProvider().getCompanionActionStatus(actionId)
            val body = resp.body()
            if (resp.isSuccessful && body != null) {
                VoiceGatewayResult.Success(body)
            } else {
                VoiceGatewayResult.Failure(resp.code(), extractErrorDetail(resp.errorBody()?.string(), resp.code()))
            }
        } catch (_: IOException) {
            VoiceGatewayResult.Failure(null, "Network connection lost while refreshing status.", isNetworkError = true)
        } catch (e: Exception) {
            VoiceGatewayResult.Failure(null, e.message ?: "Failed to fetch desktop action status.")
        }
    }

    private fun extractErrorDetail(rawBody: String?, code: Int): String {
        if (!rawBody.isNullOrBlank()) {
            try {
                val root = JsonParser.parseString(rawBody)
                if (root.isJsonObject) {
                    val detailEl = root.asJsonObject.get("detail")
                    if (detailEl != null && detailEl.isJsonPrimitive) {
                        val msg = detailEl.asString.trim()
                        if (msg.isNotEmpty()) return msg
                    }
                }
            } catch (_: Exception) {
                // Fall back to HTTP code mapping below
            }
        }
        return mapHttpMessage(code)
    }

    private fun mapHttpMessage(code: Int): String = when (code) {
        401 -> "Device credential missing or expired. Re-pair your Android companion."
        403 -> "Paired device lacks required permission scope."
        409 -> "Duplicate request rejected. Please retry cleanly."
        423 -> "Emergency Stop is active. Voice actions are locked."
        429 -> "Rate limit reached. Please wait a moment."
        503 -> "AI service is unavailable or missing GEMINI_API_KEY."
        else -> "Command rejected by backend (HTTP $code)."
    }

    companion object {
        fun parseCompanionSseEvent(
            eventName: String,
            rawData: String,
            gson: Gson = Gson()
        ): CompanionStreamEvent? {
            if (rawData.isBlank()) return null
            return try {
                val jsonObj = JsonParser.parseString(rawData).asJsonObject
                when (eventName.lowercase(Locale.US)) {
                    "start" -> CompanionStreamEvent.Started(
                        conversationId = jsonObj.get("conversation_id")?.takeIf { !it.isJsonNull }?.asString.orEmpty(),
                        requestId = jsonObj.get("request_id")?.takeIf { !it.isJsonNull }?.asString
                    )
                    "agent_status" -> CompanionStreamEvent.AgentStatus(
                        message = jsonObj.get("message")?.takeIf { !it.isJsonNull }?.asString ?: "Thinking…",
                        phase = jsonObj.get("phase")?.takeIf { !it.isJsonNull }?.asString
                    )
                    "tool_started" -> CompanionStreamEvent.ToolStarted(
                        callId = jsonObj.get("call_id")?.takeIf { !it.isJsonNull }?.asString,
                        tool = jsonObj.get("tool")?.takeIf { !it.isJsonNull }?.asString.orEmpty(),
                        label = jsonObj.get("label")?.takeIf { !it.isJsonNull }?.asString ?: "Running tool"
                    )
                    "tool_completed" -> {
                        val dto = gson.fromJson(jsonObj, CompanionToolExecutionDto::class.java)
                        CompanionStreamEvent.ToolCompleted(dto)
                    }
                    "tool_failed" -> CompanionStreamEvent.ToolFailed(
                        tool = jsonObj.get("tool")?.takeIf { !it.isJsonNull }?.asString.orEmpty(),
                        error = jsonObj.get("error")?.takeIf { !it.isJsonNull }?.asString ?: "Tool execution failed"
                    )
                    "approval_required" -> {
                        val dto = CompanionPendingApprovalDto(
                            approvalType = jsonObj.get("approval_type")?.takeIf { !it.isJsonNull }?.asString.orEmpty(),
                            targetId = (jsonObj.get("action_id") ?: jsonObj.get("approval_id") ?: jsonObj.get("plan_id") ?: jsonObj.get("target_id"))
                                ?.takeIf { !it.isJsonNull }?.asString.orEmpty(),
                            actionId = jsonObj.get("action_id")?.takeIf { !it.isJsonNull }?.asString,
                            approvalId = jsonObj.get("approval_id")?.takeIf { !it.isJsonNull }?.asString,
                            planId = jsonObj.get("plan_id")?.takeIf { !it.isJsonNull }?.asString,
                            actionType = jsonObj.get("action_type")?.takeIf { !it.isJsonNull }?.asString,
                            paramsHash = jsonObj.get("params_hash")?.takeIf { !it.isJsonNull }?.asString,
                            expiresAtUtc = jsonObj.get("expires_at_utc")?.takeIf { !it.isJsonNull }?.asString,
                            summary = jsonObj.get("summary")?.takeIf { !it.isJsonNull }?.asString ?: "Approval required",
                            canCompanionApprove = jsonObj.get("can_companion_approve")?.takeIf { !it.isJsonNull }?.asBoolean
                                ?: (jsonObj.get("approval_type")?.takeIf { !it.isJsonNull }?.asString != "desktop_action"),
                            requiresPrimaryPcApproval = jsonObj.get("requires_primary_pc_approval")?.takeIf { !it.isJsonNull }?.asBoolean
                                ?: (jsonObj.get("approval_type")?.takeIf { !it.isJsonNull }?.asString == "desktop_action")
                        )
                        CompanionStreamEvent.ApprovalRequired(dto)
                    }
                    "chunk" -> {
                        val txt = (jsonObj.get("delta") ?: jsonObj.get("text"))
                            ?.takeIf { !it.isJsonNull }?.asString.orEmpty()
                        if (txt.isEmpty()) null else CompanionStreamEvent.TextChunk(txt)
                    }
                    "done" -> {
                        val doneDto = gson.fromJson(jsonObj, MobileConverseResponse::class.java)
                        CompanionStreamEvent.Done(doneDto)
                    }
                    "error" -> CompanionStreamEvent.Failed(
                        httpCode = jsonObj.get("code")?.takeIf { !it.isJsonNull }?.asInt,
                        message = jsonObj.get("detail")?.takeIf { !it.isJsonNull }?.asString
                            ?: "AI assistant conversation failed."
                    )
                    else -> null
                }
            } catch (_: Exception) {
                null
            }
        }
    }
}

