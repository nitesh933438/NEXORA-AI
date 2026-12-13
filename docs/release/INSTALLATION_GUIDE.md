# NEXORA AI — NATIVE INSTALLATION & RUNTIME GUIDE

**Version:** 1.0.0  
**Target Platforms:** Windows 10/11 x64, Android 8.0+ (API 26+)  

---

## 1. SYSTEM REQUIREMENTS

### Windows 10 / 11 Desktop
- **Operating System:** Windows 10 (version 1903+) or Windows 11 64-bit.
- **Hardware:** Intel Core i5 or AMD Ryzen equivalent, 8 GB RAM (16 GB recommended), 2 GB free disk space.
- **Audio:** Working microphone for voice input and speakers/headphones for speech synthesis.
- **Network:** Local Area Network (Wi-Fi or Ethernet) for desktop-to-mobile companion pairing.

### Android Companion
- **Operating System:** Android 8.0 Oreo (API 26) through Android 15 / 16 (API 36).
- **Hardware:** Quad-core processor, 3 GB RAM, camera (for QR pairing), microphone.

---

## 2. WINDOWS INSTALLATION & SETUP

### Option A: Running from the NSIS Installer (Recommended)
1. Run `NEXORA-AI-Setup-1.0.0-x64.exe`.
2. Follow the setup wizard to choose your installation directory (default: `%LOCALAPPDATA%\Programs\NEXORA AI`).
3. Select whether to create a Desktop and Start Menu shortcut.
4. Click **Install**. The installer will configure the Electron shell and bundled Python backend runtime automatically.
5. Launch **NEXORA AI** from your desktop or Start Menu.

### Option B: Building Locally with One Command
If you have the source package on a Windows machine:
1. Open PowerShell as Administrator.
2. Ensure Node.js (>=20) and Python (>=3.11) are in your PATH.
3. Run the one-command build script:
   ```powershell
   # Standard production build (builds installer and portable with backend):
   .\scripts\build-windows.ps1

   # Or with explicit parameters:
   .\scripts\build-windows.ps1 -Mode all -IncludeBackend
   ```
4. The compiled installer and portable executable will be placed in `desktop-app/release-builds/`.

### Windows First-Time Launch & Permissions
- When launched, NEXORA starts its background backend service automatically on `127.0.0.1:8000`.
- Grant Windows microphone permission when prompted by the application.
- If desktop automation is enabled, approve read-only or application-switching actions when prompted on the Live Plan Inspector HUD.
- The global Emergency Stop shortcut (`Ctrl + Shift + Esc` or clicking the red STOP button in the top bar) halts all background tasks instantly.

---

## 3. ANDROID COMPANION INSTALLATION & SETUP

### Option A: Installing the Release APK
1. Transfer `app-release.apk` to your Android device via USB, Google Drive, or local transfer.
2. Open your device file manager, tap the APK, and enable "Install from unknown sources" if prompted.
3. Tap **Install** and open **NEXORA AI**.

### Option B: Building Locally with One Command
If you have the source package with Android SDK installed:
1. Open PowerShell or terminal.
2. Ensure `ANDROID_HOME` points to your Android SDK and JDK 17 is installed.
3. Run:
   ```powershell
   # For beginner zero-keystore Debug APK (Recommended):
   .\scripts\build-android.ps1 -Target debug

   # For local unsigned release evaluation (no keystore needed):
   .\scripts\build-android.ps1 -Target apk -AllowUnsigned

   # If you have your release signing keystore configured:
   .\scripts\build-android.ps1 -Target apk
   # (or: .\scripts\build-android.ps1 -Target release)
   ```
4. The generated APK will be placed in:
   - Debug: `android-app/app/build/outputs/apk/debug/app-debug.apk`
   - Unsigned: `android-app/app/build/outputs/apk/release/app-release-unsigned.apk`
   - Signed: `android-app/app/build/outputs/apk/release/app-release.apk`

### Pairing Android with Windows Desktop
1. Ensure both your Windows PC and Android phone are connected to the same local Wi-Fi or LAN.
2. On Windows, run `SETUP-LAN-SECURE.bat` to configure the local TLS certificate for your PC's LAN IP.
3. In the Windows NEXORA app, navigate to **My Devices** -> **Add New Device**.
4. On Android, open NEXORA, tap **Scan Pairing QR**, and scan the QR code displayed on the Windows desktop (or enter the PC's IP and pairing code manually).
5. A confirmation dialog appears on the Windows desktop HUD. Click **Approve**.
6. The Android companion is now paired with authenticated session tokens and can submit voice commands and sync tasks.

---

## 4. GEMINI API KEY CONFIGURATION

NEXORA AI requires a Google Gemini API key to power its natural-language intelligence, multilingual conversation, and semantic reasoning.

### How to Obtain an API Key
1. Go to **Google AI Studio** at [https://aistudio.google.com/](https://aistudio.google.com/).
2. Sign in with your Google account.
3. Click **Get API key** and select or create a Google Cloud project.
4. Copy your API key (starts with `AIza...`).

### How to Configure the Key Securely
1. In the NEXORA backend directory, create or edit the `.env` file (copy from `.env.example`):
   ```bash
   cp backend/.env.example backend/.env
   ```
2. Set the `GEMINI_API_KEY` variable:
   ```ini
   GEMINI_API_KEY=AIzaSyYourActualSecretKeyHere
   ```
3. Alternatively, set it as a system environment variable on Windows:
   ```powershell
   [System.Environment]::SetEnvironmentVariable("GEMINI_API_KEY", "AIzaSyYourActualSecretKeyHere", "User")
   ```
4. Restart the NEXORA application.
5. The backend validates the key against Google Gemini servers upon first query and reports healthy status on the **Overview** dashboard.

> **Security Note:** Never commit `.env` or paste your API key into git repositories, issue trackers, or public chat channels.

---

## 5. TROUBLESHOOTING & EMERGENCY RECOVERY

| Issue | Cause | Solution |
| :--- | :--- | :--- |
| **Backend Offline (Red status dot)** | Python runtime failed to start or port 8000 is occupied. | Check if another app uses port 8000 (`netstat -ano \| findstr 8000`). Restart NEXORA using `START-NEXORA.ps1`. |
| **Gemini 401 Unauthorized** | Invalid or expired API key. | Verify `GEMINI_API_KEY` in `backend/.env`. Check for accidental spaces or quotes. |
| **Gemini 429 Resource Exhausted** | Free tier quota exceeded. | Wait 60 seconds or switch to a billing-enabled project in Google AI Studio. |
| **Android Pairing Failed (Connection Refused)** | Windows Firewall blocking port 8000 or devices on different subnets. | In Windows Defender Firewall, allow incoming TCP connections for port 8000 on private networks. |
| **Microphone Not Hearing Speech** | Audio permission denied in Windows/browser. | In Windows Settings -> Privacy & Security -> Microphone, verify desktop apps are allowed microphone access. |
| **Emergency Stop Active** | Emergency Stop was triggered. | In the top bar, click the orange **Emergency Stop Active** badge and select **Resume Operations** to unlock. |
