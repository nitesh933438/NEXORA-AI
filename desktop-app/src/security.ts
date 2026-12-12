import * as fs from 'fs';
import * as path from 'path';

export const ALLOWED_INVOKE_CHANNELS: readonly string[] = [
  'nexora:backend-status',
  'nexora:restart-backend',
  'nexora:get-app-version',
  'nexora:open-external-url',
  'nexora:get-mic-permission-status',
  'nexora:show-desktop-notification',
  'nexora:cancel-desktop-notification',
];

export const ALLOWED_SEND_CHANNELS: readonly string[] = [
  'nexora:window-minimize',
  'nexora:window-maximize',
  'nexora:window-close',
];

export const ALLOWED_EVENT_CHANNELS: readonly string[] = [
  'nexora:backend-status-changed',
  'nexora:window-visibility-changed',
];

export function isAllowedInvokeChannel(channel: string): boolean {
  return typeof channel === 'string' && ALLOWED_INVOKE_CHANNELS.includes(channel);
}

export function isAllowedSendChannel(channel: string): boolean {
  return typeof channel === 'string' && ALLOWED_SEND_CHANNELS.includes(channel);
}

export function isAllowedEventChannel(channel: string): boolean {
  return typeof channel === 'string' && ALLOWED_EVENT_CHANNELS.includes(channel);
}

export function isSafeExternalHttpUrl(rawUrl: unknown): boolean {
  if (typeof rawUrl !== 'string') return false;
  const trimmed = rawUrl.trim();
  if (!trimmed) return false;
  try {
    const parsed = new URL(trimmed);
    return (parsed.protocol === 'https:' || parsed.protocol === 'http:') && Boolean(parsed.hostname);
  } catch {
    return false;
  }
}

export function isAllowedAppNavigation(
  navigationUrl: string,
  options: {
    isPackaged: boolean;
    devOrigin?: string;
    backendOrigin?: string;
  }
): boolean {
  const devOrigin = options.devOrigin ?? 'http://localhost:3000';
  const backendOrigin = options.backendOrigin ?? 'http://127.0.0.1:8000';
  try {
    const parsed = new URL(navigationUrl);
    if (options.isPackaged) {
      if (parsed.origin === backendOrigin) return true;
      if (parsed.protocol === 'file:' && parsed.pathname.endsWith('index.html')) return true;
      return false;
    }
    return parsed.origin === devOrigin || parsed.origin === backendOrigin;
  } catch {
    return false;
  }
}

export function evaluateMediaPermissionRequest(options: {
  permission: string;
  requestingUrl: string;
  isMainFrame?: boolean;
  isPackaged: boolean;
  devOrigin?: string;
  backendOrigin?: string;
}): boolean {
  const perm = typeof options.permission === 'string' ? options.permission.trim() : '';
  if (perm !== 'media' && perm !== 'audioCapture' && perm !== 'notifications') {
    return false;
  }
  // Explicit subframe requests are denied even when embedded by a trusted app page.
  if (options.isMainFrame === false) return false;
  if (!options.requestingUrl) return false;
  return isAllowedAppNavigation(options.requestingUrl, {
    isPackaged: options.isPackaged,
    devOrigin: options.devOrigin,
    backendOrigin: options.backendOrigin,
  });
}

export interface ValidatedDesktopNotificationPayload {
  notificationId: string;
  title: string;
  body: string;
  priority: 'low' | 'normal' | 'high' | 'urgent';
  silent: boolean;
}

