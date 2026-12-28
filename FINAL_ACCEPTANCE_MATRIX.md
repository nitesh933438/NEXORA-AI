# NEXORA AI — Final Acceptance Matrix

**Audit Date:** 2026-12-27  
**Release Status:** `SOURCE_VERIFIED_HOST_BUILD_PENDING` (Source verification, native build verification, and physical-device acceptance are tracked separately below.)  
**Environment:** Headless Debian Linux verification container (`python3`, `node`, `bun`; no `pwsh`, no `pip`/FastAPI/`httpx`, no Windows PE/NSIS, no JDK 17–21, no Android SDK 36, no physical phones, no live `GEMINI_API_KEY`).

## A. Source Verification — Executed in This Container

| Acceptance Check | Command / Verification | Result | Notes |
| :--- | :--- | :--- | :--- |
| Python syntax compile | `python3 -m compileall -q backend desktop-agent browser-agent` + `py_compile` on updated scripts | PASS | Exit code 0 |
| PyInstaller spec syntax | `python3 -c 'import ast; ast.parse(open("desktop-app/nexora_backend.spec").read())'` | PASS | Fixed `hooksconfig={{}}` crash |
| Full Python unittest suite | `PYTHONPATH=backend python3 -m unittest discover -s tests -p "test_*.py"` | PASS (env skips) | **357 ran, 287 passed, 70 skipped, 0 failed, 0 errors** (69 skipped: FastAPI/TestClient not installed; 1 skipped: live `GEMINI_API_KEY` multimodal test) |
| Android JDK 17–21 detection spec | Included in unittest above (`tests/test_android_jdk_detection_spec.py`) | PASS (offline model) | 14/14 passed (script invariants + state-machine scenarios); native `pwsh` execution pending Windows host |
| Standalone security audit (offline) | `python3 tests/verify_phase_9_1a_standalone.py` | PASS | 10/10 domains passed; SSRF checks use deterministic DNS mocks (public allow, localhost, RFC1918 private, IPv6 loopback, metadata, DNS failure, mixed public/private DNS, mixed public/IPv6 loopback DNS) |
| Desktop packaging exclusion check | `node desktop-app/scripts/verify_packaging_security.mjs` | PASS | Exclusion rules clean; 0 packaged output dirs present in container |
| Desktop security & lifecycle tests | `bun test desktop-app/tests/desktop_tests.test.ts` | PASS | 14 pass, 0 fail |
| Frontend lint | `lint_applet` (`oxlint`) | PASS | 0 warnings, 0 errors (35 files) |
| Frontend TypeScript & Vite build | `compile_applet` | PASS | Build succeeded |
| Frontend streaming & DSP wake tests | `bun run tests/test_frontend_streaming_utils.ts` | PASS | All assertions passed; 0/241 false triggers |
| Frontend voice intelligence tests | `bun run tests/test_p26_voice_intelligence.ts` | PASS | PASS |
| Frontend proactive assistant tests | `bun test ./tests/test_p29_proactive.ts` | PASS | 4 pass, 0 fail |

### Exact Unittest Skip Breakdown (70 Total — Zero Silent Skips)
- **69 skips** (`FastAPI / TestClient not installed in local environment`): `test_p5_desktop_agent_operations` (16), `test_p6_mobile_pairing_and_companion` (19), `test_p7_screen_sharing_and_remote_control` (15), `test_p8_automation_and_developer_console` (11), `test_p9_e2e_journeys_and_hardening` (8).
- **1 skip** (`Live Gemini multimodal integration tests require NEXORA_RUN_LIVE_GEMINI_TESTS=1 and a real GEMINI_API_KEY`): `test_p28_multimodal_intelligence` (1).

## B. Native Build Verification — Pending Windows Host

| Acceptance Item | Required Environment | Exact Command / Action | Status |
| :--- | :--- | :--- | :--- |
| Windows EXE (NSIS + Portable + Backend) | Windows 10/11 x64, Node 20+, Python 3.11+, PyInstaller | `powershell -ExecutionPolicy Bypass -File .\scripts\build-windows.ps1 -Mode all -IncludeBackend` | PENDING (Windows host required) |
| Android Debug APK (zero keystore) | Windows 10/11, JDK 17 (matching `java.exe`/`javac.exe`), Android SDK Platform 36 + Build-Tools | `powershell -ExecutionPolicy Bypass -File .\scripts\build-android.ps1 -Target debug` | PENDING (JDK 17 + SDK 36 required) |
| Android Release APK (unsigned evaluation only) | Same as above | `powershell -ExecutionPolicy Bypass -File .\scripts\build-android.ps1 -Target apk -AllowUnsigned` | PENDING (Evaluation only; never distribute as signed) |
| Android Signed Production APK/AAB | Same as above + owner keystore env vars | Set `NEXORA_KEYSTORE_PATH`, `NEXORA_KEYSTORE_PASSWORD`, `NEXORA_KEY_ALIAS`, `NEXORA_KEY_PASSWORD` then run `-Target all` | PENDING (Owner keystore required) |
| PowerShell build-script runtime verification | Windows PowerShell or `pwsh` | Execute `build-android.ps1` / `build-windows.ps1` / `verify-release.ps1 -RequireBinaries` | PENDING (`pwsh` unavailable in container) |

## C. Physical-Device & External Credential Acceptance — Pending

| Acceptance Item | Required Environment | Exact Action | Status |
| :--- | :--- | :--- | :--- |
| Live Gemini AI Chat / Research / Multimodal | Valid `GEMINI_API_KEY` in `backend/.env` | Test chat, streaming, file analysis, Hindi/Hinglish voice replies | PENDING (External API key required) |
| Physical Android-to-Windows LAN Pairing & WebRTC | Windows PC + Android phone on same Wi-Fi | Run `SETUP-LAN-SECURE.bat <PC-LAN-IP>`, verify SHA-256 TLS pin, scan QR, test view-only + consent remote control | PENDING (Physical devices required) |
| Android & Web Mic/TTS Voice Hardware Test | Physical phone + PC mic/speakers | Test Hindi, English, and Hinglish speech recognition and playback | PENDING (Physical devices required) |

## D. Explicitly Excluded Scope (Not Release Gates)
- **Gmail** and **Google Calendar** integrations are intentionally excluded per owner directive and are **not** release gates.
