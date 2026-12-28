# Security Summary

During this full-repository engineering audit and repair of NEXORA AI, all backend, desktop, frontend, Android, and build-script layers were reviewed against real source code. Confirmed security, routing, packaging, and cross-device issues were remediated while preserving existing security boundaries and keeping Gmail/Google Calendar OAuth strictly excluded.

### Key Fixes Applied
1. **Cross-Device Overview Redaction, Auth & Route Ordering (`backend/app/main.py`, `backend/app/cross_device_sync.py`):**
   - **Finding:** `GET /cross-device/*` endpoints were registered *after* the catch-all SPA fallback route `GET /{full_path:path}`, causing FastAPI to shadow them. In addition, `/cross-device/overview` ignored auth exceptions, selected all columns from `paired_devices` (including `credential_hash`), returned raw WebRTC SDP/ICE fields, and `update_webrtc_session` lacked a participant authorization check.
   - **Fix:** Added `"cross-device"` to `API_ROUTE_PREFIXES`, moved the SPA catch-all route to the end of `backend/app/main.py`, required primary-session or paired-device auth on `/cross-device/overview`, restricted SQL queries to non-secret public columns scoped to the calling paired device, and enforced session participant authorization (returning HTTP `403`).
2. **LAN TLS Setup & Fail-Closed mDNS Advertisement (`SETUP-LAN-SECURE.bat`, `backend/setup_lan_tls.py`, `backend/app/network_discovery.py`):**
   - **Finding:** `SETUP-LAN-SECURE.bat` referenced the wrong script path from repository root; `setup_lan_tls.py` wrote fake placeholder cert/key files when OpenSSL failed and lacked strict IP/port checks; `network_discovery.py` only checked file existence when TLS env vars were non-empty.
   - **Fix:** Fixed the batch script path and argument validation, removed the placeholder certificate fallback so OpenSSL errors fail non-zero, validated IP addresses with `ipaddress.ip_address()`, blocked reserved desktop-agent port `8765`, and updated mDNS advertisement to fail closed unless both real, non-placeholder cert and key files exist on disk.
3. **Android mDNS TLS Pinning & Deduplication (`android-app/.../ApiClient.kt`, `PcDiscoveryScreen.kt`):**
   - **Finding:** When enrolling a newly discovered PC, `PcDiscoveryScreen.kt` pre-filled the fingerprint field from the *previously active* base URL instead of the selected PC's origin, and deduplicated discovered PCs by host alone.
   - **Fix:** Added `getPinnedFingerprintForEndpoint(endpointUrl)` to look up pins strictly by the selected PC origin, and updated deduplication to compare `(host, port, serviceName)`.
4. **Desktop Backend Packaging & Android JDK Validation (`desktop-app/build_backend.py`, `nexora_backend.spec`, `scripts/build-android.ps1`, `scripts/build-windows.ps1`, `package_release.py`):**
   - **Finding:** `nexora_backend.spec` contained invalid Python `hooksconfig={{}},` that crashes PyInstaller on Windows; `build-android.ps1` only ran `java -version` without matching `javac`, checking JDK 17–21 compatibility (e.g., catching `JAVA_HOME` Java 26 vs `PATH` `javac 17`), or verifying Build-Tools; `build-windows.ps1` used `Get-ChildItem -Include` without `-Recurse`/wildcard; `package_release.py` lacked exclusions for `.env.*`, keys, certs, caches, and nested ZIPs.
   - **Fix:** Corrected `hooksconfig={}`, added full `java`/`javac` same-JDK-root validation with safe auto-selection of installed JDK 17–21 and strict Platform 36 / Build-Tools verification, fixed PowerShell string concatenation and artifact scanning bugs, added `PYTHONPATH=backend` to `build_windows_release.ps1`, synced release version to `1.0.0`, and hardened `package_release.py` exclusions.

### Dependency Audit Notes
- `bun audit` identified 10 advisories in dev/build dependencies (`vite@5.4.21` and `esbuild@0.21.5`). The production runtime does not expose the Vite dev server; avoid exposing the dev server to untrusted networks and schedule a coordinated Vite major upgrade separately.

---

## PoC Verification

All checks below were executed directly in this Linux verification environment (native Windows PE/NSIS, JDK 17+, Android SDK 36, and physical device tests remain pending on a Windows host):

1. **Targeted Security & Routing Verification (4/4 Passed):**
   - Confirmed `network_discovery.start_mdns_advertisement()` returns `False` when TLS cert/key env vars are missing, when port `8765` is passed, or when a placeholder cert file is supplied.
   - Confirmed `cross_device_sync.update_webrtc_session()` raises `PermissionError` for a non-participant paired device, and `get_cross_device_overview()` strips `credential_hash`, `sdp_offer`, `sdp_answer`, and `ice_candidates_json` while scoping results to the caller.
   - Confirmed `GET /cross-device/*` routes are registered strictly before the SPA catch-all route in `backend/app/main.py`.
   - Confirmed `backend/setup_lan_tls.py` exits non-zero for invalid IP (`not-an-ip`) and reserved port (`8765`).
2. **Backend, Security & Packaging Regression Suites (2026-12-27):**
   - `python3 -m compileall -q backend desktop-agent browser-agent` — Passed.
   - `ast.parse("desktop-app/nexora_backend.spec")` — Passed.
   - `PYTHONPATH=backend python3 -m unittest discover -s tests -p "test_*.py"` — **357 ran, 287 passed, 70 skipped, 0 failed, 0 errors** (69 skipped: FastAPI/TestClient absent in container; 1 skipped: live `GEMINI_API_KEY` multimodal test). Includes 14 offline tests for Android JDK 17–21 detection (`tests/test_android_jdk_detection_spec.py`); native `pwsh` execution remains pending on Windows.
   - `python3 tests/verify_phase_9_1a_standalone.py` — 10/10 security domains passed completely offline (deterministic DNS mocks for public allow, localhost, RFC1918 private networks, IPv6 loopback, cloud metadata, DNS failure, and mixed public/private + public/IPv6 loopback DNS results).
   - `node desktop-app/scripts/verify_packaging_security.mjs` — Passed (0 packaged dirs present in container).
   - `bun test desktop-app/tests/desktop_tests.test.ts` — 14 passed, 0 failed.
3. **Frontend Verification:**
   - `lint_applet` (`oxlint`) — 0 warnings, 0 errors across 35 files.
   - `compile_applet` (TypeScript + Vite production build) — Passed.
   - `tests/test_frontend_streaming_utils.ts`, `tests/test_p26_voice_intelligence.ts`, `tests/test_p29_proactive.ts` — All passed.
