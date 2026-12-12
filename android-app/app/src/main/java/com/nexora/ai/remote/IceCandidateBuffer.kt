package com.nexora.ai.remote

data class BufferedIceCandidate(
    val candidate: String,
    val sdpMid: String?,
    val sdpMLineIndex: Int
)

/**
 * Thread-safe ICE candidate buffer and deduplicator.
 * Buffers remote ICE candidates arriving before setRemoteDescription() succeeds,
 * then drains them in arrival order while ignoring duplicates.
 */
class IceCandidateBuffer {
    private val lock = Any()
    private var remoteDescriptionSet = false
    private val pending = mutableListOf<BufferedIceCandidate>()
    private val seenKeys = mutableSetOf<String>()

    fun enqueueOrReady(
        candidate: String,
        sdpMid: String?,
        sdpMLineIndex: Int?
    ): BufferedIceCandidate? = synchronized(lock) {
        val cleanCandidate = candidate.trim()
        if (cleanCandidate.isEmpty()) {
            return null
        }
        val mLine = sdpMLineIndex ?: 0
        val dedupKey = "${sdpMid ?: ""}|$mLine|$cleanCandidate"
        if (!seenKeys.add(dedupKey)) {
            return null
        }
        val item = BufferedIceCandidate(
            candidate = cleanCandidate,
            sdpMid = sdpMid,
            sdpMLineIndex = mLine
        )
        if (!remoteDescriptionSet) {
            pending.add(item)
            null
        } else {
            item
        }
    }

    fun markRemoteDescriptionSet(): List<BufferedIceCandidate> = synchronized(lock) {
        remoteDescriptionSet = true
        if (pending.isEmpty()) {
            emptyList()
        } else {
            val drained = pending.toList()
            pending.clear()
            drained
        }
    }

    fun pendingCount(): Int = synchronized(lock) { pending.size }

    fun isRemoteDescriptionSet(): Boolean = synchronized(lock) { remoteDescriptionSet }

    fun reset() = synchronized(lock) {
        remoteDescriptionSet = false
        pending.clear()
        seenKeys.clear()
    }
}
