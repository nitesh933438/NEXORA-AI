package com.nexora.ai.data.api

import com.nexora.ai.data.models.CompanionFileAnalysisDto
import com.nexora.ai.data.models.CompanionFileAnalyzeRequest
import com.nexora.ai.data.models.CompanionFileCancelDto
import com.nexora.ai.data.models.CompanionFileDeleteDto
import com.nexora.ai.data.models.CompanionFileDto
import com.nexora.ai.data.models.CompanionFileListResponse
import okhttp3.MultipartBody
import okhttp3.RequestBody
import retrofit2.Response
import retrofit2.http.Body
import retrofit2.http.DELETE
import retrofit2.http.GET
import retrofit2.http.Multipart
import retrofit2.http.POST
import retrofit2.http.Part
import retrofit2.http.Path
import retrofit2.http.Query

interface MultimodalApiService {
    @Multipart
    @POST("mobile/companion/files/upload")
    suspend fun uploadFile(
        @Part file: MultipartBody.Part,
        @Part("conversation_id") conversationId: RequestBody? = null
    ): Response<CompanionFileDto>

    @GET("mobile/companion/files")
    suspend fun listFiles(
        @Query("conversation_id") conversationId: String? = null,
        @Query("limit") limit: Int = 40
    ): Response<CompanionFileListResponse>

    @GET("mobile/companion/files/{file_id}")
    suspend fun getFile(
        @Path("file_id") fileId: String
    ): Response<CompanionFileDto>

    @POST("mobile/companion/files/{file_id}/analyze")
    suspend fun analyzeFile(
        @Path("file_id") fileId: String,
        @Body request: CompanionFileAnalyzeRequest
    ): Response<CompanionFileAnalysisDto>

    @POST("mobile/companion/files/{file_id}/cancel")
    suspend fun cancelFile(
        @Path("file_id") fileId: String
    ): Response<CompanionFileCancelDto>

    @DELETE("mobile/companion/files/{file_id}")
    suspend fun deleteFile(
        @Path("file_id") fileId: String
    ): Response<CompanionFileDeleteDto>
}
