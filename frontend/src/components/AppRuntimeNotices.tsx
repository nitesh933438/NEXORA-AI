import { useEffect, useState } from "react";
import { Download, WifiOff, X } from "lucide-react";

interface InstallPromptEvent extends Event {
  prompt: () => Promise<void>;
  userChoice: Promise<{ outcome: "accepted" | "dismissed"; platform: string }>;
}

export function AppRuntimeNotices() {
  const [installEvent, setInstallEvent] = useState<InstallPromptEvent | null>(null);
  const [online, setOnline] = useState(() => navigator.onLine);
  const [dismissed, setDismissed] = useState(() => {
    try { return sessionStorage.getItem("nexora_pwa_prompt_dismissed") === "1"; }
    catch { return false; }
  });

  useEffect(() => {
    const onBeforeInstall = (event: Event) => {
      event.preventDefault();
      setInstallEvent(event as InstallPromptEvent);
    };
    const onInstalled = () => {
      setInstallEvent(null);
      setDismissed(true);
    };
    const onOnline = () => setOnline(true);
    const onOffline = () => setOnline(false);

    window.addEventListener("beforeinstallprompt", onBeforeInstall);
    window.addEventListener("appinstalled", onInstalled);
    window.addEventListener("online", onOnline);
    window.addEventListener("offline", onOffline);
    return () => {
      window.removeEventListener("beforeinstallprompt", onBeforeInstall);
      window.removeEventListener("appinstalled", onInstalled);
      window.removeEventListener("online", onOnline);
      window.removeEventListener("offline", onOffline);
    };
  }, []);

  const install = async () => {
    if (!installEvent) return;
    await installEvent.prompt();
    const choice = await installEvent.userChoice;
    if (choice.outcome === "accepted") setInstallEvent(null);
  };

  const dismiss = () => {
    setDismissed(true);
    try { sessionStorage.setItem("nexora_pwa_prompt_dismissed", "1"); }
    catch { /* session storage may be disabled */ }
  };

  return (
    <>
      {!online && (
        <div className="runtime-notice runtime-notice-offline" role="status" aria-live="polite">
          <WifiOff size={16} aria-hidden="true" />
          <span>You're offline. Saved app shell is available; AI and sync need a connection.</span>
        </div>
      )}
      {online && installEvent && !dismissed && (
        <div className="runtime-notice runtime-notice-install" role="region" aria-label="Install NEXORA AI">
          <Download size={17} aria-hidden="true" />
          <span>Install NEXORA AI for an app-like experience on this device.</span>
          <button type="button" onClick={() => void install()}>Install</button>
          <button type="button" className="runtime-notice-dismiss" onClick={dismiss} aria-label="Dismiss install prompt">
            <X size={16} />
          </button>
        </div>
      )}
    </>
  );
}
