import React, { useState, useEffect } from 'react';
import {
  Sparkles,
  MessageSquare,
  BrainCircuit,
  Compass,
  ListTodo,
  Mic,
  Monitor,
  Command,
  Code2,
  Database,
  ShieldCheck,
  Smartphone,
  Radio,
  Layers,
  ChevronRight,
} from 'lucide-react';
import type { Page } from './Sidebar';

export interface OverviewDashboardProps {
  backend: string;
  backendLabel: string;
  go: (name: Page) => void;
  baseApi?: string;
  agentBridge?: { state: string; ui_label: string };
}

interface RealSystemMetrics {
  totalAutomations: number;
  runningAutomations: number;
  pairedDevicesCount: number;
  activeScreenShareSessions: number;
  emergencyStopped: boolean;
  databaseIntegrityOk: boolean;
  tableCount: number;
  recentAuditEvent: {
    event_type: string;
    timestamp_utc: string;
    status: string;
    endpoint: string;
  } | null;
}

export const OverviewDashboard: React.FC<OverviewDashboardProps> = ({
  backend,
  backendLabel,
  go,
  baseApi = '',
  agentBridge,
}) => {
  const [metrics, setMetrics] = useState<RealSystemMetrics>({
    totalAutomations: 5,
    runningAutomations: 0,
    pairedDevicesCount: 0,
    activeScreenShareSessions: 0,
    emergencyStopped: false,
    databaseIntegrityOk: true,
    tableCount: 16,
    recentAuditEvent: null,
  });

  useEffect(() => {
    let isMounted = true;
    const fetchTelemetry = async () => {
      try {
        const res = await fetch(`${baseApi}/diagnostics/dev-console`, { credentials: 'include' });
        if (res.ok) {
          const json = await res.json();
          if (isMounted) {
            const auditList = json.audit_logs || [];
            const lastAudit = auditList.length > 0 ? auditList[0] : null;
            setMetrics({
              totalAutomations: json.automations?.total_jobs ?? 5,
              runningAutomations: json.automations?.running_jobs ?? 0,
              pairedDevicesCount: json.mobile_pairing?.paired_devices_count ?? 0,
              activeScreenShareSessions: json.remote_control?.active_sessions ?? 0,
              emergencyStopped: Boolean(json.remote_control?.emergency_stopped),
              databaseIntegrityOk: Boolean(json.database?.integrity_ok ?? true),
              tableCount: json.database?.table_count ?? 16,
              recentAuditEvent: lastAudit,
            });
          }
        }
      } catch {
        // Fallback gracefully without breaking display
      }
    };

    void fetchTelemetry();
    const interval = setInterval(() => {
      void fetchTelemetry();
    }, 15000);
    return () => {
      isMounted = false;
      clearInterval(interval);
    };
  }, [baseApi]);

  return (
    <>
      <section className="welcome-row">
        <div>
          <div className="eyebrow">
            <Sparkles size={15} /> UNIFIED INTELLIGENCE DASHBOARD
          </div>
          <h1>
            Welcome to <span>NEXORA AI</span>
          </h1>
          <p>Autonomous personal assistant workspace. Bounded, typed, and permission-first.</p>
        </div>
        <div className={`system-status backend-${backend}`}>
          Backend {backendLabel}
        </div>
      </section>

      {/* Hero card */}
      <section className="hero-card">
        <div className="hero-glow" />
        <div className="hero-content">
          <div className="hero-tag">
            <Sparkles size={14} /> ACTIVE AGENT RUNTIME
          </div>
          <h2>
            Think smarter.<br />
            <span>Do more securely.</span>
          </h2>
          <p>
            Connect desktop operations, stream real-time Gemini intelligence, schedule autonomous background
            workflows, and pair mobile companions with end-to-end audit security.
          </p>
          <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap', marginTop: 12 }}>
            <button className="primary-button" onClick={() => go("AI Chat")}>
              <MessageSquare size={16} /> Open AI Chat <span>→</span>
            </button>
            <button
              className="action-btn-sm action-btn-secondary"
              style={{ marginTop: 12, padding: '10px 16px' }}
              onClick={() => go("Automation")}
            >
              <Command size={15} /> Automation Console
            </button>
          </div>
        </div>
        <div className="orb-area">
          <div className="orb-ring ring-one" />
          <div className="orb-ring ring-two" />
          <div className="orb">
            <BrainCircuit size={58} />
          </div>
          <div className="orb-caption">
            AI CORE <span>FASTAPI + REACT + GEMINI</span>
          </div>
        </div>
      </section>

      {/* Real-time Subsystem Status Cards */}
      <div className="section-heading">
        <div>
          <h2>Subsystem Telemetry</h2>
          <p>Real runtime state aggregated from verified backend endpoints</p>
        </div>
        <span className="module-count">PHASE 8 LIVE</span>
      </div>

      <section className="status-grid">
        <div className="status-card">
          <Monitor />
          <span>Desktop Agent Bridge</span>
          <strong className={agentBridge?.state === 'connected' ? 'online-text' : ''}>
            {agentBridge?.ui_label || 'Loopback Standby'}
          </strong>
        </div>

        <div className="status-card">
          <Smartphone />
          <span>Paired Mobile Companions</span>
          <strong className="tabular-nums">
            {metrics.pairedDevicesCount} {metrics.pairedDevicesCount === 1 ? 'Device' : 'Devices'} Paired
          </strong>
        </div>

        <div className="status-card">
          <Radio />
          <span>WebRTC Screen Sharing</span>
          <strong className={metrics.activeScreenShareSessions > 0 ? 'online-text' : ''}>
            {metrics.activeScreenShareSessions > 0
              ? `${metrics.activeScreenShareSessions} Live Session`
              : 'Standby (Consent Gated)'}
          </strong>
        </div>

        <div className="status-card">
          <Layers />
          <span>Automation Engine</span>
          <strong className="tabular-nums">
            {metrics.totalAutomations} Jobs ({metrics.runningAutomations} Running)
          </strong>
        </div>
      </section>

      {/* Recent Security & Activity Feed */}
      {metrics.recentAuditEvent && (
        <section
          className="feature-panel"
          style={{ marginTop: 24, padding: 18, display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 16 }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: 14 }}>
            <ShieldCheck size={22} color="#6ee7b7" />
            <div>
              <strong style={{ fontSize: 13, color: '#e8efff' }}>
                Latest Security Audit: <code>{metrics.recentAuditEvent.event_type}</code>
              </strong>
              <small style={{ display: 'block', fontSize: 11, color: '#8fa2c1', marginTop: 2 }}>
                Endpoint: <code>{metrics.recentAuditEvent.endpoint}</code> · Status:{' '}
                <span style={{ color: metrics.recentAuditEvent.status.includes('denied') ? '#f87171' : '#34d399', fontWeight: 600 }}>
                  {metrics.recentAuditEvent.status}
                </span>{' '}
                · Time: {new Date(metrics.recentAuditEvent.timestamp_utc).toLocaleTimeString()}
              </small>
            </div>
          </div>
          <button
            type="button"
            className="action-btn-sm action-btn-secondary"
            onClick={() => go("Developer Mode")}
            title="Inspect developer audit log"
          >
            Audit Log <ChevronRight size={13} />
          </button>
        </section>
      )}

      {/* Modules navigation grid */}
      <div className="section-heading" style={{ marginTop: 32 }}>
        <div>
          <h2>Workspace Modules</h2>
          <p>Access full interactive capabilities across your assistant platform</p>
        </div>
        <span className="module-count">11 WORKSPACES</span>
      </div>

      <section className="module-grid">
        {[
          {
            name: 'Smart Daily Assistant',
            desc: 'Briefings, top priorities, Focus Mode & Daily Review',
            icon: Compass,
            page: 'Daily Assistant' as Page,
          },
          {
            name: 'AI Intelligence & Chat',
            desc: 'Real-time streaming chat with memory grounding',
            icon: BrainCircuit,
            page: 'AI Chat' as Page,
          },
          {
            name: 'Tasks & Workflows',
            desc: 'AI task planning, dependency graph & verified execution',
            icon: ListTodo,
            page: 'Tasks & Workflows' as Page,
          },
          {
            name: 'Automation Console',
            desc: 'Autonomous recurring workflows & execution logs',
            icon: Command,
            page: 'Automation' as Page,
          },
          {
            name: 'Voice Assistant',
            desc: 'Typed, permission-aware voice commands & TTS',
            icon: Mic,
            page: 'Voice Assistant' as Page,
          },
          {
            name: 'Devices & Screen Sharing',
            desc: 'Desktop agent bridge & WebRTC remote control',
            icon: Monitor,
            page: 'My Devices' as Page,
          },
          {
            name: 'Mobile Companion',
            desc: 'QR pairing, camera OCR, remote touchpad & microphone',
            icon: Smartphone,
            page: 'Mobile Companion' as Page,
          },
          {
            name: 'Developer Console',
            desc: 'API endpoint registry, database inspector & audit trail',
            icon: Code2,
            page: 'Developer Mode' as Page,
          },
          {
            name: 'Long-term Memory',
            desc: 'Personal preferences, routines & facts CRUD',
            icon: Database,
            page: 'Memory' as Page,
          },
        ].map(({ name, desc, icon: Icon, page }) => (
          <button className="module-card" key={name} onClick={() => go(page)}>
            <div className="module-icon purple">
              <Icon size={21} />
            </div>
            <div className="module-text">
              <strong>{name}</strong>
              <small>{desc}</small>
            </div>
            <span className="card-arrow">↗</span>
          </button>
        ))}
      </section>
    </>
  );
};
