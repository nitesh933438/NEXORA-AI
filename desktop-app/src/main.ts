import { app, BrowserWindow, ipcMain, Notification, shell, Tray, Menu, nativeImage, session, systemPreferences } from 'electron';
import { spawn, ChildProcess } from 'child_process';
import * as path from 'path';
import * as http from 'http';
import * as fs from 'fs';
import {
  CrashTracker,
  isCurrentBackendProcess,
  isTrustedIpcRequest,
  evaluateMediaPermissionRequest,
  isAllowedAppNavigation,
  isSafeExternalHttpUrl,
  resolveBackendLaunchConfig,
  rotateLogFileIfNeeded,
  validateDesktopNotificationPayload,
} from './security.js';

let mainWindow: BrowserWindow | null = null;
let backendProcess: ChildProcess | null = null;
let tray: Tray | null = null;
let isQuitting = false;
const activeDesktopNotifications = new Map<string, Notification>();

const BACKEND_PORT = 8000;
const BACKEND_ORIGIN = `http://127.0.0.1:${BACKEND_PORT}`;
const BACKEND_HEALTH_URL = `${BACKEND_ORIGIN}/health`;
const crashTracker = new CrashTracker(5, 60_000);

// Enforce single-instance lock
const gotTheLock = app.requestSingleInstanceLock();
if (!gotTheLock) {
  app.quit();
} else {
  app.on('second-instance', () => {
    if (mainWindow) {
      if (mainWindow.isMinimized()) mainWindow.restore();
      mainWindow.focus();
    }
  });
}

function ensureUserDataDirectory(): string {
  const userDataDir = app.getPath('userData');
  const dbDir = path.join(userDataDir, 'database');
  const logsDir = path.join(userDataDir, 'logs');

  if (!fs.existsSync(dbDir)) fs.mkdirSync(dbDir, { recursive: true });
  if (!fs.existsSync(logsDir)) fs.mkdirSync(logsDir, { recursive: true });

  const firstRunMarker = path.join(userDataDir, '.first_run_completed');
  if (!fs.existsSync(firstRunMarker)) {
    console.log('NEXORA AI: First-run setup initialized user data directory at', userDataDir);
    fs.writeFileSync(firstRunMarker, new Date().toISOString(), 'utf-8');
  }

  return userDataDir;
}

