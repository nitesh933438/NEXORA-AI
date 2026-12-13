import test from 'node:test';
import assert from 'node:assert';
import * as path from 'path';
import * as fs from 'fs';
import * as os from 'os';
import {
  CrashTracker,
  createIpcListenerSubscription,
  isCurrentBackendProcess,
  ALLOWED_INVOKE_CHANNELS,
  ALLOWED_SEND_CHANNELS,
  ALLOWED_EVENT_CHANNELS,
  isTrustedIpcRequest,
  auditPackagedDirectoryForSensitiveFiles,
  evaluateMediaPermissionRequest,
  isAllowedAppNavigation,
  isAllowedEventChannel,
  isAllowedInvokeChannel,
  isAllowedSendChannel,
  isSafeExternalHttpUrl,
  resolveBackendLaunchConfig,
  rotateLogFileIfNeeded,
  validateDesktopNotificationPayload,
  validateElectronBuilderPackagingConfig,
} from '../src/security.js';

test('Desktop Security - IPC Allowlist Enforces Exact Channels', () => {
  assert.strictEqual(isAllowedInvokeChannel('nexora:backend-status'), true);
  assert.strictEqual(isAllowedInvokeChannel('nexora:restart-backend'), true);
  assert.strictEqual(isAllowedInvokeChannel('nexora:get-app-version'), true);
  assert.strictEqual(isAllowedInvokeChannel('nexora:open-external-url'), true);
  assert.strictEqual(isAllowedInvokeChannel('nexora:get-mic-permission-status'), true);
  assert.strictEqual(isAllowedInvokeChannel('nexora:show-desktop-notification'), true);
  assert.strictEqual(isAllowedInvokeChannel('nexora:cancel-desktop-notification'), true);
  assert.strictEqual(isAllowedInvokeChannel('nexora:exec-shell'), false);
  assert.strictEqual(isAllowedInvokeChannel(''), false);

  assert.strictEqual(isAllowedSendChannel('nexora:window-minimize'), true);
  assert.strictEqual(isAllowedSendChannel('nexora:window-maximize'), true);
  assert.strictEqual(isAllowedSendChannel('nexora:window-close'), true);
  assert.strictEqual(isAllowedSendChannel('nexora:read-file'), false);

  assert.strictEqual(isAllowedEventChannel('nexora:backend-status-changed'), true);
  assert.strictEqual(isAllowedEventChannel('nexora:window-visibility-changed'), true);
  assert.strictEqual(isAllowedEventChannel('nexora:arbitrary-event'), false);
});

test('Desktop Security - Main Process Rejects Untrusted IPC Senders and Subframes', () => {
  const trusted = {
    senderIsMainWindow: true,
    isMainFrame: true,
    frameUrl: 'http://127.0.0.1:8000/app',
    isPackaged: true,
  };
  assert.strictEqual(isTrustedIpcRequest(trusted), true);
  assert.strictEqual(isTrustedIpcRequest({ ...trusted, senderIsMainWindow: false }), false);
  assert.strictEqual(isTrustedIpcRequest({ ...trusted, isMainFrame: false }), false);
  assert.strictEqual(isTrustedIpcRequest({ ...trusted, frameUrl: 'https://evil.example.com/' }), false);
  assert.strictEqual(isTrustedIpcRequest({ ...trusted, frameUrl: 'file:///tmp/evil.html' }), false);
});

