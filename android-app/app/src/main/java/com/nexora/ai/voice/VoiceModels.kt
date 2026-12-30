package com.nexora.ai.voice

import com.nexora.ai.data.models.CompanionClarificationQuestionDto
import com.nexora.ai.data.models.CompanionPendingApprovalDto
import com.nexora.ai.data.models.CompanionToolExecutionDto

enum class VoiceSessionState {
    IDLE,
    REQUESTING_PERMISSION,
    LISTENING,
    RECOGNIZING,
    PROCESSING,
    SPEAKING,
    INTERRUPTED,
    PAUSED,
    EMERGENCY_LOCKED,
    ERROR
}

enum class VoiceLanguageMode(val label: String, val bcp47Tag: String) {
    AUTO("Auto (HI / EN / Hinglish)", "en-IN"),
    HINDI("Hindi (hi-IN)", "hi-IN"),
    HINGLISH("Hinglish (en-IN)", "en-IN"),
    ENGLISH("English (en-US)", "en-US")
}

data class VoiceSettings(
    val languageMode: VoiceLanguageMode = VoiceLanguageMode.AUTO,
    val speechRate: Float = 1.0f,
    val volume: Float = 1.0f,
    val autoSpeak: Boolean = true,
    val handsFree: Boolean = false,
    val bargeInEnabled: Boolean = true,
    val silenceTimeoutMs: Long = 1800L
)

data class PendingVoiceConfirmation(
    val commandId: String,
    val intentType: String,
    val summary: String,
    val requiredScope: String,
    val paramsHash: String?
)

data class CompanionChatMessage(
    val id: String,
    val role: String, // "user" or "assistant"
    val text: String,
    val inputMode: String = "voice",
    val isStreaming: Boolean = false,
    val toolExecutions: List<CompanionToolExecutionDto> = emptyList(),
    val clarificationQuestions: List<CompanionClarificationQuestionDto> = emptyList()
)

data class VoiceUiState(
    val sessionState: VoiceSessionState = VoiceSessionState.IDLE,
    val micPermissionGranted: Boolean = false,
    val isPaired: Boolean = false,
    val isListening: Boolean = false,
    val isSpeaking: Boolean = false,
    val isPushToTalkActive: Boolean = false,
    val audioFocusHeld: Boolean = false,
    val detectedLanguage: String = "en",
    val partialTranscript: String = "",
    val finalTranscript: String = "",
    val lastAssistantResponse: String = "",
    val statusMessage: String = "Ready. Tap Listen, hold Push-to-Talk, or type a message.",
    val errorMessage: String? = null,
    val networkRetriesUsed: Int = 0,
    val pendingConfirmation: PendingVoiceConfirmation? = null,
    val settings: VoiceSettings = VoiceSettings(),
    val conversationId: String? = null,
    val chatMessages: List<CompanionChatMessage> = emptyList(),
    val pendingApprovals: List<CompanionPendingApprovalDto> = emptyList(),
    val isStreamingReply: Boolean = false,
    val thinkingMessage: String? = null,
    val lastInputMode: String = "voice"
)


object VoiceLanguageDetector {
    private val devanagariRegex = Regex("[\u0900-\u097F]")
    private val hinglishWords = setOf(
        "kya", "kaise", "hai", "hain", "haan", "nahi", "karo", "karna",
        "banao", "batao", "dikhao", "kholo", "aaj", "kal", "mera", "meri",
        "mere", "yaad", "rakhna", "ruko", "sunno", "suno", "accha", "theek",
        "naya", "kaam", "bhai", "chalo"
    )

    fun detectLanguage(text: String): String {
        val clean = text.trim()
        if (clean.isEmpty()) return "en"
        if (devanagariRegex.containsMatchIn(clean)) return "hi"
        val tokens = clean.lowercase().split(Regex("[\\s,.;:!?]+")).filter { it.isNotEmpty() }
        val matches = tokens.count { it in hinglishWords }
        return if (matches >= 1) "hinglish" else "en"
    }

    fun resolveTtsLocaleTag(text: String, mode: VoiceLanguageMode): String {
        if (devanagariRegex.containsMatchIn(text)) return "hi-IN"
        return when (mode) {
            VoiceLanguageMode.HINDI -> "hi-IN"
            VoiceLanguageMode.HINGLISH -> "en-IN"
            VoiceLanguageMode.ENGLISH -> "en-US"
            VoiceLanguageMode.AUTO -> when (detectLanguage(text)) {
                "hi" -> "hi-IN"
                "hinglish" -> "en-IN"
                else -> "en-IN"
            }
        }
    }

    fun recognitionLocaleForMode(mode: VoiceLanguageMode, lastDetectedLanguage: String): String {
        return when (mode) {
            VoiceLanguageMode.HINDI -> "hi-IN"
            VoiceLanguageMode.HINGLISH -> "en-IN"
            VoiceLanguageMode.ENGLISH -> "en-US"
            VoiceLanguageMode.AUTO -> if (lastDetectedLanguage == "hi") "hi-IN" else "en-IN"
        }
    }
}

data class TranscriptFilterResult(
    val accepted: Boolean,
    val cleanTranscript: String,
    val reason: String? = null
)

object VoiceTranscriptSanitizer {
    private val noiseTokens = setOf(
        "uh", "um", "uhh", "umm", "hmm", "hm", "ah", "ahh", "er", "erm", "mhm"
    )

    fun sanitize(
        rawTranscript: String,
        confidence: Float? = null,
        lastAssistantSpoken: String = "",
        suppressEcho: Boolean = false
    ): TranscriptFilterResult {
        val normalized = rawTranscript.replace(Regex("\\s+"), " ").trim()
        if (normalized.isEmpty()) {
            return TranscriptFilterResult(false, "", "empty")
        }
        val stripped = normalized.replace(Regex("[^\\p{L}\\p{M}\\p{N}\\s]+"), "").trim()
        if (stripped.length < 2) {
            return TranscriptFilterResult(false, "", "noise")
        }
        val tokens = stripped.lowercase().split(Regex("\\s+")).filter { it.isNotEmpty() }
        if (tokens.isNotEmpty() && tokens.all { it in noiseTokens }) {
            return TranscriptFilterResult(false, "", "filler_noise")
        }
        if (confidence != null && confidence in 0f..0.27f && tokens.size <= 2) {
            return TranscriptFilterResult(false, "", "low_confidence")
        }
        if (suppressEcho && lastAssistantSpoken.isNotBlank()) {
            val spokenNorm = lastAssistantSpoken.lowercase().replace(Regex("[^\\p{L}\\p{M}\\p{N}\\s]+"), " ").trim()
            val candidateNorm = stripped.lowercase()
            if (candidateNorm.length >= 6 && (spokenNorm.contains(candidateNorm) || candidateNorm == spokenNorm)) {
                return TranscriptFilterResult(false, "", "tts_echo")
            }
        }
        return TranscriptFilterResult(true, normalized)
    }
}