export function validateDesktopNotificationPayload(
  raw: unknown
): { valid: true; payload: ValidatedDesktopNotificationPayload } | { valid: false; reason: string } {
  if (!raw || typeof raw !== 'object') {
    return { valid: false, reason: 'Notification payload must be an object.' };
  }
  const obj = raw as Record<string, unknown>;
  const rawId = typeof obj.notificationId === 'string' ? obj.notificationId.trim() : '';
  const rawTitle = typeof obj.title === 'string' ? obj.title : '';
  const rawBody = typeof obj.body === 'string' ? obj.body : '';
  const rawPrio = typeof obj.priority === 'string' ? obj.priority.trim().toLowerCase() : 'normal';

  const sanitizeText = (input: string, maxLen: number): string =>
    input
      .replace(/[\x00-\x08\x0B\x0C\x0E-\x1F\x7F]/g, '')
      .replace(/<[^>]*>/g, '')
      .trim()
      .slice(0, maxLen);

  const cleanTitle = sanitizeText(rawTitle, 200);
  const cleanBody = sanitizeText(rawBody, 600);
  if (!cleanTitle) {
    return { valid: false, reason: 'Notification title is required.' };
  }
  const cleanId = (rawId || `notif-${Date.now()}`).replace(/[^A-Za-z0-9._:-]/g, '').slice(0, 120);
  const priority: 'low' | 'normal' | 'high' | 'urgent' =
    rawPrio === 'low' || rawPrio === 'high' || rawPrio === 'urgent' ? rawPrio : 'normal';

  return {
    valid: true,
    payload: {
      notificationId: cleanId || `notif-${Date.now()}`,
      title: cleanTitle,
      body: cleanBody,
      priority,
      silent: Boolean(obj.silent) || priority === 'low',
    },
  };
}

export interface BackendLaunchConfig {
  command: string;
  args: string[];
  cwd: string;
  mode: 'packaged-executable' | 'packaged-python-fallback' | 'development';
  env: Record<string, string>;
}

export function resolveBackendLaunchConfig(options: {
  isPackaged: boolean;
  resourcesPath: string;
  devRootDir: string;
  userDataDir: string;
  platform: NodeJS.Platform;
  port: number;
  existsSync?: (p: string) => boolean;
}): BackendLaunchConfig {
  const exists = options.existsSync ?? fs.existsSync;
  const pythonCmd = options.platform === 'win32' ? 'python' : 'python3';
  const exeName = options.platform === 'win32' ? 'nexora_backend.exe' : 'nexora_backend';
  const dbPath = path.join(options.userDataDir, 'database', 'nexora.db');
  const logDir = path.join(options.userDataDir, 'logs');

  const baseEnv: Record<string, string> = {
    NEXORA_ALLOW_LAN_BIND: 'false',
    NEXORA_HOST: '127.0.0.1',
    NEXORA_PORT: String(options.port),
    NEXORA_DATA_DIR: options.userDataDir,
    NEXORA_DB_PATH: dbPath,
    NEXORA_LOG_DIR: logDir,
    NEXORA_SERVE_FRONTEND: 'true',
  };

  if (options.isPackaged) {
    const frontendDist = path.join(options.resourcesPath, 'frontend', 'dist');
    baseEnv.NEXORA_FRONTEND_DIST = frontendDist;

    const bundledExePath = path.join(options.resourcesPath, 'dist-backend', exeName);
    const altBundledExePath = path.join(options.resourcesPath, 'backend', exeName);

    if (exists(bundledExePath)) {
      return {
        command: bundledExePath,
        args: [],
        cwd: options.resourcesPath,
        mode: 'packaged-executable',
        env: baseEnv,
      };
    }

    if (exists(altBundledExePath)) {
      return {
        command: altBundledExePath,
        args: [],
        cwd: options.resourcesPath,
        mode: 'packaged-executable',
        env: baseEnv,
      };
    }

    const backendModuleDir = path.join(options.resourcesPath, 'backend');
    return {
      command: pythonCmd,
      args: [path.join(backendModuleDir, 'run_production.py')],
      cwd: backendModuleDir,
      mode: 'packaged-python-fallback',
      env: {
        ...baseEnv,
        PYTHONPATH: backendModuleDir,
      },
    };
  }

  return {
    command: pythonCmd,
    args: [
      '-m',
      'uvicorn',
      'backend.app.main:app',
      '--host',
      '127.0.0.1',
      '--port',
      String(options.port),
    ],
    cwd: options.devRootDir,
    mode: 'development',
    env: {
      ...baseEnv,
      NEXORA_FRONTEND_DIST: path.join(options.devRootDir, 'frontend', 'dist'),
    },
  };
}

export function rotateLogFileIfNeeded(logPath: string, maxBytes = 5 * 1024 * 1024): boolean {
  try {
    if (!fs.existsSync(logPath)) return false;
    const stats = fs.statSync(logPath);
    if (stats.size < maxBytes) return false;
    const rotatedPath = `${logPath}.1`;
    if (fs.existsSync(rotatedPath)) {
      fs.unlinkSync(rotatedPath);
    }
    fs.renameSync(logPath, rotatedPath);
    return true;
  } catch {
    return false;
  }
}

