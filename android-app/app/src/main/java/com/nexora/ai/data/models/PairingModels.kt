package com.nexora.ai.data.models

import com.google.gson.annotations.SerializedName

data class PairingQrPayload(
    val version: String,
    val challengeId: String,
    val pairingToken: String,
    val origin: String
)

data class ClaimRequest(
    @SerializedName("challenge_id") val challengeId: String,
    @SerializedName("pairing_token") val pairingToken: String,
    @SerializedName("device_name") val deviceName: String,
    @SerializedName("platform") val platform: String = "android",
    @SerializedName("server_origin") val serverOrigin: String? = null
)

data class ClaimResponse(
    @SerializedName("challenge_id") val challengeId: String,
    @SerializedName("status") val status: String,
    @SerializedName("device_name") val deviceName: String? = null,
    @SerializedName("platform") val platform: String? = null,
    @SerializedName("poll_secret") val pollSecret: String? = null,
    @SerializedName("claim_secret") val claimSecret: String? = null,
    @SerializedName("server_origin") val serverOrigin: String? = null,
    @SerializedName("expires_at_utc") val expiresAtUtc: String? = null,
    @SerializedName("message") val message: String? = null
)

data class ChallengeStatusResponse(
    @SerializedName("challenge_id") val challengeId: String,
    @SerializedName("status") val status: String,
    @SerializedName("server_origin") val serverOrigin: String? = null,
    @SerializedName(value = "claiming_device_name", alternate = ["device_name"]) val deviceName: String? = null,
    @SerializedName("claiming_platform") val claimingPlatform: String? = null,
    @SerializedName("approved_scopes") val approvedScopes: List<String>? = null,
    @SerializedName("expires_at_utc") val expiresAtUtc: String? = null
)

data class RedeemRequest(
    @SerializedName("challenge_id") val challengeId: String,
    @SerializedName("pairing_token") val pairingToken: String,
    @SerializedName("claim_secret") val claimSecret: String,
    @SerializedName("server_origin") val serverOrigin: String? = null
)

data class RedeemResponse(
    @SerializedName(value = "device_credential", alternate = ["access_token"]) val accessToken: String,
    @SerializedName("device_id") val deviceId: String,
    @SerializedName("device_name") val deviceName: String? = null,
    @SerializedName("platform") val platform: String? = null,
    @SerializedName("permission_scopes") val permissionScopes: List<String>? = null,
    @SerializedName("status") val status: String? = null,
    @SerializedName("expires_at_utc") val expiresAtUtc: String? = null,
    @SerializedName("server_origin") val serverOrigin: String? = null,
    @SerializedName(value = "token_id", alternate = ["paired_via_challenge_id"]) val tokenId: String? = null
)

data class DisconnectDeviceResponse(
    @SerializedName("disconnected") val disconnected: Boolean = false,
    @SerializedName("revoked") val revoked: Boolean = false,
    @SerializedName("already_revoked") val alreadyRevoked: Boolean = false,
    @SerializedName("device_id") val deviceId: String? = null,
    @SerializedName("revoked_at") val revokedAt: String? = null
)

data class MobileVoiceCommandRequest(
    @SerializedName("command_text") val commandText: String,
    @SerializedName("request_id") val requestId: String,
    @SerializedName("device_id") val deviceId: String? = null
)

data class MobileVoiceCommandConfirmRequest(
    @SerializedName("expected_params_hash") val expectedParamsHash: String? = null
)

data class MobileVoiceCommandResponse(
    @SerializedName("command_id") val commandId: String,
    @SerializedName("request_id") val requestId: String,
    @SerializedName("device_id") val deviceId: String,
    @SerializedName("intent_type") val intentType: String,
    @SerializedName("action_category") val actionCategory: String,
    @SerializedName("required_scope") val requiredScope: String,
    @SerializedName("confirmation_required") val confirmationRequired: Boolean = false,
    @SerializedName("status") val status: String,
    @SerializedName("summary") val summary: String,
    @SerializedName("params_hash") val paramsHash: String? = null,
    @SerializedName("linked_action_id") val linkedActionId: String? = null,
    @SerializedName("result") val result: Map<String, Any?>? = null
)

data class MobileVoiceCommandConfirmResponse(
    @SerializedName("command_id") val commandId: String,
    @SerializedName("request_id") val requestId: String,
    @SerializedName("device_id") val deviceId: String,
    @SerializedName("intent_type") val intentType: String,
    @SerializedName("status") val status: String,
    @SerializedName("linked_action_id") val linkedActionId: String? = null,
    @SerializedName("result") val result: Map<String, Any?>? = null
)

data class MobileVoiceCommandCancelResponse(
    @SerializedName("command_id") val commandId: String,
    @SerializedName("device_id") val deviceId: String,
    @SerializedName("status") val status: String
)

