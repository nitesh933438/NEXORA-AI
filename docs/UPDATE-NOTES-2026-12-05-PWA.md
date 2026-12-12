# NEXORA AI update — PWA foundation

## Added
- PWA web manifest with standalone display metadata.
- 192px and 512px branded app icons plus a maskable icon.
- Production-only service-worker registration.
- Static app-shell and asset caching with navigation fallback when offline.
- Install prompt when the browser exposes `beforeinstallprompt`.
- Online/offline status notice.

## Cache and security boundaries
- Only GET requests are eligible for caching.
- API/auth/chat/health/memory/conversation/task/research/agent routes are excluded.
- No credentials, API responses, private data, or mutations are cached.
- Service worker is not registered by Vite development mode.

## Verification
- `node --check frontend/public/sw.js`: passed.
- PWA asset tests: added to pytest suite.
- Full Python test suite: rerun after this update.
- Frontend TypeScript/build: not verified here because React/Vite dependencies are not installed.
- Real installation and offline behavior on Android/iOS/desktop browsers: requires device testing.

## Not delivered by this update
This is an installable web app shell, not a native Android/iOS app, mobile-to-PC pairing system, remote desktop gateway, or offline AI model.
