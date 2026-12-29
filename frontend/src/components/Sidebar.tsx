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
        <nav className="sidebar-navigation" aria-label="Workspace navigation">
          {([
            { title: "HOME", names: ["Overview", "Daily Assistant"] },
            { title: "INTELLIGENCE", names: ["AI Chat", "Voice Assistant", "Memory"] },
            { title: "PRODUCTIVITY", names: ["Tasks & Workflows", "Automation"] },
            { title: "DEVICES", names: ["My Devices", "Mobile Companion"] },
            { title: "ADVANCED", names: ["Developer Mode"] },
            { title: "PREFERENCES", names: ["Settings"] },
          ] as const).map((group) => {
            const items = pages.filter(({ name }) => (group.names as readonly string[]).includes(name));
            if (!items.length) return null;
            return (
              <section className="sidebar-nav-group" key={group.title} aria-label={group.title}>
                <div className="workspace-label">{group.title}</div>
                {items.map(({ name, icon: Icon }) => (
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
              </section>
            );
          })}
        </nav>
        <div className="sidebar-bottom">
          <div className="secure-card">
            <ShieldCheck size={20} aria-hidden="true"/>
            <div><strong>Local workspace</strong><small>Protected local workspace</small></div>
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
