# NEXORA AI — Complete Source Audit

**Audit Date:** 2026-12-27  
**Repository:** Existing NEXORA AI repository (`/app/applet`)  
**Scope:** Backend (`backend/`), Frontend (`frontend/`), Desktop Shell (`desktop-app/`), Desktop Agent (`desktop-agent/`), Browser Agent (`browser-agent/`), Android Companion (`android-app/`), Build & Release Scripts (`scripts/`, root scripts), Documentation (`docs/`), and Tests (`tests/`).

## 1. Truth-in-Reporting Environment Baseline
- **Execution Container:** Headless Debian Linux (Python 3.11.2, Node.js 20+, Bun 1.4.5, npm).
- **Unavailable Native Toolchains in Container:** Windows PE / NSIS (`electron-builder --win`), PyInstaller Windows executable compilation, JDK 17–21, Android SDK Platform 36, physical Android / Windows hardware, live `GEMINI_API_KEY` credentials.
- **Explicit Exclusions Maintained:** Gmail and Google Calendar OAuth integrations remain strictly excluded.
- **Claim Policy:** No native `.exe`, `.apk`, or `.aab` binary build or physical device test is claimed as passed in this Linux container.

## 2. Architecture & Component Map

| Layer | Directory / Entry Point | Actual Implementation | Communication Protocol |
| :--- | :--- | :--- | :--- |
| FastAPI Backend | `backend/app/main.py` (7,055 lines), `backend/run_production.py` | 100+ REST endpoints, SSE streaming (chat, research, task plans, proactive briefing), authenticated WebSocket tunnels (`/ws/agent/tunnel`, `/ws/companion/events`), SQLite WAL persistence with PostgreSQL migration path (`001_initial_postgres.sql`), Redis coordination store (`redis_store.py`), security middleware (`security/`), AI provider (`ai_provider.py`), mobile pairing, remote control, automation scheduler, cross-device sync, mDNS advertiser | HTTP/HTTPS REST + SSE + Authenticated WebSocket (WSS) |
| Web / Desktop Dashboard | `frontend/src/App.tsx`, 17 components, 2 voice hooks (`useBrowserVoice.ts`, `useWakeWord.ts`), 9 utility modules | React 18 + Vite 5 + TypeScript SPA with 11 views, in-memory authenticated API client (`apiClient.ts`), universal responsive CSS, persisted System/Dark/Light theme modes | `fetch` REST + SSE (`Authorization: Bearer` + `X-Nexora-CSRF`) |
| Electron Windows Shell | `desktop-app/src/main.ts`, `preload.ts`, `security.ts` | Sandboxed renderer (`sandbox: true`, `contextIsolation: true`, `nodeIntegration: false`), strict IPC allowlist, loopback backend launcher, `NEXORA_DATA_DIR` isolation, NSIS + Portable config (`deleteAppDataOnUninstall: false`) | Electron IPC (inlined allowlist) + loopback HTTP (`127.0.0.1:8000`) |
| Windows Local Agent | `desktop-agent/agent.py` (2,424 lines) | Loopback bridge (`127.0.0.1:8765`) with token auth, DNS-rebinding/Origin guards, human approval gating, Emergency Stop lock (`423`), remote input capability grants | Loopback HTTP with `NEXORA_AGENT_TOKEN` |
| Browser Agent | `browser-agent/browser_agent.py` (396 lines) | Helper automation module for controlled browser interactions | Local Python module |
| Android Companion | `android-app/` (Kotlin, Jetpack Compose, AGP `8.11.1`, Kotlin `2.2.20`, Gradle `8.13`, `compileSdk`/`targetSdk` `36`, `minSdk` `26`) | Encrypted storage (`AES256_SIV`/`AES256_GCM`), origin-scoped SHA-256 TLS cert pinning, mDNS NSD PC discovery, CameraX + ML Kit QR pairing, WebRTC SDK `125.6422.07`, System/Light/Dark theme persistence | Retrofit/OkHttp HTTPS + WebRTC |
| Packaging & Scripts | `scripts/build-windows.ps1`, `scripts/build-android.ps1`, `scripts/verify-release.ps1`, `desktop-app/build_backend.py`, `package_release.py`, `SETUP-LAN-SECURE.bat` | Native host build orchestration, PyInstaller spec generator, SHA-256 manifest generation, clean source release packager | PowerShell / Python / Batch |

## 3. Critical Defects Found & Repaired During This Audit

1. **PyInstaller Crash Bug (`desktop-app/build_backend.py` & `desktop-app/nexora_backend.spec`)**
   - *Cause:* Plain triple-quoted string contained double braces `hooksconfig={{}},` producing invalid Python (`TypeError: unhashable type: 'dict'`) in `nexora_backend.spec`.
   - *Fix:* Corrected to `hooksconfig={},` in both files and verified `ast.parse()` succeeds.
2. **SPA Catch-All Shadowing Cross-Device GET Endpoints (`backend/app/main.py`)**
   - *Cause:* `@app.get("/{full_path:path}")` was registered before `@app.get("/cross-device/overview")`, `@app.get("/cross-device/sync/{domain}")`, and `@app.get("/cross-device/offline-queue")`. FastAPI matches routes in registration order, so GET requests to `/cross-device/*` were intercepted by the SPA fallback.
   - *Fix:* Added `"cross-device"` to `API_ROUTE_PREFIXES` and moved the SPA catch-all mount to the end of `main.py` after all API routes.
