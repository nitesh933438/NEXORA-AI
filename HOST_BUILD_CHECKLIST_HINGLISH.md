# NEXORA AI — Windows & Android Host Build Checklist (Hinglish)

Yeh checklist aapko **Windows 10/11 x64 host PC** par NEXORA AI ke native builds (`.exe` installer, portable `.exe`, aur Android `app-debug.apk`) execute karne me madad karegi.

---

## 1. Host System Requirements & Prerequisites

### A. Common Toolchain (Windows PC)
1. **Node.js 20.19.0+ LTS**: Download from [nodejs.org](https://nodejs.org/). Verify: `node -v`
2. **Python 3.11+**: Download from [python.org](https://www.python.org/) (*Make sure to check "Add python.exe to PATH"*). Verify: `python --version`
3. **PyInstaller**: Automatically checked/installed by build scripts, or run: `pip install pyinstaller`

### B. Android Native Build Prerequisites
1. **Eclipse Temurin JDK 17 (Recommended)** or **JDK 21**:
   - **Important:** AGP 8.11.1 and Gradle 8.13 fail with Java 26. Make sure `JAVA_HOME` points to JDK 17 and `%JAVA_HOME%\bin` is at the start of `PATH`.
   - Verify: `java -version` and `javac -version` must both show matching version `17` (or `21`).
2. **Android Studio & Android SDK**:
   - Install Android Studio or Android SDK Command-line Tools.
   - Install **Android SDK Platform 36** (`platforms;android-36`) and **Build-Tools** (`build-tools;35.0.0` or `36.0.0`).
   - Set environment variable `ANDROID_HOME` (e.g. `C:\Users\<Username>\AppData\Local\Android\Sdk`).

---

## 2. Step-by-Step Build Instructions (PowerShell / CMD)

*Sabhi commands repository root (`/app/applet`) se run karein.*

### Step 1: Windows Desktop EXE + Installer + Standalone Backend
```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\build-windows.ps1 -Mode all -IncludeBackend
```
- **Expected Output (`desktop-app\release-builds\`):**
  - `NEXORA-AI-Setup-1.0.0-x64.exe` (NSIS Installer)
  - `NEXORA-AI-Portable-1.0.0-x64.exe` (Portable Executable)
  - `windows-build-manifest.json` & `windows-build.log`

### Step 2: Android Debug APK (Beginner Friendly — No Keystore Required)
```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\build-android.ps1 -Target debug
```
- **Expected Output (`android-app\app\build\outputs\apk\debug\`):**
  - `app-debug.apk` (`DEBUG_DEV_ONLY`)
  - `android-build-manifest.json` & `android-build.log`

### Step 3: Android Unsigned Release APK (Evaluation / Testing Only)
```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\build-android.ps1 -Target apk -AllowUnsigned
```
- **Note:** Unsigned APKs are strictly for local emulator or developer testing and cannot be published to Google Play.

### Step 4: Android Signed Production APK + AAB
Apne owner keystore credentials set karein (kabhi git me commit na karein):
```powershell
$env:NEXORA_KEYSTORE_PATH = "C:\path\to\your-release-key.jks"
$env:NEXORA_KEYSTORE_PASSWORD = "YOUR_STORE_PASSWORD"
$env:NEXORA_KEY_ALIAS = "YOUR_ALIAS"
$env:NEXORA_KEY_PASSWORD = "YOUR_KEY_PASSWORD"
powershell -ExecutionPolicy Bypass -File .\scripts\build-android.ps1 -Target all
```

---

## 3. LAN Secure Setup & Pairing (Android to PC)

1. Windows PC par OpenSSL installed hona chahiye (e.g. Git for Windows ya `winget install ShiningLight.OpenSSL.Light`).
2. Run from repository root (apna PC LAN IP dalein):
   ```bat
   SETUP-LAN-SECURE.bat 192.168.1.150
   ```
3. Start backend with TLS (`NEXORA_ALLOW_LAN_BIND=true`, certfile, keyfile).
4. Open Android app -> **Find NEXORA PCs (Wi-Fi)** -> Verify **64-character SHA-256 TLS fingerprint** -> Scan QR code to pair securely.

---

## 4. Troubleshooting & Common Issues

- **Java 26 vs javac 17 Conflict:** If `java -version` shows Java 26 while `javac` is 17, run this in PowerShell before building:
  ```powershell
  $env:JAVA_HOME = "C:\Program Files\Eclipse Adoptium\jdk-17"
  $env:PATH = "$env:JAVA_HOME\bin;$env:PATH"
  ```
- **Android SDK Platform 36 Missing:** Run `sdkmanager "platforms;android-36" "build-tools;35.0.0"`.
- **Gemini API Key:** Set `GEMINI_API_KEY=` inside `backend\.env` for live AI chat and research. **Never commit `.env` or keystore files to git.**
- **Gmail & Google Calendar:** Intentionally excluded per owner directive.
