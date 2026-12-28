import React from 'react';
import { Settings, ShieldCheck, RefreshCw } from 'lucide-react';

export interface SettingsViewProps {
  settingsUrl: string;
  setSettingsUrl: (url: string) => void;
  saveApiSettings: (url: string) => void;
  settingsSaved: boolean;
  voice: any;
  wakeWord: any;
  checkHealth?: () => Promise<void> | void;
  themeMode?: 'system' | 'dark' | 'light';
  onThemeModeChange?: (mode: 'system' | 'dark' | 'light') => void;
}

export const SettingsView: React.FC<SettingsViewProps> = ({
  settingsUrl,
  setSettingsUrl,
  saveApiSettings,
  settingsSaved,
  voice,
  wakeWord,
  checkHealth,
  themeMode = 'system',
  onThemeModeChange,
}) => {
  return (
    <section className="module-page">
      <div className="eyebrow"><Settings size={15}/> CONFIGURATION</div>
      <h1>Settings</h1>
      <p className="page-description">Configure your backend connection or switch between the integrated dev server and an external FastAPI server.</p>
      <div className="feature-panel">
        <label className="settings-label" htmlFor="backend-url-input">Backend URL</label>
        <input
          id="backend-url-input"
          value={settingsUrl}
          onChange={e => setSettingsUrl(e.target.value)}
          placeholder="Leave empty for Integrated Dev Server (recommended)"
        />
        <div className="settings-actions-row">
          <button type="button" className="primary-button" onClick={() => saveApiSettings(settingsUrl)} style={{ marginTop: 0 }}>
            Save & Apply
          </button>
          <button type="button" className="secondary-button" onClick={() => saveApiSettings("")} style={{ marginTop: 0 }}>
            Reset to Integrated (Port 3000)
          </button>
          <button type="button" className="secondary-button" onClick={() => saveApiSettings("http://127.0.0.1:8000")} style={{ marginTop: 0 }}>
            Set to Local (127.0.0.1:8000)
          </button>
        </div>
        {settingsSaved && (
          <div className="chat-error" role="status" style={{ background: "#173d36", borderColor: "#2d6a5c", color: "#a6f4dc" }}>
            Backend configuration updated! Checking connection...
          </div>
        )}

        {onThemeModeChange && (
          <>
            <h3 style={{ marginTop: "24px" }}>Appearance</h3>
            <p style={{ marginTop: "-4px", marginBottom: "10px" }}>Choose how NEXORA looks. Your preference is saved locally on this device.</p>
            <div className="voice-settings-grid" style={{ textAlign: "left", marginBottom: "12px" }}>
              <div className="voice-settings-item">
                <label htmlFor="settings-theme-mode">Theme Mode</label>
                <select
                  id="settings-theme-mode"
                  value={themeMode}
                  onChange={e => onThemeModeChange(e.target.value as 'system' | 'dark' | 'light')}
                >
                  <option value="system">Follow device (System)</option>
                  <option value="dark">Dark</option>
                  <option value="light">Light</option>
                </select>
              </div>
            </div>
          </>
        )}

        <h3 style={{ marginTop: "24px" }}>Voice & Speech Settings</h3>
        <div className="voice-settings-grid" style={{ textAlign: "left", marginBottom: "16px" }}>
          <div className="voice-settings-item">
            <label htmlFor="settings-voice-device">Microphone Input Device</label>
            <select
              id="settings-voice-device"
              value={voice.settings.deviceId || ""}
              onChange={e => voice.updateSettings({ deviceId: e.target.value })}
            >
              <option value="">System Default Microphone</option>
              {(voice.audioInputDevices || []).map((d: any) => (
                <option key={d.deviceId} value={d.deviceId}>
                  {d.label}
                </option>
              ))}
            </select>
          </div>
          <div className="voice-settings-item">
            <label htmlFor="settings-voice-lang">Language / Dialect</label>
            <select
              id="settings-voice-lang"
              value={voice.settings.language}
              onChange={e => voice.updateSettings({ language: e.target.value })}
            >
              <option value="hi-IN">Hindi (India - hi-IN)</option>
              <option value="en-IN">English (India / Hinglish - en-IN)</option>
              <option value="en-US">English (United States - en-US)</option>
            </select>
          </div>
          <div className="voice-settings-item">
            <label htmlFor="settings-voice-name">Synthesized Voice</label>
            <select
              id="settings-voice-name"
              value={voice.settings.voiceName}
              onChange={e => voice.updateSettings({ voiceName: e.target.value })}
            >
              <option value="">Auto (Per-Sentence Match)</option>
              {voice.voices.map((v: any) => (
                <option key={v.name} value={v.name}>
                  {v.name} ({v.lang})
                </option>
              ))}
            </select>
          </div>
          <div className="voice-settings-item">
            <label htmlFor="settings-voice-volume">TTS Volume: <span className="tabular-nums">{Math.round(((voice.settings.volume ?? 1.0) as number) * 100)}%</span></label>
            <input
              id="settings-voice-volume"
              type="range" min="0" max="1" step="0.05"
              value={voice.settings.volume ?? 1.0}
              onChange={e => voice.updateSettings({ volume: parseFloat(e.target.value) })}
            />
          </div>
          <div className="voice-settings-item">
            <label htmlFor="settings-voice-rate">Speech Rate: <span className="tabular-nums">{voice.settings.rate}x</span></label>
            <input
              id="settings-voice-rate"
              type="range" min="0.5" max="2.0" step="0.1"
              value={voice.settings.rate}
              onChange={e => voice.updateSettings({ rate: parseFloat(e.target.value) })}
            />
          </div>
          <div className="voice-settings-item">
            <label htmlFor="settings-voice-pitch">Speech Pitch: <span className="tabular-nums">{voice.settings.pitch}</span></label>
            <input
              id="settings-voice-pitch"
              type="range" min="0.5" max="1.5" step="0.1"
              value={voice.settings.pitch}
              onChange={e => voice.updateSettings({ pitch: parseFloat(e.target.value) })}
            />
          </div>
        </div>
        <label className="voice-settings-toggle">
          <span>Auto-Speak AI Responses</span>
          <input
            type="checkbox"
            checked={voice.settings.autoSpeak}
            onChange={e => voice.updateSettings({ autoSpeak: e.target.checked })}
            style={{ width: "18px", height: "18px", accentColor: "#7062df" }}
          />
        </label>
        <label className="voice-settings-toggle">
          <span>Hands-Free Verbal Barge-In while Speaking</span>
          <input
            type="checkbox"
            checked={Boolean(voice.settings.voiceBargeIn ?? true)}
            onChange={e => voice.updateSettings({ voiceBargeIn: e.target.checked })}
            style={{ width: "18px", height: "18px", accentColor: "#7062df" }}
          />
        </label>
        <label className="voice-settings-toggle">
          <span>Auto-Send Recognized Speech to AI</span>
          <input
            type="checkbox"
            checked={voice.settings.autoSend}
            onChange={e => voice.updateSettings({ autoSend: e.target.checked })}
            style={{ width: "18px", height: "18px", accentColor: "#7062df" }}
          />
        </label>
        <label className="voice-settings-toggle">
          <span>Hands-Free Conversation Mode</span>
          <input
            type="checkbox"
            checked={voice.settings.handsFree}
            onChange={e => voice.updateSettings({ handsFree: e.target.checked })}
            style={{ width: "18px", height: "18px", accentColor: "#7062df" }}
          />
        </label>
        <label className="voice-settings-toggle">
          <span>Wake Word Detection (Opt-In)</span>
          <input
            type="checkbox"
            checked={wakeWord.settings.enabled}
            onChange={e => wakeWord.updateSettings({ enabled: e.target.checked })}
            style={{ width: "18px", height: "18px", accentColor: "#7062df" }}
          />
        </label>
        <div style={{ fontSize: "11px", color: "#ffd47e", textAlign: "left", marginTop: "-6px", marginBottom: "12px" }}>
          Acoustic-energy prototype, not trained ML recognition. Opt-in only.
        </div>

        <div className="device-row" style={{ marginTop: "20px" }}>
          <ShieldCheck size={24}/>
          <div>
            <strong>API Configuration & Security</strong>
            <small>Port 3000 is default. Gemini API keys remain secure in environment variables.</small>
          </div>
        </div>
        {checkHealth && (
          <div style={{ marginTop: "16px" }}>
            <button type="button" className="secondary-button" onClick={() => void checkHealth()}>
              <RefreshCw size={15}/> Test connection now
            </button>
          </div>
        )}
      </div>
    </section>
  );
};