export class CrashTracker {
  private readonly timestamps: number[] = [];

  constructor(
    private readonly maxCrashes: number = 5,
    private readonly windowMs: number = 60_000
  ) {}

  recordCrashAndCanRestart(nowMs: number = Date.now()): boolean {
    const cutoff = nowMs - this.windowMs;
    while (this.timestamps.length > 0 && this.timestamps[0] < cutoff) {
      this.timestamps.shift();
    }
    this.timestamps.push(nowMs);
    return this.timestamps.length <= this.maxCrashes;
  }

  reset(): void {
    this.timestamps.length = 0;
  }
}

export interface PackagingAuditFinding {
  relativePath: string;
  reason: string;
}

export interface PackagingAuditResult {
  passed: boolean;
  scannedFiles: number;
  findings: PackagingAuditFinding[];
}

const FORBIDDEN_PACKAGED_EXTENSIONS = new Set([
  '.key',
  '.pem',
  '.p12',
  '.pfx',
  '.jks',
  '.keystore',
  '.kdbx',
  '.ppk',
  '.ovpn',
  '.csr',
  '.der',
]);

const FORBIDDEN_PACKAGED_BASENAMES = new Set([
  '.env',
  'id_rsa',
  'id_ed25519',
  'id_ecdsa',
  'credentials.json',
  'secrets.json',
]);

const ALLOWED_PUBLIC_CA_BASENAMES = new Set([
  'cacert.pem',
]);

const PRIVATE_KEY_HEADER_REGEX = /-----BEGIN\s+(?:[A-Z0-9\s]+)?PRIVATE\s+KEY-----/;
const TEXT_INSPECTION_MAX_BYTES = 256 * 1024;

export function auditPackagedDirectoryForSensitiveFiles(
  rootDir: string,
  options: { allowPublicCaBundles?: boolean } = {}
): PackagingAuditResult {
  const allowPublicCaBundles = options.allowPublicCaBundles ?? true;
  const findings: PackagingAuditFinding[] = [];
  let scannedFiles = 0;

  if (!fs.existsSync(rootDir)) {
    return { passed: true, scannedFiles: 0, findings: [] };
  }

  const walk = (currentDir: string): void => {
    const entries = fs.readdirSync(currentDir, { withFileTypes: true });
    for (const entry of entries) {
      const fullPath = path.join(currentDir, entry.name);
      const relPath = path.relative(rootDir, fullPath).split(path.sep).join('/');
      if (entry.isDirectory()) {
        if (entry.name.toLowerCase() === 'certs') {
          findings.push({
            relativePath: relPath,
            reason: 'Forbidden certificate directory (certs/) included in packaged output.',
          });
        }
        walk(fullPath);
        continue;
      }
      if (!entry.isFile()) {
        continue;
      }

      scannedFiles += 1;
      const lowerName = entry.name.toLowerCase();
      const ext = path.extname(lowerName);
      const pathSegments = relPath.toLowerCase().split('/');

      if (pathSegments.includes('certs')) {
        findings.push({
          relativePath: relPath,
          reason: 'File located inside forbidden certs/ directory.',
        });
        continue;
      }

      if (lowerName === '.env' || (lowerName.startsWith('.env.') && lowerName !== '.env.example')) {
        findings.push({
          relativePath: relPath,
          reason: 'Environment secrets file (.env) must not be packaged.',
        });
        continue;
      }

      if (FORBIDDEN_PACKAGED_BASENAMES.has(lowerName) || lowerName.endsWith('.db') || lowerName.endsWith('.db-wal') || lowerName.endsWith('.db-shm')) {
        findings.push({
          relativePath: relPath,
          reason: `Forbidden credential or local database file (${entry.name}) included in packaged output.`,
        });
        continue;
      }

      const isAllowedPublicCa =
        allowPublicCaBundles &&
        ALLOWED_PUBLIC_CA_BASENAMES.has(lowerName) &&
        (relPath.includes('certifi/') || relPath.includes('site-packages/'));

      if (FORBIDDEN_PACKAGED_EXTENSIONS.has(ext) && !isAllowedPublicCa) {
        findings.push({
          relativePath: relPath,
          reason: `Forbidden key or certificate extension (${ext}) included in packaged output.`,
        });
        continue;
      }

      // Inspect small text/certificate-like files for embedded private key material
      try {
        const stat = fs.statSync(fullPath);
        if (stat.size > 0 && stat.size <= TEXT_INSPECTION_MAX_BYTES) {
          const isInspectable =
            ext === '.crt' ||
            ext === '.cer' ||
            ext === '.txt' ||
            ext === '.cfg' ||
            ext === '.conf' ||
            ext === '.json' ||
            isAllowedPublicCa;
          if (isInspectable) {
            const content = fs.readFileSync(fullPath, 'utf-8');
            if (PRIVATE_KEY_HEADER_REGEX.test(content)) {
              findings.push({
                relativePath: relPath,
                reason: 'Embedded PEM private key material detected in packaged file.',
              });
            }
          }
        }
      } catch {
        // Ignore unreadable binary/ephemeral entries
      }
    }
  };

  walk(rootDir);
  return {
    passed: findings.length === 0,
    scannedFiles,
    findings,
  };
}

