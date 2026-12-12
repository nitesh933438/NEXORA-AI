import React, { useState, useEffect, useCallback, useRef } from 'react';
import QRCode from 'qrcode';
import {
  Monitor,
  RefreshCw,
  Square,
  Check,
  X,
  ShieldAlert,
  ShieldCheck,
  Play,
  FolderOpen,
  FileText,
  FilePlus,
  Globe,
  Clock,
  Lock,
  AlertTriangle,
  Eye,
  Smartphone,
  QrCode,
  RotateCw,
  Edit3,
  Copy,
  Cast,
  MousePointerClick,
  Keyboard,
  StopCircle,
  Unlock,
} from 'lucide-react';
import { apiFetch } from '../utils/apiClient';
import {
  buildRtcConfiguration,
  closePeerConnection,
  formatDurationClock,
  generateSignalMessageId,
  isWebRtcSupported,
  startLocalScreenCapture,
  stopMediaStreamTracks,
  type RemoteSessionSummary,
} from '../utils/webrtcClient';

async function fetchAgentJson(baseApi: string, path: string, init: RequestInit = {}): Promise<any> {
  const resp = await apiFetch(baseApi, path, init);
  let data: any = null;
  try {
    data = await resp.json();
  } catch {
    data = null;
  }
  if (!resp.ok) {
    const detail = data?.detail || data?.error || data?.message || `HTTP ${resp.status}`;
    throw new Error(String(detail));
  }
  return data;
}

export interface AllowlistedAppItem {
  app_id: string;
  display_name: string;
  description: string;
  available_on_host: boolean;
  platform: string;
  requires_approval: boolean;
}

export interface WorkspaceFileItem {
  path: string;
  name: string;
  extension: string;
  size_bytes: number;
  modified_utc: string;
}

export interface DesktopActionRecord {
  action_id: string;
  action_type: string;
  params: Record<string, any>;
  params_hash: string;
  lifecycle_state:
    | 'requested'
    | 'validated'
    | 'awaiting_approval'
    | 'approved'
    | 'executing'
    | 'succeeded'
    | 'failed'
    | 'cancelled';
  state_history: string[];
  requested_by: string;
  approved_by?: string | null;
  executed_by?: string | null;
  created_at_utc: string;
  approved_at_utc?: string | null;
  executed_at_utc?: string | null;
  cancelled_at_utc?: string | null;
  expires_at_utc: string;
  expired: boolean;
  execution_count: number;
  approval_token?: string;
  result?: Record<string, any> | null;
  error?: string | null;
}

export interface DevicesViewProps {
  agentBridge: any;
  agentBusy: boolean;
  handleConnectAgent: () => Promise<void>;
  handleDisconnectAgent: () => Promise<void>;
  handleEmergencyStopAgent?: () => Promise<void>;
  handleSetAgentApproval: (approved: boolean, tools?: string[]) => Promise<void>;
  formatRelativeActivity: (dateStr: string) => string;
  baseApi?: string;
}

