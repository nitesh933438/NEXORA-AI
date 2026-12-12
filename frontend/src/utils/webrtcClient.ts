/**
 * Phase 7 WebRTC Screen-Sharing & Track-Cleanup Utilities
 *
 * Security & privacy invariants:
 * - Uses real browser navigator.mediaDevices.getDisplayMedia() only on explicit user click.
 * - Never invokes MediaRecorder or silent/background recording.
 * - Always stops every MediaStreamTrack and closes RTCPeerConnection on stop/revoke/error/unmount.
 * - Never embeds permanent secrets in SDP, ICE, or localStorage.
 */

export interface IceServerDescriptor {
  urls: string | string[];
  username?: string;
  credential?: string;
}

export interface RemoteIceConfig {
  iceServers: IceServerDescriptor[];
  mode?: string;
  privacy_notice?: string;
  ephemeral_turn_ttl_seconds?: number;
}

export interface RemoteSessionSummary {
  session_id: string;
  device_id: string;
  device_name: string;
  device_platform: string;
  status: 'awaiting_mobile' | 'active' | 'ended' | 'expired' | 'emergency_stopped' | string;
  mode: 'view_only' | 'remote_control' | string;
  view_only: boolean;
  remote_control_enabled: boolean;
  allow_mouse: boolean;
  allow_keyboard: boolean;
  capability_id?: string | null;
  capability_expires_at_utc?: string | null;
  mobile_joined: boolean;
  mobile_joined_at_utc?: string | null;
  remote_control_requested: boolean;
  remote_control_request_note?: string | null;
  screen_width: number;
  screen_height: number;
  has_offer: boolean;
  has_answer: boolean;
  duration_seconds: number;
  created_at_utc: string;
  expires_at_utc: string;
  ended_at_utc?: string | null;
  end_reason?: string | null;
  input_events_processed?: number;
  session_auth_token?: string;
  ice_config?: RemoteIceConfig;
}

export interface CapturedScreenResult {
  stream: MediaStream;
  videoTrack: MediaStreamTrack;
  width: number;
  height: number;
}

function randomHex(byteCount = 8): string {
  const bytes = new Uint8Array(byteCount);
  if (typeof globalThis !== 'undefined' && globalThis.crypto?.getRandomValues) {
    globalThis.crypto.getRandomValues(bytes);
  } else {
    for (let i = 0; i < bytes.length; i += 1) {
      bytes[i] = Math.floor(Math.random() * 256);
    }
  }
  return Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('');
}

export function generateSignalMessageId(prefix = 'sig'): string {
  return `${prefix}_${Date.now()}_${randomHex(6)}`;
}

export function generateInputEventId(): string {
  return `inp_${Date.now()}_${randomHex(6)}`;
}

export function formatDurationClock(totalSeconds: number): string {
  const safe = Math.max(0, Math.floor(Number.isFinite(totalSeconds) ? totalSeconds : 0));
  const hrs = Math.floor(safe / 3600);
  const mins = Math.floor((safe % 3600) / 60);
  const secs = safe % 60;
  const pad = (n: number) => String(n).padStart(2, '0');
  return hrs > 0 ? `${pad(hrs)}:${pad(mins)}:${pad(secs)}` : `${pad(mins)}:${pad(secs)}`;
}

export function buildRtcConfiguration(iceConfig?: RemoteIceConfig | null): RTCConfiguration {
  const servers = Array.isArray(iceConfig?.iceServers)
    ? iceConfig.iceServers.map((entry) => {
        const cleaned: RTCIceServer = { urls: entry.urls };
        if (entry.username) cleaned.username = entry.username;
        if (entry.credential) cleaned.credential = entry.credential;
        return cleaned;
      })
    : [];

  return {
    iceServers: servers,
    iceCandidatePoolSize: 2,
  };
}

export async function startLocalScreenCapture(): Promise<CapturedScreenResult> {
  if (typeof window === 'undefined' || !window.isSecureContext) {
    throw new Error(
      'Screen sharing requires a secure HTTPS or localhost browser context (window.isSecureContext).'
    );
  }
  if (!navigator.mediaDevices || typeof navigator.mediaDevices.getDisplayMedia !== 'function') {
    throw new Error(
      'Screen capture (navigator.mediaDevices.getDisplayMedia) is not supported in this browser.'
    );
  }

  const stream = await navigator.mediaDevices.getDisplayMedia({
    video: {
      frameRate: { ideal: 24, max: 30 },
    },
    audio: false,
  });

  const videoTrack = stream.getVideoTracks()[0];
  if (!videoTrack) {
    stopMediaStreamTracks(stream);
    throw new Error('No video track was returned by browser screen capture.');
  }

  const settings = typeof videoTrack.getSettings === 'function' ? videoTrack.getSettings() : {};
  const width =
    typeof settings.width === 'number' && settings.width >= 320 && settings.width <= 7680
      ? Math.round(settings.width)
      : 1920;
  const height =
    typeof settings.height === 'number' && settings.height >= 240 && settings.height <= 4320
      ? Math.round(settings.height)
      : 1080;

  return { stream, videoTrack, width, height };
}

export interface TrackLike {
  stop: () => void;
  onended?: ((this: any, ev: any) => any) | null;
}

export interface StreamLike {
  getTracks: () => TrackLike[];
}

export interface VideoElementLike {
  srcObject: any;
  pause?: () => void;
}

/**
 * Guaranteed media-track cleanup helper.
 * Stops every audio/video track unconditionally and clears attached HTMLVideoElement.srcObject.
 */
export function stopMediaStreamTracks(
  stream: StreamLike | null | undefined,
  videoElement?: VideoElementLike | null
): number {
  let stoppedCount = 0;
  if (stream && typeof stream.getTracks === 'function') {
    const tracks = stream.getTracks();
    for (const track of tracks) {
      try {
        track.onended = null;
      } catch {
        // ignore handler reset error
      }
      try {
        track.stop();
        stoppedCount += 1;
      } catch {
        // ignore track stop error
      }
    }
  }
  if (videoElement) {
    try {
      videoElement.pause?.();
    } catch {
      // ignore pause error
    }
    try {
      videoElement.srcObject = null;
    } catch {
      // ignore srcObject reset error
    }
  }
  return stoppedCount;
}

export interface PeerConnectionLike {
  getSenders?: () => Array<{ track?: TrackLike | null }>;
  close: () => void;
  onicecandidate?: any;
  ontrack?: any;
  onconnectionstatechange?: any;
  oniceconnectionstatechange?: any;
}

/**
 * Guaranteed RTCPeerConnection teardown helper.
 * Detaches event handlers, stops any remaining sender tracks, and closes the peer connection.
 */
export function closePeerConnection(pc: PeerConnectionLike | null | undefined): boolean {
  if (!pc) return false;
  try {
    pc.onicecandidate = null;
    pc.ontrack = null;
    pc.onconnectionstatechange = null;
    pc.oniceconnectionstatechange = null;
  } catch {
    // ignore callback clearing error
  }
  try {
    const senders = typeof pc.getSenders === 'function' ? pc.getSenders() : [];
    for (const sender of senders) {
      if (sender?.track && typeof sender.track.stop === 'function') {
        try {
          sender.track.stop();
        } catch {
          // ignore track stop error
        }
      }
    }
  } catch {
    // ignore sender inspection error
  }
  try {
    pc.close();
  } catch {
    // ignore close error
  }
  return true;
}

export function isWebRtcSupported(): boolean {
  return typeof window !== 'undefined' && typeof window.RTCPeerConnection === 'function';
}
