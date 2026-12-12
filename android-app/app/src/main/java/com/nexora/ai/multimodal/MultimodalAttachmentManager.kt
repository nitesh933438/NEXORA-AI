package com.nexora.ai.multimodal

import android.content.Context
import android.net.Uri
import android.provider.OpenableColumns
import androidx.lifecycle.ViewModel
import androidx.lifecycle.ViewModelProvider
import androidx.lifecycle.viewModelScope
import com.nexora.ai.data.api.MultimodalApiService
import com.nexora.ai.data.models.CompanionAttachmentValidator
import com.nexora.ai.data.models.CompanionFileAnalysisDto
import com.nexora.ai.data.models.CompanionFileAnalyzeRequest
import com.nexora.ai.data.models.CompanionFileDto
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import okhttp3.MediaType.Companion.toMediaTypeOrNull
import okhttp3.MultipartBody
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONObject
import java.io.ByteArrayOutputStream

data class MultimodalUiState(
    val files: List<CompanionFileDto> = emptyList(),
    val isUploading: Boolean = false,
    val activeFileOperationId: String? = null,
    val analysisResult: CompanionFileAnalysisDto? = null,
    val errorMessage: String? = null,
    val statusMessage: String? = null
)

class MultimodalViewModel(
    private val serviceProvider: () -> MultimodalApiService
) : ViewModel() {

    private val _uiState = MutableStateFlow(MultimodalUiState())
    val uiState: StateFlow<MultimodalUiState> = _uiState.asStateFlow()

    private var activeUploadJob: Job? = null
    private var activeAnalysisJob: Job? = null

    fun refreshFiles() {
        viewModelScope.launch {
            try {
                val resp = withContext(Dispatchers.IO) { serviceProvider().listFiles() }
                if (resp.isSuccessful) {
                    val items = resp.body()?.files ?: emptyList()
                    _uiState.update { it.copy(files = items) }
                }
            } catch (_: Exception) {
                // Keep quiet on initial passive refresh if device isn't paired yet
            }
        }
    }

    fun uploadFromScopedUri(context: Context, uri: Uri) {
        activeUploadJob?.cancel()
        activeUploadJob = viewModelScope.launch {
            _uiState.update {
                it.copy(
                    isUploading = true,
                    errorMessage = null,
                    statusMessage = "Reading selected file securely…"
                )
            }
            try {
                val readPayload = withContext(Dispatchers.IO) {
                    readScopedUriBounded(context, uri)
                }
                val validationError = CompanionAttachmentValidator.validateSelection(
                    readPayload.filename,
                    readPayload.bytes.size.toLong()
                )
                if (validationError != null) {
                    _uiState.update {
                        it.copy(
                            isUploading = false,
                            errorMessage = validationError,
                            statusMessage = null
                        )
                    }
                    return@launch
                }

                _uiState.update { it.copy(statusMessage = "Uploading & scanning ${readPayload.filename}…") }
                val mediaType = readPayload.mimeType.toMediaTypeOrNull()
                    ?: "application/octet-stream".toMediaTypeOrNull()
                val reqBody = readPayload.bytes.toRequestBody(mediaType)
                val part = MultipartBody.Part.createFormData("file", readPayload.filename, reqBody)

                val resp = withContext(Dispatchers.IO) {
                    serviceProvider().uploadFile(part, null)
                }
                if (!resp.isSuccessful || resp.body() == null) {
                    val detail = parseHttpErrorDetail(resp.errorBody()?.string(), "Upload failed (${resp.code()})")
                    _uiState.update {
                        it.copy(
                            isUploading = false,
                            errorMessage = detail,
                            statusMessage = null
                        )
                    }
                    return@launch
                }

                val uploaded = resp.body()!!
                _uiState.update { prev ->
                    prev.copy(
                        isUploading = false,
                        files = listOf(uploaded) + prev.files.filterNot { it.fileId == uploaded.fileId },
                        statusMessage = "Ready: ${uploaded.filename}",
                        errorMessage = null
                    )
                }
            } catch (_: CancellationException) {
                _uiState.update {
                    it.copy(isUploading = false, statusMessage = "Upload cancelled")
                }
            } catch (e: Exception) {
                _uiState.update {
                    it.copy(
                        isUploading = false,
                        errorMessage = e.message ?: "Failed to read or upload file.",
                        statusMessage = null
                    )
                }
            }
        }
    }

    fun analyzeFile(
        fileId: String,
        mode: String,
        question: String? = null,
        compareFileIds: List<String> = emptyList()
    ) {
        activeAnalysisJob?.cancel()
        activeAnalysisJob = viewModelScope.launch {
            _uiState.update {
                it.copy(
                    activeFileOperationId = fileId,
                    errorMessage = null,
                    statusMessage = "Analyzing file with NEXORA AI…"
                )
            }
            try {
                val resp = withContext(Dispatchers.IO) {
                    serviceProvider().analyzeFile(
                        fileId = fileId,
                        request = CompanionFileAnalyzeRequest(
                            mode = mode,
                            question = question?.trim()?.takeIf { it.isNotEmpty() },
                            compareFileIds = compareFileIds
                        )
                    )
                }
                if (!resp.isSuccessful || resp.body() == null) {
                    val detail = parseHttpErrorDetail(resp.errorBody()?.string(), "Analysis failed (${resp.code()})")
                    _uiState.update {
                        it.copy(
                            activeFileOperationId = null,
                            errorMessage = detail,
                            statusMessage = null
                        )
                    }
                    return@launch
                }
                _uiState.update {
                    it.copy(
                        activeFileOperationId = null,
                        analysisResult = resp.body(),
                        statusMessage = "Analysis completed",
                        errorMessage = null
                    )
                }
            } catch (_: CancellationException) {
                _uiState.update {
                    it.copy(activeFileOperationId = null, statusMessage = "Analysis cancelled")
                }
            } catch (e: Exception) {
                _uiState.update {
                    it.copy(
                        activeFileOperationId = null,
                        errorMessage = e.message ?: "File analysis failed.",
                        statusMessage = null
                    )
                }
            }
        }
    }

    fun cancelActiveOperation() {
        val targetId = _uiState.value.activeFileOperationId
        activeUploadJob?.cancel()
        activeAnalysisJob?.cancel()
        _uiState.update {
            it.copy(
                isUploading = false,
                activeFileOperationId = null,
                statusMessage = "Operation cancelled"
            )
        }
        if (!targetId.isNullOrBlank()) {
            viewModelScope.launch(Dispatchers.IO) {
                try {
                    serviceProvider().cancelFile(targetId)
                } catch (_: Exception) {
                }
            }
        }
    }

    fun deleteFile(fileId: String) {
        viewModelScope.launch {
            try {
                val resp = withContext(Dispatchers.IO) { serviceProvider().deleteFile(fileId) }
                if (resp.isSuccessful) {
                    _uiState.update { prev ->
                        prev.copy(
                            files = prev.files.filterNot { it.fileId == fileId },
                            analysisResult = prev.analysisResult?.takeUnless { it.fileIds.contains(fileId) },
                            statusMessage = "File deleted"
                        )
                    }
                } else {
                    val detail = parseHttpErrorDetail(resp.errorBody()?.string(), "Delete failed (${resp.code()})")
                    _uiState.update { it.copy(errorMessage = detail) }
                }
            } catch (e: Exception) {
                _uiState.update { it.copy(errorMessage = e.message ?: "Could not delete file.") }
            }
        }
    }

    fun clearAnalysisResult() {
        _uiState.update { it.copy(analysisResult = null, errorMessage = null) }
    }

    private data class BoundedUriPayload(
        val filename: String,
        val mimeType: String,
        val bytes: ByteArray
    )

    private fun readScopedUriBounded(context: Context, uri: Uri): BoundedUriPayload {
        val resolver = context.contentResolver
        var displayName = "attachment"
        var declaredSize = -1L

        resolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE), null, null, null)
            ?.use { cursor ->
                if (cursor.moveToFirst()) {
                    val nameIdx = cursor.getColumnIndex(OpenableColumns.DISPLAY_NAME)
                    val sizeIdx = cursor.getColumnIndex(OpenableColumns.SIZE)
                    if (nameIdx >= 0 && !cursor.isNull(nameIdx)) {
                        displayName = cursor.getString(nameIdx)
                    }
                    if (sizeIdx >= 0 && !cursor.isNull(sizeIdx)) {
                        declaredSize = cursor.getLong(sizeIdx)
                    }
                }
            }

        if (declaredSize > CompanionAttachmentValidator.MAX_UPLOAD_BYTES) {
            throw IllegalArgumentException("File exceeds maximum 15 MB upload limit.")
        }

        val mimeType = resolver.getType(uri) ?: "application/octet-stream"
        val out = ByteArrayOutputStream()
        val buf = ByteArray(16 * 1024)
        var total = 0L

        resolver.openInputStream(uri)?.use { input ->
            while (true) {
                val read = input.read(buf)
                if (read <= 0) break
                total += read
                if (total > CompanionAttachmentValidator.MAX_UPLOAD_BYTES) {
                    throw IllegalArgumentException("File exceeds maximum 15 MB upload limit.")
                }
                out.write(buf, 0, read)
            }
        } ?: throw IllegalStateException("Unable to open selected document via Scoped Storage.")

        return BoundedUriPayload(
            filename = displayName,
            mimeType = mimeType,
            bytes = out.toByteArray()
        )
    }

    private fun parseHttpErrorDetail(raw: String?, fallback: String): String {
        if (raw.isNullOrBlank()) return fallback
        return try {
            val detail = JSONObject(raw).optString("detail", "")
            detail.ifBlank { fallback }
        } catch (_: Exception) {
            fallback
        }
    }

    class Factory(
        private val serviceProvider: () -> MultimodalApiService
    ) : ViewModelProvider.Factory {
        @Suppress("UNCHECKED_CAST")
        override fun <T : ViewModel> create(modelClass: Class<T>): T {
            return MultimodalViewModel(serviceProvider) as T
        }
    }
}
