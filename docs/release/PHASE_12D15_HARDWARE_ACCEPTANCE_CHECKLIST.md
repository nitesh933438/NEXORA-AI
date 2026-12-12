# NEXORA AI — Phase 12D.15 Hardware Acceptance Test Runbook & Checklist

> **Status Notice:** This guide covers physical Android device installation via USB debugging and a structured QA test checklist. No physical device test has been executed inside this headless Linux container environment. All runtime acceptance tests remain **PENDING HARDWARE VERIFICATION**.

---

## 1. Windows 11 + Physical Android Device Installation Guide

### Prerequisites
1. Windows 11 PC with Android SDK Platform-Tools (`adb`) installed.
2. Android phone running Android 8.0 (API 26) or newer.
3. Exported debug APK located at `release-artifacts/android/debug/app-debug.apk` (or `android-app/app/build/outputs/apk/debug/app-debug.apk`).

### Step-by-Step Installation
1. **Enable Developer Options on Android:**
   - Go to **Settings → About phone**, tap **Build number** 7 times until *"You are now a developer"* appears.
   - Go to **Settings → System → Developer options** and enable **USB debugging**.
2. **Connect via USB & Authorize:**
   - Plug the phone into your Windows 11 PC using a data USB cable.
   - Run in PowerShell:
     ```powershell
     adb devices -l
     ```
   - Accept the **"Allow USB debugging?"** RSA prompt on your phone screen. Verify state shows `device`.
3. **Tunnel Backend Port (`adb reverse`):**
   - To let the Android app connect directly to your local FastAPI backend (`http://localhost:8000`) without changing network security rules or exposing ports to your Wi-Fi router, tunnel port 8000:
     ```powershell
     adb reverse tcp:8000 tcp:8000
     adb reverse --list
     ```
4. **Install Debug APK:**
   ```powershell
   adb install -r release-artifacts/android/debug/app-debug.apk
   ```
5. **Launch App:**
   ```powershell
   adb shell am start -n com.nexora.ai.debug/com.nexora.ai.MainActivity
   ```

---

## 2. Hardware Acceptance Test Checklist

| # | Test Case / Scenario | Expected Result / Verification Criteria | Status |
| :--- | :--- | :--- | :--- |
| **1** | **APK Installation & Launch** | App installs successfully without parsing errors. Cold starts to Home Dashboard / Pairing screen with zero crashes. | **Pending Hardware Test** |
| **2** | **Navigation & UI Responsiveness** | Smooth bottom/top navigation between Home, Pairing, Connected PC Screen, and Settings. Independent scrolling works correctly. | **Pending Hardware Test** |
| **3** | **API Base URL Configuration** | In Settings, configuring `http://localhost:8000/` (with `adb reverse`) saves successfully and persists across app restarts. | **Pending Hardware Test** |
| **4** | **CameraX QR Scanning** | Tapping "Scan Pairing QR Code" prompts for camera permission (no microphone prompt requested). CameraX preview opens and ML Kit decodes the desktop pairing QR code. | **Pending Hardware Test** |
| **5** | **Desktop Approval Flow** | Scanning a QR code sends `POST /mobile/pairing/claim`. App transitions to "Waiting for PC Approval..." (`ClaimedPendingApproval`). Approving on desktop triggers token redemption and transitions to "Successfully Paired!" (`Connected`). | **Pending Hardware Test** |
| **6** | **Credential Persistence** | Force-closing the app and relaunching restores the paired state (`Connected` with stored device ID) without requiring re-pairing. | **Pending Hardware Test** |
| **7** | **Live WebRTC Screen Viewing** | Selecting an active Windows screen-sharing session joins successfully, negotiates `sendonly` / `recvonly` SDP, exchanges Trickle ICE, and renders live video inside `SurfaceViewRenderer`. | **Pending Hardware Test** |
| **8** | **View-Only & Zero Audio Enforcements** | Interacting with the video stream transmits zero touch/mouse/keyboard events. Zero audio tracks or microphone permissions are requested or active. | **Pending Hardware Test** |
| **9** | **Rotation & Background Recovery** | Rotating the phone preserves the active WebRTC stream (`isChangingConfigurations == true`). Pressing Home (`ON_STOP`) cleanly disconnects the session. | **Pending Hardware Test** |
| **10** | **Emergency Stop** | Triggering Emergency Stop from Android returns `HTTP 403` if scope is missing, or `HTTP 200` + immediate session termination & desktop lock if `app_operations` scope is granted. | **Pending Hardware Test** |
| **11** | **Local Unpair vs. Server Revocation** | Tapping "Unpair Device" clears local `EncryptedSharedPreferences`. Revoking the device from the desktop UI (`POST /mobile/devices/{id}/revoke`) causes subsequent API calls to return `HTTP 401`, prompting re-pairing. | **Pending Hardware Test** |
