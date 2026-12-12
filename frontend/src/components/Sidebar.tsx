import React from 'react';
import { BrainCircuit, ShieldCheck, Settings, X } from 'lucide-react';

export type Page = "Overview" | "Daily Assistant" | "AI Chat" | "Tasks & Workflows" | "Voice Assistant" | "My Devices" | "Mobile Companion" | "Automation" | "Developer Mode" | "Memory" | "Settings";

export interface SidebarProps {
  sidebarOpen: boolean;
  setSidebarOpen: (open: boolean) => void;
  active: Page;
  go: (name: Page) => void;
  pages: Array<{ name: Page; icon: any }>;
}

export const Sidebar: React.FC<SidebarProps> = ({
  sidebarOpen,
  setSidebarOpen,
  active,
  go,
  pages,
}) => {
  return (
    <>
      <aside
        className={`sidebar ${sidebarOpen ? "sidebar-open" : ""}`}
        aria-label="Primary sidebar"
      >
        <div className="brand">
          <div className="brand-icon" aria-hidden="true"><BrainCircuit size={25}/></div>
          <div><h2>NEXORA<span> AI</span></h2><small>PERSONAL INTELLIGENCE</small></div>
          <button
            type="button"
            className="mobile-close"
            onClick={() => setSidebarOpen(false)}
            aria-label="Close sidebar"
          >
            <X size={20}/>
          </button>
        </div>
        <div className="workspace-label" id="workspace-nav-heading">WORKSPACE</div>
        <nav aria-labelledby="workspace-nav-heading">
          {pages.map(({ name, icon: Icon }) => (
            <button
              key={name}
              type="button"
              className={`nav-item ${active === name ? "active" : ""}`}
              onClick={() => go(name)}
              aria-current={active === name ? "page" : undefined}
            >
              <Icon size={19} aria-hidden="true"/><span>{name}</span>
            </button>
          ))}
        </nav>
        <div className="sidebar-bottom">
          <div className="secure-card">
            <ShieldCheck size={20} aria-hidden="true"/>
            <div><strong>Local workspace</strong><small>Port 3000 Active</small></div>
          </div>
          <div className="profile">
            <div className="avatar" aria-hidden="true">N</div>
            <div><strong>My Workspace</strong><small>Personal account</small></div>
            <Settings size={17} aria-hidden="true"/>
          </div>
        </div>
      </aside>
      {sidebarOpen && (
        <div
          className="mobile-overlay"
          onClick={() => setSidebarOpen(false)}
          aria-hidden="true"
        />
      )}
    </>
  );
};