function startBackendProcess() {
  if (backendProcess) return;

  const userDataDir = ensureUserDataDirectory();
  const logFile = path.join(userDataDir, 'logs', 'backend.log');
  rotateLogFileIfNeeded(logFile);
  const logStream = fs.createWriteStream(logFile, { flags: 'a' });

  const launchConfig = resolveBackendLaunchConfig({
    isPackaged: app.isPackaged,
    resourcesPath: process.resourcesPath,
    devRootDir: path.resolve(__dirname, '../../../'),
    userDataDir,
    platform: process.platform,
    port: BACKEND_PORT,
  });

  console.log(`Starting NEXORA backend (${launchConfig.mode}): ${launchConfig.command}`);

  const child = spawn(launchConfig.command, launchConfig.args, {
    cwd: launchConfig.cwd,
    env: {
      ...process.env,
      ...launchConfig.env,
    },
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  backendProcess = child;

  child.stdout?.on('data', (data) => {
    logStream.write(data.toString());
  });

  child.stderr?.on('data', (data) => {
    logStream.write(data.toString());
  });

  child.on('error', (err) => {
    logStream.write(`[Backend Spawn Error]: ${err.message}\n`);
  });

  child.on('exit', (code, signal) => {
    console.log(`Backend process exited with code ${code} and signal ${signal}`);
    logStream.end();

    // Ignore stale child events after an intentional restart replaced this process.
    if (!isCurrentBackendProcess(backendProcess, child)) return;
    backendProcess = null;

    if (!isQuitting) {
      if (crashTracker.recordCrashAndCanRestart()) {
        setTimeout(() => {
          if (!isQuitting) startBackendProcess();
        }, 3000);
      } else {
        console.error('NEXORA backend exceeded maximum crash restart limit within 60 seconds; auto-restart halted.');
        mainWindow?.webContents.send('nexora:backend-status-changed', {
          status: 'crashed',
          port: BACKEND_PORT,
        });
      }
    }
  });
}

let backendStopPromise: Promise<void> | null = null;

function waitForBackendProcessExit(child: ChildProcess, timeoutMs = 10_000): Promise<void> {
  if (child.exitCode !== null || child.signalCode !== null) return Promise.resolve();

  return new Promise((resolve, reject) => {
    let settled = false;
    let gracefulTimeout: NodeJS.Timeout | undefined;
    let forcedTimeout: NodeJS.Timeout | undefined;
    const cleanup = () => {
      if (gracefulTimeout) clearTimeout(gracefulTimeout);
      if (forcedTimeout) clearTimeout(forcedTimeout);
      child.removeListener('exit', onExit);
      child.removeListener('error', onError);
    };
    const finish = (error?: Error) => {
      if (settled) return;
      settled = true;
      cleanup();
      if (error) reject(error);
      else resolve();
    };
    const hasExited = () => child.exitCode !== null || child.signalCode !== null;
    const onExit = () => finish();
    const onError = (error: Error) => {
      if (hasExited()) finish();
      else finish(new Error(`Backend process emitted an error before confirmed exit: ${error.message}`));
    };

    gracefulTimeout = setTimeout(() => {
      if (hasExited()) {
        finish();
        return;
      }
      console.warn('Backend did not exit after graceful termination; forcing process termination.');
      try {
        const killRequested = child.kill('SIGKILL');
        if (!killRequested && !hasExited()) {
          finish(new Error('Unable to force-stop backend process; exit was not confirmed.'));
          return;
        }
      } catch (error) {
        finish(new Error(`Unable to force-stop backend process: ${String(error)}`));
        return;
      }

      if (hasExited()) {
        finish();
        return;
      }
      // A kill request is not proof of termination. Keep waiting before allowing restart.
      forcedTimeout = setTimeout(() => {
        if (hasExited()) finish();
        else finish(new Error('Backend process did not exit after forced termination; restart must remain blocked.'));
      }, 5_000);
    }, timeoutMs);

    child.once('exit', onExit);
    child.once('error', onError);
    // Close the race where the child exits between the initial state check and listener setup.
    if (hasExited()) finish();
  });
}

async function stopBackendProcess(): Promise<void> {
  if (backendStopPromise) return backendStopPromise;

  const child = backendProcess;
  if (!child) return;

  // Detach supervision before termination so an intentional exit cannot trigger crash recovery.
  backendProcess = null;
  backendStopPromise = (async () => {
    console.log('Stopping FastAPI backend...');
    if (process.platform === 'win32' && child.pid) {
      await new Promise<void>((resolve, reject) => {
        const killer = spawn('taskkill', ['/pid', String(child.pid), '/f', '/t'], { windowsHide: true });
        killer.once('error', reject);
        killer.once('close', (code) => {
          if (code === 0 || child.exitCode !== null || child.signalCode !== null) resolve();
          else reject(new Error(`taskkill exited with code ${code}`));
        });
      });
    } else if (child.exitCode === null && child.signalCode === null) {
      child.kill('SIGTERM');
    }

    await waitForBackendProcessExit(child);
  })();

  try {
    await backendStopPromise;
  } finally {
    backendStopPromise = null;
  }
}

async function checkBackendHealth(): Promise<boolean> {
  return new Promise((resolve) => {
    const req = http.get(BACKEND_HEALTH_URL, (res) => {
      resolve(res.statusCode === 200);
      res.resume();
    });
    req.on('error', () => resolve(false));
    req.setTimeout(2000, () => {
      req.destroy();
      resolve(false);
    });
  });
}

async function waitForBackend(maxAttempts = 20): Promise<boolean> {
  for (let i = 0; i < maxAttempts; i++) {
    if (await checkBackendHealth()) {
      crashTracker.reset();
      return true;
    }
    await new Promise((r) => setTimeout(r, 1000));
  }
  return false;
}

function createWindow() {
  mainWindow = new BrowserWindow({
    width: 1280,
    height: 800,
    minWidth: 900,
    minHeight: 600,
    title: 'NEXORA AI',
    backgroundColor: '#0f172a',
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });

  const devUrl = process.env.VITE_DEV_SERVER_URL || 'http://localhost:3000';
  let devOrigin = 'http://localhost:3000';
  try {
    devOrigin = new URL(devUrl).origin;
  } catch {
    devOrigin = 'http://localhost:3000';
  }

  if (app.isPackaged) {
    // Serve the bundled React/Vite UI from the backend's same-origin SPA route.
    // The backend root (/) is a JSON health response; /app serves frontend/dist/index.html.
    // Same-origin loading also keeps authenticated API calls and microphone permissions
    // inside the trusted local backend origin instead of an opaque file:// origin.
    mainWindow.loadURL(`${BACKEND_ORIGIN}/app`).catch((error) => {
      console.error('Failed to load bundled NEXORA dashboard from local backend:', error);
    });
  } else {
    mainWindow.loadURL(devUrl).catch(() => {
      const indexPath = path.join(__dirname, '../../../frontend/dist/index.html');
      mainWindow?.loadFile(indexPath);
    });
  }

  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    if (isSafeExternalHttpUrl(url)) {
      void shell.openExternal(url);
    }
    return { action: 'deny' };
  });

  mainWindow.webContents.on('will-navigate', (event, navigationUrl) => {
    if (
      !isAllowedAppNavigation(navigationUrl, {
        isPackaged: app.isPackaged,
        devOrigin,
        backendOrigin: BACKEND_ORIGIN,
      })
    ) {
      event.preventDefault();
      if (isSafeExternalHttpUrl(navigationUrl)) {
        void shell.openExternal(navigationUrl);
      }
    }
  });

  mainWindow.on('hide', () => {
    mainWindow?.webContents.send('nexora:window-visibility-changed', { visible: false });
  });

  mainWindow.on('minimize', () => {
    mainWindow?.webContents.send('nexora:window-visibility-changed', { visible: false });
  });

  mainWindow.on('show', () => {
    mainWindow?.webContents.send('nexora:window-visibility-changed', { visible: true });
  });

  mainWindow.on('restore', () => {
    mainWindow?.webContents.send('nexora:window-visibility-changed', { visible: true });
  });

  mainWindow.on('close', (event) => {
    if (!isQuitting) {
      event.preventDefault();
      mainWindow?.hide();
    }
  });

  mainWindow.on('closed', () => {
    mainWindow = null;
  });
}