export const DevicesView: React.FC<DevicesViewProps> = ({
  agentBridge,
  agentBusy,
  handleConnectAgent,
  handleDisconnectAgent,
  handleEmergencyStopAgent,
  handleSetAgentApproval,
  formatRelativeActivity,
  baseApi = '',
}) => {
  const emergencyStopped = Boolean(
    agentBridge?.approval?.emergency_stopped || agentBridge?.emergency_stopped
  );
  const manuallyDisconnected = Boolean(agentBridge?.manually_disconnected);

  // Phase 5 state
  const [allowlistedApps, setAllowlistedApps] = useState<AllowlistedAppItem[]>([]);
  const [allowedHosts, setAllowedHosts] = useState<string[]>([]);
  const [workspaceFiles, setWorkspaceFiles] = useState<WorkspaceFileItem[]>([]);
  const [selectedFileContent, setSelectedFileContent] = useState<{
    path: string;
    content: string;
    size_bytes: number;
  } | null>(null);
  const [actions, setActions] = useState<DesktopActionRecord[]>([]);

  // Workspace file creation/writing form state
  const [fileOpMode, setFileOpMode] = useState<'workspace_create_file' | 'workspace_write_file'>(
    'workspace_create_file'
  );
  const [filePathInput, setFilePathInput] = useState<string>('notes/session-summary.md');
  const [fileContentInput, setFileContentInput] = useState<string>(
    '# NEXORA Workspace Note\n\nCreated inside confined NEXORA_WORKSPACE_ROOT.\n'
  );

  // Browser automation form state
  const [browserWorkflow, setBrowserWorkflow] = useState<
    'browser_open_url' | 'browser_extract_text' | 'browser_capture_screenshot'
  >('browser_extract_text');
  const [browserUrlInput, setBrowserUrlInput] = useState<string>('https://example.com');
  const [screenshotFilename, setScreenshotFilename] = useState<string>('example_capture.png');

  const [opsBusy, setOpsBusy] = useState<boolean>(false);
  const [opsFeedback, setOpsFeedback] = useState<{
    type: 'ok' | 'error';
    message: string;
  } | null>(null);

  // Phase 6 Mobile Pairing & Paired Device Registry state
  const [pairingChallenge, setPairingChallenge] = useState<{
    challenge_id: string;
    pairing_token: string;
    qr_uri: string;
    server_origin: string;
    expires_at_utc: string;
    expires_in_seconds: number;
    status: string;
  } | null>(null);
  const [qrImageUrl, setQrImageUrl] = useState<string>('');
  const [pairingChallengesList, setPairingChallengesList] = useState<any[]>([]);
  const [pairedDevices, setPairedDevices] = useState<any[]>([]);
  const [mobileBusy, setMobileBusy] = useState<boolean>(false);
  const [mobileFeedback, setMobileFeedback] = useState<{
    type: 'ok' | 'error';
    message: string;
  } | null>(null);
  const [approvalScopesByChallenge, setApprovalScopesByChallenge] = useState<
    Record<string, { read_only: boolean; app_operations: boolean }>
  >({});
  const [renamingDeviceId, setRenamingDeviceId] = useState<string | null>(null);
  const [renameInput, setRenameInput] = useState<string>('');
  const [rotatedSecretDisplay, setRotatedSecretDisplay] = useState<{
    device_id: string;
    device_name: string;
    credential_version: number;
    device_credential: string;
  } | null>(null);
  const [pairingCountdownSec, setPairingCountdownSec] = useState<number>(0);

  // Phase 7 Secure Screen Sharing & Consent-Based Remote Control state
  const [remoteSessions, setRemoteSessions] = useState<RemoteSessionSummary[]>([]);
  const [remoteEmergencyStopped, setRemoteEmergencyStopped] = useState<boolean>(false);
  const [selectedShareDeviceId, setSelectedShareDeviceId] = useState<string>('');
  const [activeShareSession, setActiveShareSession] = useState<RemoteSessionSummary | null>(null);
  const [webrtcPeerState, setWebrtcPeerState] = useState<string>('idle');
  const [shareBusy, setShareBusy] = useState<boolean>(false);
  const [shareFeedback, setShareFeedback] = useState<{
    type: 'ok' | 'error';
    message: string;
  } | null>(null);
  const [shareElapsedSec, setShareElapsedSec] = useState<number>(0);
  const [consentPanelOpen, setConsentPanelOpen] = useState<boolean>(false);
  const [consentAllowMouse, setConsentAllowMouse] = useState<boolean>(true);
  const [consentAllowKeyboard, setConsentAllowKeyboard] = useState<boolean>(true);
  const [consentWarningAck, setConsentWarningAck] = useState<boolean>(false);
  const [consentExplicitConfirm, setConsentExplicitConfirm] = useState<boolean>(false);
  const [localCaptureActive, setLocalCaptureActive] = useState<boolean>(false);

  const localStreamRef = useRef<MediaStream | null>(null);
  const hostPcRef = useRef<RTCPeerConnection | null>(null);
  const localPreviewVideoRef = useRef<HTMLVideoElement | null>(null);
  const appliedAnswerSessionRef = useRef<string | null>(null);
  const lastMobileIceSeqRef = useRef<number>(0);
  const activeShareSessionIdRef = useRef<string | null>(null);

  const cleanupLocalScreenShare = useCallback(() => {
    stopMediaStreamTracks(localStreamRef.current, localPreviewVideoRef.current);
    localStreamRef.current = null;
    closePeerConnection(hostPcRef.current);
    hostPcRef.current = null;
    appliedAnswerSessionRef.current = null;
    lastMobileIceSeqRef.current = 0;
    activeShareSessionIdRef.current = null;
    setLocalCaptureActive(false);
    setWebrtcPeerState('idle');
    setConsentPanelOpen(false);
    setConsentWarningAck(false);
    setConsentExplicitConfirm(false);
  }, []);

  const loadPhase7RemoteState = useCallback(async () => {
    try {
      const res = await fetchAgentJson(baseApi, '/remote/sessions');
      if (res) {
        setRemoteEmergencyStopped(Boolean(res.emergency_stopped));
        if (Array.isArray(res.sessions)) {
          setRemoteSessions(res.sessions);
          const live = res.sessions.find(
            (s: RemoteSessionSummary) => s.status === 'awaiting_mobile' || s.status === 'active'
          );
          if (live) {
            setActiveShareSession(live);
            activeShareSessionIdRef.current = live.session_id;
          } else {
            if (activeShareSessionIdRef.current || localStreamRef.current || hostPcRef.current) {
              cleanupLocalScreenShare();
            }
            setActiveShareSession(null);
          }
        }
      }
    } catch {
      // Ignore transient poll errors
    }
  }, [baseApi, cleanupLocalScreenShare]);

  const loadPhase6MobileState = useCallback(async () => {
    try {
      const [challengesRes, devicesRes] = await Promise.all([
        fetchAgentJson(baseApi, '/mobile/pairing/challenges?limit=15').catch(() => null),
        fetchAgentJson(baseApi, '/mobile/devices').catch(() => null),
      ]);
      if (challengesRes && Array.isArray(challengesRes.challenges)) {
        setPairingChallengesList(challengesRes.challenges);
        setPairingChallenge((prev) => {
          if (!prev) return prev;
          const updated = challengesRes.challenges.find(
            (c: any) => c.challenge_id === prev.challenge_id
          );
          if (!updated) return prev;
          if (['redeemed', 'rejected', 'cancelled', 'expired'].includes(updated.status)) {
            return null;
          }
          return { ...prev, status: updated.status };
        });
      }
      if (devicesRes && Array.isArray(devicesRes.devices)) {
        setPairedDevices(devicesRes.devices);
      }
    } catch {
      // Ignore background refresh failures
    }
  }, [baseApi]);

  const loadPhase5Metadata = useCallback(async () => {
    try {
      const [appsRes, hostsRes, actionsRes] = await Promise.all([
        fetchAgentJson(baseApi, '/agent/apps').catch(() => null),
        fetchAgentJson(baseApi, '/agent/browser/hosts').catch(() => null),
        fetchAgentJson(baseApi, '/agent/actions?limit=30').catch(() => null),
      ]);

      if (appsRes && Array.isArray(appsRes.applications)) {
        setAllowlistedApps(appsRes.applications);
      }
      if (hostsRes && Array.isArray(hostsRes.allowed_hosts)) {
        setAllowedHosts(hostsRes.allowed_hosts);
      }
      if (actionsRes && Array.isArray(actionsRes.actions)) {
        setActions(actionsRes.actions);
      }
    } catch {
      // Keep current state on background poll errors
    }
  }, [baseApi]);

  const loadWorkspaceFiles = useCallback(async () => {
    if (emergencyStopped || manuallyDisconnected) {
      return;
    }
    try {
      const res = await fetchAgentJson(baseApi, '/agent/workspace/files?limit=100');
      if (res && Array.isArray(res.files)) {
        setWorkspaceFiles(res.files);
      }
    } catch {
      // Ignored when agent is locked or disconnected
    }
  }, [baseApi, emergencyStopped, manuallyDisconnected]);

  useEffect(() => {
    void loadPhase5Metadata();
    void loadWorkspaceFiles();
    void loadPhase6MobileState();
    void loadPhase7RemoteState();
  }, [loadPhase5Metadata, loadWorkspaceFiles, loadPhase6MobileState, loadPhase7RemoteState]);

  // Keep selected mobile device defaulted to first active paired device
  useEffect(() => {
    const activeDevs = pairedDevices.filter((d) => d.status === 'active');
    if (activeDevs.length === 0) {
      setSelectedShareDeviceId('');
      return;
    }
    if (!selectedShareDeviceId || !activeDevs.some((d) => d.device_id === selectedShareDeviceId)) {
      setSelectedShareDeviceId(activeDevs[0].device_id);
    }
  }, [pairedDevices, selectedShareDeviceId]);

  // Guaranteed cleanup of screen capture & RTCPeerConnection on component unmount
  useEffect(() => {
    return () => {
      cleanupLocalScreenShare();
    };
  }, [cleanupLocalScreenShare]);

  // Live elapsed timer (tabular-nums) while a screen-sharing session is active
  useEffect(() => {
    if (
      !activeShareSession ||
      (activeShareSession.status !== 'awaiting_mobile' && activeShareSession.status !== 'active')
    ) {
      setShareElapsedSec(0);
      return;
    }
    const startMs = new Date(activeShareSession.created_at_utc).getTime();
    const tick = () => {
      if (Number.isFinite(startMs)) {
        setShareElapsedSec(Math.max(0, Math.floor((Date.now() - startMs) / 1000)));
      }
    };
    tick();
    const id = window.setInterval(tick, 1000);
    return () => window.clearInterval(id);
  }, [activeShareSession]);

  // Attach local MediaStream to preview <video> element once rendered
  useEffect(() => {
    const videoEl = localPreviewVideoRef.current;
    if (videoEl && localStreamRef.current && localCaptureActive) {
      videoEl.srcObject = localStreamRef.current;
      void videoEl.play().catch(() => {});
    }
  }, [localCaptureActive, activeShareSession?.session_id]);

  // Poll signaling endpoint while a screen-sharing session is live
  useEffect(() => {
    if (
      !activeShareSession ||
      (activeShareSession.status !== 'awaiting_mobile' && activeShareSession.status !== 'active')
    ) {
      return;
    }
    const sid = activeShareSession.session_id;
    let cancelled = false;

    const pollSignals = async () => {
      try {
        const res = await fetchAgentJson(
          baseApi,
          `/remote/sessions/${encodeURIComponent(sid)}/signals?since_ice_seq=${lastMobileIceSeqRef.current}`
        );
        if (cancelled || !res) return;
        const updatedSess: RemoteSessionSummary | undefined = res.session;
        if (updatedSess) {
          setActiveShareSession(updatedSess);
          if (updatedSess.status !== 'awaiting_mobile' && updatedSess.status !== 'active') {
            cleanupLocalScreenShare();
            setShareFeedback({
              type: updatedSess.status === 'emergency_stopped' ? 'error' : 'ok',
              message: updatedSess.end_reason || `Screen-sharing session ${updatedSess.status}.`,
            });
            await loadPhase7RemoteState();
            return;
          }
        }

        const pc = hostPcRef.current;
        if (pc && res.answer_sdp?.sdp && appliedAnswerSessionRef.current !== sid) {
          appliedAnswerSessionRef.current = sid;
          await pc.setRemoteDescription({
            type: 'answer',
            sdp: String(res.answer_sdp.sdp),
          });
        }

        if (pc && Array.isArray(res.mobile_ice_candidates)) {
          for (const ice of res.mobile_ice_candidates) {
            const seq = Number(ice.seq || 0);
            if (seq > lastMobileIceSeqRef.current) {
              lastMobileIceSeqRef.current = seq;
            }
            try {
              await pc.addIceCandidate({
                candidate: String(ice.candidate),
                sdpMid: ice.sdp_mid ?? null,
                sdpMLineIndex:
                  typeof ice.sdp_mline_index === 'number' ? ice.sdp_mline_index : null,
              });
            } catch {
              // Ignore late or duplicate ICE candidate errors
            }
          }
        }
      } catch {
        // Keep polling on transient hiccups
      }
    };

    const timer = window.setInterval(() => {
      void pollSignals();
    }, 1200);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [activeShareSession?.session_id, activeShareSession?.status, baseApi, cleanupLocalScreenShare, loadPhase7RemoteState]);

  useEffect(() => {
    if (!pairingChallenge) {
      setQrImageUrl('');
      setPairingCountdownSec(0);
      return;
    }
    let cancelled = false;
    void QRCode.toDataURL(pairingChallenge.qr_uri, {
      errorCorrectionLevel: 'M',
      width: 210,
      margin: 2,
    })
      .then((url) => {
        if (!cancelled) setQrImageUrl(url);
      })
      .catch(() => {
        if (!cancelled) setQrImageUrl('');
      });

    const updateTimer = () => {
      const remaining = Math.max(
        0,
        Math.floor((new Date(pairingChallenge.expires_at_utc).getTime() - Date.now()) / 1000)
      );
      setPairingCountdownSec(remaining);
    };
    updateTimer();
    const countdown = window.setInterval(updateTimer, 1000);
    const poll = window.setInterval(() => {
      void loadPhase6MobileState();
    }, 2500);

    return () => {
      cancelled = true;
      window.clearInterval(countdown);
      window.clearInterval(poll);
    };
  }, [pairingChallenge, loadPhase6MobileState]);

  const handleGeneratePairingChallenge = async () => {
    setMobileBusy(true);
    setMobileFeedback(null);
    try {
      const created = await fetchAgentJson(baseApi, '/mobile/pairing/challenges', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          ttl_seconds: 120,
          requested_scopes: ['read_only', 'app_operations'],
        }),
      });
      setPairingChallenge(created);
      setMobileFeedback({
        type: 'ok',
        message: `One-time QR pairing challenge '${created.challenge_id}' issued (120s expiry). Scan or paste the URI on your mobile device.`,
      });
      await loadPhase6MobileState();
    } catch (err: any) {
      setMobileFeedback({
        type: 'error',
        message: err?.message || 'Could not generate pairing QR challenge.',
      });
    } finally {
      setMobileBusy(false);
    }
  };

  const handleCancelPairingChallenge = async (cid: string) => {
    setMobileBusy(true);
    setMobileFeedback(null);
    try {
      await fetchAgentJson(baseApi, `/mobile/pairing/challenges/${encodeURIComponent(cid)}/cancel`, {
        method: 'POST',
      });
      if (pairingChallenge?.challenge_id === cid) {
        setPairingChallenge(null);
      }
      setMobileFeedback({ type: 'ok', message: `Pairing challenge '${cid}' cancelled.` });
      await loadPhase6MobileState();
    } catch (err: any) {
      setMobileFeedback({ type: 'error', message: err?.message || 'Cancel failed.' });
    } finally {
      setMobileBusy(false);
    }
  };

  const handleDecidePairingChallenge = async (
    challenge: any,
    decision: 'approve' | 'reject'
  ) => {
    setMobileBusy(true);
    setMobileFeedback(null);
    try {
      const sel = approvalScopesByChallenge[challenge.challenge_id] || {
        read_only: true,
        app_operations: true,
      };
      const scopes = ['read_only'];
      if (sel.app_operations) scopes.push('app_operations');

      await fetchAgentJson(
        baseApi,
        `/mobile/pairing/challenges/${encodeURIComponent(challenge.challenge_id)}/decision`,
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            decision,
            approved_scopes: decision === 'approve' ? scopes : undefined,
          }),
        }
      );
      setMobileFeedback({
        type: 'ok',
        message:
          decision === 'approve'
            ? `Approved '${challenge.claiming_device_name}'. Waiting for device to complete one-time credential exchange.`
            : `Rejected pairing request from '${challenge.claiming_device_name}'.`,
      });
      await loadPhase6MobileState();
    } catch (err: any) {
      setMobileFeedback({ type: 'error', message: err?.message || 'Pairing decision failed.' });
    } finally {
      setMobileBusy(false);
    }
  };

  const handleRenameDevice = async (deviceId: string) => {
    if (!renameInput.trim()) return;
    setMobileBusy(true);
    setMobileFeedback(null);
    try {
      await fetchAgentJson(baseApi, `/mobile/devices/${encodeURIComponent(deviceId)}`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ device_name: renameInput.trim() }),
      });
      setRenamingDeviceId(null);
      setRenameInput('');
      setMobileFeedback({ type: 'ok', message: 'Device renamed.' });
      await loadPhase6MobileState();
    } catch (err: any) {
      setMobileFeedback({ type: 'error', message: err?.message || 'Rename failed.' });
    } finally {
      setMobileBusy(false);
    }
  };

  const handleRevokeDevice = async (deviceId: string) => {
    setMobileBusy(true);
    setMobileFeedback(null);
    try {
      await fetchAgentJson(baseApi, `/mobile/devices/${encodeURIComponent(deviceId)}/revoke`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ reason: 'Revoked immediately from My Devices UI.' }),
      });
      setMobileFeedback({
        type: 'ok',
        message: `Paired device '${deviceId}' revoked immediately.`,
      });
      await loadPhase6MobileState();
    } catch (err: any) {
      setMobileFeedback({ type: 'error', message: err?.message || 'Revocation failed.' });
    } finally {
      setMobileBusy(false);
    }
  };

  const handleRotateDeviceCredential = async (deviceId: string) => {
    setMobileBusy(true);
    setMobileFeedback(null);
    try {
      const rotated = await fetchAgentJson(
        baseApi,
        `/mobile/devices/${encodeURIComponent(deviceId)}/rotate`,
        { method: 'POST' }
      );
      setRotatedSecretDisplay({
        device_id: rotated.device_id,
        device_name: rotated.device_name,
        credential_version: rotated.credential_version,
        device_credential: rotated.device_credential,
      });
      setMobileFeedback({
        type: 'ok',
        message: `Credential rotated to v${rotated.credential_version}. Previous credential is immediately invalid.`,
      });
      await loadPhase6MobileState();
    } catch (err: any) {
      setMobileFeedback({ type: 'error', message: err?.message || 'Rotation failed.' });
    } finally {
      setMobileBusy(false);
    }
  };

  // Phase 7 Screen Sharing & Consent-Based Remote Control handlers
  const handleStopScreenSharing = useCallback(
    async (reason = 'Stopped locally by PC owner.') => {
      const sid = activeShareSessionIdRef.current || activeShareSession?.session_id;
      setShareBusy(true);
      try {
        cleanupLocalScreenShare();
        if (sid) {
          await fetchAgentJson(baseApi, `/remote/sessions/${encodeURIComponent(sid)}/stop`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ reason }),
          }).catch(() => null);
        }
        setActiveShareSession(null);
        setShareFeedback({
          type: 'ok',
          message: `Screen sharing stopped and all capture tracks closed (${reason}).`,
        });
        await loadPhase7RemoteState();
      } finally {
        setShareBusy(false);
      }
    },
    [activeShareSession?.session_id, baseApi, cleanupLocalScreenShare, loadPhase7RemoteState]
  );

  const handleStartScreenSharing = async () => {
    if (!selectedShareDeviceId) {
      setShareFeedback({
        type: 'error',
        message: 'Select an active paired mobile device before starting screen sharing.',
      });
      return;
    }
    if (!isWebRtcSupported()) {
      setShareFeedback({
        type: 'error',
        message: 'WebRTC (RTCPeerConnection) is not supported in this browser.',
      });
      return;
    }

    setShareBusy(true);
    setShareFeedback(null);
    let capturedStream: MediaStream | null = null;
    try {
      // 1. Local browser screen-capture prompt (explicit user gesture required)
      const captured = await startLocalScreenCapture();
      capturedStream = captured.stream;

      // 2. Create authenticated view-only session bound strictly to the chosen paired device
      const created: RemoteSessionSummary = await fetchAgentJson(baseApi, '/remote/sessions', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          device_id: selectedShareDeviceId,
          ttl_seconds: 900,
          screen_width: captured.width,
          screen_height: captured.height,
        }),
      });

      localStreamRef.current = captured.stream;
      activeShareSessionIdRef.current = created.session_id;
      appliedAnswerSessionRef.current = null;
      lastMobileIceSeqRef.current = 0;
      setLocalCaptureActive(true);
      setActiveShareSession(created);

      // Stop session immediately if user clicks browser's native "Stop sharing" button
      captured.videoTrack.onended = () => {
        void handleStopScreenSharing('Screen capture stopped via browser sharing controls.');
      };

      // 3. Establish real RTCPeerConnection with backend-provided ICE config (local host-only by default)
      const pc = new RTCPeerConnection(buildRtcConfiguration(created.ice_config));
      hostPcRef.current = pc;
      setWebrtcPeerState('connecting');

      for (const track of captured.stream.getTracks()) {
        pc.addTrack(track, captured.stream);
      }

      pc.onconnectionstatechange = () => {
        const st = pc.connectionState || 'unknown';
        setWebrtcPeerState(st);
        if (st === 'failed' || st === 'closed') {
          void handleStopScreenSharing(`WebRTC peer connection ${st}.`);
        }
      };

      pc.onicecandidate = (ev) => {
        if (!ev.candidate || !ev.candidate.candidate) return;
        void fetchAgentJson(
          baseApi,
          `/remote/sessions/${encodeURIComponent(created.session_id)}/ice`,
          {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
              candidate: ev.candidate.candidate,
              sdp_mid: ev.candidate.sdpMid ?? null,
              sdp_mline_index:
                typeof ev.candidate.sdpMLineIndex === 'number' ? ev.candidate.sdpMLineIndex : null,
              message_id: generateSignalMessageId('pcice'),
            }),
          }
        ).catch(() => {});
      };

      const offer = await pc.createOffer({
        offerToReceiveAudio: false,
        offerToReceiveVideo: false,
      });
      await pc.setLocalDescription(offer);

      if (!offer.sdp) {
        throw new Error('Browser did not produce a valid WebRTC SDP offer.');
      }

      await fetchAgentJson(
        baseApi,
        `/remote/sessions/${encodeURIComponent(created.session_id)}/offer`,
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            type: 'offer',
            sdp: offer.sdp,
            message_id: generateSignalMessageId('pcoffer'),
          }),
        }
      );

      setShareFeedback({
        type: 'ok',
        message: `View-Only screen sharing started for '${created.device_name}' (${captured.width}×${captured.height}). Open Mobile Companion on that phone and tap Join Screen Share.`,
      });
      await loadPhase7RemoteState();
    } catch (err: any) {
      if (capturedStream) {
        stopMediaStreamTracks(capturedStream, localPreviewVideoRef.current);
      }
      cleanupLocalScreenShare();
      setShareFeedback({
        type: 'error',
        message:
          err?.name === 'NotAllowedError'
            ? 'Screen sharing cancelled or denied in browser permission dialog.'
            : err?.message || 'Unable to start WebRTC screen sharing.',
      });
    } finally {
      setShareBusy(false);
    }
  };

  const handleEnableRemoteControl = async () => {
    if (!activeShareSession) return;
    setShareBusy(true);
    setShareFeedback(null);
    try {
      // 1. Request short-lived (60s) single-use server consent challenge
      const challengeRes = await fetchAgentJson(
        baseApi,
        `/remote/sessions/${encodeURIComponent(activeShareSession.session_id)}/remote-control/challenge`,
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
        }
      );

      // 2. Submit explicit consent with challenge_id for single-use verification
      const updated = await fetchAgentJson(
        baseApi,
        `/remote/sessions/${encodeURIComponent(activeShareSession.session_id)}/remote-control/enable`,
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            warning_acknowledged: consentWarningAck,
            explicit_confirm: consentExplicitConfirm,
            challenge_id: challengeRes?.challenge_id,
            allow_mouse: consentAllowMouse,
            allow_keyboard: consentAllowKeyboard,
            capability_ttl_seconds: 300,
          }),
        }
      );
      setActiveShareSession(updated);
      setConsentPanelOpen(false);
      setConsentWarningAck(false);
      setConsentExplicitConfirm(false);
      setShareFeedback({
        type: 'ok',
        message: `Remote Control enabled for '${updated.device_name}' (5m session capability). Click Revoke Remote Control at any time to return to View-Only.`,
      });
      await loadPhase7RemoteState();
    } catch (err: any) {
      setShareFeedback({
        type: 'error',
        message: err?.message || 'Could not enable remote control.',
      });
    } finally {
      setShareBusy(false);
    }
  };

  const handleRevokeRemoteControl = async () => {
    if (!activeShareSession) return;
    setShareBusy(true);
    setShareFeedback(null);
    try {
      const updated = await fetchAgentJson(
        baseApi,
        `/remote/sessions/${encodeURIComponent(activeShareSession.session_id)}/remote-control/revoke`,
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ reason: 'Revoked locally by PC owner.' }),
        }
      );
      setActiveShareSession(updated);
      setShareFeedback({
        type: 'ok',
        message: 'Remote input capability revoked immediately. Session returned to View-Only mode.',
      });
      await loadPhase7RemoteState();
    } catch (err: any) {
      setShareFeedback({
        type: 'error',
        message: err?.message || 'Failed to revoke remote control.',
      });
    } finally {
      setShareBusy(false);
    }
  };

  const handleRemoteEmergencyStop = async () => {
    setShareBusy(true);
    setShareFeedback(null);
    try {
      cleanupLocalScreenShare();
      await fetchAgentJson(baseApi, '/remote/emergency-stop', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ reason: 'Emergency stop triggered locally from PC Devices console.' }),
      });
      setActiveShareSession(null);
      setRemoteEmergencyStopped(true);
      setShareFeedback({
        type: 'error',
        message:
          'Emergency Stop engaged: all screen sharing tracks stopped, remote-input capabilities revoked, and new sessions locked until you explicitly reset.',
      });
      if (handleEmergencyStopAgent) {
        await handleEmergencyStopAgent().catch(() => {});
      }
      await loadPhase7RemoteState();
    } catch (err: any) {
      setShareFeedback({
        type: 'error',
        message: err?.message || 'Emergency Stop failed.',
      });
    } finally {
      setShareBusy(false);
    }
  };

  const handleResetRemoteEmergencyStop = async () => {
    setShareBusy(true);
    setShareFeedback(null);
    try {
      await fetchAgentJson(baseApi, '/remote/emergency-stop/reset', {
        method: 'POST',
      });
      setRemoteEmergencyStopped(false);
      setShareFeedback({
        type: 'ok',
        message:
          'Emergency Stop lock explicitly reset by PC owner. Screen sharing may now be started in View-Only mode.',
      });
      await loadPhase7RemoteState();
    } catch (err: any) {
      setShareFeedback({
        type: 'error',
        message: err?.message || 'Could not reset Emergency Stop lock.',
      });
    } finally {
      setShareBusy(false);
    }
  };

  const handleReadFile = async (relPath: string) => {
    setOpsBusy(true);
    setOpsFeedback(null);
    try {
      const res = await fetchAgentJson(
        baseApi,
        `/agent/workspace/file?path=${encodeURIComponent(relPath)}`
      );
      setSelectedFileContent({
        path: res.path,
        content: res.content,
        size_bytes: res.size_bytes,
      });
      setFilePathInput(res.path);
      setFileContentInput(res.content);
      setFileOpMode('workspace_write_file');
    } catch (err: any) {
      setOpsFeedback({
        type: 'error',
        message: err?.message || `Failed to read workspace file '${relPath}'.`,
      });
    } finally {
      setOpsBusy(false);
    }
  };

  const handleRequestAction = async (actionType: string, params: Record<string, any>) => {
    setOpsBusy(true);
    setOpsFeedback(null);
    try {
      const created: DesktopActionRecord = await fetchAgentJson(
        baseApi,
        '/agent/actions/request',
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            action_type: actionType,
            params,
            ttl_seconds: 300,
          }),
        }
      );
      setOpsFeedback({
        type: 'ok',
        message: `Action '${created.action_type}' (${created.action_id}) validated and awaiting explicit approval.`,
      });
      await loadPhase5Metadata();
    } catch (err: any) {
      setOpsFeedback({
        type: 'error',
        message: err?.message || `Action request rejected by backend security policy.`,
      });
    } finally {
      setOpsBusy(false);
    }
  };

  const handleApproveAction = async (action: DesktopActionRecord, executeImmediately: boolean) => {
    setOpsBusy(true);
    setOpsFeedback(null);
    try {
      const updated: DesktopActionRecord = await fetchAgentJson(
        baseApi,
        `/agent/actions/${encodeURIComponent(action.action_id)}/approve`,
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            expected_params_hash: action.params_hash,
            execute: executeImmediately,
          }),
        }
      );
      if (executeImmediately) {
        if (updated.lifecycle_state === 'succeeded') {
          setOpsFeedback({
            type: 'ok',
            message: `Action '${updated.action_type}' (${updated.action_id}) approved and succeeded.`,
          });
        } else {
          setOpsFeedback({
            type: 'error',
            message:
              updated.error ||
              `Action '${updated.action_type}' completed with status '${updated.lifecycle_state}'.`,
          });
        }
      } else {
        setOpsFeedback({
          type: 'ok',
          message: `Action '${updated.action_type}' (${updated.action_id}) approved. Click 'Execute Approved' to run.`,
        });
      }
      await loadPhase5Metadata();
      await loadWorkspaceFiles();
    } catch (err: any) {
      setOpsFeedback({
        type: 'error',
        message: err?.message || 'Approval or execution failed.',
      });
      await loadPhase5Metadata();
    } finally {
      setOpsBusy(false);
    }
  };

  const handleExecuteApprovedAction = async (action: DesktopActionRecord) => {
    setOpsBusy(true);
    setOpsFeedback(null);
    try {
      const updated: DesktopActionRecord = await fetchAgentJson(
        baseApi,
        `/agent/actions/${encodeURIComponent(action.action_id)}/execute`,
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            expected_params_hash: action.params_hash,
          }),
        }
      );
      if (updated.lifecycle_state === 'succeeded') {
        setOpsFeedback({
          type: 'ok',
          message: `Action '${updated.action_type}' (${updated.action_id}) executed and succeeded.`,
        });
      } else {
        setOpsFeedback({
          type: 'error',
          message:
            updated.error ||
            `Action '${updated.action_type}' finished with state '${updated.lifecycle_state}'.`,
        });
      }
      await loadPhase5Metadata();
      await loadWorkspaceFiles();
    } catch (err: any) {
      setOpsFeedback({
        type: 'error',
        message: err?.message || 'Execution failed.',
      });
      await loadPhase5Metadata();
    } finally {
      setOpsBusy(false);
    }
  };

  const handleCancelAction = async (action: DesktopActionRecord) => {
    setOpsBusy(true);
    setOpsFeedback(null);
    try {
      const updated: DesktopActionRecord = await fetchAgentJson(
        baseApi,
        `/agent/actions/${encodeURIComponent(action.action_id)}/cancel`,
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            reason: 'Rejected or cancelled by user in Devices UI.',
          }),
        }
      );
      setOpsFeedback({
        type: 'ok',
        message: `Action '${updated.action_id}' cancelled.`,
      });
      await loadPhase5Metadata();
    } catch (err: any) {
      setOpsFeedback({
        type: 'error',
        message: err?.message || 'Unable to cancel action.',
      });
    } finally {
      setOpsBusy(false);
    }
  };

  const pendingActions = actions.filter((a) =>
    ['requested', 'validated', 'awaiting_approval', 'approved', 'executing'].includes(
      a.lifecycle_state
    )
  );

  const latestBrowserResult = actions.find(
    (a) =>
      a.action_type.startsWith('browser_') &&
      (a.lifecycle_state === 'succeeded' || a.lifecycle_state === 'failed') &&
      a.result
  );

  const contentByteLength = new TextEncoder().encode(fileContentInput).length;

  const activePairedDevices = pairedDevices.filter((d) => d.status === 'active');
  const isSharingLive = Boolean(
    activeShareSession &&
      (activeShareSession.status === 'awaiting_mobile' || activeShareSession.status === 'active')
  );
  const anyEmergencyStopped = emergencyStopped || remoteEmergencyStopped;

  return (
    <section className="module-page">
      {/* PERSISTENT HIGH-VISIBILITY SCREEN SHARING / REMOTE CONTROL / EMERGENCY INDICATOR */}
      {isSharingLive && activeShareSession && (
        <div
          className={`p7-persistent-banner ${
            activeShareSession.remote_control_enabled ? 'is-remote-control' : ''
          }`}
          role="status"
          aria-live="polite"
        >
          <div className="p7-banner-info">
            <span className="p7-live-dot" aria-hidden="true" />
            <div>
              <strong>
                {activeShareSession.remote_control_enabled
                  ? 'REMOTE CONTROL ACTIVE'
                  : 'SCREEN SHARING ACTIVE (VIEW-ONLY)'}
              </strong>
              <div>
                <small>
                  Connected mobile: <strong>{activeShareSession.device_name}</strong> · Elapsed:{' '}
                  <span className="p7-timer">{formatDurationClock(shareElapsedSec)}</span> · Peer:{' '}
                  <code>{webrtcPeerState}</code>
                </small>
              </div>
            </div>
          </div>
          <div className="p7-banner-actions">
            {activeShareSession.remote_control_enabled && (
              <button
                type="button"
                className="secondary-button tiny-btn"
                disabled={shareBusy}
                onClick={() => void handleRevokeRemoteControl()}
              >
                <Lock size={13} /> Revoke Remote Control
              </button>
            )}
            <button
              type="button"
              className="danger-button tiny-btn"
              disabled={shareBusy}
              onClick={() => void handleStopScreenSharing('Stopped from persistent PC indicator.')}
            >
              <StopCircle size={13} /> Stop Sharing
            </button>
            <button
              type="button"
              className="danger-button emergency-stop-button tiny-btn"
              disabled={shareBusy}
              onClick={() => void handleRemoteEmergencyStop()}
            >
              <ShieldAlert size={13} /> Emergency Stop
            </button>
          </div>
        </div>
      )}

      {anyEmergencyStopped && (
        <div className="p7-persistent-banner is-emergency" role="alert">
          <div className="p7-banner-info">
            <ShieldAlert size={20} />
            <div>
              <strong>EMERGENCY STOP ENGAGED</strong>
              <div>
                <small>
                  All screen sharing, remote input capabilities, and desktop approvals are revoked
                  and locked until you explicitly reset.
                </small>
              </div>
            </div>
          </div>
          <div className="p7-banner-actions">
            <button
              type="button"
              className="secondary-button tiny-btn"
              disabled={shareBusy}
              onClick={() => void handleResetRemoteEmergencyStop()}
            >
              <Unlock size={13} /> Reset Emergency Stop Lock
            </button>
          </div>
        </div>
      )}

      <div className="eyebrow">
        <Monitor size={15} /> LOCAL DEVICE BRIDGE & APPROVED PC OPERATIONS
      </div>
      <h1>My Devices — Windows Local Agent</h1>
      <p className="page-description">
        Authenticated loopback bridge (<code>127.0.0.1:8765</code>) for read-only Windows diagnostics
        and permission-gated desktop operations. Every application launch, workspace file write, and
        constrained browser workflow requires explicit per-action parameter-bound approval.
      </p>

      {/* 1. BRIDGE CONNECTION, HEARTBEAT & EMERGENCY STOP */}
      <div className="feature-panel">
        <div className="device-row">
          <Monitor size={28} />
          <div>
            <strong>Windows Local Agent Bridge</strong>
            <small>
              Endpoint: <code>{agentBridge.bridge_url}</code> · Loopback-only (
              <code>127.0.0.1</code>) · HMAC Token + Nonce Verified
            </small>
          </div>
          <span
            className={`status-pill ${
              emergencyStopped
                ? 'bad'
                : agentBridge.state === 'connected'
                  ? 'good'
                  : agentBridge.state === 'connecting'
                    ? 'connecting'
                    : ''
            }`}
          >
            {emergencyStopped ? 'Emergency Stop Locked' : agentBridge.ui_label}
          </span>
        </div>

        <div className="agent-bridge-controls">
          <button
            type="button"
            className="primary-button"
            disabled={agentBusy || opsBusy}
            onClick={async () => {
              await handleConnectAgent();
              await loadPhase5Metadata();
              await loadWorkspaceFiles();
            }}
          >
            <RefreshCw size={14} className={agentBusy ? 'spin-icon' : ''} />
            {agentBridge.connected ? 'Refresh Heartbeat' : 'Connect / Retry Bridge'}
          </button>
          <button
            type="button"
            className="danger-button"
            disabled={
              agentBusy ||
              opsBusy ||
              (agentBridge.state === 'offline' && agentBridge.manually_disconnected)
            }
            onClick={async () => {
              await handleDisconnectAgent();
              await loadPhase5Metadata();
            }}
          >
            <Square size={13} /> Disconnect Agent Immediately
          </button>
          {handleEmergencyStopAgent && (
            <button
              type="button"
              className="danger-button emergency-stop-button"
              disabled={agentBusy || opsBusy || emergencyStopped}
              onClick={async () => {
                cleanupLocalScreenShare();
                await handleEmergencyStopAgent();
                await loadPhase5Metadata();
                await loadPhase7RemoteState();
              }}
            >
              <ShieldAlert size={14} />{' '}
              {emergencyStopped ? 'Emergency Stop Active' : 'Emergency Stop'}
            </button>
          )}
        </div>

        {agentBridge.error && (
          <div className="chat-error" role="status">
            <strong>Bridge Status:</strong> {agentBridge.error}
          </div>
        )}

        {opsFeedback && (
          <div
            className={opsFeedback.type === 'error' ? 'chat-error' : 'p5-feedback-banner'}
            role="status"
          >
            <strong>{opsFeedback.type === 'error' ? 'Security / Action Notice:' : 'Action Update:'}</strong>{' '}
            {opsFeedback.message}
          </div>
        )}

        <div className="agent-metrics-grid">
          <div className="agent-metric-card">
            <span>Connection State</span>
            <strong>{emergencyStopped ? 'Emergency Stop Locked' : agentBridge.ui_label}</strong>
          </div>
          <div className="agent-metric-card">
            <span>Last Heartbeat</span>
            <strong>
              {agentBridge.last_heartbeat_utc
                ? `${formatRelativeActivity(agentBridge.last_heartbeat_utc)} (${new Date(
                    agentBridge.last_heartbeat_utc
                  ).toLocaleTimeString()})`
                : 'No heartbeat received'}
            </strong>
          </div>
          <div className="agent-metric-card">
            <span>Auth Token</span>
            <strong>
              {agentBridge.token_configured ? 'Configured (HMAC-Verified)' : 'Not Configured'}
            </strong>
          </div>
          <div className="agent-metric-card">
            <span>Windows Runtime</span>
            <strong>
              {agentBridge.connected && agentBridge.runtime_summary
                ? `${agentBridge.runtime_summary.platform} (${agentBridge.runtime_summary.architecture}) · v${agentBridge.runtime_summary.agent_version}`
                : 'Agent Offline'}
            </strong>
          </div>
        </div>

        <h3>Human Approval & Read-Only Telemetry Permissions (Phase 4.2)</h3>
        <p>
          Gemini cannot grant itself access to your PC. Approve or revoke read-only Windows
          inspection tools below. Disconnecting or triggering Emergency Stop immediately revokes all
          approvals.
        </p>
        <div className="agent-approval-bar">
          <button
            type="button"
            className="primary-button"
            disabled={agentBusy || emergencyStopped}
            onClick={() => void handleSetAgentApproval(true)}
          >
            <Check size={14} /> Approve All Read-Only Tools (15m)
          </button>
          <button
            type="button"
            className="secondary-button"
            disabled={agentBusy || agentBridge.approval.approved_tools.length === 0}
            onClick={() => void handleSetAgentApproval(false)}
          >
            <X size={14} /> Revoke All Approvals
          </button>
        </div>

        <div className="agent-tools-grid">
          {agentBridge.available_tools.map((t: any) => (
            <div key={t.name} className="agent-tool-row">
              <div>
                <strong>
                  <code>{t.name}</code> — {t.label}
                </strong>
                <small>
                  {t.requires_approval
                    ? 'Permission boundary: windows_local_agent_read_only (Human approval required)'
                    : 'Permission boundary: windows_local_agent_status (Bridge health metadata)'}
                </small>
              </div>
              {t.requires_approval ? (
                <button
                  type="button"
                  className={t.approved ? 'danger-button' : 'secondary-button'}
                  disabled={agentBusy || emergencyStopped}
                  onClick={() => void handleSetAgentApproval(!t.approved, [t.name])}
                >
                  {t.approved ? 'Approved · Click to Revoke' : 'Grant Approval'}
                </button>
              ) : (
                <span className="status-pill good">Always Allowed</span>
              )}
            </div>
          ))}
        </div>
      </div>

      {/* 2. PENDING ACTION APPROVAL LIFECYCLE QUEUE */}
      <div className="feature-panel">
        <div className="device-row">
          <ShieldCheck size={24} />
          <div>
            <strong>Per-Action Parameter-Bound Approval Queue (Phase 5)</strong>
            <small>
              Lifecycle: <code>requested → validated → awaiting_approval → approved → executing → succeeded | failed | cancelled</code>
            </small>
          </div>
          <span className={`status-pill ${pendingActions.length > 0 ? 'connecting' : 'good'}`}>
            {pendingActions.length} Pending
          </span>
        </div>

        {pendingActions.length === 0 ? (
          <p className="p5-muted-note">
            No pending desktop actions awaiting approval. Request an allowlisted app launch,
            confined workspace file operation, or constrained browser action below.
          </p>
        ) : (
          <div className="p5-approval-cards">
            {pendingActions.map((act) => (
              <div key={act.action_id} className="p5-approval-card">
                <div className="p5-approval-card-header">
                  <div>
                    <span className="voice-intent-badge">{act.action_type}</span>
                    <code className="p5-action-id">{act.action_id}</code>
                  </div>
                  <span className="status-pill connecting">{act.lifecycle_state}</span>
                </div>

                <div className="p5-params-box">
                  <div>
                    <strong>Bound Parameters:</strong>{' '}
                    <code>{JSON.stringify(act.params)}</code>
                  </div>
                  <div>
                    <strong>SHA-256 Digest:</strong>{' '}
                    <code>{act.params_hash.slice(0, 24)}…</code> ·{' '}
                    <span>
                      <Clock size={12} /> Expires:{' '}
                      {new Date(act.expires_at_utc).toLocaleTimeString()}
                    </span>
                  </div>
                  <div>
                    <strong>Lifecycle Trail:</strong>{' '}
                    <code>{act.state_history.join(' → ')}</code>
                  </div>
                </div>

                <div className="p5-approval-actions">
                  {act.lifecycle_state === 'awaiting_approval' && (
                    <>
                      <button
                        type="button"
                        className="primary-button"
                        disabled={opsBusy || emergencyStopped}
                        onClick={() => void handleApproveAction(act, true)}
                      >
                        <Check size={14} /> Approve & Execute Now
                      </button>
                      <button
                        type="button"
                        className="secondary-button"
                        disabled={opsBusy || emergencyStopped}
                        onClick={() => void handleApproveAction(act, false)}
                      >
                        <ShieldCheck size={14} /> Approve Only
                      </button>
                    </>
                  )}
                  {act.lifecycle_state === 'approved' && (
                    <button
                      type="button"
                      className="primary-button"
                      disabled={opsBusy || emergencyStopped}
                      onClick={() => void handleExecuteApprovedAction(act)}
                    >
                      <Play size={14} /> Execute Approved Action
                    </button>
                  )}
                  <button
                    type="button"
                    className="danger-button"
                    disabled={opsBusy}
                    onClick={() => void handleCancelAction(act)}
                  >
                    <X size={14} /> Cancel / Reject
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* 3. ALLOWLISTED APPLICATION LAUNCHER */}
      <div className="feature-panel">
        <div className="device-row">
          <Play size={24} />
          <div>
            <strong>Allowlisted Application Launching</strong>
            <small>
              Maps explicit <code>app_id</code> entries to fixed executables (<code>shell=False</code>).
              Arbitrary paths, PowerShell, <code>cmd.exe</code>, and shell chaining are rejected.
            </small>
          </div>
          <span className="status-pill good">{allowlistedApps.length} Allowlisted Apps</span>
        </div>

        <div className="p5-apps-grid">
          {allowlistedApps.map((app) => (
            <div key={app.app_id} className="p5-app-card">
              <div className="p5-app-card-top">
                <div>
                  <strong>{app.display_name}</strong>
                  <div>
                    <code>app_id: {app.app_id}</code>
                  </div>
                </div>
                <span className={`status-pill ${app.available_on_host ? 'good' : ''}`}>
                  {app.available_on_host
                    ? `Installed (${app.platform})`
                    : `Unavailable on ${app.platform}`}
                </span>
              </div>
              <p className="p5-app-desc">{app.description}</p>
              <button
                type="button"
                className="secondary-button"
                disabled={opsBusy || emergencyStopped || manuallyDisconnected}
                onClick={() =>
                  void handleRequestAction('launch_allowlisted_app', { app_id: app.app_id })
                }
              >
                <Play size={13} /> Request Launch Approval
              </button>
            </div>
          ))}
        </div>
      </div>

      {/* 4. CONFINED WORKSPACE FILE BROWSER & EDITOR */}
      <div className="feature-panel">
        <div className="device-row">
          <FolderOpen size={24} />
          <div>
            <strong>Confined Workspace File Operations (NEXORA_WORKSPACE_ROOT)</strong>
            <small>
              Canonical path confinement enforced on both backend and agent. Rejects traversal (
              <code>..</code>), symlinks, reserved device names (<code>CON</code>, <code>NUL</code>
              ), executable extensions, and file deletion.
            </small>
          </div>
          <button
            type="button"
            className="secondary-button tiny-btn"
            disabled={opsBusy || emergencyStopped || manuallyDisconnected}
            onClick={() => void loadWorkspaceFiles()}
          >
            <RefreshCw size={13} /> Refresh Files
          </button>
        </div>

        <div className="p5-workspace-split">
          <div className="p5-workspace-list-pane">
            <h4>Workspace Files ({workspaceFiles.length})</h4>
            {workspaceFiles.length === 0 ? (
              <p className="p5-muted-note">
                No text files in <code>NEXORA_WORKSPACE_ROOT</code> yet. Request a file creation on
                the right to add one.
              </p>
            ) : (
              <div className="p5-file-list">
                {workspaceFiles.map((f) => (
                  <div key={f.path} className="p5-file-item">
                    <div>
                      <FileText size={14} /> <code>{f.path}</code>
                      <small>{f.size_bytes} bytes</small>
                    </div>
                    <button
                      type="button"
                      className="secondary-button tiny-btn"
                      disabled={opsBusy || emergencyStopped}
                      onClick={() => void handleReadFile(f.path)}
                    >
                      <Eye size={12} /> Read
                    </button>
                  </div>
                ))}
              </div>
            )}

            {selectedFileContent && (
              <div className="p5-file-preview">
                <div className="p5-file-preview-header">
                  <strong>
                    Preview: <code>{selectedFileContent.path}</code>
                  </strong>
                  <small>{selectedFileContent.size_bytes} bytes</small>
                </div>
                <pre>{selectedFileContent.content}</pre>
              </div>
            )}
          </div>

          <div className="p5-workspace-editor-pane">
            <h4>Request Confined File Create / Write</h4>
            <div className="p5-form-group">
              <label htmlFor="p5-file-op-mode">Operation Type</label>
              <select
                id="p5-file-op-mode"
                value={fileOpMode}
                onChange={(e) =>
                  setFileOpMode(
                    e.target.value as 'workspace_create_file' | 'workspace_write_file'
                  )
                }
              >
                <option value="workspace_create_file">
                  create_workspace_file (New file only — fails if exists)
                </option>
                <option value="workspace_write_file">
                  write_workspace_file (Atomic create or update)
                </option>
              </select>
            </div>

            <div className="p5-form-group">
              <label htmlFor="p5-file-path">
                Relative Path inside <code>NEXORA_WORKSPACE_ROOT</code> (Allowed: .txt, .md, .json,
                .csv, .yaml, .log)
              </label>
              <input
                id="p5-file-path"
                type="text"
                value={filePathInput}
                onChange={(e) => setFilePathInput(e.target.value)}
                placeholder="notes/project-plan.md"
              />
            </div>

            <div className="p5-form-group">
              <label htmlFor="p5-file-content">
                UTF-8 Text Content ({contentByteLength} / 65536 bytes)
              </label>
              <textarea
                id="p5-file-content"
                rows={5}
                value={fileContentInput}
                onChange={(e) => setFileContentInput(e.target.value)}
              />
            </div>

            <button
              type="button"
              className="primary-button"
              disabled={
                opsBusy ||
                emergencyStopped ||
                manuallyDisconnected ||
                !filePathInput.trim()
              }
              onClick={() =>
                void handleRequestAction(fileOpMode, {
                  path: filePathInput.trim(),
                  content: fileContentInput,
                })
              }
            >
              <FilePlus size={14} /> Request File Operation Approval
            </button>
          </div>
        </div>
      </div>

      {/* 5. CONSTRAINED HTTPS BROWSER AUTOMATION */}
      <div className="feature-panel">
        <div className="device-row">
          <Globe size={24} />
          <div>
            <strong>Constrained Browser Automation (HTTPS Allowlist Only)</strong>
            <small>
              Permits read-only navigation, sanitized text extraction, and confined screenshots on
              explicitly allowlisted HTTPS domains. Rejects <code>http://</code>,{' '}
              <code>file://</code>, IP literals, localhost, and unapproved redirects.
            </small>
          </div>
          <span className="status-pill good">{allowedHosts.length} Approved Domains</span>
        </div>

        <div className="p5-host-chips">
          <span>Approved HTTPS Hosts:</span>
          {allowedHosts.map((host) => (
            <button
              key={host}
              type="button"
              className="p5-host-chip"
              onClick={() => setBrowserUrlInput(`https://${host}`)}
            >
              https://{host}
            </button>
          ))}
        </div>

        <div className="p5-browser-form">
          <div className="p5-form-group">
            <label htmlFor="p5-browser-workflow">Constrained Workflow</label>
            <select
              id="p5-browser-workflow"
              value={browserWorkflow}
              onChange={(e) =>
                setBrowserWorkflow(
                  e.target.value as
                    | 'browser_open_url'
                    | 'browser_extract_text'
                    | 'browser_capture_screenshot'
                )
              }
            >
              <option value="browser_open_url">
                browser_open_url — Open & verify allowlisted HTTPS page
              </option>
              <option value="browser_extract_text">
                browser_extract_text — Extract sanitized readable text
              </option>
              <option value="browser_capture_screenshot">
                browser_capture_screenshot — Capture page screenshot into workspace
              </option>
            </select>
          </div>

          <div className="p5-form-group">
            <label htmlFor="p5-browser-url">Target HTTPS URL</label>
            <input
              id="p5-browser-url"
              type="url"
              value={browserUrlInput}
              onChange={(e) => setBrowserUrlInput(e.target.value)}
              placeholder="https://example.com"
            />
          </div>

          {browserWorkflow === 'browser_capture_screenshot' && (
            <div className="p5-form-group">
              <label htmlFor="p5-screenshot-name">Confined Screenshot Filename (.png)</label>
              <input
                id="p5-screenshot-name"
                type="text"
                value={screenshotFilename}
                onChange={(e) => setScreenshotFilename(e.target.value)}
                placeholder="example_capture.png"
              />
            </div>
          )}

          <button
            type="button"
            className="primary-button"
            disabled={
              opsBusy ||
              emergencyStopped ||
              manuallyDisconnected ||
              !browserUrlInput.trim()
            }
            onClick={() => {
              const params: Record<string, any> = { url: browserUrlInput.trim() };
              if (browserWorkflow === 'browser_extract_text') {
                params.max_chars = 2000;
              } else if (browserWorkflow === 'browser_capture_screenshot') {
                params.filename = screenshotFilename.trim() || 'browser_screenshot.png';
              }
              void handleRequestAction(browserWorkflow, params);
            }}
          >
            <Lock size={14} /> Request Browser Action Approval
          </button>
        </div>

        {latestBrowserResult && latestBrowserResult.result && (
          <div className="p5-file-preview">
            <div className="p5-file-preview-header">
              <strong>
                Latest Browser Outcome ({latestBrowserResult.action_type} ·{' '}
                {latestBrowserResult.lifecycle_state})
              </strong>
              <small>{latestBrowserResult.result.final_url || latestBrowserResult.result.requested_url}</small>
            </div>
            <pre>{JSON.stringify(latestBrowserResult.result, null, 2)}</pre>
          </div>
        )}
      </div>

      {/* 6. DESKTOP ACTION HISTORY & AUDIT OUTCOMES */}
      <div className="feature-panel">
        <div className="device-row">
          <Clock size={22} />
          <div>
            <strong>Desktop Action Lifecycle History & Audit Outcomes</strong>
            <small>
              Every action request, parameter digest, approval, execution, failure, and cancellation
              is recorded in the SQLite security audit log.
            </small>
          </div>
        </div>

        {actions.length === 0 ? (
          <p className="p5-muted-note">No desktop actions recorded in this session yet.</p>
        ) : (
          <div className="p5-history-list">
            {actions.slice(0, 12).map((act) => (
              <div key={act.action_id} className="p5-history-row">
                <div>
                  <strong>
                    <code>{act.action_type}</code>
                  </strong>{' '}
                  <code className="p5-action-id">{act.action_id}</code>
                  <div>
                    <small>
                      Lifecycle: <code>{act.state_history.join(' → ')}</code> · Digest:{' '}
                      <code>{act.params_hash.slice(0, 12)}…</code>
                    </small>
                  </div>
                  {act.error && (
                    <div className="p5-history-error">
                      <AlertTriangle size={12} /> {act.error}
                    </div>
                  )}
                </div>
                <span
                  className={`status-pill ${
                    act.lifecycle_state === 'succeeded'
                      ? 'good'
                      : act.lifecycle_state === 'failed' || act.lifecycle_state === 'cancelled'
                        ? 'bad'
                        : 'connecting'
                  }`}
                >
                  {act.lifecycle_state}
                </span>
              </div>
            ))}
          </div>
        )}

        <h3>Start Local Agent Bridge on Windows (PowerShell)</h3>
        <pre>
          cd desktop-agent{'\n'}
          pip install -r requirements.txt{'\n'}
          $env:NEXORA_AGENT_TOKEN = (py agent.py --generate-token){'\n'}
          # Add the same NEXORA_AGENT_TOKEN to backend/.env{'\n'}
          py agent.py --serve --host 127.0.0.1 --port 8765
        </pre>
      </div>

      {/* 7. SECURE MOBILE PAIRING & PAIRED DEVICE REGISTRY (PHASE 6) */}
      <div className="feature-panel">
        <div className="device-row">
          <Smartphone size={26} />
          <div>
            <strong>Secure Mobile Companion Pairing &amp; Device Registry (Phase 6)</strong>
            <small>
              One-time 120s QR challenge + explicit two-step approval. QR contains only an opaque
              single-use challenge token (never API keys, agent secrets, or permanent credentials).
            </small>
          </div>
          <span className="status-pill good">
            {pairedDevices.filter((d) => d.status === 'active').length} Active Devices
          </span>
        </div>

        <div className="agent-bridge-controls">
          <button
            type="button"
            className="primary-button"
            disabled={mobileBusy}
            onClick={() => void handleGeneratePairingChallenge()}
          >
            <QrCode size={14} /> Generate One-Time Pairing QR (120s)
          </button>
          <button
            type="button"
            className="secondary-button"
            disabled={mobileBusy}
            onClick={() => void loadPhase6MobileState()}
          >
            <RefreshCw size={14} /> Refresh Mobile State
          </button>
        </div>

        {mobileFeedback && (
          <div
            className={mobileFeedback.type === 'error' ? 'chat-error' : 'p5-feedback-banner'}
            role="status"
          >
            <strong>{mobileFeedback.type === 'error' ? 'Mobile Pairing Notice:' : 'Mobile Update:'}</strong>{' '}
            {mobileFeedback.message}
          </div>
        )}

        {pairingChallenge && (
          <div className="p6-qr-pairing-card">
            <div className="p6-qr-visual">
              {qrImageUrl ? (
                <img
                  src={qrImageUrl}
                  alt="NEXORA One-Time Mobile Pairing QR Code"
                  width={210}
                  height={210}
                />
              ) : (
                <div className="p6-qr-placeholder">Generating QR…</div>
              )}
            </div>
            <div className="p6-qr-details">
              <div>
                <strong>Challenge ID:</strong> <code>{pairingChallenge.challenge_id}</code>{' '}
                <span className="status-pill connecting">
                  {pairingChallenge.status} · {pairingCountdownSec}s left
                </span>
              </div>
              <small>
                Origin bound: <code>{pairingChallenge.server_origin}</code> · Single-use · Max 5
                attempts
              </small>
              <div className="p6-qr-uri-box">
                <code>{pairingChallenge.qr_uri}</code>
              </div>
              <div className="agent-bridge-controls">
                <button
                  type="button"
                  className="secondary-button tiny-btn"
                  onClick={() => {
                    void navigator.clipboard?.writeText(pairingChallenge.qr_uri);
                    setMobileFeedback({
                      type: 'ok',
                      message: 'One-time pairing URI copied to clipboard.',
                    });
                  }}
                >
                  <Copy size={13} /> Copy Pairing URI
                </button>
                <button
                  type="button"
                  className="danger-button tiny-btn"
                  disabled={mobileBusy}
                  onClick={() => void handleCancelPairingChallenge(pairingChallenge.challenge_id)}
                >
                  <X size={13} /> Cancel Challenge
                </button>
              </div>
            </div>
          </div>
        )}

        {/* Pending Claims Awaiting Primary Approval */}
        {pairingChallengesList.filter((c) => c.status === 'claimed_awaiting_approval').length >
          0 && (
          <div className="p6-pending-approvals">
            <h4>Pending Phone Pairing Requests (Explicit Approval Required)</h4>
            {pairingChallengesList
              .filter((c) => c.status === 'claimed_awaiting_approval')
              .map((ch) => {
                const scopeState = approvalScopesByChallenge[ch.challenge_id] || {
                  read_only: true,
                  app_operations: true,
                };
                return (
                  <div key={ch.challenge_id} className="p5-approval-card">
                    <div className="p5-approval-card-header">
                      <div>
                        <strong>{ch.claiming_device_name || 'Unknown Mobile Device'}</strong> (
                        <code>{ch.claiming_platform || 'mobile_web'}</code>)
                      </div>
                      <span className="status-pill connecting">Awaiting Your Approval</span>
                    </div>
                    <div className="p6-scope-toggles">
                      <label>
                        <input type="checkbox" checked disabled /> <code>read_only</code> (Required
                        base scope)
                      </label>
                      <label>
                        <input
                          type="checkbox"
                          checked={scopeState.app_operations}
                          onChange={(e) =>
                            setApprovalScopesByChallenge((prev) => ({
                              ...prev,
                              [ch.challenge_id]: {
                                read_only: true,
                                app_operations: e.target.checked,
                              },
                            }))
                          }
                        />{' '}
                        <code>app_operations</code> (Voice tasks/memories &amp; queued requests)
                      </label>
                    </div>
                    <div className="p5-approval-actions">
                      <button
                        type="button"
                        className="primary-button tiny-btn"
                        disabled={mobileBusy}
                        onClick={() => void handleDecidePairingChallenge(ch, 'approve')}
                      >
                        <Check size={13} /> Approve Device
                      </button>
                      <button
                        type="button"
                        className="danger-button tiny-btn"
                        disabled={mobileBusy}
                        onClick={() => void handleDecidePairingChallenge(ch, 'reject')}
                      >
                        <X size={13} /> Reject
                      </button>
                    </div>
                  </div>
                );
              })}
          </div>
        )}

        {rotatedSecretDisplay && (
          <div className="p5-feedback-banner" role="status">
            <strong>
              Rotated Credential for {rotatedSecretDisplay.device_name} (v
              {rotatedSecretDisplay.credential_version}) — Shown Once:
            </strong>{' '}
            <code>{rotatedSecretDisplay.device_credential}</code>{' '}
            <button
              type="button"
              className="secondary-button tiny-btn"
              onClick={() => setRotatedSecretDisplay(null)}
            >
              Dismiss
            </button>
          </div>
        )}

        <h4>Paired Mobile Devices ({pairedDevices.length})</h4>
        {pairedDevices.length === 0 ? (
          <p className="p5-muted-note">
            No mobile devices paired yet. Generate a QR challenge above and open{' '}
            <strong>Mobile Companion</strong> on your phone to pair.
          </p>
        ) : (
          <div className="p5-history-list">
            {pairedDevices.map((dev) => (
              <div key={dev.device_id} className="p6-device-card">
                <div className="p5-approval-card-header">
                  <div>
                    {renamingDeviceId === dev.device_id ? (
                      <div className="p6-inline-row">
                        <input
                          type="text"
                          value={renameInput}
                          onChange={(e) => setRenameInput(e.target.value)}
                          placeholder="New device name"
                        />
                        <button
                          type="button"
                          className="primary-button tiny-btn"
                          disabled={mobileBusy}
                          onClick={() => void handleRenameDevice(dev.device_id)}
                        >
                          Save
                        </button>
                        <button
                          type="button"
                          className="secondary-button tiny-btn"
                          onClick={() => setRenamingDeviceId(null)}
                        >
                          Cancel
                        </button>
                      </div>
                    ) : (
                      <>
                        <strong>{dev.device_name}</strong>{' '}
                        <code>{dev.platform}</code> · <code>{dev.device_id}</code>
                      </>
                    )}
                    <div>
                      <small>
                        Scopes: <code>{(dev.permission_scopes || []).join(', ')}</code> · Credential
                        v{dev.credential_version} · Last seen:{' '}
                        {dev.last_seen_at ? formatRelativeActivity(dev.last_seen_at) : 'Never'}
                      </small>
                    </div>
                  </div>
                  <span className={`status-pill ${dev.status === 'active' ? 'good' : 'bad'}`}>
                    {dev.status}
                  </span>
                </div>

                {dev.status === 'active' && (
                  <div className="p5-approval-actions">
                    <button
                      type="button"
                      className="secondary-button tiny-btn"
                      disabled={mobileBusy}
                      onClick={() => {
                        setRenamingDeviceId(dev.device_id);
                        setRenameInput(dev.device_name);
                      }}
                    >
                      <Edit3 size={12} /> Rename
                    </button>
                    <button
                      type="button"
                      className="secondary-button tiny-btn"
                      disabled={mobileBusy}
                      onClick={() => void handleRotateDeviceCredential(dev.device_id)}
                    >
                      <RotateCw size={12} /> Rotate Credential
                    </button>
                    <button
                      type="button"
                      className="danger-button tiny-btn"
                      disabled={mobileBusy}
                      onClick={() => void handleRevokeDevice(dev.device_id)}
                    >
                      <X size={12} /> Revoke Immediately
                    </button>
                  </div>
                )}
              </div>
            ))}
          </div>
        )}
      </div>

      {/* 8. SECURE SCREEN SHARING & CONSENT-BASED REMOTE PC CONTROL (PHASE 7) */}
      <div className="feature-panel">
        <div className="device-row">
          <Cast size={26} />
          <div>
            <strong>Secure Screen Sharing &amp; Consent-Based Remote Control (Phase 7)</strong>
            <small>
              PC-initiated WebRTC via browser <code>getDisplayMedia()</code>. Always starts{' '}
              <strong>View-Only</strong>; remote mouse/keyboard requires explicit two-step local
              confirmation and can be revoked instantly.
            </small>
          </div>
          <span
            className={`status-pill ${
              anyEmergencyStopped
                ? 'bad'
                : isSharingLive
                  ? activeShareSession?.remote_control_enabled
                    ? 'connecting'
                    : 'good'
                  : ''
            }`}
          >
            {anyEmergencyStopped
              ? 'Emergency Stop Locked'
              : isSharingLive
                ? activeShareSession?.remote_control_enabled
                  ? 'Remote Control Active'
                  : 'Sharing · View-Only'
                : 'Idle'}
          </span>
        </div>

        {shareFeedback && (
          <div
            className={shareFeedback.type === 'error' ? 'chat-error' : 'p5-feedback-banner'}
            role="status"
          >
            <strong>
              {shareFeedback.type === 'error' ? 'Screen Share Notice:' : 'Screen Share Status:'}
            </strong>{' '}
            {shareFeedback.message}
          </div>
        )}

        <div className="p6-form-grid">
          <div className="p5-form-group">
            <label htmlFor="p7-target-device">Target Paired Mobile Device (Strict 1:1 Binding)</label>
            <select
              id="p7-target-device"
              value={selectedShareDeviceId}
              disabled={isSharingLive || activePairedDevices.length === 0}
              onChange={(e) => setSelectedShareDeviceId(e.target.value)}
            >
              {activePairedDevices.length === 0 ? (
                <option value="">No active paired mobile devices available</option>
              ) : (
                activePairedDevices.map((dev) => (
                  <option key={dev.device_id} value={dev.device_id}>
                    {dev.device_name} ({dev.platform}) — {dev.device_id}
                  </option>
                ))
              )}
            </select>
          </div>

          <div className="agent-bridge-controls">
            {!isSharingLive ? (
              <button
                type="button"
                className="primary-button"
                disabled={shareBusy || anyEmergencyStopped || !selectedShareDeviceId}
                onClick={() => void handleStartScreenSharing()}
              >
                <Cast size={14} /> Start Screen Sharing (View-Only)
              </button>
            ) : (
              <button
                type="button"
                className="danger-button"
                disabled={shareBusy}
                onClick={() => void handleStopScreenSharing('Stopped locally by PC owner.')}
              >
                <StopCircle size={14} /> Stop Sharing &amp; Release Capture
              </button>
            )}
            <button
              type="button"
              className="secondary-button"
              disabled={shareBusy}
              onClick={() => void loadPhase7RemoteState()}
            >
              <RefreshCw size={14} /> Refresh Session State
            </button>
            <button
              type="button"
              className="danger-button emergency-stop-button"
              disabled={shareBusy || anyEmergencyStopped}
              onClick={() => void handleRemoteEmergencyStop()}
            >
              <ShieldAlert size={14} /> Emergency Stop
            </button>
            {anyEmergencyStopped && (
              <button
                type="button"
                className="secondary-button"
                disabled={shareBusy}
                onClick={() => void handleResetRemoteEmergencyStop()}
              >
                <Unlock size={14} /> Reset Emergency Lock
              </button>
            )}
          </div>
        </div>

        {/* Local Live Screen Capture Stage */}
        {isSharingLive && activeShareSession && (
          <>
            <div className="p7-stage-shell">
              <div className="p7-stage-header">
                <span>
                  Session <code>{activeShareSession.session_id}</code> · Bound to{' '}
                  <strong>{activeShareSession.device_name}</strong> (
                  {activeShareSession.mobile_joined ? 'Mobile Joined' : 'Waiting for Mobile Join'})
                </span>
                <span>
                  Mode:{' '}
                  <strong>
                    {activeShareSession.remote_control_enabled ? 'Remote Control' : 'View-Only'}
                  </strong>{' '}
                  · Duration: <span className="p7-timer">{formatDurationClock(shareElapsedSec)}</span>
                </span>
              </div>
              <div className="p7-video-frame">
                {localCaptureActive ? (
                  <video
                    ref={localPreviewVideoRef}
                    muted
                    playsInline
                    autoPlay
                    className="p7-video-element"
                    aria-label="Local PC Screen Share Preview"
                  />
                ) : (
                  <div className="p7-video-empty">
                    <Monitor size={28} />
                    <strong>Backend session active — no local capture track in this tab</strong>
                    <small>
                      Start screen sharing locally from this tab or click Stop Sharing to terminate
                      the session.
                    </small>
                  </div>
                )}
              </div>
            </div>

            {/* Two-Step Consent-Based Remote Input Control Panel */}
            <div
              className={`p7-consent-box ${
                activeShareSession.remote_control_enabled ? 'is-active' : ''
              }`}
            >
              <div className="p5-approval-card-header">
                <div>
                  <strong>
                    <MousePointerClick size={15} /> Consent-Based Remote Mouse &amp; Keyboard Control
                  </strong>
                  <div>
                    <small>
                      Disabled by default. Requires explicit local PC confirmation per session.
                    </small>
                  </div>
                </div>
                <span
                  className={`status-pill ${
                    activeShareSession.remote_control_enabled ? 'connecting' : 'good'
                  }`}
                >
                  {activeShareSession.remote_control_enabled ? 'Remote Control Active' : 'View-Only'}
                </span>
              </div>

              {activeShareSession.remote_control_requested &&
                !activeShareSession.remote_control_enabled && (
                  <div className="p7-consent-warning" role="status">
                    <AlertTriangle size={18} />
                    <div>
                      <strong>{activeShareSession.device_name} requested remote control:</strong>{' '}
                      {activeShareSession.remote_control_request_note ||
                        'Review warning and confirm locally if you want to allow temporary mouse/keyboard input.'}
                    </div>
                  </div>
                )}

              {activeShareSession.remote_control_enabled ? (
                <div>
                  <p className="p7-consent-warning">
                    <ShieldAlert size={18} />
                    <span>
                      <strong>Remote Control Active:</strong>{' '}
                      <code>{activeShareSession.device_name}</code> may send bounded mouse{' '}
                      ({activeShareSession.allow_mouse ? 'ON' : 'OFF'}) and allowlisted keyboard (
                      {activeShareSession.allow_keyboard ? 'ON' : 'OFF'}) events (processed:{' '}
                      <span className="p7-timer">
                        {activeShareSession.input_events_processed ?? 0}
                      </span>
                      ).
                    </span>
                  </p>
                  <div className="agent-bridge-controls">
                    <button
                      type="button"
                      className="danger-button"
                      disabled={shareBusy}
                      onClick={() => void handleRevokeRemoteControl()}
                    >
                      <Lock size={14} /> Revoke Remote Control Immediately
                    </button>
                  </div>
                </div>
              ) : !consentPanelOpen ? (
                <div className="agent-bridge-controls">
                  <button
                    type="button"
                    className="secondary-button"
                    disabled={shareBusy || anyEmergencyStopped}
                    onClick={() => setConsentPanelOpen(true)}
                  >
                    <Keyboard size={14} /> Enable Remote Control (Requires Warning Confirmation)
                  </button>
                </div>
              ) : (
                <>
                  <div className="p7-consent-warning">
                    <AlertTriangle size={18} />
                    <span>
                      <strong>Security Warning:</strong> Enabling remote control allows{' '}
                      <strong>{activeShareSession.device_name}</strong> to move/click your mouse and
                      type allowlisted keys on this PC for this session only (5-minute cap) via a single-use server consent challenge.
                      Keyboard text injection types directly into whichever window or control currently has OS focus on this PC.
                      Password fields are not specially masked unless protected by OS privilege isolation.
                      Modifier shortcuts (Ctrl/Alt/Win), shells, and desktop agent approvals remain blocked.
                      You can revoke immediately at any time, and Emergency Stop instantly revokes all access.
                    </span>
                  </div>
                  <div className="p7-consent-checks">
                    <label>
                      <input
                        type="checkbox"
                        checked={consentAllowMouse}
                        onChange={(e) => setConsentAllowMouse(e.target.checked)}
                      />{' '}
                      Allow bounded mouse movement, clicks, and vertical scroll
                    </label>
                    <label>
                      <input
                        type="checkbox"
                        checked={consentAllowKeyboard}
                        onChange={(e) => setConsentAllowKeyboard(e.target.checked)}
                      />{' '}
                      Allow allowlisted safe keys &amp; short printable text (no Ctrl/Alt/Win
                      shortcuts)
                    </label>
                    <label>
                      <input
                        type="checkbox"
                        checked={consentWarningAck}
                        onChange={(e) => setConsentWarningAck(e.target.checked)}
                      />{' '}
                      I have read the remote-control security warning above.
                    </label>
                    <label>
                      <input
                        type="checkbox"
                        checked={consentExplicitConfirm}
                        onChange={(e) => setConsentExplicitConfirm(e.target.checked)}
                      />{' '}
                      I explicitly authorize <strong>{activeShareSession.device_name}</strong> to
                      control this PC for session <code>{activeShareSession.session_id}</code>.
                    </label>
                  </div>
                  <div className="agent-bridge-controls">
                    <button
                      type="button"
                      className="primary-button"
                      disabled={
                        shareBusy ||
                        !consentWarningAck ||
                        !consentExplicitConfirm ||
                        (!consentAllowMouse && !consentAllowKeyboard)
                      }
                      onClick={() => void handleEnableRemoteControl()}
                    >
                      <Check size={14} /> Confirm &amp; Enable Remote Control
                    </button>
                    <button
                      type="button"
                      className="secondary-button"
                      disabled={shareBusy}
                      onClick={() => {
                        setConsentPanelOpen(false);
                        setConsentWarningAck(false);
                        setConsentExplicitConfirm(false);
                      }}
                    >
                      <X size={14} /> Cancel (Stay View-Only)
                    </button>
                  </div>
                </>
              )}
            </div>
          </>
        )}

        <p className="p7-privacy-note">
          <strong>Network &amp; Privacy Note:</strong> WebRTC defaults to local host-only ICE
          candidates (no external STUN/TURN servers). If external STUN/TURN is explicitly configured
          for remote networks, peer IP addresses or encrypted media relays traverse the configured
          ICE server using short-lived ephemeral credentials. Video is streamed directly over
          DTLS-SRTP and is never recorded or stored on disk.
        </p>

        {remoteSessions.length > 0 && (
          <div className="p5-history-list">
            {remoteSessions.slice(0, 5).map((rs) => (
              <div key={rs.session_id} className="p5-history-row">
                <div>
                  <strong>{rs.device_name}</strong> · <code>{rs.session_id}</code> ·{' '}
                  <code>{rs.mode}</code>
                  <div>
                    <small>
                      Started: {new Date(rs.created_at_utc).toLocaleTimeString()}
                      {rs.end_reason ? ` · ${rs.end_reason}` : ''}
                    </small>
                  </div>
                </div>
                <span
                  className={`status-pill ${
                    rs.status === 'active'
                      ? 'good'
                      : rs.status === 'awaiting_mobile'
                        ? 'connecting'
                        : 'bad'
                  }`}
                >
                  {rs.status}
                </span>
              </div>
            ))}
          </div>
        )}
      </div>
    </section>
  );
};
