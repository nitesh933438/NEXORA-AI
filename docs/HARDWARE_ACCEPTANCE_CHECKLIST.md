# NEXORA AI — Physical Host & Hardware Acceptance Checklist

Use this checklist on real physical Windows PC + Android hardware (and optionally live cloud infrastructure) to sign off production releases. Do NOT mark items PASS based on headless emulation or unit tests alone.

> **Policy Check:** Gmail and Google Calendar must remain absent from all UI screens, OAuth scopes, and tools.

| # | Acceptance Gate | Test Steps | Expected Verification Result | Host Status |
|---|---|---|---|---|
| 1 | **Windows PyInstaller + Electron Packaging** | Run `.\scripts\build-windows.ps1` on Windows 10/11 | Produces signed/runnable Electron setup EXE, `desktop-agent.exe`, `nexora-backend.exe` | `[ ] PENDING` |
| 2 | **Android Release APK/AAB Build** | Run `.\scripts\build-android.ps1` with JDK 17 + SDK 36 | Clean Gradle build producing `app-debug.apk` / `app-release.aab` | `[ ] PENDING` |
| 3 | **Live Gemini Hindi/Hinglish/English NLU** | Run conversational voice & text tests with valid `GEMINI_API_KEY` | SSE streaming tokens, accurate Hindi/Hinglish intent, tool approval cards | `[ ] PENDING` |
| 4 | **LAN QR Pairing + mDNS + TLS Pinning** | Pair Android phone to PC over Wi-Fi via QR + SHA-256 cert pin | PBKDF2 token saved in Android Keystore; invalid cert pin rejected cleanly | `[ ] PENDING` |
| 5 | **Cloud Outbound WSS Tunnel** | Connect `desktop-agent/agent.py --serve --cloud-tunnel-url wss://...` | `/connectivity/status` reports `cloud_wss_tunnel`, zero inbound PC ports needed | `[ ] PENDING` |
| 6 | **Android Remote Control over Cellular/TURN** | Join WebRTC session over 4G/5G cellular with Coturn, request control, grant on PC | Live screen video, touchpad tap/drag/scroll, keyboard input verified on PC | `[ ] PENDING` |
| 7 | **FCM Background Push & Offline Queue** | Put Android app in background, trigger due reminder; toggle preference offline then reconnect | Push notification wakes device; offline edit replays idempotently without duplicates | `[ ] PENDING` |
| 8 | **Emergency Stop Kill-Switch** | Tap **Emergency Stop** on Android during active remote control + mic capture | Remote session locks (HTTP 423), WSS broadcasts `emergency_stop`, mic service stops | `[ ] PENDING` |
| 9 | **Browser DOM & Guarded Form Fill** | Test `inspect_dom` and `fill_form` on allowlisted HTTPS page; attempt password field | Safe fields inspect/fill after human approval; password/OTP/CAPTCHA strictly blocked | `[ ] PENDING` |
| 10 | **PostgreSQL + pgvector + Redis Stack** | Boot `deploy/docker-compose.production.yml`, run migration `--apply`, check `/health/ready` & `/metrics` | `/health/ready` returns 200 with Postgres + Redis active; `/metrics` emits telemetry | `[ ] PENDING` |