function createTray() {
  try {
    const iconPath = path.join(__dirname, '../../assets/icon.ico');
    const image = nativeImage.createFromPath(iconPath);
    tray = new Tray(image.isEmpty() ? nativeImage.createEmpty() : image);

    const contextMenu = Menu.buildFromTemplate([
      { label: 'Open NEXORA AI', click: () => mainWindow?.show() },
      { type: 'separator' },
      {
        label: 'Quit',
        click: () => {
          isQuitting = true;
          app.quit();
        },
      },
    ]);

    tray.setToolTip('NEXORA AI Desktop');
    tray.setContextMenu(contextMenu);
    tray.on('click', () => mainWindow?.show());
  } catch (e) {
    console.log('Tray creation skipped (icon asset missing):', e);
  }
}


function isTrustedIpcEvent(event: { sender: Electron.WebContents; senderFrame: Electron.WebFrameMain | null }): boolean {
  const devUrl = process.env.VITE_DEV_SERVER_URL || 'http://localhost:3000';
  let devOrigin = 'http://localhost:3000';
  try {
    devOrigin = new URL(devUrl).origin;
  } catch {
    // Keep the explicit localhost development origin.
  }
  return isTrustedIpcRequest({
    senderIsMainWindow: event.sender === mainWindow?.webContents,
    isMainFrame: Boolean(event.senderFrame && event.senderFrame === event.sender.mainFrame),
    frameUrl: event.senderFrame?.url || '',
    isPackaged: app.isPackaged,
    devOrigin,
    backendOrigin: BACKEND_ORIGIN,
  });
}

ipcMain.handle('nexora:backend-status', async (event) => {
  if (!isTrustedIpcEvent(event)) throw new Error('Unauthorized IPC sender');
  const healthy = await checkBackendHealth();
  return {
    status: healthy ? 'healthy' : 'unhealthy',
    port: BACKEND_PORT,
    isPackaged: app.isPackaged,
    userDataDir: app.getPath('userData'),
  };
});

ipcMain.handle('nexora:restart-backend', async (event) => {
  if (!isTrustedIpcEvent(event)) throw new Error('Unauthorized IPC sender');
  crashTracker.reset();
  try {
    await stopBackendProcess();
  } catch (error) {
    console.error('Backend restart aborted because the previous process could not be stopped:', error);
    return false;
  }
  if (isQuitting) return false;
  startBackendProcess();
  return await waitForBackend();
});

ipcMain.handle('nexora:get-app-version', (event) => {
  if (!isTrustedIpcEvent(event)) throw new Error('Unauthorized IPC sender');
  return app.getVersion();
});

ipcMain.handle('nexora:open-external-url', async (event, url: unknown) => {
  if (!isTrustedIpcEvent(event)) throw new Error('Unauthorized IPC sender');
  if (isSafeExternalHttpUrl(url)) {
    await shell.openExternal((url as string).trim());
    return true;
  }
  throw new Error('Invalid or non-HTTP URL');
});

ipcMain.handle('nexora:get-mic-permission-status', (event) => {
  if (!isTrustedIpcEvent(event)) throw new Error('Unauthorized IPC sender');
  try {
    if (typeof systemPreferences?.getMediaAccessStatus === 'function') {
      const status = systemPreferences.getMediaAccessStatus('microphone');
      return { status, platform: process.platform };
    }
  } catch {
    // Fallback on Linux/unsupported platforms
  }
  return { status: 'unknown', platform: process.platform };
});