test('Desktop Security - Media & Notification Permissions Only Allowed for Verified Local App Origins', () => {
  assert.strictEqual(
    evaluateMediaPermissionRequest({
      permission: 'media',
      requestingUrl: 'http://127.0.0.1:8000/',
      isPackaged: true,
    }),
    true
  );
  assert.strictEqual(
    evaluateMediaPermissionRequest({
      permission: 'audioCapture',
      requestingUrl: 'http://localhost:3000/',
      isPackaged: false,
    }),
    true
  );
  assert.strictEqual(
    evaluateMediaPermissionRequest({
      permission: 'notifications',
      requestingUrl: 'http://127.0.0.1:8000/',
      isPackaged: true,
    }),
    true
  );
  assert.strictEqual(
    evaluateMediaPermissionRequest({
      permission: 'notifications',
      requestingUrl: 'https://untrusted.example.com/',
      isPackaged: false,
    }),
    false
  );
  assert.strictEqual(
    evaluateMediaPermissionRequest({
      permission: 'media',
      requestingUrl: 'https://untrusted.example.com/',
      isPackaged: false,
    }),
    false
  );
  assert.strictEqual(
    evaluateMediaPermissionRequest({
      permission: 'media',
      requestingUrl: 'http://127.0.0.1:8000/app',
      isMainFrame: false,
      isPackaged: true,
    }),
    false
  );
  assert.strictEqual(
    evaluateMediaPermissionRequest({
      permission: 'media',
      requestingUrl: '',
      isMainFrame: true,
      isPackaged: true,
    }),
    false
  );
  assert.strictEqual(
    evaluateMediaPermissionRequest({
      permission: 'geolocation',
      requestingUrl: 'http://127.0.0.1:8000/',
      isPackaged: true,
    }),
    false
  );
});

test('Desktop Security - Desktop Notification Payload Validation & Sanitization', () => {
  const valid = validateDesktopNotificationPayload({
    notificationId: 'rem-123',
    title: '<b>Reminder:</b> Review Architecture Doc',
    body: 'Scheduled for 10:00 AM\x00<script>alert(1)</script>',
    priority: 'urgent',
  });
  assert.strictEqual(valid.valid, true);
  if (valid.valid) {
    assert.strictEqual(valid.payload.notificationId, 'rem-123');
    assert.strictEqual(valid.payload.title, 'Reminder: Review Architecture Doc');
    assert.strictEqual(valid.payload.body, 'Scheduled for 10:00 AMalert(1)');
    assert.strictEqual(valid.payload.priority, 'urgent');
    assert.strictEqual(valid.payload.silent, false);
  }

  const invalid = validateDesktopNotificationPayload({ title: '   ', body: 'No title' });
  assert.strictEqual(invalid.valid, false);
});

test('Desktop Security - External URL Validation Rejects Unsafe Schemes', () => {
  assert.strictEqual(isSafeExternalHttpUrl('https://nexora.ai/docs'), true);
  assert.strictEqual(isSafeExternalHttpUrl('http://127.0.0.1:8000/health'), true);
  assert.strictEqual(isSafeExternalHttpUrl('file:///C:/Windows/system32/cmd.exe'), false);
  assert.strictEqual(isSafeExternalHttpUrl('javascript:alert(1)'), false);
  assert.strictEqual(isSafeExternalHttpUrl('data:text/html,<script>alert(1)</script>'), false);
  assert.strictEqual(isSafeExternalHttpUrl('not-a-valid-url'), false);
  assert.strictEqual(isSafeExternalHttpUrl(null), false);
});

test('Desktop Security - Navigation Rules Separate Packaged and Development Modes', () => {
  // Packaged mode must block dev server origin and arbitrary sites
  assert.strictEqual(
    isAllowedAppNavigation('http://127.0.0.1:8000/', { isPackaged: true }),
    true
  );
  assert.strictEqual(
    isAllowedAppNavigation('file:///C:/Program%20Files/NEXORA/resources/frontend/dist/index.html', {
      isPackaged: true,
    }),
    true
  );
  assert.strictEqual(
    isAllowedAppNavigation('http://localhost:3000/', { isPackaged: true }),
    false
  );
  assert.strictEqual(
    isAllowedAppNavigation('https://evil.example.com/', { isPackaged: true }),
    false
  );

  // Development mode permits localhost:3000 and 127.0.0.1:8000, blocks external hosts
  assert.strictEqual(
    isAllowedAppNavigation('http://localhost:3000/chat', { isPackaged: false }),
    true
  );
  assert.strictEqual(
    isAllowedAppNavigation('https://evil.example.com/', { isPackaged: false }),
    false
  );
});

