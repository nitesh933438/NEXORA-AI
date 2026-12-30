import React, { useCallback, useEffect, useRef, useState } from 'react';
import jsQR from 'jsqr';
import {
  ArrowDown,
  ArrowLeft,
  ArrowRight,
  ArrowUp,
  Camera,
  Cast,
  Check,
  Clock,
  Command,
  Eye,
  Keyboard,
  Lock,
  Mic,
  MicOff,
  Monitor,
  MousePointerClick,
  Play,
  Power,
  QrCode,
  RefreshCw,
  Send,
  ShieldAlert,
  ShieldCheck,
  Smartphone,
  StopCircle,
  Unplug,
  X,
} from 'lucide-react';
import { PWAInstallButton } from './PWAInstallButton';
import {
  extractPendingApprovalFromFrame,
  parseSSEBuffer,
  type PendingChatApprovalItem,
} from '../utils/chatStream';
import {
  buildRtcConfiguration,
  closePeerConnection,
  formatDurationClock,
  generateInputEventId,
  generateSignalMessageId,
  isWebRtcSupported,
  stopMediaStreamTracks,
  type RemoteSessionSummary,
} from '../utils/webrtcClient';

export interface MobileCompanionViewProps {
  baseApi?: string;
}

interface PairedCompanionSession {
  device_id: string;
  device_name: string;
  platform: string;
  device_credential: string;
  credential_version: number;
  permission_scopes: string[];
  expires_at_utc: string;
  server_origin: string;
}

interface PendingClaimState {
  challenge_id: string;
  pairing_token: string;
  claim_secret: string;
  poll_secret: string;
  device_name: string;
  platform: string;
  server_origin: string;
  status: string;
  expires_at_utc: string;
}

interface CompanionServerStatus {
  connected: boolean;
  device_id: string;
  device_name: string;
  platform: string;
  permission_scopes: string[];
  credential_version: number;
  expires_at_utc: string;
  emergency_stopped: boolean;
  server_time_utc: string;
}

interface CompanionCommandRecord {
  command_id: string;
  request_id: string;
  intent_type: string;
  action_category: string;
  confirmation_required?: boolean;
  status: string;
  summary?: string;
  params: Record<string, any>;
  params_hash: string;
  linked_action_id?: string | null;
  result?: Record<string, any> | null;
  created_at: string;
}

function parsePairingInput(rawInput: string): {
  challenge_id: string;
  pairing_token: string;
  server_origin: string;
} | null {
  const trimmed = (rawInput || '').trim();
  if (!trimmed) return null;

  // 1. JSON payload format
  if (trimmed.startsWith('{')) {
    try {
      const obj = JSON.parse(trimmed);
      if (obj?.challenge_id && obj?.pairing_token) {
        return {
          challenge_id: String(obj.challenge_id).trim(),
          pairing_token: String(obj.pairing_token).trim(),
          server_origin: obj.server_origin ? String(obj.server_origin).trim() : '',
        };
      }
    } catch {
      return null;
    }
  }

  // 2. nexora://pair?v=1&cid=...&t=...&origin=... OR http(s)://.../?mode=companion&cid=...
  try {
    const normalized = trimmed.replace(/^nexora:\/\/pair/i, 'https://nexora.invalid/pair');
    const url = new URL(normalized);
    const cid = url.searchParams.get('cid') || url.searchParams.get('challenge_id') || '';
    const token = url.searchParams.get('t') || url.searchParams.get('pairing_token') || '';
    const origin = url.searchParams.get('origin') || url.searchParams.get('server_origin') || '';
    if (cid && token) {
      return {
        challenge_id: cid.trim(),
        pairing_token: token.trim(),
        server_origin: origin.trim(),
      };
    }
  } catch {
    // Ignore non-URL format
  }

  return null;
}

function generateRequestId(): string {
  const bytes = new Uint8Array(8);
  if (typeof crypto !== 'undefined' && crypto.getRandomValues) {
    crypto.getRandomValues(bytes);
  } else {
    for (let i = 0; i < bytes.length; i += 1) {
      bytes[i] = Math.floor(Math.random() * 256);
    }
  }
  const hex = Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('');
  return `mob_${Date.now()}_${hex}`;
}

function detectBrowserMobilePlatform(): string {
  if (typeof navigator === 'undefined') return 'mobile_web';
  const ua = (navigator.userAgent || '').toLowerCase();
  if (/iphone|ipad|ipod/.test(ua)) return 'ios';
  if (/android/.test(ua)) return 'android';
  return 'mobile_web';
}

