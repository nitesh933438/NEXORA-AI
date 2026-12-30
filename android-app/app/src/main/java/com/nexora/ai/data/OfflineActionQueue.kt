package com.nexora.ai.data

import android.content.Context
import com.google.gson.Gson
import com.google.gson.reflect.TypeToken
import com.nexora.ai.data.api.PairingApiService
import com.nexora.ai.data.models.OfflineQueueEnqueueRequest
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.time.Instant
import java.util.UUID

data class QueuedOfflineMutation(
    val idempotencyKey: String,
    val domain: String,
    val actionType: String,
    val payload: Map<String, Any?>,
    val queuedAtUtc: String
)

data class OfflineReplaySummary(
    val uploadedCount: Int,
    val replayedCount: Int,
    val failedCount: Int,
    val remainingLocalCount: Int
)

/**
 * Local durable offline mutation queue for Android companion actions (memories, preferences, reminders).
 * Uses non-secret SharedPreferences storage and idempotency keys so replayed writes never duplicate.
 */
class OfflineActionQueue(context: Context) {
    private val prefs = context.applicationContext.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
    private val gson = Gson()
    private val listType = object : TypeToken<MutableList<QueuedOfflineMutation>>() {}.type

    @Synchronized
    fun enqueue(
        domain: String,
        actionType: String,
        payload: Map<String, Any?>,
        idempotencyKey: String = "android_${UUID.randomUUID()}"
    ): QueuedOfflineMutation {
        val current = loadList().toMutableList()
        val existing = current.firstOrNull { it.idempotencyKey == idempotencyKey }
        if (existing != null) return existing

        val item = QueuedOfflineMutation(
            idempotencyKey = idempotencyKey,
            domain = domain,
            actionType = actionType,
            payload = payload,
            queuedAtUtc = Instant.now().toString()
        )
        current.add(item)
        saveList(current.takeLast(MAX_ITEMS))
        return item
    }

    @Synchronized
    fun listQueued(): List<QueuedOfflineMutation> = loadList()

    @Synchronized
    fun pendingCount(): Int = loadList().size

    @Synchronized
    fun removeByKey(idempotencyKey: String) {
        val filtered = loadList().filterNot { it.idempotencyKey == idempotencyKey }
        saveList(filtered)
    }

    @Synchronized
    fun clear() {
        prefs.edit().remove(KEY_ITEMS).apply()
    }

    suspend fun syncAndReplay(api: PairingApiService): OfflineReplaySummary = withContext(Dispatchers.IO) {
        val snapshot = listQueued()
        var uploaded = 0
        for (item in snapshot) {
            try {
                val resp = api.enqueueOfflineAction(
                    OfflineQueueEnqueueRequest(
                        domain = item.domain,
                        actionType = item.actionType,
                        payload = item.payload,
                        idempotencyKey = item.idempotencyKey
                    )
                )
                if (resp.isSuccessful) {
                    uploaded += 1
                    removeByKey(item.idempotencyKey)
                }
            } catch (_: Exception) {
                // Keep unsent items queued locally for next connectivity window
            }
        }

        var replayed = 0
        var failed = 0
        try {
            val replayResp = api.replayOfflineQueue()
            if (replayResp.isSuccessful) {
                val body = replayResp.body()
                replayed = body?.replayedCount ?: 0
                failed = body?.failedCount ?: 0
            }
        } catch (_: Exception) {
            // Backend unreachable; remaining local items stay safely queued
        }

        OfflineReplaySummary(
            uploadedCount = uploaded,
            replayedCount = replayed,
            failedCount = failed,
            remainingLocalCount = pendingCount()
        )
    }

    private fun loadList(): List<QueuedOfflineMutation> {
        val raw = prefs.getString(KEY_ITEMS, null) ?: return emptyList()
        return try {
            gson.fromJson<MutableList<QueuedOfflineMutation>>(raw, listType) ?: emptyList()
        } catch (_: Exception) {
            emptyList()
        }
    }

    private fun saveList(items: List<QueuedOfflineMutation>) {
        prefs.edit().putString(KEY_ITEMS, gson.toJson(items)).apply()
    }

    companion object {
        private const val PREFS_NAME = "nexora_offline_action_queue"
        private const val KEY_ITEMS = "queued_mutations_v1"
        private const val MAX_ITEMS = 100
    }
}
