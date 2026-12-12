import React from 'react';
import { Menu, RefreshCw, Sun, Moon, Mic, Volume2, Square } from 'lucide-react';
import type { Page } from './Sidebar';

export interface TopBarProps {
  sidebarOpen: boolean;
  setSidebarOpen: (open: boolean) => void;
  active: Page;
  agentBridge: { state: string; ui_label: string };
  go: (name: Page) => void;
  backend: string;
  backendLabel: string;
  checkHealth: () => void;
  loadAgentStatus: (probe: boolean) => void;
  theme?: 'dark' | 'light';
  toggleTheme?: () => void;
  voiceListening?: boolean;
  wakeListening?: boolean;
  voiceSpeaking?: boolean;
  emergencyLocked?: boolean;
  onStopAllVoice?: () => void;
}

export const TopBar: React.FC<TopBarProps> = ({
  setSidebarOpen,
  active,
  agentBridge,
  go,
  backend,
  backendLabel,
  checkHealth,
  loadAgentStatus,
  theme = 'dark',
  toggleTheme,
  voiceListening = false,
  wakeListening = false,
  voiceSpeaking = false,
  emergencyLocked = false,
  onStopAllVoice,
}) => {
  const showMicIndicator = !emergencyLocked && (voiceListening || wakeListening);
  const showSpeakingIndicator = !emergencyLocked && voiceSpeaking;

  return (
    <header className="topbar">
      <div className="top-left">
        <button className="menu-button" onClick={() => setSidebarOpen(true)} aria-label="Open menu"><Menu size={21}/></button>
        <div className="breadcrumb">Workspace <span>/</span> {active}</div>
      </div>
      <div className="top-actions">
        {(showMicIndicator || showSpeakingIndicator) && (
          <div
            className={`voice-topbar-indicator ${showMicIndicator ? 'recording' : 'speaking'}`}
            role="status"
            aria-live="polite"
          >
            <button
              type="button"
              className="voice-topbar-status-btn"
              onClick={() => go("Voice Assistant")}
              title={voiceListening ? "Microphone actively capturing dictation" : wakeListening ? "Wake word listening enabled (opt-in)" : "NEXORA speaking"}
            >
              {showMicIndicator ? <Mic size={13} /> : <Volume2 size={13} />}
              <span>
                {voiceListening
                  ? "MIC ACTIVE"
                  : wakeListening
                  ? "WAKE STANDBY"
                  : "SPEAKING"}
              </span>
            </button>
            {onStopAllVoice && (
              <button
                type="button"
                className="voice-topbar-stop-btn"
                onClick={onStopAllVoice}
                aria-label="Stop all voice activity"
                title="Immediately stop microphone and speech"
              >
                <Square size={11} /> Stop
              </button>
            )}
          </div>
        )}
        <button
          type="button"
          className={`agent-top-pill agent-state-${agentBridge.state}`}
          onClick={() => go("My Devices")}
          title="Open Windows Local Agent Bridge status"
        >
          <span className="agent-dot"/>
          {agentBridge.ui_label}
        </button>
        <div className={`connection backend-${backend}`}><span/>Backend {backendLabel}</div>
        {toggleTheme && (
          <button
            type="button"
            className="icon-button"
            aria-label={`Switch to ${theme === 'dark' ? 'light' : 'dark'} mode`}
            title={`Switch to ${theme === 'dark' ? 'light' : 'dark'} mode`}
            onClick={toggleTheme}
          >
            {theme === 'dark' ? <Sun size={17}/> : <Moon size={17}/>}
          </button>
        )}
        <button className="icon-button" aria-label="Refresh status" onClick={() => { void checkHealth(); void loadAgentStatus(true); }}><RefreshCw size={17}/></button>
        <div className="avatar small-avatar">N</div>
      </div>
    </header>
  );
};

