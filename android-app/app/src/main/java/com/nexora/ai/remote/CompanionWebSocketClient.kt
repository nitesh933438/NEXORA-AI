package com.nexora.ai.remote

import com.google.gson.Gson
import com.google.gson.JsonObject
import com.nexora.ai.NexoraApplication
import com.nexora.ai.data.api.ApiClient
import com.nexora.ai.security.SecureStorage
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asSharedFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener

data class CompanionPushEvent(
    val eventId: String,
    val eventType: String,
    val payload: JsonObject,
    val timestampUtc: String?
)

/**
 * Authenticated WSS WebSocket client subscribing to /ws/companion/events.
 * Automatically acknowledges delivered events and reconnects with exponential backoff.
 */
class CompanionWebSocketClient(
    private val apiClient: ApiClient,
    private val secureStorage: SecureStorage
) {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val gson = Gson()
    private val _events = MutableSharedFlow<CompanionPushEvent>(extraBufferCapacity = 64)
    val events: SharedFlow<CompanionPushEvent> = _events.asSharedFlow()

    private val _connected = MutableStateFlow(false)
    val connected: StateFlow<Boolean> = _connected.asStateFlow()

    private var connectionJob: Job? = null
    @Volatile
    private var activeSocket: WebSocket? = null

    fun start() {
        if (connectionJob?.isActive == true) return
        val token = secureStorage.getToken(NexoraApplication.KEY_AUTH_TOKEN)?.trim()
        if (token.isNullOrEmpty()) return

        connectionJob = scope.launch {
            var backoffMs = 1000L
            while (isActive) {
                val activeToken = secureStorage.getToken(NexoraApplication.KEY_AUTH_TOKEN)?.trim()
                if (activeToken.isNullOrEmpty()) {
                    _connected.value = false
                    break
                }
                val wsUrl = apiClient.buildWebSocketUrl("/ws/companion/events")
                val request = Request.Builder().url(wsUrl).build()

                val closedLatch = kotlinx.coroutines.CompletableDeferred<Unit>()
                val socket = apiClient.getOkHttpClient().newWebSocket(request, object : WebSocketListener() {
                    override fun onOpen(webSocket: WebSocket, response: Response) {
                        backoffMs = 1000L
                        _connected.value = true
                    }

                    override fun onMessage(webSocket: WebSocket, text: String) {
                        try {
                            val obj = gson.fromJson(text, JsonObject::class.java) ?: return
                            val msgType = obj.get("type")?.asString ?: ""
                            if (msgType == "companion_event") {
                                val eid = obj.get("event_id")?.asString ?: ""
                                val etype = obj.get("event_type")?.asString ?: ""
                                val payload = obj.getAsJsonObject("payload") ?: JsonObject()
                                val ts = obj.get("timestamp_utc")?.asString
                                if (eid.isNotEmpty() && etype.isNotEmpty()) {
                                    _events.tryEmit(
                                        CompanionPushEvent(
                                            eventId = eid,
                                            eventType = etype,
                                            payload = payload,
                                            timestampUtc = ts
                                        )
                                    )
                                    val ackJson = gson.toJson(mapOf("type" to "ack", "event_id" to eid))
                                    webSocket.send(ackJson)
                                }
                            }
                        } catch (_: Exception) {
                        }
                    }

                    override fun onClosing(webSocket: WebSocket, code: Int, reason: String) {
                        webSocket.close(code, reason)
                    }

                    override fun onClosed(webSocket: WebSocket, code: Int, reason: String) {
                        _connected.value = false
                        closedLatch.complete(Unit)
                    }

                    override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                        _connected.value = false
                        closedLatch.complete(Unit)
                    }
                })
                activeSocket = socket
                closedLatch.await()
                activeSocket = null
                if (!isActive) break
                delay(backoffMs)
                backoffMs = (backoffMs * 2L).coerceAtMost(30_000L)
            }
        }
    }

    fun sendPing() {
        activeSocket?.send("""{"type":"ping"}""")
    }

    fun stop() {
        connectionJob?.cancel()
        connectionJob = null
        activeSocket?.close(1000, "Client stopped")
        activeSocket = null
        _connected.value = false
    }
}
