# NEXORA AI — Installation & Cross-Device Pairing Guide

## 1. Windows PC Setup

1. Install prerequisites on Windows 10/11 (x64):
   - Python 3.11+
   - Node.js 20 LTS
   - (For Android builds) Microsoft/Eclipse Temurin JDK 17 + Android Studio SDK Platform 36
2. Run the Windows installer / setup script from the repository root:
   ```powershell
   .\INSTALL-WINDOWS.ps1
   ```
3. Configure `.env` with your `GEMINI_API_KEY` and security tokens (`NEXORA_AUTH_TOKEN`, `NEXORA_AGENT_TOKEN`).
4. Start NEXORA locally (or launch the packaged Electron desktop app):
   ```powershell
   .\START-NEXORA.ps1
   ```
5. For LAN HTTPS with self-signed TLS fingerprint pinning, run `SETUP-LAN-SECURE.bat` and note the 64-character SHA-256 certificate fingerprint.

## 2. Android Companion Installation & Pairing

1. Install the Android APK built from `android-app/` (`scripts/build-android.ps1`) onto your Android 10+ phone.
2. Open **Settings** on Android:
   - Enter your Windows LAN HTTPS origin (`https://<PC_LAN_IP>:8443`) OR your cloud URL (`https://nexora.example.com`).
   - For self-signed LAN HTTPS, enter the 64-character SHA-256 TLS certificate fingerprint and tap **Save TLS Pin**.
3. On Windows NEXORA UI, open **Device Pairing** -> **Generate Pairing QR**.
4. On Android, open **Pairing** -> **Scan QR Code** (or **Find NEXORA PCs on Wi-Fi** via mDNS).
5. On Windows, explicitly **Approve** the pairing request and grant least-privilege scopes (`read_only`, `app_operations`, `remote_screen_view`).
   - **Never** grant unnecessary scopes to untrusted devices.

## 3. Using JARVIS Voice, Screen Sharing & Remote Control

- **Voice & Text (Hindi / Hinglish / English):** Open **AI Assistant**, speak or type naturally (e.g., *"Jarvis, mera PC status batao"* or *"Kal subah 9 baje reminder lagao"*). Mutating actions always show a confirmation card before executing.
- **Foreground Mic & Wake Word (Opt-In):** Android mic capture displays a persistent `"NEXORA Microphone Active"` notification with an instant **Stop Mic** button. Wake-word gate is OFF by default and only arms when manually toggled on.
- **Remote Screen View & Control:** From **Connected PC**, join an active PC screen-share session. By default it starts in **View-Only** mode. Tap **Request Remote Control** and grant **Local PC Consent** on Windows to enable touchpad pointer/scroll/keyboard controls.
- **Emergency Stop:** Available in one tap on Android and Windows (`POST /mobile/companion/emergency-stop`). Immediately locks remote input, desktop automation, and background wake-word listening until explicitly reset on the PC.

> **Exclusions:** Gmail and Google Calendar are intentionally not supported in NEXORA AI.
