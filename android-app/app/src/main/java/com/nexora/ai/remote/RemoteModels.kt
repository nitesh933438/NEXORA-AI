package com.nexora.ai.remote

import com.google.gson.*
import com.google.gson.annotations.JsonAdapter
import com.google.gson.annotations.SerializedName
import java.lang.reflect.Type

data class RemoteSessionsListResponse(
    @SerializedName("device_id") val deviceId: String,
    @SerializedName("emergency_stopped") val emergencyStopped: Boolean = false,
    @SerializedName("sessions") val sessions: List<RemoteSessionSummary> = emptyList()
)

data class ScreenBoundsDto(
    @SerializedName("width") val width: Int = 1920,
    @SerializedName("height") val height: Int = 1080
)

@JsonAdapter(IceServerDeserializer::class)
data class IceServerDto(
    @SerializedName("urls") val urls: List<String> = emptyList(),
    @SerializedName("username") val username: String? = null,
    @SerializedName("credential") val credential: String? = null
)

class IceServerDeserializer : JsonDeserializer<IceServerDto> {
    override fun deserialize(
        json: JsonElement?,
        typeOfT: Type?,
        context: JsonDeserializationContext?
    ): IceServerDto {
        if (json == null || !json.isJsonObject) {
            return IceServerDto()
        }
        val obj = json.asJsonObject
        val urlsElem = obj.get("urls")
        val urlsList = when {
            urlsElem == null || urlsElem.isJsonNull -> emptyList()
            urlsElem.isJsonArray -> urlsElem.asJsonArray
                .mapNotNull { if (it.isJsonPrimitive) it.asString.trim() else null }
                .filter { it.isNotEmpty() }
            urlsElem.isJsonPrimitive -> listOf(urlsElem.asString.trim()).filter { it.isNotEmpty() }
            else -> emptyList()
        }
        val username = obj.get("username")?.takeIf { it.isJsonPrimitive }?.asString
        val credential = obj.get("credential")?.takeIf { it.isJsonPrimitive }?.asString
        return IceServerDto(urls = urlsList, username = username, credential = credential)
    }
}

data class IceConfigDto(
    @SerializedName("iceServers") val iceServers: List<IceServerDto> = emptyList(),
    @SerializedName("uses_public_stun") val usesPublicStun: Boolean = false,
    @SerializedName("uses_turn") val usesTurn: Boolean = false,
    @SerializedName("privacy_notice") val privacyNotice: String? = null
)

data class RemoteSessionSummary(
    @SerializedName("session_id") val sessionId: String,
    @SerializedName("device_id") val deviceId: String = "",
    @SerializedName("device_name") val deviceName: String? = null,
    @SerializedName("device_platform") val devicePlatform: String? = null,
    @SerializedName("status") val status: String = "awaiting_mobile",
    @SerializedName("mode") val mode: String = "view_only",
    @SerializedName("view_only") val viewOnly: Boolean = true,
    @SerializedName("remote_control_enabled") val remoteControlEnabled: Boolean = false,
    @SerializedName("mobile_joined") val mobileJoined: Boolean = false,
    @SerializedName("has_offer") val hasOffer: Boolean = false,
    @SerializedName("has_answer") val hasAnswer: Boolean = false,
    @SerializedName("pc_ice_count") val pcIceCount: Int = 0,
    @SerializedName("mobile_ice_count") val mobileIceCount: Int = 0,
    @SerializedName("screen_bounds") val screenBounds: ScreenBoundsDto? = null,
    @SerializedName("created_at_utc") val createdAtUtc: String? = null,
    @SerializedName("expires_at_utc") val expiresAtUtc: String? = null,
    @SerializedName("ended_at_utc") val endedAtUtc: String? = null,
    @SerializedName("end_reason") val endReason: String? = null,
    @SerializedName("emergency_stopped") val emergencyStopped: Boolean = false,
    @SerializedName("ice_config") val iceConfig: IceConfigDto? = null
)

data class JoinSessionRequest(
    @SerializedName("session_auth_token") val sessionAuthToken: String? = null
)

data class SdpDto(
    @SerializedName("type") val type: String,
    @SerializedName("sdp") val sdp: String,
    @SerializedName("message_id") val messageId: String? = null,
    @SerializedName("timestamp_utc") val timestampUtc: String? = null
)

data class IceCandidateDto(
    @SerializedName("candidate") val candidate: String,
    @SerializedName(value = "sdpMid", alternate = ["sdp_mid"]) val sdpMid: String? = null,
    @SerializedName(value = "sdpMLineIndex", alternate = ["sdp_mline_index"]) val sdpMLineIndex: Int? = null,
    @SerializedName("message_id") val messageId: String? = null,
    @SerializedName("seq") val seq: Int = 0
)

data class SignalsPollResponse(
    @SerializedName("session") val session: RemoteSessionSummary? = null,
    @SerializedName("offer_sdp") val offerSdp: SdpDto? = null,
    @SerializedName("pc_ice_candidates") val pcIceCandidates: List<IceCandidateDto> = emptyList()
)

data class SignalAnswerRequest(
    @SerializedName("sdp") val sdp: String,
    @SerializedName("type") val type: String,
    @SerializedName("message_id") val messageId: String
)

data class SignalAnswerResponse(
    @SerializedName("ok") val ok: Boolean = false,
    @SerializedName("session_id") val sessionId: String? = null,
    @SerializedName("message_id") val messageId: String? = null,
    @SerializedName("status") val status: String? = null
)

data class IceCandidateRequest(
    @SerializedName("candidate") val candidate: String,
    @SerializedName("sdp_mid") val sdpMid: String? = null,
    @SerializedName("sdp_mline_index") val sdpMLineIndex: Int? = null,
    @SerializedName("message_id") val messageId: String
)

data class IceSubmitResponse(
    @SerializedName("ok") val ok: Boolean = false,
    @SerializedName("session_id") val sessionId: String? = null,
    @SerializedName("seq") val seq: Int? = null
)

data class EmergencyStopRequest(
    @SerializedName("reason") val reason: String = "Emergency stop triggered from Android companion."
)

data class EmergencyStopResponse(
    @SerializedName("emergency_stopped") val emergencyStopped: Boolean = false,
    @SerializedName("terminated_sessions") val terminatedSessions: Int = 0,
    @SerializedName("reason") val reason: String? = null,
    @SerializedName("agent_state") val agentState: String? = null
)