test('Desktop Lifecycle - Packaged Backend Executable Resolution & Data Dir Isolation', () => {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'nexora-desktop-test-'));
  try {
    const resourcesDir = path.join(tmpDir, 'resources');
    const distBackendDir = path.join(resourcesDir, 'dist-backend');
    const userDataDir = path.join(tmpDir, 'user-data');
    fs.mkdirSync(distBackendDir, { recursive: true });
    const mockExe = path.join(distBackendDir, 'nexora_backend.exe');
    fs.writeFileSync(mockExe, 'mock-pe', 'utf-8');

    const cfg = resolveBackendLaunchConfig({
      isPackaged: true,
      resourcesPath: resourcesDir,
      devRootDir: tmpDir,
      userDataDir,
      platform: 'win32',
      port: 8000,
    });

    assert.strictEqual(cfg.mode, 'packaged-executable');
    assert.strictEqual(cfg.command, mockExe);
    assert.strictEqual(cfg.env.NEXORA_DATA_DIR, userDataDir);
    assert.strictEqual(cfg.env.NEXORA_DB_PATH, path.join(userDataDir, 'database', 'nexora.db'));
    assert.strictEqual(cfg.env.NEXORA_LOG_DIR, path.join(userDataDir, 'logs'));
    assert.strictEqual(cfg.env.NEXORA_ALLOW_LAN_BIND, 'false');
    assert.strictEqual(cfg.env.NEXORA_SERVE_FRONTEND, 'true');

    // Missing executable falls back safely to bundled run_production.py
    fs.unlinkSync(mockExe);
    const fallbackCfg = resolveBackendLaunchConfig({
      isPackaged: true,
      resourcesPath: resourcesDir,
      devRootDir: tmpDir,
      userDataDir,
      platform: 'win32',
      port: 8000,
    });
    assert.strictEqual(fallbackCfg.mode, 'packaged-python-fallback');
    assert.strictEqual(fallbackCfg.args[0].endsWith('run_production.py'), true);
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});

test('Desktop Lifecycle - Stale Child Exit Cannot Clear a Replacement Backend', () => {
  const previousChild = {};
  const replacementChild = {};
  assert.strictEqual(isCurrentBackendProcess(replacementChild, previousChild), false);
  assert.strictEqual(isCurrentBackendProcess(previousChild, previousChild), true);
  assert.strictEqual(isCurrentBackendProcess(null, previousChild), false);
});

test('Desktop Lifecycle - Log Rotation and Bounded Crash Recovery', () => {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'nexora-log-test-'));
  try {
    const logPath = path.join(tmpDir, 'backend.log');
    fs.writeFileSync(logPath, 'x'.repeat(2048), 'utf-8');
    assert.strictEqual(rotateLogFileIfNeeded(logPath, 4096), false);
    assert.strictEqual(rotateLogFileIfNeeded(logPath, 1024), true);
    assert.strictEqual(fs.existsSync(`${logPath}.1`), true);
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }

  const tracker = new CrashTracker(3, 60_000);
  const t0 = 1_000_000;
  assert.strictEqual(tracker.recordCrashAndCanRestart(t0 + 1000), true);
  assert.strictEqual(tracker.recordCrashAndCanRestart(t0 + 2000), true);
  assert.strictEqual(tracker.recordCrashAndCanRestart(t0 + 3000), true);
  assert.strictEqual(tracker.recordCrashAndCanRestart(t0 + 4000), false);
  tracker.reset();
  assert.strictEqual(tracker.recordCrashAndCanRestart(t0 + 5000), true);
});

const resolveDesktopRoot = () => {
  const sub = path.resolve(process.cwd(), 'desktop-app');
  return fs.existsSync(path.join(sub, 'package.json')) ? sub : process.cwd();
};

