# NEXORA AI — Phase 12D.13 Hardware Test Runbook (Windows 11 + FastAPI + Android Companion)

> **Status Notice:** This runbook prepares the cross-platform release handoff for **physical hardware and emulator acceptance testing** on a Windows 11 host. No physical Android device, Android emulator, or Windows desktop hardware test has been executed inside the headless build container. All runtime tests listed below are **PENDING HARDWARE VERIFICATION**.

---

## 1. Windows 11 Prerequisites

Before starting the NEXORA AI stack and pairing the Android companion app, verify that your Windows 11 host has the following tools installed:

1. **Python 3.11 or newer (64-bit)**
   - Download from [python.org](https://www.python.org/downloads/windows/).
   - Enable **"Add python.exe to PATH"** and install the `py` launcher.
   - Verify in PowerShell:
     ```powershell
     py --version
     ```
2. **Node.js LTS (v20.19.0+ or v22+)** and **npm**
   - Download from [nodejs.org](https://nodejs.org/).
   - Verify in PowerShell:
     ```powershell
     node --version
     npm --version
     ```
3. **Java Development Kit (JDK 17)** *(required if building or rebuilding Android APKs locally)*
   - Bundled with Android Studio (`C:\Program Files\Android\Android Studio\jbr`) or Eclipse Temurin JDK 17.
   - Verify in PowerShell:
     ```powershell
     java -version
     ```
4. **Android SDK Platform-Tools (`adb`) & Android Studio (API 34 SDK)**
   - Install Android Studio (or standalone Android SDK Command-Line Tools + `platform-tools` + `platforms;android-34` + `build-tools;34.0.0`).
   - Default SDK location on Windows 11: `$env:LOCALAPPDATA\Android\Sdk`
   - Add Platform-Tools to your current PowerShell session `PATH`:
     ```powershell
     $env:ANDROID_HOME = "$env:LOCALAPPDATA\Android\Sdk"
     $env:PATH = "$env:ANDROID_HOME\platform-tools;$env:ANDROID_HOME\build-tools\34.0.0;$env:PATH"
     adb version
     ```
5. **Modern Chromium/WebRTC-Capable Desktop Browser**
   - Microsoft Edge or Google Chrome on Windows 11 (required for `getDisplayMedia` desktop screen-capture WebRTC offer generation).

---

## 2. Backend Startup Instructions & Required Environment Variables

### 2.1 Automated Windows Setup (`INSTALL-WINDOWS.ps1`)
From the repository root in Windows PowerShell:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\INSTALL-WINDOWS.ps1
```

This script:
1. Validates Python 3.11+, Node.js, and npm.
2. Creates `backend\.venv` and installs `backend\requirements.txt` (`fastapi`, `uvicorn[standard]`, `python-dotenv`, `google-genai`, `pydantic`, `opentelemetry-api`).
3. Copies `backend\.env.example` to `backend\.env` (and `frontend\.env.example` to `frontend\.env`) without overwriting existing `.env` files.
4. Installs frontend npm dependencies in `frontend\node_modules`.

### 2.2 Required & Optional Environment Variables (`backend\.env`)

Edit `backend\.env` locally (never commit or share this file):

| Variable | Required? | Default | Purpose |
| :--- | :--- | :--- | :--- |
| `GEMINI_API_KEY` | Required for live AI | *(empty)* | Google Gemini API key for live AI chat/research. If omitted, backend runs in `local_deterministic` fallback mode. |
| `GEMINI_MODEL` | Optional | `gemini-2.5-flash` | Default Gemini model identifier. |
| `NEXORA_ENV` | Optional | `development` | Set to `development` for local testing or `production` for strict secret enforcement (`>= 32` chars). |
| `NEXORA_HOST` | Optional | `127.0.0.1` | FastAPI bind host. Must remain `127.0.0.1` unless behind an authenticated TLS proxy with `NEXORA_ALLOW_REMOTE_BIND=true`. |
| `NEXORA_PORT` | Optional | `8000` | FastAPI listen port (shared deterministically with Vite proxy and startup scripts). |
| `NEXORA_DB_PATH` | Optional | `./nexora.db` | SQLite WAL database path (relative to `backend/`). |
| `SQLITE_BUSY_TIMEOUT_MS` | Optional | `15000` | SQLite lock busy timeout in milliseconds. |
| `ALLOWED_ORIGINS` | Optional | `http://localhost:3000,http://127.0.0.1:3000,http://localhost:5173,http://127.0.0.1:5173` | Comma-separated CORS allowlist (wildcards `*` are automatically stripped). |
| `NEXORA_SECRET` | Required in `production` | Ephemeral CSPRNG in `development` | Signing secret for session tokens and pairing challenges (`>= 32` random characters required when `NEXORA_ENV=production`). |
| `NEXORA_AGENT_URL` | Optional | `http://127.0.0.1:8765` | Loopback URL of the Windows Local Agent Bridge (`desktop-agent/agent.py`). |
| `NEXORA_AGENT_TOKEN` | Required for Desktop Agent | *(empty)* | Shared high-entropy Bearer token (`>= 16` chars in dev, `>= 32` chars in prod) authenticating FastAPI ↔ `desktop-agent`. |
| `NEXORA_STUN_URLS` | Optional (WebRTC) | *(empty — host-only ICE)* | Comma-separated `stun:`/`stuns:` URLs. By default, no third-party STUN servers are queried. |
| `NEXORA_TURN_URL` | Optional (WebRTC) | *(empty)* | `turn:` or `turns:` relay URI for cross-subnet/NAT WebRTC traversal. |
| `NEXORA_TURN_SHARED_SECRET` | Optional (WebRTC) | *(empty)* | Shared coturn REST HMAC-SHA1 secret used by `backend/app/remote_control.py` to mint short-lived ephemeral TURN credentials. |

Generate high-entropy secrets in PowerShell for `NEXORA_SECRET` and `NEXORA_AGENT_TOKEN`:

```powershell
$secret = py -c "import secrets; print(secrets.token_urlsafe(32))"
$agentToken = py desktop-agent\agent.py --generate-token
Write-Host "Set NEXORA_SECRET=$secret and NEXORA_AGENT_TOKEN=$agentToken in backend\.env"
```

### 2.3 Starting the FastAPI Backend

**Option A — Development Launcher (starts both FastAPI on `127.0.0.1:8000` and Vite on `127.0.0.1:3000`):**
```powershell
.\RUN-NEXORA.ps1
```

**Option B — Manual FastAPI Backend Startup (Development Mode):**
```powershell
cd backend
.\.venv\Scripts\Activate.ps1
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

**Option C — Standalone Production ASGI Runner (serves pre-built `frontend\dist` from FastAPI on `127.0.0.1:8000`):**
```powershell
cd frontend
npm run build
cd ..\backend
.\.venv\Scripts\python.exe run_production.py
```

Verify backend health in PowerShell:
```powershell
Invoke-RestMethod -Uri "http://127.0.0.1:8000/health"
```

---

## 3. Desktop Application & Windows Local Agent Startup Instructions

> **Packaging Architecture Note:** NEXORA AI does **not** use Electron (`electron-builder` / `electron-forge`) or a compiled `.exe`/`.msi` Windows installer. The desktop experience consists of:
> 1. The **NEXORA Web/PWA Dashboard** (`frontend/`, served at `http://127.0.0.1:3000` in dev or `http://127.0.0.1:8000` in production mode, installable in Edge/Chrome as a desktop PWA).
> 2. The **Windows Local Agent Bridge** (`desktop-agent/agent.py`, bound strictly to loopback `127.0.0.1:8765`).

### 3.1 Starting the Windows Local Agent Bridge (`127.0.0.1:8765`)
Open a separate PowerShell window:

```powershell
cd desktop-agent
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

# Set the exact same NEXORA_AGENT_TOKEN configured in backend\.env
$env:NEXORA_AGENT_TOKEN = "<PASTE_SAME_NEXORA_AGENT_TOKEN_FROM_BACKEND_ENV>"

# Verify read-only CLI dry-run and execution
py agent.py system_info
py agent.py agent_status --execute

# Start the loopback-only HTTP bridge on 127.0.0.1:8765
py agent.py --serve --host 127.0.0.1 --port 8765
```

### 3.2 Connecting the Desktop Agent in the NEXORA UI
1. Open `http://127.0.0.1:3000` (or `http://127.0.0.1:8000` if using `run_production.py`) in Microsoft Edge or Google Chrome.
2. Navigate to **My Devices** (or click the **Agent Status** indicator in the top bar).
3. Click **Connect / Retry Bridge** and confirm the loopback heartbeat transitions to **Online (`127.0.0.1:8765`)**.

---

## 4. Android APK Build & Installation Instructions

### 4.1 Building (or Verifying) the Canonical Android APKs on Windows 11
Because `build/` is excluded by `.gitignore`, fresh repository clones or container resets do not retain `android-app/app/build/outputs/apk/...` on disk. Build the canonical Android project (`android-app/`) on Windows 11 using the committed Gradle 8.4 wrapper:

```powershell
cd android-app

# Run JVM unit tests (42 tests across RemoteViewModelTest and PairingAdvancedTest)
.\gradlew.bat testDebugUnitTest

# Assemble debug APK (com.nexora.ai.debug) and unsigned release APK (com.nexora.ai)
.\gradlew.bat assembleDebug assembleRelease
```

Verify the generated APKs in PowerShell:
```powershell
Get-Item app\build\outputs\apk\debug\app-debug.apk, app\build\outputs\apk\release\app-release-unsigned.apk | Select-Object FullName, Length
Get-FileHash app\build\outputs\apk\debug\app-debug.apk, app\build\outputs\apk\release\app-release-unsigned.apk -Algorithm SHA256
```

- **Debug APK (`app-debug.apk`):** Package ID `com.nexora.ai.debug`, `versionCode=1`, `versionName="1.0.0"`, `minSdk=26`, `targetSdk=34`, signed with the Android Debug keystore (`CN=Android Debug`). Ready for immediate installation via `adb`.
- **Release APK (`app-release-unsigned.apk`):** Package ID `com.nexora.ai`, `versionCode=1`, `versionName="1.0.0"`, R8-minified (`isMinifyEnabled=true`), **unsigned** unless `NEXORA_KEYSTORE_PATH`, `NEXORA_KEYSTORE_PASSWORD`, `NEXORA_KEY_ALIAS`, and `NEXORA_KEY_PASSWORD` are explicitly provided at build time. Do **not** generate fake production keystores; use `app-debug.apk` for hardware acceptance testing.

### 4.2 Installing `app-debug.apk` via ADB
With an Android emulator running or a physical Android phone connected via USB (see Section 5):

```powershell
adb install -r android-app\app\build\outputs\apk\debug\app-debug.apk
adb shell am start -n com.nexora.ai.debug/com.nexora.ai.MainActivity
```

---

## 5. USB Debugging and ADB Setup

1. On your physical Android phone (Android 8.0 / API 26 or newer), open **Settings → About phone** and tap **Build number** 7 times to unlock **Developer options**.
2. Open **Settings → System → Developer options** and enable **USB debugging**.
3. Connect the phone to your Windows 11 PC using a data-capable USB cable.
4. On the phone screen, accept the **"Allow USB debugging?"** RSA fingerprint prompt.
5. Verify in Windows PowerShell that the device state is `device` (not `unauthorized` or `offline`):
   ```powershell
   adb devices -l
   ```

---

## 6. Emulator vs. Physical Phone Networking & Android API Base URL Configuration

### 6.1 Enforced Android Network Security Policy
Inspect `android-app/app/src/main/res/xml/network_security_config.xml` and `SettingsScreen.kt`:
- **Production default:** `cleartextTrafficPermitted="false"` (HTTPS required; system CA certificates trusted).
- **Development cleartext exceptions:** Cleartext `http://` is permitted **only** for `localhost` and `10.0.2.2`. Arbitrary LAN HTTP URLs (such as `http://192.168.1.x:8000`) are blocked by both `SettingsScreen.kt` validation and Android's `network_security_config.xml`.

### 6.2 Option A — Android Studio Emulator Networking (`10.0.2.2`)
Android Studio's emulator routes `10.0.2.2` directly to the Windows 11 host's `127.0.0.1` loopback interface:
1. Keep FastAPI bound to `127.0.0.1:8000` on Windows 11.
2. Launch **Nexora AI** on the Android emulator and open **Settings & Configuration**.
3. Enter Backend URL:
   ```text
   http://10.0.2.2:8000/
   ```
4. Tap **Save Backend URL** and confirm the message `"Backend URL saved."` appears.
5. **Important QR Origin Matching Note:** Because `PairingViewModel.parsePairingQrPayload()` strictly verifies that the `origin` parameter inside the QR code (`nexora://pair?v=1&cid=...&t=...&origin=...`) matches the configured Backend URL origin (`normalizeHttpOrigin`), when testing on an emulator with `http://10.0.2.2:8000/`, ensure the pairing challenge is generated with `origin=http://10.0.2.2:8000` (or test via `adb reverse` + `http://localhost:8000/` as shown in Section 6.3 so both the Windows browser at `http://localhost:8000` and the Android device agree on `http://localhost:8000`).

### 6.3 Option B — Physical Phone (or Emulator) USB Networking via `adb reverse` (`http://localhost:8000/`)
Using `adb reverse` tunnels port `8000` (and optionally port `3000`) on the Android device's `localhost` directly over USB to `127.0.0.1` on Windows 11. This works identically on physical phones and emulators without exposing FastAPI on your Wi-Fi LAN or relaxing TLS rules:

1. Run in Windows PowerShell:
   ```powershell
   adb reverse tcp:8000 tcp:8000
   adb reverse tcp:3000 tcp:3000
   adb reverse --list
   ```
2. On Windows 11, open the NEXORA dashboard using `http://localhost:3000` (or `http://localhost:8000` in standalone production mode) so the desktop's origin uses `localhost`.
3. On the Android phone, open **Nexora AI → Settings & Configuration**.
4. Set **Backend URL** to:
   ```text
   http://localhost:8000/
   ```
   *(Or `http://localhost:3000/` if routing API calls through the Vite dev proxy on port 3000).*
5. Tap **Save Backend URL**.
6. Force-close and relaunch the Android app to verify that `KEY_BASE_URL` persists across cold restarts via `EncryptedSharedPreferences`.

---

## 7. QR Pairing and Desktop Approval Workflow

Execute this step-by-step sequence to verify Phase 12D.10 pairing compatibility against `backend/app/mobile_pairing.py`:

1. **Start Redacted Logcat Monitor on Windows 11:**
   ```powershell
   adb logcat -c
   adb logcat NexoraNetwork:D AndroidRuntime:E *:S
   ```
2. **Generate Pairing QR on Windows Desktop:**
   - In the NEXORA Desktop web UI (`http://localhost:3000` or `http://localhost:8000`), open **My Devices → Pair Mobile Companion**.
   - Generate a new one-time pairing QR code. Confirm the QR payload follows:
     `nexora://pair?v=1&cid=<challenge_id>&t=<pairing_token>&origin=<encoded_origin>`
3. **Scan QR on Android Companion:**
   - On Android, navigate to **Secure Device Pairing** and tap **Scan Pairing QR Code**.
   - Grant the runtime `android.permission.CAMERA` prompt.
   - Point the camera at the desktop QR code.
   - Verify:
     - CameraX + ML Kit decodes the QR code once and transitions immediately to **Waiting for PC Approval...** (`PairingState.ClaimedPendingApproval`).
     - Continuous camera frames do **not** trigger duplicate `POST /mobile/pairing/claim` requests (`isClaimInFlight` lock).
     - `CameraX` preview unbinds cleanly as soon as the screen leaves `PairingState.Scanning`.
4. **Approve Pairing on Windows Desktop:**
   - Confirm the desktop UI shows the pending claim for `"Android Companion"` (platform `"android"`).
   - Click **Approve** on the desktop UI (note whether `app_operations` scope is enabled or disabled for Emergency Stop testing in Section 9).
5. **Verify Token Redemption on Android:**
   - Android polls `GET /mobile/pairing/challenges/{challenge_id}?poll_secret=...` every 3 seconds.
   - Upon `"approved"` status, Android calls `POST /mobile/pairing/redeem` and transitions to **Successfully Paired!** (`PairingState.Connected(deviceId)`).
   - Confirm in `adb logcat` that sensitive lines are replaced with `[SENSITIVE DATA REDACTED]` and no `pairing_token`, `claim_secret`, `poll_secret`, or `access_token` is printed.
6. **Negative Pairing Tests:**
   - Scan an expired QR code (`> TTL`) and confirm Android transitions to **QR Code Expired** (`HTTP 410`).
   - Scan a fresh QR code, click **Reject** on the desktop UI, and confirm Android transitions to **Pairing Rejected**.
   - Scan a QR code whose `origin` does not match the Android app's configured **Backend URL** and confirm Android rejects it client-side with `"Invalid or untrusted pairing QR code."` before making any network call.

---

## 8. Live WebRTC Screen Viewing Checks

Execute this sequence to verify view-only WebRTC streaming (`backend/app/remote_control.py` ↔ `frontend/src/utils/webrtcClient.ts` ↔ Android `WebRtcClient.kt` / `RemoteViewModel.kt`):

1. **Start a Screen-Sharing Session on Windows Desktop:**
   - In the NEXORA Desktop UI (**My Devices → Remote Screen Sharing**), start a new screen-sharing session and select a monitor or window in the browser's `getDisplayMedia` picker.
   - Confirm the session is listed in `awaiting_mobile` status.
2. **Discover and Join Session on Android:**
   - On Android, open **Connected PC Screen View** (`ConnectedPcScreen`).
   - Tap **Refresh** (`GET /remote/companion/sessions`) and confirm the active desktop session appears.
   - If the desktop session requires a session auth token, enter it in the optional token field; then tap **View Screen** (`POST /remote/companion/sessions/{session_id}/join`).
3. **Verify SDP & Trickle ICE Negotiation:**
   - Desktop browser detects mobile join, creates a `sendonly` video SDP offer, and uploads it to FastAPI.
   - Android polls `GET /remote/companion/sessions/{session_id}/signals?since_ice_seq=...` every `1200ms`.
   - Android applies the remote offer, creates a `recvonly` SDP answer (`OfferToReceiveVideo=true`, `OfferToReceiveAudio=false`, zero local media tracks added), submits `POST /remote/companion/sessions/{session_id}/answer`, and exchanges Trickle ICE candidates (`POST /remote/companion/sessions/{session_id}/ice`).
4. **Verify Live Video Rendering & View-Only Enforcement:**
   - Confirm the Android UI transitions to **Live Screen Stream Active (View-Only)** (`RemoteState.Connected`) and renders live Windows 11 desktop frames inside `SurfaceViewRenderer`.
   - Confirm the ICE privacy notice banner is visible.
   - Tap, drag, or long-press the video surface on Android and confirm **zero** mouse, keyboard, or touch events are transmitted to the Windows PC.
   - Confirm **zero** audio tracks or microphone permissions (`RECORD_AUDIO`) are requested or active.
5. **Verify Lifecycle & Recovery Window (Phase 12D.8 Verification):**
   - **Screen Rotation:** Rotate the Android phone between portrait and landscape (`isChangingConfigurations == true`). Confirm the stream continues without disconnecting.
   - **Backgrounding (`ON_STOP`):** Press the Android Home button (`Lifecycle.Event.ON_STOP` with `isChangingConfigurations == false`). Confirm `ConnectedPcScreen` calls `viewModel.stopViewing()` and sends `POST /remote/companion/sessions/{session_id}/disconnect`.
   - **8-Second Recovery Timeout:** Rejoin a live stream, then disable `adb reverse` (or disconnect Wi-Fi) for `> 8 seconds` (`DISCONNECT_RECOVERY_TIMEOUT_MS = 8000L`). Confirm `RemoteViewModel` transitions from `"Connection interrupted. Attempting WebRTC recovery..."` to `RemoteState.Disconnected("WebRTC connection lost after recovery window...")` without self-cancelling its cleanup coroutine.

---

## 9. Emergency Stop Verification

Verify both permission-denied (`HTTP 403`) and authorized (`HTTP 200`) paths for Global Emergency Stop (`POST /remote/companion/emergency-stop`):

1. **Case A — Paired Device WITHOUT `app_operations` Scope (`HTTP 403`):**
   - Pair the Android device with standard `remote_view` scope only (without granting `app_operations`).
   - On Android **Connected PC Screen View**, tap **Emergency Stop** in the top app bar.
   - Confirm the **Confirm Global Emergency Stop** modal dialog appears.
   - Tap **Trigger Emergency Stop**.
   - **Expected Result:** Server returns `HTTP 403`. Android dismisses the modal, keeps the current state honest (does **not** falsely claim Emergency Stop succeeded), and displays the error card:
     `"Permission denied (HTTP 403): This paired device lacks the required 'app_operations' scope for Emergency Stop."`
2. **Case B — Paired Device WITH `app_operations` Scope (`HTTP 200`):**
   - Grant `app_operations` scope to the paired device (or pair with `app_operations` enabled) and start a live WebRTC screen-sharing session.
   - Tap **Emergency Stop → Trigger Emergency Stop** on Android.
   - **Expected Result:**
     - Server returns `HTTP 200` (`emergency_stopped = true`).
     - Active WebRTC session terminates immediately on both Android and the Windows PC.
     - Android displays the red banner: `"Global Emergency Stop is active on the PC. Reset it locally on NEXORA Desktop before starting new sessions."`
     - Attempting to start or join a new session returns `HTTP 423` (`EMERGENCY_STOPPED`) until Emergency Stop is explicitly reset locally on the Windows PC.

---

## 10. Unpairing versus Server-Side Credential Revocation

Testing must explicitly distinguish local Android unpairing from server-side device revocation:

1. **Local Android Unpair (`PairingViewModel.unpairDevice()`):**
   - On Android **Secure Device Pairing**, tap **Unpair Device**.
   - **What it does:** Calls `PairingRepository.unpair()`, which deletes `KEY_AUTH_TOKEN` and `KEY_DEVICE_ID` from local `EncryptedSharedPreferences` (`nexora_secure_prefs`). Android immediately blocks session discovery/joining locally.
   - **What it does NOT do:** It does **not** call the FastAPI backend to revoke the credential server-side, because `POST /mobile/devices/{device_id}/revoke` (`backend/app/main.py:1750`) is gated by `RequireDeviceOps` (primary desktop operator authentication) rather than companion `RequirePairedDevice` auth.
2. **Server-Side Credential Revocation (`POST /mobile/devices/{device_id}/revoke`):**
   - Pair the Android device so it holds an active credential in `EncryptedSharedPreferences`.
   - On the **Windows Desktop UI** (**My Devices**), click **Revoke** next to the paired Android device.
   - On Android, navigate to **Connected PC Screen View** and tap **Refresh** (or attempt to join a session).
   - **Expected Result:** FastAPI rejects the revoked bearer token with `HTTP 401`. Android maps `401` to `RemoteErrorKind.UNAUTHORIZED`, sets `requiresRepairing = true`, and displays `"Device credential is invalid, expired, or revoked. Please re-pair your device."` with a **Go to Pairing** button.

---

## 11. Troubleshooting Common Connection Failures

| Symptom | Root Cause | Resolution |
| :--- | :--- | :--- |
| Android Settings rejects `http://192.168.x.x:8000` | `SettingsScreen.kt` and `network_security_config.xml` block cleartext HTTP except `localhost` and `10.0.2.2`. | Use USB `adb reverse tcp:8000 tcp:8000` with `http://localhost:8000/`, use emulator `http://10.0.2.2:8000/`, or place FastAPI behind a valid TLS (`https://`) reverse proxy. |
| `"Invalid or untrusted pairing QR code"` immediately on scan | QR `origin` parameter does not match the Backend URL saved in Android **Settings**. | Ensure the URL in Android **Settings** has the exact same scheme, host, and port as the `origin` embedded in the desktop QR code (e.g., both `http://localhost:8000`). |
| `Network error while trying to claim pairing challenge` | `adb reverse` tunnel dropped after USB reconnect, or FastAPI is not running on port `8000`. | Re-run `adb reverse tcp:8000 tcp:8000` and verify `Invoke-RestMethod http://127.0.0.1:8000/health` on Windows 11. |
| WebRTC stays on `"Joined session. Waiting for PC screen offer..."` | Desktop browser tab is minimized/throttled or did not start `getDisplayMedia` capture. | Keep the NEXORA Desktop browser tab active on Windows 11 and ensure screen capture was granted in Edge/Chrome. |
| WebRTC ICE fails (`ICE connection lost`) across different networks | Default ICE mode is host-only (`iceServers: []`); cross-subnet/cellular networks require TURN. | Keep PC and phone on the same host/LAN for host-candidate ICE, or configure `NEXORA_TURN_URL` and `NEXORA_TURN_SHARED_SECRET` in `backend\.env`. |

---

## 12. Security Precautions for Local Testing

1. **Loopback Binding Only:** Keep FastAPI (`127.0.0.1:8000`) and the Windows Desktop Agent (`127.0.0.1:8765`) bound strictly to loopback. Do not bind to `0.0.0.0` or open Windows Firewall ports on untrusted networks.
2. **Never Log or Share Secrets:** Do not paste `GEMINI_API_KEY`, `NEXORA_SECRET`, `NEXORA_AGENT_TOKEN`, `NEXORA_TURN_SHARED_SECRET`, or QR pairing tokens into issue trackers, screenshots, or chat logs.
3. **Revoke Test Devices After QA:** When hardware acceptance testing is complete, revoke all test mobile credentials from **My Devices** on the desktop UI AND tap **Unpair Device** on the Android handset.
4. **Do Not Distribute Unsigned or Debug APKs as Production Releases:** `app-debug.apk` is signed with a debug key for QA only, and `app-release-unsigned.apk` is unsigned. Production distribution requires signing with a hardware-backed or restricted release keystore and completing full physical-device sign-off.
