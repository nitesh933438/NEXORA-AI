import React, { useEffect, useState } from 'react';
import { Download, Smartphone, Wifi, WifiOff, CheckCircle2 } from 'lucide-react';

interface BeforeInstallPromptEvent extends Event {
  prompt: () => Promise<void>;
  userChoice: Promise<{ outcome: 'accepted' | 'dismissed'; platform: string }>;
}

export interface PWAInstallButtonProps {
  compact?: boolean;
}

export const PWAInstallButton: React.FC<PWAInstallButtonProps> = ({ compact = false }) => {
  const [deferredPrompt, setDeferredPrompt] = useState<BeforeInstallPromptEvent | null>(null);
  const [isInstalled, setIsInstalled] = useState<boolean>(false);
  const [isOnline, setIsOnline] = useState<boolean>(
    typeof navigator !== 'undefined' ? navigator.onLine : true
  );
  const [installNote, setInstallNote] = useState<string>('');

  const isIos =
    typeof navigator !== 'undefined' &&
    /iphone|ipad|ipod/i.test(navigator.userAgent || '');

  useEffect(() => {
    const checkStandalone = () => {
      const standaloneMedia =
        typeof window !== 'undefined' &&
        window.matchMedia?.('(display-mode: standalone)').matches;
      const iosStandalone =
        typeof navigator !== 'undefined' && Boolean((navigator as any).standalone);
      setIsInstalled(Boolean(standaloneMedia || iosStandalone));
    };
    checkStandalone();

    const onBeforeInstall = (e: Event) => {
      e.preventDefault();
      setDeferredPrompt(e as BeforeInstallPromptEvent);
    };
    const onAppInstalled = () => {
      setIsInstalled(true);
      setDeferredPrompt(null);
      setInstallNote('NEXORA Companion installed as a standalone PWA.');
    };
    const onOnline = () => setIsOnline(true);
    const onOffline = () => setIsOnline(false);

    window.addEventListener('beforeinstallprompt', onBeforeInstall);
    window.addEventListener('appinstalled', onAppInstalled);
    window.addEventListener('online', onOnline);
    window.addEventListener('offline', onOffline);

    return () => {
      window.removeEventListener('beforeinstallprompt', onBeforeInstall);
      window.removeEventListener('appinstalled', onAppInstalled);
      window.removeEventListener('online', onOnline);
      window.removeEventListener('offline', onOffline);
    };
  }, []);

  const handleInstallClick = async () => {
    if (!deferredPrompt) {
      if (isIos) {
        setInstallNote('On iOS Safari, tap the Share button and choose "Add to Home Screen".');
      } else {
        setInstallNote(
          'Browser install prompt is available over HTTPS (or localhost) in supported Chromium browsers, or via your browser menu ("Install App").'
        );
      }
      return;
    }
    try {
      await deferredPrompt.prompt();
      const choice = await deferredPrompt.userChoice;
      if (choice.outcome === 'accepted') {
        setInstallNote('Installation accepted.');
      } else {
        setInstallNote('Installation dismissed.');
      }
      setDeferredPrompt(null);
    } catch {
      setInstallNote('Unable to open native install prompt in this browser context.');
    }
  };

  return (
    <div className={`p6-pwa-bar ${compact ? 'compact' : ''}`}>
      <div className="p6-pwa-meta">
        <span className={`status-pill ${isOnline ? 'good' : 'bad'}`}>
          {isOnline ? <Wifi size={12} /> : <WifiOff size={12} />}{' '}
          {isOnline ? 'Network Online' : 'Offline Mode (App Shell Cached)'}
        </span>

        {isInstalled ? (
          <span className="status-pill good">
            <CheckCircle2 size={12} /> Installed PWA
          </span>
        ) : (
          <button
            type="button"
            className="secondary-button tiny-btn"
            onClick={() => void handleInstallClick()}
          >
            {deferredPrompt ? <Download size={13} /> : <Smartphone size={13} />}
            {deferredPrompt ? 'Install Companion PWA' : isIos ? 'iOS Home Screen Guide' : 'Install App Info'}
          </button>
        )}
      </div>

      {installNote && <small className="p6-pwa-note">{installNote}</small>}
    </div>
  );
};