test('Desktop Packaging - electron-builder Configuration Uses extraResources and Preserves User Data', () => {
  const desktopRoot = resolveDesktopRoot();
  const pkgPath = path.resolve(desktopRoot, 'package.json');
  const pkg = JSON.parse(fs.readFileSync(pkgPath, 'utf-8'));

  assert.strictEqual(pkg.main, 'dist/src/main.js');
  assert.strictEqual(fs.existsSync(path.resolve(desktopRoot, 'src/main.ts')) || fs.existsSync(path.resolve(desktopRoot, pkg.main)), true);
  assert.strictEqual(pkg.build.nsis.deleteAppDataOnUninstall, false);
  assert.strictEqual(pkg.build.nsis.artifactName, 'NEXORA-AI-Setup-${version}-${arch}.${ext}');
  assert.strictEqual(pkg.build.portable.artifactName, 'NEXORA-AI-Portable-${version}-${arch}.${ext}');
  assert.strictEqual(Array.isArray(pkg.build.extraResources), true);
  const resourceTargets = pkg.build.extraResources.map((r: { to: string }) => r.to);
  assert.strictEqual(resourceTargets.includes('dist-backend'), true);
  assert.strictEqual(resourceTargets.includes('backend'), true);
  assert.strictEqual(resourceTargets.includes('desktop-agent'), true);
  assert.strictEqual(resourceTargets.includes('frontend/dist'), true);

  const iconPath = path.resolve(desktopRoot, pkg.build.win.icon);
  assert.strictEqual(fs.existsSync(iconPath), true);
  const iconBytes = fs.readFileSync(iconPath);
  // ICO header: reserved=0 (2B), type=1 (2B), count>=1 (2B), width=0 (256px), height=0 (256px)
  assert.strictEqual(iconBytes.readUInt16LE(0), 0);
  assert.strictEqual(iconBytes.readUInt16LE(2), 1);
  assert.strictEqual(iconBytes.readUInt16LE(4) >= 1, true);
  assert.strictEqual(iconBytes.readUInt8(6), 0);
  assert.strictEqual(iconBytes.readUInt8(7), 0);
});

test('Desktop Packaging Security - Excludes Certificates, Private Keys, and Secrets', () => {
  const desktopRoot = resolveDesktopRoot();
  const pkgPath = path.resolve(desktopRoot, 'package.json');
  const pkg = JSON.parse(fs.readFileSync(pkgPath, 'utf-8'));
  const configErrors = validateElectronBuilderPackagingConfig(pkg);
  assert.deepStrictEqual(configErrors, []);

  // Clean packaged resources pass audit (including explicit public CA bundle under certifi/)
  const cleanDir = fs.mkdtempSync(path.join(os.tmpdir(), 'nexora-pkg-clean-'));
  try {
    fs.mkdirSync(path.join(cleanDir, 'backend', 'app'), { recursive: true });
    fs.mkdirSync(path.join(cleanDir, 'backend', 'certifi'), { recursive: true });
    fs.writeFileSync(path.join(cleanDir, 'backend', 'app', 'main.py'), '# app', 'utf-8');
    fs.writeFileSync(
      path.join(cleanDir, 'backend', 'certifi', 'cacert.pem'),
      '-----BEGIN CERTIFICATE-----\nPUBLIC_CA_BUNDLE\n-----END CERTIFICATE-----\n',
      'utf-8'
    );
    const cleanAudit = auditPackagedDirectoryForSensitiveFiles(cleanDir);
    assert.strictEqual(cleanAudit.passed, true);
    assert.strictEqual(cleanAudit.findings.length, 0);
  } finally {
    fs.rmSync(cleanDir, { recursive: true, force: true });
  }

  // Dirty packaged resources containing certs/, private key, .env, or embedded PEM key FAIL audit
  const dirtyDir = fs.mkdtempSync(path.join(os.tmpdir(), 'nexora-pkg-dirty-'));
  try {
    fs.mkdirSync(path.join(dirtyDir, 'backend', 'certs'), { recursive: true });
    fs.writeFileSync(
      path.join(dirtyDir, 'backend', 'certs', 'key.pem'),
      '-----BEGIN PRIVATE KEY-----\nTEST_KEY\n-----END PRIVATE KEY-----\n',
      'utf-8'
    );
    fs.writeFileSync(
      path.join(dirtyDir, 'backend', 'certs', 'cert.pem'),
      '-----BEGIN CERTIFICATE-----\nTEST_CERT\n-----END CERTIFICATE-----\n',
      'utf-8'
    );
    fs.writeFileSync(path.join(dirtyDir, 'backend', '.env'), 'NEXORA_SECRET=test\n', 'utf-8');
    fs.writeFileSync(
      path.join(dirtyDir, 'backend', 'leaked.txt'),
      '-----BEGIN RSA PRIVATE KEY-----\nFAKE_KEY_MATERIAL\n-----END RSA PRIVATE KEY-----\n',
      'utf-8'
    );
    const dirtyAudit = auditPackagedDirectoryForSensitiveFiles(dirtyDir);
    assert.strictEqual(dirtyAudit.passed, false);
    assert.strictEqual(dirtyAudit.findings.length >= 4, true);
  } finally {
    fs.rmSync(dirtyDir, { recursive: true, force: true });
  }
});


