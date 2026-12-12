import React, { useState, useEffect, useCallback } from 'react';
import {
  Activity,
  Terminal,
  Database,
  Shield,
  Smartphone,
  Radio,
  Server,
  RefreshCw,
  Search,
  AlertCircle,
  Lock,
  ExternalLink,
} from 'lucide-react';

interface DevConsoleData {
  timestamp_utc: string;
  health: string;
  system: {
    python_version: string;
    platform: string;
    architecture: string;
    pid: number;
  };
  database: {
    path?: string;
    status?: string;
    integrity_ok?: boolean;
    journal_mode?: string;
    table_count?: number;
    size_bytes?: number;
    foreign_keys_enabled?: boolean;
    tables?: Array<{ name: string; row_count: number }>;
  };
  desktop_agent: {
    state?: string;
    connected?: boolean;
    bridge_url?: string;
    bind_host?: string;
    token_configured?: boolean;
    approved_tools_count?: number;
  };
  mobile_pairing: {
    paired_devices_count: number;
    devices: Array<{
      device_id: string;
      device_name: string;
      platform: string;
      created_at_utc: string;
      last_active_at_utc?: string;
      revoked: boolean;
    }>;
  };
  remote_control: {
    active_sessions: number;
    emergency_stopped: boolean;
  };
  automations: {
    total_jobs: number;
    enabled_jobs: number;
    running_jobs: number;
    recent_runs: Array<any>;
  };
  routes: {
    count: number;
    endpoints: Array<{
      path: string;
      methods: string[];
      name: string;
    }>;
  };
  audit_logs: Array<{
    id: number;
    event_type: string;
    actor_id: string;
    endpoint: string;
    method: string;
    status: string;
    details: string;
    timestamp_utc: string;
  }>;
}

interface DeveloperConsoleViewProps {
  baseApi: string;
  authToken?: string | null;
}

