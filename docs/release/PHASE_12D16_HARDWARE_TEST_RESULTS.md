# NEXORA AI — Phase 12D.16 Hardware Test Results & Execution Report

- **Test Execution Date:** `2026-12-07`
- **Environment Limitation Notice:** This report records test results using the standardized `NOT RUN` / `PASS` / `FAIL` / `BLOCKED` taxonomy. Because Google AI Studio is a headless cloud environment without USB access to personal Windows PCs or physical Android handsets, all physical device tests are officially recorded as **NOT RUN** (Pending execution by user on Windows 11 host).
- **Canonical Android Project:** `android-app/`
- **Verified Debug APK:** `release-artifacts/hardware-test/app-debug.apk`
- **Verified SHA-256:** `31e7ef70c46615ded2a96ebced437e63bca4408b027bd4d3b41ab1976252dcbd`

---

## Hardware Test Execution Matrix

| Test ID | Test Category & Scenario | Test Status | Observed Behavior / Evidence / Notes |
| :--- | :--- | :--- | :--- |
| **HW-01** | **ADB Connection & Device Discovery** (`adb devices`) | **NOT RUN** | Pending user execution on Windows 11 host (`adb devices -l`). |
| **HW-02** | **APK Installation & Launch** (`adb install -r app-debug.apk`) | **NOT RUN** | Pending debug APK sideloading and intent launch (`com.nexora.ai.debug`). |
| **HW-03** | **USB Reverse Networking** (`adb reverse tcp:8000 tcp:8000`) | **NOT RUN** | Pending port tunneling so Android can reach `http://localhost:8000/`. |
| **HW-04** | **Backend API Base URL Persistence** | **NOT RUN** | Pending configuration of `http://localhost:8000/` in Android Settings and cold restart check. |
| **HW-05** | **CameraX QR Scanning & Permission** | **NOT RUN** | Pending camera permission prompt, ML Kit barcode decoding, and single-claim lock. |
| **HW-06** | **Desktop Pairing Approval & Redemption** | **NOT RUN** | Pending `POST /mobile/pairing/claim`, desktop approval prompt, and token redemption. |
| **HW-07** | **Encrypted Credential Persistence** | **NOT RUN** | Pending app restart verification confirming stored session survives process death. |
| **HW-08** | **Live WebRTC Screen Viewing** | **NOT RUN** | Pending `sendonly` → `recvonly` SDP negotiation, Trickle ICE exchange, and `SurfaceViewRenderer` video paint. |
| **HW-09** | **View-Only & Zero-Audio Verification** | **NOT RUN** | Pending verification that zero mouse/keyboard input is injected and zero audio/mic tracks are active. |
| **HW-10** | **Lifecycle & Recovery Window** | **NOT RUN** | Pending screen rotation test and 8-second transient network loss recovery timer test. |
| **HW-11** | **Emergency Stop (HTTP 403 vs HTTP 200)** | **NOT RUN** | Pending permission-denied scope check (`HTTP 403`) and authorized global termination (`HTTP 200`). |
| **HW-12** | **Local Unpair vs. Server Revocation** | **NOT RUN** | Pending verification of local token removal (`EncryptedSharedPreferences`) vs server-side revocation (`POST /mobile/devices/{id}/revoke`). |

---

## Test Execution Instructions for Windows 11 Host

To execute the tests above on your physical Windows 11 PC and update this report with `PASS` statuses:

1. **Copy Test Package:**
   Copy `release-artifacts/hardware-test/` to your Windows 11 PC.
2. **Start Backend & Desktop Agent:**
   ```powershell
   # Window 1: FastAPI Backend
   cd backend
   .\.venv\Scripts\Activate.ps1
   uvicorn app.main:app --reload --host 127.0.0.1 --port 8000

   # Window 2: Windows Local Agent Bridge
   cd desktop-agent
   .\.venv\Scripts\Activate.ps1
   $env:NEXORA_AGENT_TOKEN = "<your_token>"
   py agent.py --serve --host 127.0.0.1 --port 8765
   ```
3. **Connect Phone & Install APK:**
   ```powershell
   adb devices -l
   adb install -r app-debug.apk
   adb reverse tcp:8000 tcp:8000
   adb shell am start -n com.nexora.ai.debug/com.nexora.ai.MainActivity
   ```
4. **Execute Checklist & Record Results:**
   Follow `HARDWARE_ACCEPTANCE_CHECKLIST.md` and update each test status from `NOT RUN` to `PASS` upon successful verification.