3. **Cross-Device Security & Privacy Bugs (`backend/app/main.py`, `backend/app/cross_device_sync.py`)**
   - *Cause:* `GET /cross-device/overview` swallowed auth failures, `SELECT * FROM paired_devices` returned `credential_hash`, `active_webrtc_sessions` exposed raw SDP/ICE fields, and `update_webrtc_session` did not check caller participation.
   - *Fix:* Required primary session or paired-device auth on `/cross-device/overview`, selected only public non-secret columns, scoped device/session lists to the calling paired device, and enforced participant authorization (returning HTTP `403`).
4. **LAN TLS Setup & mDNS Fail-Open Defects (`SETUP-LAN-SECURE.bat`, `backend/setup_lan_tls.py`, `backend/app/network_discovery.py`)**
   - *Cause:* `SETUP-LAN-SECURE.bat` invoked `setup_lan_tls.py` from repo root instead of `backend\setup_lan_tls.py`; `setup_lan_tls.py` wrote fake `PLACEHOLDER_CERT`/`PLACEHOLDER_KEY` files when OpenSSL failed and lacked strict IP/port validation; `network_discovery.py` only checked file existence when env vars were non-empty.
   - *Fix:* Fixed batch path + argument check + exit propagation; removed placeholder cert fallback; added `ipaddress.ip_address()` and port `8765` validation; required both real non-placeholder cert and key files before mDNS advertisement.
5. **Android JDK Mismatch & PowerShell Build Script Bugs (`scripts/build-android.ps1`, `scripts/build-windows.ps1`, `desktop-app/build_windows_release.ps1`)**
   - *Cause:* `build-android.ps1` only ran `java -version` (missing `javac`, same-JDK directory verification, JDK 17–21 compatibility cap against Java 26, conflict warnings, null-safe version formatting under `StrictMode`, and strict `build-tools` + Platform 36 checks) and had an unparenthesized string concatenation bug inside `Log-Message`. `build-windows.ps1` used `Get-ChildItem -Path $OutputDir -File -Include ...` without `-Recurse` or wildcard (which returns empty in PowerShell). `build_windows_release.ps1` omitted `PYTHONPATH=backend`.
   - *Fix:* Implemented full `java`/`javac` same-root validation, `PATH`-derived JDK root discovery, `PATH java` and `PATH javac` conflict warnings, null-safe StrictMode checks, safe auto-selection of installed JDK 17–21 (failing closed when none exists), strict Platform 36 + Build-Tools checks, fixed `Log-Message` concatenation, fixed Windows artifact scan, logged `-IncludeBackend`, and set `PYTHONPATH=backend`. Added 14 offline tests in `tests/test_android_jdk_detection_spec.py` (native `pwsh` execution pending Windows host).
6. **Android mDNS Discovery Pinning & Deduplication Bugs (`ApiClient.kt`, `PcDiscoveryScreen.kt`)**
   - *Cause:* Discovery dialog pre-filled `fingerprintInput` with the *previous* server's pin instead of the *selected* PC origin pin, and deduped PCs by `host` alone.
   - *Fix:* Added `getPinnedFingerprintForEndpoint(endpointUrl)` on `ApiClient` and updated `PcDiscoveryScreen` to pre-fill per-selected-origin pin and deduplicate by `(host, port, serviceName)`.
7. **Web Theme Mode Parity Gap (`frontend/src/App.tsx`, `frontend/src/components/SettingsView.tsx`)**
   - *Cause:* Android supported `system` / `light` / `dark` persisted appearance modes; web only supported `dark` / `light`.
   - *Fix:* Added `system` / `dark` / `light` with `matchMedia('(prefers-color-scheme: dark)')` listener, `localStorage('nexora_theme')` persistence, and an Appearance selector in `SettingsView`.
8. **Release Packager Version & Exclusion Drift (`package_release.py`)**
   - *Cause:* Hardcoded `"version": "1.4.2"` and omitted exclusions for `.env.*`, private keys, certs, Gradle/build caches, `local.properties`, and existing ZIP copies.
   - *Fix:* Synced version to `1.0.0` and added comprehensive security/cache exclusions.

## 4. Known Honest Architectural Notes & Remaining Gaps
- **Real-time Transport:** Backend integrates dual real-time protocols: SSE streaming for progressive text/turn generation, and authenticated WebSocket channels (`/ws/agent/tunnel` for outbound Windows agents and `/ws/companion/events` for paired mobile companions with SQLite/Postgres outbox queuing).
- **Wake Word Detection:** Web wake-word hook (`useWakeWord.ts`) is explicitly labeled as an opt-in acoustic-energy prototype, not trained ML wake-word recognition. Android Companion includes opt-in `WakeWordController.kt` and `VoiceForegroundService.kt`.
- **Test Suite Verification:** Python unit tests passed with **366 passed and 1 skipped** (`test_09_gemini_api_key_configuration` requiring a live `GEMINI_API_KEY`). All 69 FastAPI `TestClient` tests executed and passed cleanly.
- **Version String Consistency:** Core packages (`package.json`, `frontend/package.json`, `desktop-app/package.json`, `android-app/app/build.gradle.kts`, `package_release.py`) are aligned on `1.0.0`.
- **Build/Dev Dependency Advisories:** `bun audit` flags advisories in dev-time `vite@5.4.21` and `esbuild@0.21.5`. The production runtime does not expose the Vite dev server.
