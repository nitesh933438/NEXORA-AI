package com.nexora.ai.remote

import android.content.Context
import org.webrtc.DataChannel
import org.webrtc.DefaultVideoDecoderFactory
import org.webrtc.EglBase
import org.webrtc.IceCandidate
import org.webrtc.MediaConstraints
import org.webrtc.MediaStream
import org.webrtc.PeerConnection
import org.webrtc.PeerConnectionFactory
import org.webrtc.RtpReceiver
import org.webrtc.SdpObserver
import org.webrtc.SessionDescription
import org.webrtc.VideoTrack
import java.nio.ByteBuffer
import java.util.concurrent.atomic.AtomicBoolean

/**
 * Abstraction over WebRTC PeerConnection lifecycle so RemoteViewModel can be unit-tested
 * without requiring native libjingle_peerconnection_so.so on JVM.
 */
interface RemotePeerSession {
    fun getEglContext(): EglBase.Context?
    fun createPeerConnection(iceConfig: IceConfigDto?): Boolean
    fun setRemoteOfferAndCreateAnswer(
        offerSdp: String,
        onAnswerCreated: (sdp: String, type: String) -> Unit,
        onFailure: (String) -> Unit
    )
    fun addRemoteIceCandidate(candidate: String, sdpMid: String?, sdpMLineIndex: Int?)
    fun sendInputFrame(jsonPayload: String): Boolean = false
    fun close()
}

interface RemotePeerSessionCallbacks {
    fun onLocalIceCandidate(candidate: String, sdpMid: String?, sdpMLineIndex: Int)
    fun onPeerConnectionStateChanged(state: PeerConnection.PeerConnectionState)
    fun onIceConnectionStateChanged(state: PeerConnection.IceConnectionState)
    fun onRemoteVideoTrack(videoTrack: VideoTrack)
    fun onDataChannelStateChanged(isOpen: Boolean) {}
    fun onPeerError(message: String)
}

/**
 * Android WebRTC client.
 * - Receives remote desktop video stream.
 * - Supports strictly scoped 'nexora-remote-input' DataChannel when opened by PC peer;
 *   closes any unexpected DataChannels cleanly.
 * - Buffers remote ICE candidates until setRemoteDescription(offer) completes.
 */