export function validateElectronBuilderPackagingConfig(pkgJson: Record<string, unknown>): string[] {
  const errors: string[] = [];
  const build = pkgJson.build as Record<string, unknown> | undefined;
  if (!build || !Array.isArray(build.extraResources)) {
    return ['Missing build.extraResources in desktop-app/package.json'];
  }

  const requiredBackendExclusions = [
    '!**/certs/**',
    '!**/*.key',
    '!**/*.pem',
    '!**/*.p12',
    '!**/*.pfx',
    '!**/.env',
    '!**/.env.*',
    '!**/*.db',
  ];

  const backendResource = (build.extraResources as Array<Record<string, unknown>>).find(
    (entry) => entry.to === 'backend'
  );
  if (!backendResource || !Array.isArray(backendResource.filter)) {
    errors.push('Missing backend extraResources filter configuration.');
  } else {
    const filterSet = new Set((backendResource.filter as unknown[]).map(String));
    for (const rule of requiredBackendExclusions) {
      if (!filterSet.has(rule)) {
        errors.push(`backend extraResources filter is missing required exclusion rule: ${rule}`);
      }
    }
  }

  const agentResource = (build.extraResources as Array<Record<string, unknown>>).find(
    (entry) => entry.to === 'desktop-agent'
  );
  if (!agentResource || !Array.isArray(agentResource.filter)) {
    errors.push('Missing desktop-agent extraResources filter configuration.');
  } else {
    const filterSet = new Set((agentResource.filter as unknown[]).map(String));
    for (const rule of ['!**/certs/**', '!**/*.key', '!**/*.pem', '!**/.env']) {
      if (!filterSet.has(rule)) {
        errors.push(`desktop-agent extraResources filter is missing required exclusion rule: ${rule}`);
      }
    }
  }

  return errors;
}


/** Returns true only when an exit event belongs to the currently supervised child. */
export function isCurrentBackendProcess<T extends object>(current: T | null, exiting: T): boolean {
  return current === exiting;
}

/** IPC is accepted only from the live top-level renderer owned by this app window. */
export function isTrustedIpcRequest(options: {
  senderIsMainWindow: boolean;
  isMainFrame: boolean;
  frameUrl: string;
  isPackaged: boolean;
  devOrigin?: string;
  backendOrigin?: string;
}): boolean {
  if (!options.senderIsMainWindow || !options.isMainFrame) return false;
  return isAllowedAppNavigation(options.frameUrl, {
    isPackaged: options.isPackaged,
    devOrigin: options.devOrigin,
    backendOrigin: options.backendOrigin,
  });
}


/** Registers an IPC listener and returns an idempotent disposer for its exact wrapper. */
export function createIpcListenerSubscription<T extends (...args: any[]) => void>(
  subscribe: (listener: T) => void,
  unsubscribe: (listener: T) => void,
  listener: T,
): () => void {
  let active = true;
  subscribe(listener);
  return () => {
    if (!active) return;
    active = false;
    unsubscribe(listener);
  };
}
