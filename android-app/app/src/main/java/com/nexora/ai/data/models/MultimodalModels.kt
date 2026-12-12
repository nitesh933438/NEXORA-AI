package com.nexora.ai.data.models

import com.google.gson.annotations.SerializedName
import java.util.Locale

data class CompanionFileListResponse(
    @SerializedName("files") val files: List<CompanionFileDto> = emptyList()
)

data class CompanionFileDto(
    @SerializedName("file_id") val fileId: String,
    @SerializedName("conversation_id") val conversationId: String? = null,
    @SerializedName("filename") val filename: String,
    @SerializedName("mime_type") val mimeType: String,
    @SerializedName("detected_format") val detectedFormat: String,
    @SerializedName("media_category") val mediaCategory: String,
    @SerializedName("size_bytes") val sizeBytes: Long,
    @SerializedName("processing_status") val processingStatus: String,
    @SerializedName("ocr_status") val ocrStatus: String? = null,
    @SerializedName("scan_status") val scanStatus: String? = null,
    @SerializedName("error_message") val errorMessage: String? = null,
    @SerializedName("has_extracted_text") val hasExtractedText: Boolean = false,
    @SerializedName("extracted_char_count") val extractedCharCount: Int = 0,
    @SerializedName("preview_url") val previewUrl: String? = null,
    @SerializedName("created_at_utc") val createdAtUtc: String? = null
)

data class CompanionFileAnalyzeRequest(
    @SerializedName("mode") val mode: String = "summarize",
    @SerializedName("question") val question: String? = null,
    @SerializedName("compare_file_ids") val compareFileIds: List<String> = emptyList(),
    @SerializedName("preferred_language") val preferredLanguage: String? = null
)

data class CompanionFileAnalysisDto(
    @SerializedName("analysis_id") val analysisId: String,
    @SerializedName("mode") val mode: String,
    @SerializedName("file_ids") val fileIds: List<String> = emptyList(),
    @SerializedName("model") val model: String? = null,
    @SerializedName("detected_language") val detectedLanguage: String? = null,
    @SerializedName("analysis") val analysis: String,
    @SerializedName("created_at_utc") val createdAtUtc: String? = null
)

data class CompanionFileCancelDto(
    @SerializedName("file_id") val fileId: String,
    @SerializedName("cancelled") val cancelled: Boolean
)

data class CompanionFileDeleteDto(
    @SerializedName("deleted") val deleted: Boolean,
    @SerializedName("file_id") val fileId: String
)

object CompanionAttachmentValidator {
    const val MAX_UPLOAD_BYTES: Long = 15L * 1024L * 1024L

    val SUPPORTED_EXTENSIONS: Set<String> = setOf(
        ".pdf",
        ".txt",
        ".md",
        ".markdown",
        ".docx",
        ".csv",
        ".xlsx",
        ".png",
        ".jpg",
        ".jpeg",
        ".webp",
        ".gif"
    )

    val SCOPED_PICKER_MIME_TYPES: Array<String> = arrayOf(
        "application/pdf",
        "text/plain",
        "text/markdown",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "text/csv",
        "text/comma-separated-values",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "image/png",
        "image/jpeg",
        "image/webp",
        "image/gif"
    )

    fun extractExtension(filename: String): String {
        val leaf = filename.trim().substringAfterLast('/').substringAfterLast('\\')
        val idx = leaf.lastIndexOf('.')
        if (idx <= 0) return ""
        return leaf.substring(idx).lowercase(Locale.US)
    }

    fun validateSelection(filename: String, sizeBytes: Long): String? {
        if (filename.isBlank() || filename.contains("..") || filename.contains('\u0000')) {
            return "Invalid file name selected."
        }
        val ext = extractExtension(filename)
        if (!SUPPORTED_EXTENSIONS.contains(ext)) {
            return "Unsupported file type '$ext'. Supported: PDF, DOCX, TXT, MD, CSV, XLSX, PNG, JPG, WEBP, GIF."
        }
        if (sizeBytes <= 0L) {
            return "Selected file is empty."
        }
        if (sizeBytes > MAX_UPLOAD_BYTES) {
            return "Selected file exceeds maximum 15 MB upload limit."
        }
        return null
    }
}