test('Desktop Security - IPC Listener Subscription Removes Exact Handler Once', () => {
  const registered: Array<(...args: unknown[]) => void> = [];
  const removed: Array<(...args: unknown[]) => void> = [];
  const handler = () => undefined;
  const dispose = createIpcListenerSubscription(
    (listener) => { registered.push(listener); },
    (listener) => { removed.push(listener); },
    handler,
  );
  assert.strictEqual(registered.length, 1);
  assert.strictEqual(removed.length, 0);
  dispose();
  dispose();
  assert.strictEqual(removed.length, 1);
  assert.strictEqual(removed[0], registered[0]);
});

test('Desktop Lifecycle - Backend restart waits for process-tree shutdown and quit is coordinated', () => {
  const desktopRoot = resolveDesktopRoot();
  const mainSource = fs.readFileSync(path.join(desktopRoot, 'src', 'main.ts'), 'utf-8');
  const restartHandler = mainSource.slice(
    mainSource.indexOf("ipcMain.handle('nexora:restart-backend'"),
    mainSource.indexOf("ipcMain.handle('nexora:get-app-version'")
  );
  assert.match(restartHandler, /await stopBackendProcess\(\)/);
  assert.ok(restartHandler.indexOf('await stopBackendProcess()') < restartHandler.indexOf('startBackendProcess()'));
  assert.match(mainSource, /killer\.once\('close'/);
  assert.match(mainSource, /child\.kill\('SIGKILL'\)/);
  assert.match(mainSource, /forcedTimeout = setTimeout/);
  assert.match(mainSource, /Backend process did not exit after forced termination/);
  assert.match(mainSource, /else finish\(new Error\(/);
  assert.match(mainSource, /taskkill', \['\/pid', String\(child\.pid\), '\/f', '\/t'\]/);
  const quitHandler = mainSource.slice(mainSource.indexOf("app.on('before-quit'"));
  assert.match(quitHandler, /event\.preventDefault\(\)/);
  assert.match(quitHandler, /\.finally\(\(\) => \{/);
  assert.match(quitHandler, /isQuitFinalizing = true;\s*app\.quit\(\)/);
});

test('Desktop Security - Sandboxed Preload Script Isolation and Channel Parity', () => {
  const desktopRoot = resolveDesktopRoot();
  const preloadSource = fs.readFileSync(path.join(desktopRoot, 'src', 'preload.ts'), 'utf-8');

  // Verify preload has NO relative runtime imports/requires that break under Electron sandbox: true
  assert.doesNotMatch(preloadSource, /from\s+['"]\.\//);
  assert.doesNotMatch(preloadSource, /require\s*\(\s*['"]\.\//);

  // Extract channel arrays from preload.ts source
  const extractChannels = (varName: string): string[] => {
    const match = preloadSource.match(new RegExp(`export const ${varName}:[^\\[]*\\[([\\s\\S]*?)\\];`));
    assert.ok(match, `Could not find ${varName} in preload.ts`);
    return Array.from(match[1].matchAll(/'([^']+)'/g)).map((m) => m[1]);
  };

  assert.deepStrictEqual(extractChannels('ALLOWED_INVOKE_CHANNELS'), ALLOWED_INVOKE_CHANNELS);
  assert.deepStrictEqual(extractChannels('ALLOWED_SEND_CHANNELS'), ALLOWED_SEND_CHANNELS);
  assert.deepStrictEqual(extractChannels('ALLOWED_EVENT_CHANNELS'), ALLOWED_EVENT_CHANNELS);
});