class WebRtcClient(
    private val context: Context,
    private val callbacks: RemotePeerSessionCallbacks
) : RemotePeerSession {

    private val closed = AtomicBoolean(false)
    private val iceBuffer = IceCandidateBuffer()
    private val rootEglBase: EglBase = EglBase.create()
    private var factory: PeerConnectionFactory? = null
    private var peerConnection: PeerConnection? = null
    @Volatile
    private var inputDataChannel: DataChannel? = null

    init {
        ensureFactoryInitialized(context.applicationContext)
        val options = PeerConnectionFactory.Options()
        factory = PeerConnectionFactory.builder()
            .setOptions(options)
            .setVideoDecoderFactory(DefaultVideoDecoderFactory(rootEglBase.eglBaseContext))
            .createPeerConnectionFactory()
    }

    override fun getEglContext(): EglBase.Context? {
        return if (closed.get()) null else rootEglBase.eglBaseContext
    }

    override fun createPeerConnection(iceConfig: IceConfigDto?): Boolean {
        if (closed.get()) return false
        val currentFactory = factory ?: return false

        val mappedServers = buildIceServers(iceConfig)
        val rtcConfig = PeerConnection.RTCConfiguration(mappedServers).apply {
            sdpSemantics = PeerConnection.SdpSemantics.UNIFIED_PLAN
            continualGatheringPolicy = PeerConnection.ContinualGatheringPolicy.GATHER_CONTINUALLY
        }

        val pc = currentFactory.createPeerConnection(rtcConfig, object : PeerConnection.Observer {
            override fun onSignalingChange(state: PeerConnection.SignalingState?) {}

            override fun onIceConnectionChange(newState: PeerConnection.IceConnectionState?) {
                if (!closed.get() && newState != null) {
                    callbacks.onIceConnectionStateChanged(newState)
                }
            }

            override fun onIceConnectionReceivingChange(receiving: Boolean) {}

            override fun onIceGatheringChange(newState: PeerConnection.IceGatheringState?) {}

            override fun onIceCandidate(candidate: IceCandidate?) {
                if (closed.get() || candidate == null) return
                val raw = candidate.sdp?.trim().orEmpty()
                if (raw.isNotEmpty()) {
                    callbacks.onLocalIceCandidate(raw, candidate.sdpMid, candidate.sdpMLineIndex)
                }
            }

            override fun onIceCandidatesRemoved(candidates: Array<out IceCandidate>?) {}

            override fun onAddStream(stream: MediaStream?) {
                if (closed.get()) return
                val videoTrack = stream?.videoTracks?.firstOrNull()
                if (videoTrack != null) {
                    callbacks.onRemoteVideoTrack(videoTrack)
                }
            }

            override fun onRemoveStream(stream: MediaStream?) {}

            override fun onDataChannel(dc: DataChannel?) {
                if (dc == null) return
                if (closed.get() || dc.label() != ALLOWED_INPUT_CHANNEL_LABEL) {
                    dc.close()
                    return
                }
                inputDataChannel?.let { old ->
                    try {
                        old.unregisterObserver()
                        old.close()
                    } catch (_: Exception) {
                    }
                }
                inputDataChannel = dc
                dc.registerObserver(object : DataChannel.Observer {
                    override fun onBufferedAmountChange(previousAmount: Long) {}
                    override fun onStateChange() {
                        val open = dc.state() == DataChannel.State.OPEN
                        if (!closed.get()) {
                            callbacks.onDataChannelStateChanged(open)
                        }
                    }
                    override fun onMessage(buffer: DataChannel.Buffer?) {}
                })
                callbacks.onDataChannelStateChanged(dc.state() == DataChannel.State.OPEN)
            }

            override fun onRenegotiationNeeded() {}

            override fun onAddTrack(receiver: RtpReceiver?, streams: Array<out MediaStream>?) {
                if (closed.get()) return
                val track = receiver?.track()
                if (track is VideoTrack) {
                    callbacks.onRemoteVideoTrack(track)
                }
            }

            override fun onConnectionChange(newState: PeerConnection.PeerConnectionState?) {
                if (!closed.get() && newState != null) {
                    callbacks.onPeerConnectionStateChanged(newState)
                }
            }
        })

        peerConnection = pc
        return pc != null
    }

    override fun sendInputFrame(jsonPayload: String): Boolean {
        if (closed.get()) return false
        val dc = inputDataChannel ?: return false
        if (dc.state() != DataChannel.State.OPEN) return false
        return try {
            val bytes = jsonPayload.toByteArray(Charsets.UTF_8)
            val buffer = DataChannel.Buffer(ByteBuffer.wrap(bytes), false)
            dc.send(buffer)
        } catch (_: Exception) {
            false
        }
    }

    override fun setRemoteOfferAndCreateAnswer(
        offerSdp: String,
        onAnswerCreated: (sdp: String, type: String) -> Unit,
        onFailure: (String) -> Unit
    ) {
        if (closed.get()) {
            onFailure("WebRTC client is closed.")
            return
        }
        val pc = peerConnection
        if (pc == null) {
            onFailure("PeerConnection is not initialized.")
            return
        }

        val remoteOffer = SessionDescription(SessionDescription.Type.OFFER, offerSdp)
        pc.setRemoteDescription(object : SdpObserver {
            override fun onCreateSuccess(p0: SessionDescription?) {}

            override fun onSetSuccess() {
                if (closed.get()) return
                val buffered = iceBuffer.markRemoteDescriptionSet()
                for (ice in buffered) {
                    pc.addIceCandidate(IceCandidate(ice.sdpMid, ice.sdpMLineIndex, ice.candidate))
                }

                val answerConstraints = MediaConstraints().apply {
                    mandatory.add(MediaConstraints.KeyValuePair("OfferToReceiveVideo", "true"))
                    mandatory.add(MediaConstraints.KeyValuePair("OfferToReceiveAudio", "false"))
                }
                pc.createAnswer(object : SdpObserver {
                    override fun onCreateSuccess(answerSdp: SessionDescription?) {
                        if (closed.get() || answerSdp == null) {
                            onFailure("Failed to create SDP answer.")
                            return
                        }
                        pc.setLocalDescription(object : SdpObserver {
                            override fun onCreateSuccess(p0: SessionDescription?) {}

                            override fun onSetSuccess() {
                                if (!closed.get()) {
                                    onAnswerCreated(
                                        answerSdp.description,
                                        answerSdp.type.canonicalForm()
                                    )
                                }
                            }

                            override fun onCreateFailure(err: String?) {}

                            override fun onSetFailure(err: String?) {
                                val msg = "Failed to set local SDP answer."
                                callbacks.onPeerError(msg)
                                onFailure(msg)
                            }
                        }, answerSdp)
                    }

                    override fun onSetSuccess() {}

                    override fun onCreateFailure(err: String?) {
                        val msg = "Failed to generate WebRTC SDP answer."
                        callbacks.onPeerError(msg)
                        onFailure(msg)
                    }

                    override fun onSetFailure(err: String?) {}
                }, answerConstraints)
            }

            override fun onCreateFailure(err: String?) {}

            override fun onSetFailure(err: String?) {
                val msg = "Failed to apply remote PC SDP offer."
                callbacks.onPeerError(msg)
                onFailure(msg)
            }
        }, remoteOffer)
    }

    override fun addRemoteIceCandidate(candidate: String, sdpMid: String?, sdpMLineIndex: Int?) {
        if (closed.get()) return
        val ready = iceBuffer.enqueueOrReady(candidate, sdpMid, sdpMLineIndex)
        if (ready != null) {
            peerConnection?.addIceCandidate(
                IceCandidate(ready.sdpMid, ready.sdpMLineIndex, ready.candidate)
            )
        }
    }

    override fun close() {
        if (!closed.compareAndSet(false, true)) return
        iceBuffer.reset()
        try {
            inputDataChannel?.unregisterObserver()
        } catch (_: Exception) {
        }
        try {
            inputDataChannel?.close()
        } catch (_: Exception) {
        }
        try {
            inputDataChannel?.dispose()
        } catch (_: Exception) {
        }
        inputDataChannel = null
        try {
            peerConnection?.close()
        } catch (_: Exception) {
        }
        try {
            peerConnection?.dispose()
        } catch (_: Exception) {
        }
        peerConnection = null
        try {
            factory?.dispose()
        } catch (_: Exception) {
        }
        factory = null
        try {
            rootEglBase.release()
        } catch (_: Exception) {
        }
    }

    companion object {
        const val ALLOWED_INPUT_CHANNEL_LABEL = "nexora-remote-input"
        private val initLock = Any()

        @Volatile
        private var factoryInitialized = false

        private fun ensureFactoryInitialized(appContext: Context) {
            if (factoryInitialized) return
            synchronized(initLock) {
                if (!factoryInitialized) {
                    val initOptions = PeerConnectionFactory.InitializationOptions.builder(appContext)
                        .setEnableInternalTracer(false)
                        .createInitializationOptions()
                    PeerConnectionFactory.initialize(initOptions)
                    factoryInitialized = true
                }
            }
        }

        internal fun buildIceServers(iceConfig: IceConfigDto?): List<PeerConnection.IceServer> {
            val servers = iceConfig?.iceServers.orEmpty()
            return servers.mapNotNull { server ->
                val validUrls = server.urls.map { it.trim() }.filter { it.isNotEmpty() }
                if (validUrls.isEmpty()) {
                    null
                } else {
                    try {
                        val builder = PeerConnection.IceServer.builder(validUrls)
                        if (!server.username.isNullOrBlank()) {
                            builder.setUsername(server.username)
                        }
                        if (!server.credential.isNullOrBlank()) {
                            builder.setPassword(server.credential)
                        }
                        builder.createIceServer()
                    } catch (_: Exception) {
                        null
                    }
                }
            }
        }
    }
}