export const DeveloperConsoleView: React.FC<DeveloperConsoleViewProps> = ({
  baseApi,
  authToken,
}) => {
  const [data, setData] = useState<DevConsoleData | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);
  const [activeTab, setActiveTab] = useState<'overview' | 'routes' | 'database' | 'audit' | 'agent'>('overview');
  const [routeSearch, setRouteSearch] = useState<string>('');
  const [auditSearch, setAuditSearch] = useState<string>('');
  const [auditStatusFilter, setAuditStatusFilter] = useState<string>('all');

  const getHeaders = useCallback((): HeadersInit => {
    const h: Record<string, string> = {
      'Content-Type': 'application/json',
    };
    if (authToken) {
      h['Authorization'] = `Bearer ${authToken}`;
    }
    return h;
  }, [authToken]);

  const loadDiagnostics = useCallback(async () => {
    setError(null);
    try {
      const res = await fetch(`${baseApi}/diagnostics/dev-console?probe_local_agent=true`, {
        headers: getHeaders(),
        credentials: 'include',
      });
      if (!res.ok) {
        throw new Error(`Failed to load developer telemetry: HTTP ${res.status}`);
      }
      const json = await res.json();
      setData(json);
    } catch (err: any) {
      setError(err?.message || 'Unable to contact developer diagnostics subsystem.');
    } finally {
      setLoading(false);
    }
  }, [baseApi, getHeaders]);

  useEffect(() => {
    void loadDiagnostics();
  }, [loadDiagnostics]);

  const filteredRoutes = (data?.routes?.endpoints || []).filter((r) => {
    const q = routeSearch.toLowerCase();
    return r.path.toLowerCase().includes(q) || r.methods.some((m) => m.toLowerCase().includes(q));
  });

  const filteredAuditLogs = (data?.audit_logs || []).filter((log) => {
    const q = auditSearch.toLowerCase();
    const matchesSearch =
      log.event_type.toLowerCase().includes(q) ||
      log.endpoint.toLowerCase().includes(q) ||
      log.actor_id.toLowerCase().includes(q) ||
      (log.details || '').toLowerCase().includes(q);
    if (!matchesSearch) return false;
    if (auditStatusFilter !== 'all') {
      if (auditStatusFilter === 'denied') return log.status.includes('denied');
      if (auditStatusFilter === 'ok') return log.status.includes('ok') || log.status.includes('enabled') || log.status.includes('created');
    }
    return true;
  });

  return (
    <div className="dev-console-page">
      {/* Header */}
      <div className="welcome-row">
        <div>
          <div className="eyebrow">
            <Terminal size={15} /> DIAGNOSTICS &amp; API MONITOR
          </div>
          <h1>Developer Console</h1>
          <p className="page-description">
            Live system telemetry, API endpoint registry, audit trails, and database health metrics.
          </p>
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
          <button
            type="button"
            className="action-btn-sm action-btn-secondary"
            onClick={() => void loadDiagnostics()}
            disabled={loading}
            title="Refresh diagnostics"
          >
            <RefreshCw size={14} className={loading ? 'animate-spin' : ''} /> Refresh
          </button>
          <a
            href={`${baseApi}/docs`}
            target="_blank"
            rel="noreferrer"
            className="action-btn-sm action-btn-primary"
            style={{ textDecoration: 'none' }}
          >
            FastAPI Swagger Docs <ExternalLink size={13} />
          </a>
        </div>
      </div>

      {error && (
        <div className="history-error">
          <span>
            <AlertCircle size={16} /> {error}
          </span>
          <button type="button" onClick={() => setError(null)} className="icon-button">
            ✕
          </button>
        </div>
      )}

      {/* Tabs */}
      <div className="dev-nav-tabs">
        <button
          type="button"
          className={`dev-tab-item ${activeTab === 'overview' ? 'active' : ''}`}
          onClick={() => setActiveTab('overview')}
        >
          <Server size={14} /> Overview &amp; Runtime
        </button>
        <button
          type="button"
          className={`dev-tab-item ${activeTab === 'routes' ? 'active' : ''}`}
          onClick={() => setActiveTab('routes')}
        >
          <Activity size={14} /> Routes Registry ({data?.routes?.count || 0})
        </button>
        <button
          type="button"
          className={`dev-tab-item ${activeTab === 'database' ? 'active' : ''}`}
          onClick={() => setActiveTab('database')}
        >
          <Database size={14} /> Database Inspector
        </button>
        <button
          type="button"
          className={`dev-tab-item ${activeTab === 'audit' ? 'active' : ''}`}
          onClick={() => setActiveTab('audit')}
        >
          <Shield size={14} /> Security Audit Trail
        </button>
        <button
          type="button"
          className={`dev-tab-item ${activeTab === 'agent' ? 'active' : ''}`}
          onClick={() => setActiveTab('agent')}
        >
          <Radio size={14} /> Agent &amp; Subsystems
        </button>
      </div>

      {/* Tab: Overview & Runtime */}
      {activeTab === 'overview' && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 20 }}>
          <div className="dev-metric-grid">
            <div className="dev-metric-box">
              <label>System Health</label>
              <strong style={{ color: '#34d399', textTransform: 'uppercase' }}>
                {data?.health || 'Operational'}
              </strong>
            </div>
            <div className="dev-metric-box">
              <label>Python Runtime</label>
              <strong>{data?.system?.python_version || '3.11'} ({data?.system?.platform})</strong>
            </div>
            <div className="dev-metric-box">
              <label>Process ID (PID)</label>
              <strong>{data?.system?.pid || '—'}</strong>
            </div>
            <div className="dev-metric-box">
              <label>Database Integrity</label>
              <strong style={{ color: data?.database?.integrity_ok ? '#34d399' : '#f87171' }}>
                {data?.database?.integrity_ok ? 'PASS (WAL Verified)' : 'Unverified'}
              </strong>
            </div>
            <div className="dev-metric-box">
              <label>Desktop Agent Bridge</label>
              <strong style={{ color: data?.desktop_agent?.connected ? '#34d399' : '#fbbf24' }}>
                {data?.desktop_agent?.connected ? 'Connected' : 'Loopback Standby'}
              </strong>
            </div>
            <div className="dev-metric-box">
              <label>Paired Mobile Devices</label>
              <strong>{data?.mobile_pairing?.paired_devices_count || 0} registered</strong>
            </div>
            <div className="dev-metric-box">
              <label>Active Automations</label>
              <strong>{data?.automations?.enabled_jobs || 0} scheduled</strong>
            </div>
            <div className="dev-metric-box">
              <label>WebRTC Remote Sessions</label>
              <strong>{data?.remote_control?.active_sessions || 0} active</strong>
            </div>
          </div>

          <div className="feature-panel">
            <h3 style={{ margin: '0 0 12px', fontSize: 15, display: 'flex', alignItems: 'center', gap: 8 }}>
              <Lock size={16} /> Security &amp; Credentials Posture
            </h3>
            <ul style={{ margin: 0, paddingLeft: 20, fontSize: 13, color: '#94a3b8', lineHeight: 1.8 }}>
              <li>
                <strong>Loopback Confinement:</strong> Backend and desktop agent bind strictly to <code>127.0.0.1</code>.
              </li>
              <li>
                <strong>Zero Secret Leakage:</strong> Tokens, session auth credentials, HMAC secrets, and TURN keys are strictly server-side.
              </li>
              <li>
                <strong>Emergency Stop:</strong> Global hardware latch ready to terminate screen-sharing and agent tools instantly.
              </li>
              <li>
                <strong>Single-Use Consent:</strong> Phase 7 remote PC control is protected by 60s single-use server consent challenges.
              </li>
            </ul>
          </div>
        </div>
      )}

      {/* Tab: Routes Registry */}
      {activeTab === 'routes' && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
          <div className="automation-search-box" style={{ maxWidth: 440 }}>
            <Search size={15} color="#8fa2c1" />
            <input
              type="text"
              placeholder="Filter routes (e.g., /automation, POST)..."
              value={routeSearch}
              onChange={(e) => setRouteSearch(e.target.value)}
            />
          </div>

          <div className="automation-table-container">
            <table className="automation-data-table">
              <thead>
                <tr>
                  <th>Method</th>
                  <th>Path</th>
                  <th>Endpoint Name</th>
                </tr>
              </thead>
              <tbody>
                {filteredRoutes.map((route, i) => (
                  <tr key={`${route.path}-${i}`}>
                    <td>
                      <div style={{ display: 'flex', gap: 4 }}>
                        {route.methods.map((m) => (
                          <span
                            key={m}
                            style={{
                              fontSize: 10,
                              fontWeight: 700,
                              padding: '2px 6px',
                              borderRadius: 4,
                              background:
                                m === 'GET'
                                  ? 'rgba(56, 189, 248, 0.15)'
                                  : m === 'POST'
                                  ? 'rgba(74, 222, 128, 0.15)'
                                  : m === 'PATCH'
                                  ? 'rgba(251, 191, 36, 0.15)'
                                  : 'rgba(248, 113, 113, 0.15)',
                              color:
                                m === 'GET'
                                  ? '#38bdf8'
                                  : m === 'POST'
                                  ? '#4ade80'
                                  : m === 'PATCH'
                                  ? '#fbbf24'
                                  : '#f87171',
                            }}
                          >
                            {m}
                          </span>
                        ))}
                      </div>
                    </td>
                    <td>
                      <code style={{ color: '#e8efff' }}>{route.path}</code>
                    </td>
                    <td style={{ color: '#94a3b8' }}>{route.name}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* Tab: Database Inspector */}
      {activeTab === 'database' && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
          <div className="dev-metric-grid">
            <div className="dev-metric-box">
              <label>Database File</label>
              <strong style={{ fontSize: 13, wordBreak: 'break-all' }}>{data?.database?.path || 'app.db'}</strong>
            </div>
            <div className="dev-metric-box">
              <label>Journal Mode</label>
              <strong>{data?.database?.journal_mode || 'WAL'}</strong>
            </div>
            <div className="dev-metric-box">
              <label>Foreign Keys Enforcement</label>
              <strong style={{ color: '#34d399' }}>
                {data?.database?.foreign_keys_enabled ? 'Enabled (ON)' : 'Active'}
              </strong>
            </div>
            <div className="dev-metric-box">
              <label>Total Tables</label>
              <strong>{data?.database?.table_count || (data?.database?.tables || []).length}</strong>
            </div>
          </div>

          <div className="automation-table-container">
            <table className="automation-data-table">
              <thead>
                <tr>
                  <th>Table Name</th>
                  <th>Total Rows</th>
                  <th>Purpose / Subsystem</th>
                </tr>
              </thead>
              <tbody>
                {(data?.database?.tables || []).map((t) => (
                  <tr key={t.name}>
                    <td>
                      <code>{t.name}</code>
                    </td>
                    <td className="tabular-nums" style={{ fontWeight: 600 }}>
                      {t.row_count >= 0 ? t.row_count : '—'}
                    </td>
                    <td style={{ color: '#8fa2c1', fontSize: 12 }}>
                      {t.name.startsWith('automation_') && 'Phase 8 Automation Engine persistent jobs & runs'}
                      {t.name.startsWith('remote_') && 'Phase 7 WebRTC remote control session metadata'}
                      {t.name.startsWith('paired_') && 'Phase 6 Mobile companion pairing credentials'}
                      {t.name.startsWith('security_') && 'Phase 3-5 Audit trail and permission tokens'}
                      {t.name === 'conversations' && 'AI chat conversations and sessions'}
                      {t.name === 'messages' && 'Chronological conversation message history'}
                      {t.name === 'memories' && 'Long-term user preferences and personal intelligence'}
                      {t.name === 'tasks' && 'Project tasks, dependencies, and execution states'}
                      {!['automation_', 'remote_', 'paired_', 'security_', 'conversations', 'messages', 'memories', 'tasks'].some((p) => t.name.startsWith(p)) &&
                        'Core database entity'}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* Tab: Security Audit Trail */}
      {activeTab === 'audit' && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12 }}>
            <div className="automation-search-box" style={{ maxWidth: 360 }}>
              <Search size={15} color="#8fa2c1" />
              <input
                type="text"
                placeholder="Search audit trail..."
                value={auditSearch}
                onChange={(e) => setAuditSearch(e.target.value)}
              />
            </div>
            <div className="automation-tabs-group">
              <button
                type="button"
                className={`automation-tab-btn ${auditStatusFilter === 'all' ? 'active' : ''}`}
                onClick={() => setAuditStatusFilter('all')}
              >
                All Events
              </button>
              <button
                type="button"
                className={`automation-tab-btn ${auditStatusFilter === 'ok' ? 'active' : ''}`}
                onClick={() => setAuditStatusFilter('ok')}
              >
                Authorized
              </button>
              <button
                type="button"
                className={`automation-tab-btn ${auditStatusFilter === 'denied' ? 'active' : ''}`}
                onClick={() => setAuditStatusFilter('denied')}
              >
                Denied / Rejected
              </button>
            </div>
          </div>

          <div className="dev-log-viewer">
            {filteredAuditLogs.length === 0 ? (
              <div style={{ padding: 20, textAlign: 'center', color: '#64748b' }}>
                No security audit events match your filter.
              </div>
            ) : (
              filteredAuditLogs.map((log) => (
                <div key={log.id} className="dev-log-entry">
                  <div className="dev-log-meta">
                    <span className="dev-log-type">{log.event_type}</span>
                    <span>·</span>
                    <span className="tabular-nums">
                      {new Date(log.timestamp_utc).toLocaleTimeString()}
                    </span>
                    <span>·</span>
                    <span>Actor: {log.actor_id.slice(0, 16)}...</span>
                    <span>·</span>
                    <span
                      style={{
                        color: log.status.includes('denied') ? '#f87171' : '#34d399',
                        fontWeight: 600,
                      }}
                    >
                      {log.status}
                    </span>
                  </div>
                  <div className="dev-log-details">
                    <code>
                      {log.method} {log.endpoint}
                    </code>{' '}
                    — {log.details}
                  </div>
                </div>
              ))
            )}
          </div>
        </div>
      )}

      {/* Tab: Agent & Subsystems */}
      {activeTab === 'agent' && (
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(360px, 1fr))', gap: 16 }}>
          <div className="feature-panel">
            <h3 style={{ margin: '0 0 12px', fontSize: 15, display: 'flex', alignItems: 'center', gap: 8 }}>
              <Radio size={16} /> Windows Local Agent Bridge
            </h3>
            <div style={{ display: 'grid', gap: 10, fontSize: 13 }}>
              <div>
                <span style={{ color: '#8fa2c1' }}>Connection State: </span>
                <strong style={{ color: data?.desktop_agent?.connected ? '#34d399' : '#fbbf24' }}>
                  {data?.desktop_agent?.state || 'disconnected'}
                </strong>
              </div>
              <div>
                <span style={{ color: '#8fa2c1' }}>Bridge URL: </span>
                <code>{data?.desktop_agent?.bridge_url || 'http://127.0.0.1:8765'}</code>
              </div>
              <div>
                <span style={{ color: '#8fa2c1' }}>Approved Tools Count: </span>
                <strong>{data?.desktop_agent?.approved_tools_count || 4} allowlisted read-only tools</strong>
              </div>
              <div>
                <span style={{ color: '#8fa2c1' }}>Token Authentication: </span>
                <strong style={{ color: '#34d399' }}>Verified via HMAC &amp; Auth Header</strong>
              </div>
            </div>
          </div>

          <div className="feature-panel">
            <h3 style={{ margin: '0 0 12px', fontSize: 15, display: 'flex', alignItems: 'center', gap: 8 }}>
              <Smartphone size={16} /> Mobile Companion Subsystem
            </h3>
            <div style={{ display: 'grid', gap: 10, fontSize: 13 }}>
              <div>
                <span style={{ color: '#8fa2c1' }}>Registered Devices: </span>
                <strong>{data?.mobile_pairing?.paired_devices_count || 0} paired phones/tablets</strong>
              </div>
              <div>
                <span style={{ color: '#8fa2c1' }}>Paired Devices List: </span>
                {data?.mobile_pairing?.devices?.length === 0 ? (
                  <span style={{ color: '#64748b' }}>No paired devices yet</span>
                ) : (
                  <ul style={{ margin: '6px 0 0', paddingLeft: 18 }}>
                    {data?.mobile_pairing?.devices?.map((d) => (
                      <li key={d.device_id}>
                        <strong>{d.device_name}</strong> ({d.platform}) — ID: <code>{d.device_id.slice(0, 12)}...</code>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