export const MobileCompanionView: React.FC<MobileCompanionViewProps> = ({ baseApi = '' }) => {
  const [challengeId, setChallengeId] = useState('');
  const [pairingToken, setPairingToken] = useState('');
  const [serverOrigin, setServerOrigin] = useState(
    typeof window !== 'undefined' ? window.location.origin : ''
  );
  const [manualQrText, setManualQrText] = useState('');
  const [deviceName, setDeviceName] = useState('My Mobile Phone');
  const [platform, setPlatform] = useState<string>(detectBrowserMobilePlatform);

  const [pendingClaim, setPendingClaim] = useState<PendingClaimState | null>(null);
  // Device credential is held strictly in JS memory — never exposed in localStorage or QR.
  const [session, setSession] = useState<PairedCompanionSession | null>(null);
  const [serverStatus, setServerStatus] = useState<CompanionServerStatus | null>(null);
  const [connectionState, setConnectionState] = useState<
    'unpaired' | 'checking' | 'connected' | 'disconnected' | 'revoked'
  >('unpaired');

  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState<{ type: 'ok' | 'error'; message: string } | null>(null);

  // Camera QR Scanner state
  const [scannerOpen, setScannerOpen] = useState(false);
  const [scannerStatus, setScannerStatus] = useState('');
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const rafRef = useRef<number | null>(null);

  // Remote voice & unified JARVIS AI conversation state
  const [commandInput, setCommandInput] = useState('');
  const [commands, setCommands] = useState<CompanionCommandRecord[]>([]);
  const [micListening, setMicListening] = useState(false);
  const [voiceLang, setVoiceLang] = useState<'en-IN' | 'hi-IN' | 'en-US'>('en-IN');
  const [converseId, setConverseId] = useState<string | null>(null);
  const [converseStreaming, setConverseStreaming] = useState(false);
  const [converseMessages, setConverseMessages] = useState<
    Array<{
      id: string;
      role: 'user' | 'assistant';
      text: string;
      streaming?: boolean;
      statusNote?: string;
      toolExecutions?: Array<{
        tool: string;
        label?: string;
        status: string;
        ok?: boolean;
        verified?: boolean;
        summary?: string;
      }>;
    }>
  >([]);
  const [pendingChatApprovals, setPendingChatApprovals] = useState<PendingChatApprovalItem[]>([]);
  const converseAbortRef = useRef<AbortController | null>(null);
  const recognitionRef = useRef<any>(null);

  // Phase 7 Live PC Screen Sharing & Consent-Based Remote Control state
  const [availableRemoteSessions, setAvailableRemoteSessions] = useState<RemoteSessionSummary[]>(
    []
  );
  const [joinedRemoteSession, setJoinedRemoteSession] = useState<RemoteSessionSummary | null>(null);
  const [remoteStreamReady, setRemoteStreamReady] = useState(false);
  const [viewerPeerState, setViewerPeerState] = useState<string>('idle');
  const [videoPlaybackPaused, setVideoPlaybackPaused] = useState(false);
  const [remoteBusy, setRemoteBusy] = useState(false);
  const [remoteFeedback, setRemoteFeedback] = useState<{
    type: 'ok' | 'error';
    message: string;
  } | null>(null);
  const [viewerElapsedSec, setViewerElapsedSec] = useState(0);
  const [pointerNorm, setPointerNorm] = useState<{ x: number; y: number }>({ x: 0.5, y: 0.5 });
  const [safeKeyboardText, setSafeKeyboardText] = useState('');

  const remoteVideoRef = useRef<HTMLVideoElement | null>(null);
  const remoteStreamRef = useRef<MediaStream | null>(null);
  const viewerPcRef = useRef<RTCPeerConnection | null>(null);
  const appliedOfferSessionRef = useRef<string | null>(null);
  const lastPcIceSeqRef = useRef<number>(0);
  const lastMoveSentMsRef = useRef<number>(0);

  const cleanupViewerStream = useCallback(() => {
    stopMediaStreamTracks(remoteStreamRef.current, remoteVideoRef.current);
    remoteStreamRef.current = null;
    closePeerConnection(viewerPcRef.current);
    viewerPcRef.current = null;
    appliedOfferSessionRef.current = null;
    lastPcIceSeqRef.current = 0;
    setRemoteStreamReady(false);
    setVideoPlaybackPaused(false);
    setViewerPeerState('idle');
  }, []);

  const resolveApiPrefix = useCallback(
    (targetOrigin?: string) => {
      const cleanBase = (baseApi || '').trim().replace(/\/+$/, '');
      if (cleanBase) return cleanBase;
      if (
        targetOrigin &&
        typeof window !== 'undefined' &&
        targetOrigin.replace(/\/+$/, '') !== window.location.origin
      ) {
        return targetOrigin.replace(/\/+$/, '');
      }
      return '';
    },
    [baseApi]
  );

  const stopCameraScanner = useCallback(() => {
    if (rafRef.current !== null) {
      window.cancelAnimationFrame(rafRef.current);
      rafRef.current = null;
    }
    if (streamRef.current) {
      streamRef.current.getTracks().forEach((t) => {
        try {
          t.stop();
        } catch {
          // ignore track stop failure
        }
      });
      streamRef.current = null;
    }
    setScannerOpen(false);
  }, []);

  // Pre-fill pairing parameters if opened via deep link, then scrub URL query params cleanly
  useEffect(() => {
    if (typeof window === 'undefined') return;
    const params = new URLSearchParams(window.location.search);
    const cid = params.get('cid');
    const tok = params.get('t');
    const orig = params.get('origin');
    if (cid && tok) {
      setChallengeId(cid);
      setPairingToken(tok);
      if (orig) setServerOrigin(orig);
      setFeedback({
        type: 'ok',
        message:
          'QR pairing reference loaded. Confirm your device name and submit for primary approval.',
      });
      // Scrub single-use pairing token from URL bar/history while keeping ?mode=companion
      const cleanUrl = params.get('mode')
        ? `${window.location.pathname}?mode=${encodeURIComponent(params.get('mode') || 'companion')}`
        : window.location.pathname;
      window.history.replaceState({}, document.title, cleanUrl);
    }
    return () => {
      stopCameraScanner();
      cleanupViewerStream();
      try {
        recognitionRef.current?.stop?.();
      } catch {
        // ignore speech stop error
      }
    };
  }, [cleanupViewerStream, stopCameraScanner]);

  const applyScannedValue = useCallback((rawValue: string) => {
    const parsed = parsePairingInput(rawValue);
    if (!parsed) {
      setFeedback({
        type: 'error',
        message: 'Scanned QR data is not a valid NEXORA pairing payload.',
      });
      return false;
    }
    setChallengeId(parsed.challenge_id);
    setPairingToken(parsed.pairing_token);
    if (parsed.server_origin) setServerOrigin(parsed.server_origin);
    setManualQrText(rawValue);
    setFeedback({
      type: 'ok',
      message: `QR pairing challenge '${parsed.challenge_id}' captured. Review device info and submit for approval.`,
    });
    return true;
  }, []);

  const startCameraScanner = async () => {
    setFeedback(null);
    if (typeof window === 'undefined' || !window.isSecureContext) {
      setFeedback({
        type: 'error',
        message:
          'Camera QR scanning requires a secure HTTPS or localhost origin. Use the manual pairing input below on HTTP origins.',
      });
      return;
    }
    if (!navigator.mediaDevices?.getUserMedia) {
      setFeedback({
        type: 'error',
        message: 'Camera API (getUserMedia) is unavailable in this browser. Paste the pairing code below.',
      });
      return;
    }

    try {
      setScannerStatus('Requesting camera permission...');
      const stream = await navigator.mediaDevices.getUserMedia({
        video: { facingMode: { ideal: 'environment' } },
        audio: false,
      });
      streamRef.current = stream;
      setScannerOpen(true);
      setScannerStatus('Point camera at the NEXORA QR code...');

      window.setTimeout(() => {
        const videoEl = videoRef.current;
        if (!videoEl) return;
        videoEl.srcObject = stream;
        void videoEl.play().catch(() => {});

        const BarcodeDetectorCtor = (window as any).BarcodeDetector;
        const detector = BarcodeDetectorCtor
          ? new BarcodeDetectorCtor({ formats: ['qr_code'] })
          : null;

        const scanFrame = async () => {
          const v = videoRef.current;
          if (!v || !streamRef.current) return;
          if (v.readyState >= 2 && v.videoWidth > 0 && v.videoHeight > 0) {
            try {
              if (detector) {
                const codes = await detector.detect(v);
                if (codes && codes.length > 0 && codes[0]?.rawValue) {
                  if (applyScannedValue(String(codes[0].rawValue))) {
                    stopCameraScanner();
                    return;
                  }
                }
              }

              const canvas = canvasRef.current;
              if (canvas) {
                canvas.width = v.videoWidth;
                canvas.height = v.videoHeight;
                const ctx = canvas.getContext('2d', { willReadFrequently: true });
                if (ctx) {
                  ctx.drawImage(v, 0, 0, canvas.width, canvas.height);
                  const imgData = ctx.getImageData(0, 0, canvas.width, canvas.height);
                  const decoded = jsQR(imgData.data, imgData.width, imgData.height);
                  if (decoded?.data && applyScannedValue(decoded.data)) {
                    stopCameraScanner();
                    return;
                  }
                }
              }
            } catch {
              // continue scanning next animation frame
            }
          }
          rafRef.current = window.requestAnimationFrame(() => {
            void scanFrame();
          });
        };

        rafRef.current = window.requestAnimationFrame(() => {
          void scanFrame();
        });
      }, 60);
    } catch (err: any) {
      stopCameraScanner();
      setFeedback({
        type: 'error',
        message:
          err?.name === 'NotAllowedError'
            ? 'Camera permission denied. Allow camera access or paste the pairing URI manually below.'
            : `Unable to start camera: ${err?.message || 'Permission or hardware unavailable.'}`,
      });
    }
  };

  const handleSubmitClaim = async () => {
    setBusy(true);
    setFeedback(null);
    try {
      const apiPrefix = resolveApiPrefix(serverOrigin);
      const resp = await fetch(`${apiPrefix}/mobile/pairing/claim`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          challenge_id: challengeId.trim(),
          pairing_token: pairingToken.trim(),
          device_name: deviceName.trim(),
          platform,
          server_origin: serverOrigin.trim() || undefined,
        }),
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        throw new Error(data?.detail || `Pairing claim failed (HTTP ${resp.status})`);
      }

      setPendingClaim({
        challenge_id: data.challenge_id,
        pairing_token: pairingToken.trim(),
        claim_secret: data.claim_secret,
        poll_secret: data.poll_secret,
        device_name: data.device_name,
        platform: data.platform,
        server_origin: data.server_origin,
        status: data.status,
        expires_at_utc: data.expires_at_utc,
      });
      setFeedback({
        type: 'ok',
        message:
          'Pairing request submitted! Approve this device in NEXORA -> My Devices on your primary desktop/browser.',
      });
    } catch (err: any) {
      setFeedback({
        type: 'error',
        message: err?.message || 'Could not claim pairing challenge.',
      });
    } finally {
      setBusy(false);
    }
  };

  const redeemApprovedClaim = useCallback(
    async (claim: PendingClaimState) => {
      setBusy(true);
      try {
        const apiPrefix = resolveApiPrefix(claim.server_origin);
        const resp = await fetch(`${apiPrefix}/mobile/pairing/redeem`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            challenge_id: claim.challenge_id,
            pairing_token: claim.pairing_token,
            claim_secret: claim.claim_secret,
            server_origin: claim.server_origin,
          }),
        });
        const data = await resp.json().catch(() => ({}));
        if (!resp.ok) {
          throw new Error(data?.detail || `Redemption failed (HTTP ${resp.status})`);
        }
        const paired: PairedCompanionSession = {
          device_id: data.device_id,
          device_name: data.device_name,
          platform: data.platform,
          device_credential: data.device_credential,
          credential_version: data.credential_version,
          permission_scopes: data.permission_scopes || [],
          expires_at_utc: data.expires_at_utc,
          server_origin: data.server_origin,
        };
        setSession(paired);
        setPendingClaim(null);
        setPairingToken('');
        setChallengeId('');
        setConnectionState('checking');
        setFeedback({
          type: 'ok',
          message: `Device '${paired.device_name}' paired and verified with scopes: ${paired.permission_scopes.join(', ')}.`,
        });
      } catch (err: any) {
        setFeedback({
          type: 'error',
          message: err?.message || 'Failed to redeem approved pairing.',
        });
      } finally {
        setBusy(false);
      }
    },
    [resolveApiPrefix]
  );

  // Poll pending challenge while waiting for primary approval
  useEffect(() => {
    if (!pendingClaim) return;
    let cancelled = false;
    const poll = async () => {
      try {
        const apiPrefix = resolveApiPrefix(pendingClaim.server_origin);
        const resp = await fetch(
          `${apiPrefix}/mobile/pairing/challenges/${encodeURIComponent(
            pendingClaim.challenge_id
          )}?poll_secret=${encodeURIComponent(pendingClaim.poll_secret)}`
        );
        const data = await resp.json().catch(() => ({}));
        if (cancelled || !resp.ok) return;
        setPendingClaim((prev) => (prev ? { ...prev, status: data.status } : null));
        if (data.status === 'approved') {
          await redeemApprovedClaim(pendingClaim);
        } else if (data.status === 'rejected' || data.status === 'cancelled' || data.status === 'expired') {
          setFeedback({
            type: 'error',
            message: `Pairing request was ${data.status}. Generate a fresh QR code to try again.`,
          });
          setPendingClaim(null);
        }
      } catch {
        // Keep waiting on transient poll errors
      }
    };
    const timer = window.setInterval(() => {
      void poll();
    }, 2000);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [pendingClaim, redeemApprovedClaim, resolveApiPrefix]);

  const companionFetch = useCallback(
    async (path: string, init: RequestInit = {}) => {
      if (!session) throw new Error('Companion device is not paired.');
      const apiPrefix = resolveApiPrefix(session.server_origin);
      const headers = new Headers(init.headers || {});
      headers.set('Authorization', `Bearer ${session.device_credential}`);
      headers.set('X-Nexora-Device-Token', session.device_credential);
      return fetch(`${apiPrefix}${path}`, { ...init, headers });
    },
    [resolveApiPrefix, session]
  );

  const refreshCompanionStatus = useCallback(async () => {
    if (!session) return;
    setConnectionState((prev) => (prev === 'unpaired' ? 'checking' : prev));
    try {
      const [statusResp, cmdsResp, remoteSessResp] = await Promise.all([
        companionFetch(`/mobile/companion/status?device_id=${encodeURIComponent(session.device_id)}`),
        companionFetch('/mobile/companion/voice-commands?limit=15').catch(() => null),
        companionFetch('/remote/companion/sessions').catch(() => null),
      ]);
      const data = await statusResp.json().catch(() => ({}));
      if (statusResp.status === 401) {
        cleanupViewerStream();
        setJoinedRemoteSession(null);
        setAvailableRemoteSessions([]);
        setConnectionState('revoked');
        setServerStatus(null);
        setFeedback({
          type: 'error',
          message:
            data?.detail ||
            'Device credential revoked, rotated, or expired. Re-pair this device with a new QR code.',
        });
        return;
      }
      if (!statusResp.ok) {
        setConnectionState('disconnected');
        return;
      }
      setServerStatus(data);
      setConnectionState('connected');
      if (data?.emergency_stopped) {
        cleanupViewerStream();
        setJoinedRemoteSession(null);
      }
      if (cmdsResp && cmdsResp.ok) {
        const cmdJson = await cmdsResp.json().catch(() => ({}));
        if (Array.isArray(cmdJson.commands)) {
          setCommands(cmdJson.commands);
        }
      }
      if (remoteSessResp && remoteSessResp.ok) {
        const remJson = await remoteSessResp.json().catch(() => ({}));
        if (Array.isArray(remJson.sessions)) {
          setAvailableRemoteSessions(remJson.sessions);
        }
      }
    } catch {
      setConnectionState('disconnected');
    }
  }, [cleanupViewerStream, companionFetch, session]);

  useEffect(() => {
    if (!session) return;
    void refreshCompanionStatus();
    const timer = window.setInterval(() => {
      void refreshCompanionStatus();
    }, 5000);
    return () => window.clearInterval(timer);
  }, [refreshCompanionStatus, session]);

  // Live elapsed timer for joined remote viewing session
  useEffect(() => {
    if (
      !joinedRemoteSession ||
      (joinedRemoteSession.status !== 'awaiting_mobile' && joinedRemoteSession.status !== 'active')
    ) {
      setViewerElapsedSec(0);
      return;
    }
    const startMs = new Date(joinedRemoteSession.created_at_utc).getTime();
    const tick = () => {
      if (Number.isFinite(startMs)) {
        setViewerElapsedSec(Math.max(0, Math.floor((Date.now() - startMs) / 1000)));
      }
    };
    tick();
    const id = window.setInterval(tick, 1000);
    return () => window.clearInterval(id);
  }, [joinedRemoteSession]);

  // Poll WebRTC offer, PC ICE candidates, and live consent state while joined
  useEffect(() => {
    if (!session || !joinedRemoteSession) return;
    const sid = joinedRemoteSession.session_id;
    let cancelled = false;

    const pollSignals = async () => {
      try {
        const resp = await companionFetch(
          `/remote/companion/sessions/${encodeURIComponent(sid)}/signals?since_ice_seq=${lastPcIceSeqRef.current}`
        );
        if (cancelled) return;
        if (resp.status === 401 || resp.status === 403 || resp.status === 410 || resp.status === 423) {
          cleanupViewerStream();
          setJoinedRemoteSession(null);
          setRemoteFeedback({
            type: 'error',
            message: 'Screen-sharing session ended, expired, or was stopped by PC owner.',
          });
          return;
        }
        if (!resp.ok) return;
        const data = await resp.json().catch(() => ({}));
        const updatedSess: RemoteSessionSummary | undefined = data.session;
        if (updatedSess) {
          setJoinedRemoteSession(updatedSess);
          if (updatedSess.status !== 'awaiting_mobile' && updatedSess.status !== 'active') {
            cleanupViewerStream();
            setJoinedRemoteSession(null);
            setRemoteFeedback({
              type: updatedSess.status === 'emergency_stopped' ? 'error' : 'ok',
              message: updatedSess.end_reason || `Session ${updatedSess.status}.`,
            });
            return;
          }
        }

        const pc = viewerPcRef.current;
        if (pc && data.offer_sdp?.sdp && appliedOfferSessionRef.current !== sid) {
          appliedOfferSessionRef.current = sid;
          await pc.setRemoteDescription({
            type: 'offer',
            sdp: String(data.offer_sdp.sdp),
          });
          const answer = await pc.createAnswer();
          await pc.setLocalDescription(answer);
          if (answer.sdp) {
            await companionFetch(
              `/remote/companion/sessions/${encodeURIComponent(sid)}/answer`,
              {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                  type: 'answer',
                  sdp: answer.sdp,
                  message_id: generateSignalMessageId('mobans'),
                }),
              }
            );
          }
        }

        if (pc && Array.isArray(data.pc_ice_candidates)) {
          for (const ice of data.pc_ice_candidates) {
            const seq = Number(ice.seq || 0);
            if (seq > lastPcIceSeqRef.current) {
              lastPcIceSeqRef.current = seq;
            }
            try {
              await pc.addIceCandidate({
                candidate: String(ice.candidate),
                sdpMid: ice.sdp_mid ?? null,
                sdpMLineIndex:
                  typeof ice.sdp_mline_index === 'number' ? ice.sdp_mline_index : null,
              });
            } catch {
              // Ignore late ICE candidates
            }
          }
        }
      } catch {
        // Keep polling on transient network errors
      }
    };

    void pollSignals();
    const timer = window.setInterval(() => {
      void pollSignals();
    }, 1200);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [cleanupViewerStream, companionFetch, joinedRemoteSession?.session_id, session]);

  const handleJoinRemoteSession = async (targetSess: RemoteSessionSummary) => {
    if (!session) return;
    if (!isWebRtcSupported()) {
      setRemoteFeedback({
        type: 'error',
        message: 'WebRTC (RTCPeerConnection) is not supported in this mobile browser.',
      });
      return;
    }
    setRemoteBusy(true);
    setRemoteFeedback(null);
    cleanupViewerStream();
    try {
      const resp = await companionFetch(
        `/remote/companion/sessions/${encodeURIComponent(targetSess.session_id)}/join`,
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({}),
        }
      );
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        throw new Error(data?.detail || `Could not join screen share (HTTP ${resp.status})`);
      }

      const pc = new RTCPeerConnection(buildRtcConfiguration(data.ice_config));
      viewerPcRef.current = pc;
      appliedOfferSessionRef.current = null;
      lastPcIceSeqRef.current = 0;
      setViewerPeerState('connecting');

      pc.ontrack = (event) => {
        const incomingStream = event.streams?.[0] || new MediaStream([event.track]);
        remoteStreamRef.current = incomingStream;
        setRemoteStreamReady(true);
        const videoEl = remoteVideoRef.current;
        if (videoEl) {
          videoEl.srcObject = incomingStream;
          void videoEl.play().catch(() => {
            setVideoPlaybackPaused(true);
          });
        }
      };

      pc.onconnectionstatechange = () => {
        const st = pc.connectionState || 'unknown';
        setViewerPeerState(st);
        if (st === 'failed' || st === 'closed') {
          setRemoteFeedback({
            type: 'error',
            message: `WebRTC stream ${st}. Check LAN/ICE reachability or rejoin a new PC share.`,
          });
        }
      };

      pc.onicecandidate = (ev) => {
        if (!ev.candidate || !ev.candidate.candidate) return;
        void companionFetch(
          `/remote/companion/sessions/${encodeURIComponent(targetSess.session_id)}/ice`,
          {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
              candidate: ev.candidate.candidate,
              sdp_mid: ev.candidate.sdpMid ?? null,
              sdp_mline_index:
                typeof ev.candidate.sdpMLineIndex === 'number' ? ev.candidate.sdpMLineIndex : null,
              message_id: generateSignalMessageId('mobice'),
            }),
          }
        ).catch(() => {});
      };

      setJoinedRemoteSession(data);
      setRemoteFeedback({
        type: 'ok',
        message: 'Joined PC screen share in View-Only mode. Negotiating live WebRTC stream…',
      });
    } catch (err: any) {
      cleanupViewerStream();
      setRemoteFeedback({
        type: 'error',
        message: err?.message || 'Unable to join screen-sharing session.',
      });
    } finally {
      setRemoteBusy(false);
    }
  };

  const handleDisconnectRemoteSession = async () => {
    const sid = joinedRemoteSession?.session_id;
    setRemoteBusy(true);
    try {
      cleanupViewerStream();
      if (sid) {
        await companionFetch(
          `/remote/companion/sessions/${encodeURIComponent(sid)}/disconnect`,
          { method: 'POST' }
        ).catch(() => null);
      }
      setJoinedRemoteSession(null);
      setRemoteFeedback({
        type: 'ok',
        message: 'Disconnected from PC screen sharing.',
      });
      await refreshCompanionStatus();
    } finally {
      setRemoteBusy(false);
    }
  };

  const handleRequestRemoteControl = async () => {
    if (!joinedRemoteSession) return;
    setRemoteBusy(true);
    setRemoteFeedback(null);
    try {
      const resp = await companionFetch(
        `/remote/companion/sessions/${encodeURIComponent(joinedRemoteSession.session_id)}/request-control`,
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            note: `${session?.device_name || 'Mobile companion'} requested temporary mouse & keyboard control.`,
          }),
        }
      );
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        throw new Error(data?.detail || `Request rejected (HTTP ${resp.status})`);
      }
      setJoinedRemoteSession(data);
      setRemoteFeedback({
        type: 'ok',
        message:
          'Remote control request sent. Approve explicitly on the PC screen (My Devices) to enable controls.',
      });
    } catch (err: any) {
      setRemoteFeedback({
        type: 'error',
        message: err?.message || 'Could not request remote control.',
      });
    } finally {
      setRemoteBusy(false);
    }
  };

  const sendRemoteInputEvent = async (
    kind: 'mouse' | 'keyboard',
    inputEvent: Record<string, any>
  ) => {
    if (!joinedRemoteSession || !joinedRemoteSession.remote_control_enabled) return;
    try {
      const resp = await companionFetch(
        `/remote/companion/sessions/${encodeURIComponent(joinedRemoteSession.session_id)}/input`,
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            kind,
            event_id: generateInputEventId(),
            capability_id: joinedRemoteSession.capability_id || undefined,
            input_event: inputEvent,
          }),
        }
      );
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        setRemoteFeedback({
          type: 'error',
          message: data?.detail || `Remote input blocked (HTTP ${resp.status}).`,
        });
        return;
      }
      const execStatus = data?.execution?.status;
      if (execStatus === 'unsupported_on_platform') {
        setRemoteFeedback({
          type: 'error',
          message:
            data.execution.message ||
            'PC host OS does not support native Win32 remote input injection.',
        });
      }
    } catch (err: any) {
      setRemoteFeedback({
        type: 'error',
        message: err?.message || 'Failed to send remote input.',
      });
    }
  };

  const handleTouchpadPointer = (
    e: React.PointerEvent<HTMLDivElement>,
    action: 'move' | 'click'
  ) => {
    const rect = e.currentTarget.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return;
    const xNorm = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width));
    const yNorm = Math.max(0, Math.min(1, (e.clientY - rect.top) / rect.height));
    setPointerNorm({ x: xNorm, y: yNorm });

    if (action === 'move') {
      const now = Date.now();
      if (now - lastMoveSentMsRef.current < 120) return;
      lastMoveSentMsRef.current = now;
      void sendRemoteInputEvent('mouse', { action: 'move', x_norm: xNorm, y_norm: yNorm });
    } else {
      void sendRemoteInputEvent('mouse', {
        action: 'click',
        button: 'left',
        x_norm: xNorm,
        y_norm: yNorm,
      });
    }
  };

  const stopUnifiedConverse = () => {
    converseAbortRef.current?.abort();
    converseAbortRef.current = null;
    setConverseStreaming(false);
  };

  const submitUnifiedConverse = async (
    rawText: string,
    inputMode: 'text' | 'voice' = 'text'
  ) => {
    const clean = rawText.trim();
    if (!clean || !session) return;
    stopUnifiedConverse();
    setBusy(true);
    setConverseStreaming(true);
    setFeedback(null);

    const userMsgId = `u_${Date.now()}`;
    const assistantMsgId = `a_${Date.now() + 1}`;
    setCommandInput('');
    setConverseMessages((prev) => [
      ...prev,
      { id: userMsgId, role: 'user', text: clean },
      {
        id: assistantMsgId,
        role: 'assistant',
        text: '',
        streaming: true,
        statusNote: 'Connecting to NEXORA AI brain…',
        toolExecutions: [],
      },
    ]);

    const controller = new AbortController();
    converseAbortRef.current = controller;

    try {
      const resp = await companionFetch('/mobile/companion/converse/stream', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        signal: controller.signal,
        body: JSON.stringify({
          message: clean,
          conversation_id: converseId || undefined,
          request_id: generateRequestId(),
          input_mode: inputMode,
          timezone: Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC',
          device_id: session.device_id,
        }),
      });

      if (!resp.ok) {
        const errData = await resp.json().catch(() => ({}));
        throw new Error(errData?.detail || `Assistant rejected request (HTTP ${resp.status})`);
      }

      const ctype = resp.headers.get('content-type') || '';
      if (ctype.includes('text/event-stream') && resp.body) {
        const reader = resp.body.getReader();
        const decoder = new TextDecoder();
        let buffer = '';
        let accumulated = '';
        let doneData: any = null;

        while (true) {
          const { value, done } = await reader.read();
          if (done) break;
          buffer += decoder.decode(value, { stream: true });
          const parsed = parseSSEBuffer(buffer);
          buffer = parsed.remainder;

          for (const frame of parsed.events) {
            if (frame.event === 'start' && frame.data?.conversation_id) {
              setConverseId(String(frame.data.conversation_id));
            } else if (frame.event === 'agent_status') {
              const note = String(frame.data?.message || 'Thinking…');
              setConverseMessages((prev) =>
                prev.map((m) => (m.id === assistantMsgId ? { ...m, statusNote: note } : m))
              );
            } else if (frame.event === 'tool_started') {
              const note = `Running ${frame.data?.label || frame.data?.tool || 'tool'}…`;
              setConverseMessages((prev) =>
                prev.map((m) => (m.id === assistantMsgId ? { ...m, statusNote: note } : m))
              );
            } else if (frame.event === 'tool_completed') {
              setConverseMessages((prev) =>
                prev.map((m) =>
                  m.id === assistantMsgId
                    ? {
                        ...m,
                        toolExecutions: [
                          ...(m.toolExecutions || []),
                          {
                            tool: String(frame.data?.tool || ''),
                            label: frame.data?.label,
                            status: String(frame.data?.status || 'completed'),
                            ok: Boolean(frame.data?.ok),
                            verified: Boolean(frame.data?.verified),
                            summary: frame.data?.summary,
                          },
                        ],
                      }
                    : m
                )
              );
            } else if (frame.event === 'approval_required') {
              const card = extractPendingApprovalFromFrame(frame);
              if (card) {
                setPendingChatApprovals((prev) => [
                  ...prev.filter(
                    (c) => !(c.approval_type === card.approval_type && c.target_id === card.target_id)
                  ),
                  card,
                ]);
              }
            } else if (frame.event === 'chunk') {
              const chunkTxt = String(frame.data?.delta ?? frame.data?.text ?? '');
              if (chunkTxt) {
                accumulated += chunkTxt;
                const snap = accumulated;
                setConverseMessages((prev) =>
                  prev.map((m) =>
                    m.id === assistantMsgId ? { ...m, text: snap, statusNote: undefined } : m
                  )
                );
              }
            } else if (frame.event === 'done') {
              doneData = frame.data;
            } else if (frame.event === 'error') {
              throw new Error(frame.data?.detail || 'AI stream failed.');
            }
          }
        }

        const finalText = String(doneData?.reply || accumulated || '').trim();
        if (doneData?.conversation_id) setConverseId(String(doneData.conversation_id));
        if (Array.isArray(doneData?.pending_approvals) && doneData.pending_approvals.length > 0) {
          setPendingChatApprovals((prev) => {
            let next = [...prev];
            for (const card of doneData.pending_approvals) {
              next = [
                ...next.filter(
                  (c) => !(c.approval_type === card.approval_type && c.target_id === card.target_id)
                ),
                card,
              ];
            }
            return next;
          });
        }
        setConverseMessages((prev) =>
          prev.map((m) =>
            m.id === assistantMsgId
              ? {
                  ...m,
                  text: finalText || 'Done.',
                  streaming: false,
                  statusNote: undefined,
                  toolExecutions:
                    Array.isArray(doneData?.tool_executions) && doneData.tool_executions.length > 0
                      ? doneData.tool_executions
                      : m.toolExecutions,
                }
              : m
          )
        );
      } else {
        const data = await resp.json();
        if (data?.conversation_id) setConverseId(String(data.conversation_id));
        if (Array.isArray(data?.pending_approvals) && data.pending_approvals.length > 0) {
          setPendingChatApprovals((prev) => [...prev, ...data.pending_approvals]);
        }
        setConverseMessages((prev) =>
          prev.map((m) =>
            m.id === assistantMsgId
              ? {
                  ...m,
                  text: String(data?.reply || ''),
                  streaming: false,
                  statusNote: undefined,
                  toolExecutions: data?.tool_executions || [],
                }
              : m
          )
        );
      }
      await refreshCompanionStatus();
    } catch (err: any) {
      if (err?.name === 'AbortError') {
        setConverseMessages((prev) =>
          prev
            .map((m) => (m.id === assistantMsgId ? { ...m, streaming: false, statusNote: undefined } : m))
            .filter((m) => !(m.id === assistantMsgId && !m.text))
        );
      } else {
        setConverseMessages((prev) => prev.filter((m) => m.id !== assistantMsgId));
        setFeedback({
          type: 'error',
          message: err?.message || 'AI conversation failed.',
        });
      }
    } finally {
      converseAbortRef.current = null;
      setConverseStreaming(false);
      setBusy(false);
    }
  };

  const handleUnifiedApprovalDecision = async (
    card: PendingChatApprovalItem,
    decision: 'approve' | 'reject' | 'cancel'
  ) => {
    if (!session) return;
    setBusy(true);
    try {
      const resp = await companionFetch('/mobile/companion/actions/decision', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          approval_type: card.approval_type,
          target_id: card.target_id,
          decision,
          expected_params_hash: card.params_hash || undefined,
          execute_plan: true,
        }),
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        throw new Error(data?.detail || `Approval decision failed (HTTP ${resp.status})`);
      }
      setPendingChatApprovals((prev) =>
        prev.map((c) =>
          c.approval_type === card.approval_type && c.target_id === card.target_id
            ? { ...c, resolved_status: String(data?.status || decision), error: undefined }
            : c
        )
      );
      await refreshCompanionStatus();
    } catch (err: any) {
      setPendingChatApprovals((prev) =>
        prev.map((c) =>
          c.approval_type === card.approval_type && c.target_id === card.target_id
            ? { ...c, error: err?.message || 'Action failed.' }
            : c
        )
      );
    } finally {
      setBusy(false);
    }
  };

  const handleRefreshDesktopAction = async (card: PendingChatApprovalItem) => {
    const actionId = card.action_id || card.target_id;
    if (!actionId || !session) return;
    try {
      const resp = await companionFetch(`/mobile/companion/actions/${encodeURIComponent(actionId)}`);
      const data = await resp.json().catch(() => ({}));
      if (resp.ok && data?.lifecycle_state) {
        setPendingChatApprovals((prev) =>
          prev.map((c) =>
            c.approval_type === card.approval_type && c.target_id === card.target_id
              ? { ...c, resolved_status: String(data.lifecycle_state), error: undefined }
              : c
          )
        );
      }
    } catch {
      // ignore transient status poll failures
    }
  };

  const handleConfirmCommand = async (cmd: CompanionCommandRecord) => {
    setBusy(true);
    setFeedback(null);
    try {
      const resp = await companionFetch(
        `/mobile/companion/voice-command/${encodeURIComponent(cmd.command_id)}/confirm`,
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ expected_params_hash: cmd.params_hash }),
        }
      );
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        throw new Error(data?.detail || `Confirmation failed (HTTP ${resp.status})`);
      }
      setFeedback({
        type: 'ok',
        message: data.linked_action_id
          ? `Desktop request '${data.linked_action_id}' queued for primary device approval.`
          : `Confirmed and executed ${data.intent_type}.`,
      });
      await refreshCompanionStatus();
    } catch (err: any) {
      setFeedback({
        type: 'error',
        message: err?.message || 'Could not confirm voice command.',
      });
    } finally {
      setBusy(false);
    }
  };

  const handleCancelCommand = async (cmd: CompanionCommandRecord) => {
    setBusy(true);
    try {
      const resp = await companionFetch(
        `/mobile/companion/voice-command/${encodeURIComponent(cmd.command_id)}/cancel`,
        { method: 'POST' }
      );
      if (resp.ok) {
        await refreshCompanionStatus();
      }
    } finally {
      setBusy(false);
    }
  };

  const handleEmergencyStop = async () => {
    setBusy(true);
    setFeedback(null);
    cleanupViewerStream();
    setJoinedRemoteSession(null);
    try {
      const resp = await companionFetch('/mobile/companion/emergency-stop', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ reason: 'Emergency stop triggered from mobile companion PWA.' }),
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        throw new Error(data?.detail || `Emergency Stop failed (HTTP ${resp.status})`);
      }
      setFeedback({
        type: 'error',
        message:
          'Emergency Stop engaged across NEXORA mobile companion, screen sharing, and Windows desktop agent.',
      });
      await refreshCompanionStatus();
    } catch (err: any) {
      setFeedback({
        type: 'error',
        message: err?.message || 'Emergency Stop failed.',
      });
    } finally {
      setBusy(false);
    }
  };

  const handleDisconnectAndRevoke = async () => {
    if (!session) return;
    setBusy(true);
    cleanupViewerStream();
    setJoinedRemoteSession(null);
    setAvailableRemoteSessions([]);
    try {
      await companionFetch('/mobile/companion/disconnect', { method: 'POST' });
    } catch {
      // Clear local session regardless
    } finally {
      setSession(null);
      setServerStatus(null);
      setCommands([]);
      setConnectionState('unpaired');
      setBusy(false);
      setFeedback({
        type: 'ok',
        message: 'This companion device has been disconnected and its credential revoked.',
      });
    }
  };

  const toggleMicrophone = () => {
    setFeedback(null);
    if (micListening) {
      try {
        recognitionRef.current?.stop?.();
      } catch {
        // ignore stop errors
      }
      setMicListening(false);
      return;
    }

    if (typeof window === 'undefined' || !window.isSecureContext) {
      setFeedback({
        type: 'error',
        message:
          'Browser microphone capture requires HTTPS or localhost. Type your voice command below instead.',
      });
      return;
    }

    const SpeechRec =
      (window as any).SpeechRecognition || (window as any).webkitSpeechRecognition;
    if (!SpeechRec) {
      setFeedback({
        type: 'error',
        message: 'Web Speech API is not supported in this browser. Type your command below.',
      });
      return;
    }

    try {
      const rec = new SpeechRec();
      rec.lang = voiceLang;
      rec.interimResults = false;
      rec.maxAlternatives = 1;
      rec.onresult = (event: any) => {
        const transcript = event?.results?.[0]?.[0]?.transcript || '';
        if (transcript.trim()) {
          void submitUnifiedConverse(transcript.trim(), 'voice');
        }
        setMicListening(false);
      };
      rec.onerror = (ev: any) => {
        setMicListening(false);
        setFeedback({
          type: 'error',
          message:
            ev?.error === 'not-allowed'
              ? 'Microphone permission denied. Grant mic permission or type your command.'
              : `Microphone error: ${ev?.error || 'capture failed'}.`,
        });
      };
      rec.onend = () => {
        setMicListening(false);
      };
      recognitionRef.current = rec;
      setMicListening(true);
      rec.start();
    } catch {
      setMicListening(false);
      setFeedback({
        type: 'error',
        message: 'Unable to start speech recognition in this browser.',
      });
    }
  };

  return (
    <section className="module-page p6-companion-page">
      <div className="eyebrow">
        <Smartphone size={15} /> SECURE MOBILE COMPANION PWA
      </div>
      <h1>NEXORA Mobile Companion</h1>
      <p className="page-description">
        Pair a mobile phone via one-time QR challenge and explicit primary approval. Paired devices
        receive least-privilege per-device credentials and cannot directly execute unrestricted
        desktop operations.
      </p>

      <PWAInstallButton />

      {feedback && (
        <div
          className={feedback.type === 'error' ? 'chat-error' : 'p5-feedback-banner'}
          role="status"
        >
          <strong>{feedback.type === 'error' ? 'Security / Pairing Notice:' : 'Companion Status:'}</strong>{' '}
          {feedback.message}
        </div>
      )}

      {!session ? (
        <div className="feature-panel">
          <div className="device-row">
            <QrCode size={26} />
            <div>
              <strong>Step 1 — Scan or Enter One-Time Pairing QR</strong>
              <small>
                QR codes contain only an opaque short-lived challenge reference (no API keys or
                permanent secrets).
              </small>
            </div>
            <span className={`status-pill ${pendingClaim ? 'connecting' : ''}`}>
              {pendingClaim ? `Waiting Approval (${pendingClaim.status})` : 'Unpaired'}
            </span>
          </div>

          {pendingClaim ? (
            <div className="p6-waiting-card">
              <h3>
                <Clock size={16} /> Awaiting Explicit Primary Device Approval
              </h3>
              <p>
                Device <strong>{pendingClaim.device_name}</strong> ({pendingClaim.platform}) has
                claimed challenge <code>{pendingClaim.challenge_id}</code>.
              </p>
              <p>
                Open <strong>My Devices</strong> on your primary NEXORA workspace and click{' '}
                <strong>Approve Device</strong>. This screen refreshes automatically.
              </p>
              <div className="agent-bridge-controls">
                <button
                  type="button"
                  className="secondary-button"
                  disabled={busy}
                  onClick={() => setPendingClaim(null)}
                >
                  <X size={14} /> Cancel Local Attempt
                </button>
              </div>
            </div>
          ) : (
            <>
              <div className="agent-bridge-controls">
                <button
                  type="button"
                  className="primary-button"
                  onClick={() =>
                    scannerOpen ? stopCameraScanner() : void startCameraScanner()
                  }
                >
                  <Camera size={14} />{' '}
                  {scannerOpen ? 'Stop Camera Scanner' : 'Enable Camera & Scan QR'}
                </button>
              </div>

              {scannerOpen && (
                <div className="p6-scanner-box">
                  <video
                    ref={videoRef}
                    playsInline
                    muted
                    className="p6-scanner-video"
                    aria-label="QR Code Camera Preview"
                  />
                  <canvas ref={canvasRef} style={{ display: 'none' }} />
                  <small>{scannerStatus}</small>
                </div>
              )}

              <div className="p6-form-grid">
                <div className="p5-form-group">
                  <label htmlFor="p6-manual-qr">
                    Paste Pairing URI or QR JSON (Fallback when camera is unavailable)
                  </label>
                  <div className="p6-inline-row">
                    <input
                      id="p6-manual-qr"
                      type="text"
                      value={manualQrText}
                      onChange={(e) => {
                        setManualQrText(e.target.value);
                        const parsed = parsePairingInput(e.target.value);
                        if (parsed) {
                          setChallengeId(parsed.challenge_id);
                          setPairingToken(parsed.pairing_token);
                          if (parsed.server_origin) setServerOrigin(parsed.server_origin);
                        }
                      }}
                      placeholder="nexora://pair?v=1&cid=pair_...&t=...&origin=..."
                    />
                  </div>
                </div>

                <div className="p6-two-col">
                  <div className="p5-form-group">
                    <label htmlFor="p6-cid">Challenge ID</label>
                    <input
                      id="p6-cid"
                      type="text"
                      value={challengeId}
                      onChange={(e) => setChallengeId(e.target.value)}
                      placeholder="pair_..."
                    />
                  </div>
                  <div className="p5-form-group">
                    <label htmlFor="p6-token">One-Time Pairing Token</label>
                    <input
                      id="p6-token"
                      type="password"
                      autoComplete="off"
                      value={pairingToken}
                      onChange={(e) => setPairingToken(e.target.value)}
                      placeholder="Opaque challenge token"
                    />
                  </div>
                </div>

                <div className="p6-two-col">
                  <div className="p5-form-group">
                    <label htmlFor="p6-dev-name">This Device Name</label>
                    <input
                      id="p6-dev-name"
                      type="text"
                      value={deviceName}
                      onChange={(e) => setDeviceName(e.target.value)}
                      placeholder="Pixel 9 Pro / iPhone"
                    />
                  </div>
                  <div className="p5-form-group">
                    <label htmlFor="p6-dev-platform">Platform</label>
                    <select
                      id="p6-dev-platform"
                      value={platform}
                      onChange={(e) => setPlatform(e.target.value)}
                    >
                      <option value="android">Android</option>
                      <option value="ios">iOS</option>
                      <option value="ipados">iPadOS</option>
                      <option value="mobile_web">Mobile Web / PWA</option>
                      <option value="other">Other</option>
                    </select>
                  </div>
                </div>

                <div className="p5-form-group">
                  <label htmlFor="p6-origin">Bound Server Origin</label>
                  <input
                    id="p6-origin"
                    type="url"
                    value={serverOrigin}
                    onChange={(e) => setServerOrigin(e.target.value)}
                    placeholder="https://..."
                  />
                </div>

                <button
                  type="button"
                  className="primary-button"
                  disabled={
                    busy || !challengeId.trim() || !pairingToken.trim() || !deviceName.trim()
                  }
                  onClick={() => void handleSubmitClaim()}
                >
                  <ShieldCheck size={14} /> Request Pairing Approval
                </button>
              </div>
            </>
          )}
        </div>
      ) : (
        <>
          <div className="feature-panel">
            <div className="device-row">
              <Smartphone size={26} />
              <div>
                <strong>
                  {session.device_name} ({session.platform})
                </strong>
                <small>
                  Device ID: <code>{session.device_id}</code> · Credential v
                  {session.credential_version} · Origin: <code>{session.server_origin}</code>
                </small>
              </div>
              <span
                className={`status-pill ${
                  serverStatus?.emergency_stopped
                    ? 'bad'
                    : connectionState === 'connected'
                      ? 'good'
                      : connectionState === 'checking'
                        ? 'connecting'
                        : 'bad'
                }`}
              >
                {serverStatus?.emergency_stopped
                  ? 'Emergency Stop Active'
                  : connectionState === 'connected'
                    ? 'Connected (Verified)'
                    : connectionState === 'revoked'
                      ? 'Revoked / Expired'
                      : connectionState === 'checking'
                        ? 'Verifying…'
                        : 'Disconnected'}
              </span>
            </div>

            <div className="agent-metrics-grid">
              <div className="agent-metric-card">
                <span>Granted Least-Privilege Scopes</span>
                <strong>{session.permission_scopes.join(', ') || 'read_only'}</strong>
              </div>
              <div className="agent-metric-card">
                <span>Credential Expires</span>
                <strong>{new Date(session.expires_at_utc).toLocaleDateString()}</strong>
              </div>
            </div>

            <div className="agent-bridge-controls">
              <button
                type="button"
                className="secondary-button"
                disabled={busy}
                onClick={() => void refreshCompanionStatus()}
              >
                <RefreshCw size={14} /> Verify / Reconnect
              </button>
              <button
                type="button"
                className="danger-button emergency-stop-button"
                disabled={busy || Boolean(serverStatus?.emergency_stopped)}
                onClick={() => void handleEmergencyStop()}
              >
                <ShieldAlert size={14} /> Emergency Stop
              </button>
              <button
                type="button"
                className="danger-button"
                disabled={busy}
                onClick={() => void handleDisconnectAndRevoke()}
              >
                <Unplug size={14} /> Disconnect &amp; Revoke Device
              </button>
              {connectionState === 'revoked' && (
                <button
                  type="button"
                  className="primary-button"
                  onClick={() => {
                    setSession(null);
                    setServerStatus(null);
                    setConnectionState('unpaired');
                  }}
                >
                  <Power size={14} /> Pair Again
                </button>
              )}
            </div>
          </div>

          {/* Phase 8: Mobile Automation & Intelligence Summary */}
          <div className="feature-panel" style={{ marginTop: 16 }}>
            <div className="device-row">
              <Command size={22} />
              <div>
                <strong>Autonomous Workflows &amp; Security Posture</strong>
                <small>5 scheduled assistant jobs active · Human approvals enforced · Emergency Stop ready</small>
              </div>
            </div>
            <div className="agent-metrics-grid" style={{ marginTop: 12 }}>
              <div className="agent-metric-card">
                <span>Active Workflows</span>
                <strong>Health Prober, Briefing, Task Audit, Memory Digest</strong>
              </div>
              <div className="agent-metric-card">
                <span>Remote Touchpad &amp; Screen</span>
                <strong>{joinedRemoteSession ? 'Active Session' : 'Standby (Consent Gated)'}</strong>
              </div>
            </div>
          </div>

          {/* PHASE 7: LIVE PC SCREEN VIEWER & CONSENT-BASED REMOTE CONTROL */}
          <div className="feature-panel">
            <div className="device-row">
              <Cast size={24} />
              <div>
                <strong>Live PC Screen Viewer &amp; Consent-Based Remote Control (Phase 7)</strong>
                <small>
                  View PC screen shares explicitly started by the PC owner. Defaults to{' '}
                  <strong>View-Only</strong>; touchpad and keyboard controls unlock only after local
                  PC consent.
                </small>
              </div>
              <span
                className={`status-pill ${
                  serverStatus?.emergency_stopped
                    ? 'bad'
                    : joinedRemoteSession
                      ? joinedRemoteSession.remote_control_enabled
                        ? 'connecting'
                        : 'good'
                      : availableRemoteSessions.some((s) => s.status === 'awaiting_mobile')
                        ? 'connecting'
                        : ''
                }`}
              >
                {serverStatus?.emergency_stopped
                  ? 'Emergency Stopped'
                  : joinedRemoteSession
                    ? joinedRemoteSession.remote_control_enabled
                      ? 'Remote Control Active'
                      : 'View-Only Live'
                    : availableRemoteSessions.some((s) => s.status === 'awaiting_mobile')
                      ? 'Share Available'
                      : 'No Active Share'}
              </span>
            </div>

            {remoteFeedback && (
              <div
                className={remoteFeedback.type === 'error' ? 'chat-error' : 'p5-feedback-banner'}
                role="status"
              >
                <strong>
                  {remoteFeedback.type === 'error' ? 'Remote Screen Notice:' : 'Screen Viewer:'}
                </strong>{' '}
                {remoteFeedback.message}
              </div>
            )}

            {joinedRemoteSession ? (
              <>
                <div
                  className={`p7-persistent-banner ${
                    joinedRemoteSession.remote_control_enabled ? 'is-remote-control' : ''
                  }`}
                  role="status"
                >
                  <div className="p7-banner-info">
                    <span className="p7-live-dot" aria-hidden="true" />
                    <div>
                      <strong>
                        {joinedRemoteSession.remote_control_enabled
                          ? 'REMOTE CONTROL ACTIVE'
                          : 'VIEW-ONLY MODE'}
                      </strong>
                      <div>
                        <small>
                          Session <code>{joinedRemoteSession.session_id}</code> · Elapsed:{' '}
                          <span className="p7-timer">{formatDurationClock(viewerElapsedSec)}</span>{' '}
                          · WebRTC: <code>{viewerPeerState}</code>
                        </small>
                      </div>
                    </div>
                  </div>
                  <div className="p7-banner-actions">
                    {!joinedRemoteSession.remote_control_enabled && (
                      <button
                        type="button"
                        className="secondary-button tiny-btn"
                        disabled={
                          remoteBusy ||
                          joinedRemoteSession.remote_control_requested ||
                          Boolean(serverStatus?.emergency_stopped)
                        }
                        onClick={() => void handleRequestRemoteControl()}
                      >
                        <MousePointerClick size={13} />{' '}
                        {joinedRemoteSession.remote_control_requested
                          ? 'Control Requested (Awaiting PC)'
                          : 'Request Remote Control'}
                      </button>
                    )}
                    <button
                      type="button"
                      className="danger-button tiny-btn"
                      disabled={remoteBusy}
                      onClick={() => void handleDisconnectRemoteSession()}
                    >
                      <StopCircle size={13} /> Disconnect Share
                    </button>
                  </div>
                </div>

                <div className="p7-stage-shell">
                  <div className="p7-stage-header">
                    <span>
                      <Eye size={13} />{' '}
                      {joinedRemoteSession.remote_control_enabled
                        ? 'Live Stream · Remote Input Authorized'
                        : 'Live Stream · View-Only (Input Disabled)'}
                    </span>
                    <span>
                      PC Resolution: {joinedRemoteSession.screen_width}×
                      {joinedRemoteSession.screen_height}
                    </span>
                  </div>
                  <div className="p7-video-frame">
                    <video
                      ref={remoteVideoRef}
                      playsInline
                      autoPlay
                      muted
                      className="p7-video-element"
                      style={{ display: remoteStreamReady ? 'block' : 'none' }}
                      aria-label="Live Shared PC Screen"
                    />
                    {!remoteStreamReady && (
                      <div className="p7-video-empty">
                        <Monitor size={28} />
                        <strong>Waiting for real WebRTC video frames from PC…</strong>
                        <small>
                          WebRTC peer state: <code>{viewerPeerState}</code>. Stream appears as soon
                          as DTLS-SRTP media connects.
                        </small>
                      </div>
                    )}
                  </div>
                </div>

                {videoPlaybackPaused && remoteStreamReady && (
                  <div className="agent-bridge-controls">
                    <button
                      type="button"
                      className="primary-button"
                      onClick={() => {
                        void remoteVideoRef.current?.play().then(() => setVideoPlaybackPaused(false));
                      }}
                    >
                      <Play size={14} /> Tap to Start Live Video Playback
                    </button>
                  </div>
                )}

                {/* Touchpad & Allowlisted Keyboard — rendered ONLY after explicit PC owner consent */}
                {joinedRemoteSession.remote_control_enabled && (
                  <div className="p7-touchpad-wrap">
                    {joinedRemoteSession.allow_mouse && (
                      <>
                        <div
                          className="p7-touchpad-surface"
                          tabIndex={0}
                          role="application"
                          aria-label="Remote PC Touchpad — Drag to move cursor, tap to left-click"
                          onPointerMove={(e) => {
                            if (e.buttons > 0 || e.pointerType === 'touch') {
                              handleTouchpadPointer(e, 'move');
                            }
                          }}
                          onPointerUp={(e) => handleTouchpadPointer(e, 'click')}
                        >
                          <MousePointerClick size={22} />
                          <strong>Remote PC Touchpad (Drag to Move · Tap to Click)</strong>
                          <span className="p7-touchpad-coords">
                            Cursor: ({Math.round(pointerNorm.x * joinedRemoteSession.screen_width)},{' '}
                            {Math.round(pointerNorm.y * joinedRemoteSession.screen_height)})
                          </span>
                        </div>

                        <div className="p7-touch-buttons">
                          <button
                            type="button"
                            className="p7-touch-btn"
                            onClick={() =>
                              void sendRemoteInputEvent('mouse', {
                                action: 'click',
                                button: 'left',
                                x_norm: pointerNorm.x,
                                y_norm: pointerNorm.y,
                              })
                            }
                          >
                            Left Click
                          </button>
                          <button
                            type="button"
                            className="p7-touch-btn"
                            onClick={() =>
                              void sendRemoteInputEvent('mouse', {
                                action: 'click',
                                button: 'right',
                                x_norm: pointerNorm.x,
                                y_norm: pointerNorm.y,
                              })
                            }
                          >
                            Right Click
                          </button>
                          <button
                            type="button"
                            className="p7-touch-btn"
                            onClick={() =>
                              void sendRemoteInputEvent('mouse', {
                                action: 'double_click',
                                button: 'left',
                                x_norm: pointerNorm.x,
                                y_norm: pointerNorm.y,
                              })
                            }
                          >
                            Double Click
                          </button>
                          <button
                            type="button"
                            className="p7-touch-btn"
                            onClick={() =>
                              void sendRemoteInputEvent('mouse', {
                                action: 'scroll',
                                delta_y: 120,
                                x_norm: pointerNorm.x,
                                y_norm: pointerNorm.y,
                              })
                            }
                          >
                            <ArrowUp size={14} /> Scroll Up
                          </button>
                          <button
                            type="button"
                            className="p7-touch-btn"
                            onClick={() =>
                              void sendRemoteInputEvent('mouse', {
                                action: 'scroll',
                                delta_y: -120,
                                x_norm: pointerNorm.x,
                                y_norm: pointerNorm.y,
                              })
                            }
                          >
                            <ArrowDown size={14} /> Scroll Down
                          </button>
                        </div>
                      </>
                    )}

                    {joinedRemoteSession.allow_keyboard && (
                      <>
                        <form
                          className="p6-command-form"
                          onSubmit={(e) => {
                            e.preventDefault();
                            if (!safeKeyboardText) return;
                            void sendRemoteInputEvent('keyboard', {
                              action: 'type_text',
                              text: safeKeyboardText,
                            });
                            setSafeKeyboardText('');
                          }}
                        >
                          <input
                            type="text"
                            maxLength={32}
                            value={safeKeyboardText}
                            onChange={(e) => setSafeKeyboardText(e.target.value)}
                            placeholder="Type safe short text (max 32 chars, no shortcuts)…"
                            aria-label="Safe remote text input"
                          />
                          <button
                            type="submit"
                            className="primary-button"
                            disabled={!safeKeyboardText}
                          >
                            <Keyboard size={14} /> Send Text
                          </button>
                        </form>

                        <div className="p7-keyboard-grid">
                          {[
                            { key: 'Enter', label: 'Enter' },
                            { key: 'Tab', label: 'Tab' },
                            { key: 'Escape', label: 'Esc' },
                            { key: 'Backspace', label: 'Bksp' },
                            { key: 'Space', label: 'Space' },
                            { key: 'ArrowUp', label: 'Up', icon: <ArrowUp size={14} /> },
                            { key: 'ArrowDown', label: 'Down', icon: <ArrowDown size={14} /> },
                            { key: 'ArrowLeft', label: 'Left', icon: <ArrowLeft size={14} /> },
                            { key: 'ArrowRight', label: 'Right', icon: <ArrowRight size={14} /> },
                          ].map((item) => (
                            <button
                              key={item.key}
                              type="button"
                              className="p7-touch-btn"
                              onClick={() =>
                                void sendRemoteInputEvent('keyboard', {
                                  action: 'key_press',
                                  key: item.key,
                                })
                              }
                            >
                              {item.icon}
                              {item.label}
                            </button>
                          ))}
                        </div>
                      </>
                    )}
                  </div>
                )}
              </>
            ) : (
              <div className="p6-waiting-card">
                {availableRemoteSessions.filter((s) => s.status === 'awaiting_mobile').length >
                0 ? (
                  availableRemoteSessions
                    .filter((s) => s.status === 'awaiting_mobile')
                    .map((s) => (
                      <div key={s.session_id} className="p5-approval-card">
                        <div className="p5-approval-card-header">
                          <div>
                            <strong>PC Screen Share Ready</strong> · <code>{s.session_id}</code>
                            <div>
                              <small>
                                Mode: <strong>View-Only</strong> · Resolution: {s.screen_width}×
                                {s.screen_height}
                              </small>
                            </div>
                          </div>
                          <button
                            type="button"
                            className="primary-button"
                            disabled={remoteBusy || Boolean(serverStatus?.emergency_stopped)}
                            onClick={() => void handleJoinRemoteSession(s)}
                          >
                            <Cast size={14} /> Join Screen Share
                          </button>
                        </div>
                      </div>
                    ))
                ) : (
                  <p className="p5-muted-note">
                    No active screen share from your PC. On your PC open{' '}
                    <strong>My Devices → Secure Screen Sharing</strong>, choose{' '}
                    <strong>{session.device_name}</strong>, and click{' '}
                    <strong>Start Screen Sharing (View-Only)</strong>.
                  </p>
                )}
              </div>
            )}
          </div>

          <div className="feature-panel">
            <div className="device-row">
              <Mic size={24} />
              <div>
                <strong>Unified JARVIS Companion Console</strong>
                <small>
                  Communicate naturally in Hindi, Hinglish, or English via NEXORA&apos;s unified Gemini AI brain
                  with least-privilege device scopes and server-enforced approvals.
                </small>
              </div>
              <select
                aria-label="Voice recognition language"
                value={voiceLang}
                onChange={(e) => setVoiceLang(e.target.value as 'en-IN' | 'hi-IN' | 'en-US')}
              >
                <option value="en-IN">Hinglish / en-IN</option>
                <option value="hi-IN">Hindi (hi-IN)</option>
                <option value="en-US">English (en-US)</option>
              </select>
            </div>

            <div className="p6-quick-chips">
              {[
                'Jarvis, mera PC status batao',
                'Mere pending tasks check karo',
                'Chrome kholo aur YouTube open karo',
                'Kal subah 9 baje mujhe reminder dena',
                'create task Review security alerts',
                'launch calculator',
              ].map((preset) => (
                <button
                  key={preset}
                  type="button"
                  className="p5-host-chip"
                  disabled={busy || connectionState !== 'connected' || Boolean(serverStatus?.emergency_stopped)}
                  onClick={() => void submitUnifiedConverse(preset, 'text')}
                >
                  {preset}
                </button>
              ))}
            </div>

            {converseMessages.length > 0 && (
              <div className="p5-history-list" aria-live="polite">
                {converseMessages.map((msg) => (
                  <div
                    key={msg.id}
                    className={`p5-approval-card ${msg.role === 'user' ? 'is-user' : ''}`}
                  >
                    <div className="p5-approval-card-header">
                      <strong>{msg.role === 'user' ? 'You' : 'NEXORA JARVIS'}</strong>
                      {msg.streaming && (
                        <span className="status-pill connecting">{msg.statusNote || 'Thinking…'}</span>
                      )}
                    </div>
                    <p style={{ margin: '6px 0' }}>{msg.text || msg.statusNote || 'Working…'}</p>
                    {msg.toolExecutions && msg.toolExecutions.length > 0 && (
                      <div className="p5-params-box">
                        {msg.toolExecutions.map((te, idx) => (
                          <div key={`${msg.id}_t_${idx}`}>
                            <strong>{te.label || te.tool}</strong> ·{' '}
                            <code>{te.verified ? 'verified' : te.status}</code>
                            {te.summary ? ` — ${te.summary}` : ''}
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                ))}
              </div>
            )}

            {pendingChatApprovals.length > 0 && (
              <div className="p5-history-list">
                {pendingChatApprovals.map((card) => (
                  <div key={`${card.approval_type}_${card.target_id}`} className="p5-approval-card">
                    <div className="p5-approval-card-header">
                      <div>
                        <strong>{card.summary}</strong>
                        <div>
                          <small>
                            {card.action_type || card.approval_type} · <code>{card.target_id}</code>
                          </small>
                        </div>
                      </div>
                      <span
                        className={`status-pill ${
                          card.resolved_status === 'approved' || card.resolved_status === 'executed'
                            ? 'good'
                            : card.resolved_status === 'cancelled' || card.resolved_status === 'rejected'
                              ? 'bad'
                              : 'connecting'
                        }`}
                      >
                        {card.resolved_status || 'Awaiting Approval'}
                      </span>
                    </div>
                    {card.error && <small className="tool-call-error">{card.error}</small>}
                    {!card.resolved_status && (
                      <div className="p5-approval-actions">
                        {card.requires_primary_pc_approval ? (
                          <>
                            <button
                              type="button"
                              className="secondary-button tiny-btn"
                              disabled={busy}
                              onClick={() => void handleRefreshDesktopAction(card)}
                            >
                              <RefreshCw size={13} /> Refresh Status (Approve on PC)
                            </button>
                            <button
                              type="button"
                              className="danger-button tiny-btn"
                              disabled={busy}
                              onClick={() => void handleUnifiedApprovalDecision(card, 'cancel')}
                            >
                              <Lock size={13} /> Cancel Request
                            </button>
                          </>
                        ) : (
                          <>
                            <button
                              type="button"
                              className="primary-button tiny-btn"
                              disabled={busy}
                              onClick={() => void handleUnifiedApprovalDecision(card, 'approve')}
                            >
                              <Check size={13} /> Approve &amp; Run
                            </button>
                            <button
                              type="button"
                              className="danger-button tiny-btn"
                              disabled={busy}
                              onClick={() => void handleUnifiedApprovalDecision(card, 'reject')}
                            >
                              <X size={13} /> Reject
                            </button>
                          </>
                        )}
                      </div>
                    )}
                  </div>
                ))}
              </div>
            )}

            <form
              className="p6-command-form"
              onSubmit={(e) => {
                e.preventDefault();
                void submitUnifiedConverse(commandInput, 'text');
              }}
            >
              <button
                type="button"
                className={micListening ? 'danger-button' : 'secondary-button'}
                disabled={busy || connectionState !== 'connected' || Boolean(serverStatus?.emergency_stopped)}
                onClick={toggleMicrophone}
              >
                {micListening ? <MicOff size={14} /> : <Mic size={14} />}
                {micListening ? 'Stop Mic' : 'Speak'}
              </button>
              <input
                type="text"
                value={commandInput}
                onChange={(e) => setCommandInput(e.target.value)}
                placeholder="Ask NEXORA in Hindi, Hinglish, or English…"
                disabled={connectionState !== 'connected' || Boolean(serverStatus?.emergency_stopped)}
              />
              {converseStreaming ? (
                <button
                  type="button"
                  className="danger-button"
                  onClick={stopUnifiedConverse}
                >
                  <StopCircle size={14} /> Stop
                </button>
              ) : (
                <button
                  type="submit"
                  className="primary-button"
                  disabled={
                    busy ||
                    !commandInput.trim() ||
                    connectionState !== 'connected' ||
                    Boolean(serverStatus?.emergency_stopped)
                  }
                >
                  <Send size={14} /> Send
                </button>
              )}
            </form>

            {commands.length > 0 && (
              <div className="p5-history-list">
                {commands.map((cmd) => (
                  <div key={cmd.command_id} className="p5-approval-card">
                    <div className="p5-approval-card-header">
                      <div>
                        <span className="voice-intent-badge">{cmd.intent_type}</span>{' '}
                        <code className="p5-action-id">{cmd.command_id}</code>
                      </div>
                      <span
                        className={`status-pill ${
                          cmd.status === 'executed'
                            ? 'good'
                            : cmd.status === 'cancelled'
                              ? 'bad'
                              : 'connecting'
                        }`}
                      >
                        {cmd.status}
                      </span>
                    </div>
                    <div className="p5-params-box">
                      <div>
                        <strong>Request ID:</strong> <code>{cmd.request_id}</code>
                      </div>
                      <div>
                        <strong>Params:</strong> <code>{JSON.stringify(cmd.params)}</code>
                      </div>
                      {cmd.linked_action_id && (
                        <div>
                          <strong>Primary Desktop Action ID:</strong>{' '}
                          <code>{cmd.linked_action_id}</code> (Requires approval on primary device)
                        </div>
                      )}
                      {cmd.result && (
                        <div>
                          <strong>Result:</strong> <code>{JSON.stringify(cmd.result)}</code>
                        </div>
                      )}
                    </div>

                    {cmd.status === 'awaiting_confirmation' && (
                      <div className="p5-approval-actions">
                        <button
                          type="button"
                          className="primary-button tiny-btn"
                          disabled={busy || Boolean(serverStatus?.emergency_stopped)}
                          onClick={() => void handleConfirmCommand(cmd)}
                        >
                          <Check size={13} /> Confirm Command
                        </button>
                        <button
                          type="button"
                          className="danger-button tiny-btn"
                          disabled={busy}
                          onClick={() => void handleCancelCommand(cmd)}
                        >
                          <Lock size={13} /> Cancel
                        </button>
                      </div>
                    )}
                  </div>
                ))}
              </div>
            )}
          </div>
        </>
      )}
    </section>
  );
};