ipcMain.handle('nexora:show-desktop-notification', (event, rawPayload: unknown) => {
  if (!isTrustedIpcEvent(event)) throw new Error('Unauthorized IPC sender');
  const checked = validateDesktopNotificationPayload(rawPayload);
  if (!checked.valid) {
    return { delivered: false, status: 'invalid_payload', reason: checked.reason };
  }
  if (typeof Notification?.isSupported === 'function' && !Notification.isSupported()) {
    return { delivered: false, status: 'unsupported_os_notifications' };
  }
  const { notificationId, title, body, priority, silent } = checked.payload;
  const existing = activeDesktopNotifications.get(notificationId);
  if (existing) {
    try {
      existing.close();
    } catch {
      // ignore
    }
  }
  const notif = new Notification({
    title,
    body,
    silent,
    urgency: priority === 'urgent' ? 'critical' : priority === 'low' ? 'low' : 'normal',
  });
  activeDesktopNotifications.set(notificationId, notif);
  notif.on('close', () => {
    activeDesktopNotifications.delete(notificationId);
  });
  notif.on('click', () => {
    activeDesktopNotifications.delete(notificationId);
    if (mainWindow) {
      if (mainWindow.isMinimized()) mainWindow.restore();
      mainWindow.show();
      mainWindow.focus();
    }
  });
  notif.show();
  return { delivered: true, status: 'delivered_desktop', notificationId };
});

ipcMain.handle('nexora:cancel-desktop-notification', (event, rawId: unknown) => {
  if (!isTrustedIpcEvent(event)) throw new Error('Unauthorized IPC sender');
  const id = typeof rawId === 'string' ? rawId.trim() : '';
  if (!id) {
    return { cancelled: false, reason: 'notificationId is required' };
  }
  const active = activeDesktopNotifications.get(id);
  if (active) {
    try {
      active.close();
    } catch {
      // ignore
    }
    activeDesktopNotifications.delete(id);
    return { cancelled: true, notificationId: id };
  }
  return { cancelled: false, notificationId: id, reason: 'not_active' };
});

ipcMain.on('nexora:window-minimize', (event) => { if (isTrustedIpcEvent(event)) mainWindow?.minimize(); });
ipcMain.on('nexora:window-maximize', (event) => {
  if (!isTrustedIpcEvent(event)) return;
  if (mainWindow?.isMaximized()) mainWindow.unmaximize();
  else mainWindow?.maximize();
});
ipcMain.on('nexora:window-close', (event) => { if (isTrustedIpcEvent(event)) mainWindow?.hide(); });

app.whenReady().then(async () => {
  const devUrl = process.env.VITE_DEV_SERVER_URL || 'http://localhost:3000';
  let devOrigin = 'http://localhost:3000';
  try {
    devOrigin = new URL(devUrl).origin;
  } catch {
    devOrigin = 'http://localhost:3000';
  }

  session.defaultSession.setPermissionCheckHandler((_webContents, permission, requestingOrigin, details) => {
    return evaluateMediaPermissionRequest({
      permission,
      requestingUrl: details?.requestingUrl || requestingOrigin,
      isMainFrame: details?.isMainFrame,
      isPackaged: app.isPackaged,
      devOrigin,
      backendOrigin: BACKEND_ORIGIN,
    });
  });

  session.defaultSession.setPermissionRequestHandler((_webContents, permission, callback, details) => {
    // Electron explicitly supplies the requesting frame URL; never trust the
    // top-level WebContents URL for a permission request originating in a subframe.
    const requestingUrl = details?.requestingUrl || '';
    const allowed = evaluateMediaPermissionRequest({
      permission,
      requestingUrl,
      isMainFrame: details?.isMainFrame,
      isPackaged: app.isPackaged,
      devOrigin,
      backendOrigin: BACKEND_ORIGIN,
    });
    callback(allowed);
  });

  ensureUserDataDirectory();
  startBackendProcess();
  await waitForBackend();
  createWindow();
  createTray();
});

app.on('window-all-closed', () => {
  if (process.platform !== 'darwin') {
    // Keep running in tray until explicitly quit
  }
});

let isQuitFinalizing = false;

app.on('before-quit', (event) => {
  isQuitting = true;
  if (tray) tray.destroy();

  if (isQuitFinalizing) return;
  event.preventDefault();
  void stopBackendProcess()
    .catch((error) => console.error('Backend shutdown did not complete cleanly:', error))
    .finally(() => {
      isQuitFinalizing = true;
      app.quit();
    });
});
