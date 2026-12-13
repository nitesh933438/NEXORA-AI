# NEXORA AI — Phase 15 Native Host Build Execution Guide

**Document Version:** 1.0.0  
**Target Release:** NEXORA AI v1.0.0 Production Release  
**Execution Environment:** Native Windows 10/11 x64 Host PC  
**Status:** READY FOR NATIVE HOST EXECUTION  
**Scope Boundary:** Windows x64 Desktop (NSIS + Portable) & Android Companion (APK + AAB)  
**Excluded Connectors:** Gmail and Google Calendar OAuth (excluded per owner directive)

---

## 1. Executive Summary & Host Execution Context

The NEXORA AI codebase has completed all code-level preparation, regression test suites (133 backend tests, 13 desktop security tests, frontend DSP/unit tests), Vite production compilation, and secret hygiene audits within the engineering workspace.

### Environment Boundary Notice
The AI Studio container environment is a headless Linux container that lacks:
1. Native Windows PE binary compilers, Windows SDK tools, and NSIS installer packaging engines (`makensis`).
2. Java Development Kit 17 (JDK 17) and Android SDK Platform 36 (`platforms/android-36`).
3. Physical microphone hardware, GPU hardware acceleration, and physical Android mobile devices.

Therefore, **native Windows executable generation (`.exe`) and Android package compilation (`.apk` / `.aab`) must be executed directly on the project owner's Windows 10/11 x64 PC** using the automated, single-command PowerShell build scripts provided in this repository.

---

## 2. Windows Host Prerequisites & Setup

Before executing the build scripts, verify the following prerequisites are installed on your Windows host:

| Tool | Required Version | Verification Command | Download / Installation Link |
|---|---|---|---|
| **Node.js** | `>=20.19.0` (LTS) | `node -v` | [nodejs.org](https://nodejs.org/) |
| **npm** | `>=10.0.0` | `npm -v` | Bundled with Node.js |
| **Python** | `>=3.11` (64-bit) | `python --version` | [python.org](https://www.python.org/) *(Check "Add python.exe to PATH")* |
| **PyInstaller** | `>=6.0.0` | `python -m PyInstaller --version` | Auto-installed by `build-windows.ps1` or `pip install pyinstaller` |
| **JDK** | `17+` (Temurin / OpenJDK) | `java -version` | [Adoptium Temurin 17](https://adoptium.net/temurin/releases/?version=17) |
| **Android SDK** | API Platform 36 | `sdkmanager --list` | [Android Studio / Command Line Tools](https://developer.android.com/studio) |

### Environment Variable Setup (Host PowerShell)
```powershell
# Set JAVA_HOME (replace with your actual JDK 17 path)
[System.Environment]::SetEnvironmentVariable("JAVA_HOME", "C:\Program Files\Eclipse Adoptium\jdk-17.0.10.7-hotspot", "User")

# Set ANDROID_HOME (replace with your actual Android SDK path)
[System.Environment]::SetEnvironmentVariable("ANDROID_HOME", "$env:LOCALAPPDATA\Android\Sdk", "User")
```

---

## 3. Windows Desktop Application Packaging

The script `scripts/build-windows.ps1` orchestrates the complete end-to-end Windows desktop build:
1. Validates host toolchain (Node.js, Python, PyInstaller).
2. Verifies and installs missing Python requirements (`backend/requirements.txt`) and Node modules (`desktop-app/node_modules`).
3. Compiles the React/Vite frontend static distribution (`frontend/dist/`).
4. Compiles the standalone Python backend executable (`desktop-app/dist-backend/nexora_backend.exe`) via PyInstaller.
5. Compiles Electron TypeScript (`desktop-app/dist/src/main.js` and `preload.js`).
6. Enforces packaging security rules via `node scripts/verify_packaging_security.mjs` (guarantees zero certificates, `.env` files, or private keys are bundled).
7. Executes `electron-builder` to generate the NSIS setup installer and portable executable with `--publish never` (preventing any external upload or GitHub Actions triggers).
8. Calculates SHA-256 checksums and writes `windows-build-manifest.json`.

### Exact Host Commands

#### Option A: Full Build (NSIS Setup Installer + Portable Executable) — Recommended
```powershell
cd C:\path\to\NEXORA-AI
powershell -ExecutionPolicy Bypass -File .\scripts\build-windows.ps1
```

#### Option B: Portable Executable Only (Zero Installation Required)
```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\build-windows.ps1 -PortableOnly
```

#### Option C: NSIS Installer Only (Standard Windows Wizard)
```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\build-windows.ps1 -InstallerOnly
```

#### Option D: Force Reinstallation of All Dependencies
```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\build-windows.ps1 -InstallDeps
```

### Expected Windows Build Artifacts

| Artifact | Location | Type | Description |
|---|---|---|---|
| **NEXORA AI Setup** | `desktop-app\release-builds\NEXORA-AI-Setup-1.0.0-x64.exe` | NSIS Installer (~85–110 MB) | Standard Windows installer with start menu shortcuts, desktop icon, and uninstaller. |
| **NEXORA AI Portable** | `desktop-app\release-builds\NEXORA-AI-Portable-1.0.0-x64.exe` | Portable Executable (~95–120 MB) | Single standalone `.exe` that runs without administrative installation. |
| **Build Manifest** | `desktop-app\release-builds\windows-build-manifest.json` | JSON Manifest | Contains build timestamp, file sizes, and SHA-256 checksums. |

### Electron IPC & Architecture Verification
- **Preload Isolation**: Context isolation is enabled (`contextIsolation: true`), node integration disabled (`nodeIntegration: false`), and sandbox enforced (`sandbox: true`).
- **Same-Origin Loading**: In packaged mode, Electron loads `http://127.0.0.1:8000/app` served directly by the bundled local FastAPI backend, ensuring audio/microphone permissions and API authentication share the trusted origin.
- **Backend Process Supervision**: Electron automatically spawns `dist-backend\nexora_backend.exe`, checks health at `http://127.0.0.1:8000/health`, monitors for unexpected exits with backoff restart logic (`CrashTracker`), and on app exit performs graceful termination via `taskkill /pid <PID> /f /t`.

---

## 4. Android Companion Application Build

The script `scripts/build-android.ps1` builds the Android companion application using Gradle 8.13 and Android Gradle Plugin 8.11.1.

### Signing Security Enforcement
The Gradle build file (`android-app/app/build.gradle.kts`) implements a strict failsafe task (`verifyReleaseSigningConfig`):
- Production release packaging **fails closed** if release keystore environment variables are absent.
- The build will **never fall back to debug keys** for release variants.
- For local testing without a keystore, you must explicitly pass the `-AllowUnsigned` switch.

### Exact Host Commands

#### Option A: Zero-Keystore Debug APK (Recommended for Quick Developer Testing)
```powershell
cd C:\path\to\NEXORA-AI
powershell -ExecutionPolicy Bypass -File .\scripts\build-android.ps1 -Target debug
```

#### Option B: Unsigned Release APK (Evaluation / Emulator Testing Without Keystore)
```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\build-android.ps1 -Target apk -AllowUnsigned
```

#### Option C: Signed Production Release APK (Owner Keystore)
Set the owner keystore environment variables in PowerShell, then execute:
```powershell
$env:NEXORA_KEYSTORE_PATH = "C:\Users\<user>\.android\nexora-release.jks"
$env:NEXORA_KEYSTORE_PASSWORD = "your-keystore-password"
$env:NEXORA_KEY_ALIAS = "nexora"
$env:NEXORA_KEY_PASSWORD = "your-key-password"

powershell -ExecutionPolicy Bypass -File .\scripts\build-android.ps1 -Target apk
```

#### Option D: Production Android App Bundle (.aab for Google Play)
```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\build-android.ps1 -Target bundle
```

#### Option E: Build Both APK and AAB with Unit Tests
```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\build-android.ps1 -Target all -RunUnitTests
```

### Expected Android Build Artifacts

| Artifact | Location | Type | Description |
|---|---|---|---|
| **Debug APK** | `android-app\app\build\outputs\apk\debug\app-debug.apk` | Android APK (~18–25 MB) | Debug build signed with standard auto-generated debug key. |
| **Unsigned Evaluation APK** | `android-app\app\build\outputs\apk\release\app-release-unsigned.apk` | Android APK (~18–25 MB) | Unsigned R8-optimized APK for evaluation testing. |
| **Signed Release APK** | `android-app\app\build\outputs\apk\release\app-release.apk` | Android Application (~18–25 MB) | Sideloadable signed APK for Android 8.0+ (API 26–36). |
| **Release Bundle** | `android-app\app\build\outputs\bundle\release\app-release.aab` | Android App Bundle (~15–20 MB) | Optimized publishing format for Google Play. |
| **Android Manifest** | `android-app\app\build\outputs\android-build-manifest.json` | JSON Manifest | SHA-256 checksums and build metadata. |

---

## 5. Complete Quality & Security Verification Matrix

Before running or deploying the generated packages, run the unified verification script:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\verify-release.ps1
```

### Verification Gates Executed

```
==========================================================
 NEXORA AI - Complete Release & Security Verification
==========================================================

[1/5] Checking secret & repository hygiene...
  [PASS] No private keys or TLS certificates committed
  [PASS] No root .env secrets committed

[2/5] Running Python compilation & targeted regressions...
  [PASS] Python source syntax compilation (compileall)
  [PASS] Backend Targeted Regression Group A (74 tests: Security, Gemini, Memory, Voice)
  [PASS] Backend Targeted Regression Group B (59 tests: Streaming, Multimodal, Automation, Proactive, Sync)

[3/5] Running Desktop Security & Lifecycle tests...
  [PASS] Desktop Packaging Exclusion Security Verification
  [PASS] Desktop Security & Packaging Tests (13 tests via Node.js/Bun)

[4/5] Running Frontend TypeScript, Lint & DSP tests...
  [PASS] Frontend Lint Check (oxlint: zero warnings, zero errors)
  [PASS] Frontend TypeScript & Vite Production Build
  [PASS] Frontend Streaming & DSP Wake Engine Tests
  [PASS] Frontend Voice Intelligence Unit Tests
  [PASS] Frontend Proactive Assistant Unit Tests

[5/5] Verifying release documentation & packaging...
  [PASS] Required Documentation: PHASE_15_HOST_EXECUTION_GUIDE.md
  [PASS] Required Documentation: PHASE_14_BUILD_REPORT.md
  [PASS] Required Documentation: INSTALLATION_GUIDE.md
  [PASS] Required Documentation: HARDWARE_ACCEPTANCE_CHECKLIST.md
  [PASS] Required Documentation: PHASE_13_FINAL_REPORT.md
  [PASS] Required Documentation: FINAL_RELEASE_CHECKLIST.md
  [PASS] Required Documentation: BUILD-MANIFEST.json
  [PASS] Clean Source Package: NEXORA-AI-FINAL-RELEASE-SOURCE.zip

==========================================================
 VERIFICATION SUMMARY: ALL GATES PASSED
==========================================================
```

---

## 6. Runtime Gemini API Key Provisioning

NEXORA AI enforces secure runtime credential management. **No API keys are hardcoded in the source or packages.**

### Windows Host Configuration
Choose one of the following methods:

1. **Option A: User Environment Variable (Persistent)**
   ```powershell
   [System.Environment]::SetEnvironmentVariable("GEMINI_API_KEY", "your-gemini-api-key-here", "User")
   ```
2. **Option B: Current PowerShell Session**
   ```powershell
   $env:GEMINI_API_KEY = "your-gemini-api-key-here"
   ```
3. **Option C: In-App Desktop Settings**
   Open NEXORA AI Desktop > Navigate to **Settings** > **AI Engine** > Enter your API key and click **Save & Test Connectivity**. The key is stored in your Windows DPAPI-encrypted user profile (`%APPDATA%\NEXORA AI\`).

### Valid Model Selection
The backend is configured to use supported Gemini model aliases:
- Primary Multi-turn Reasoning: `gemini-4-hydrogen`
- Fast & High-Throughput: `gemini-3.5-flash-lite`
- Fallback Tiers: `gemini-3.8-flash`, `gemini-4-carbon`

Connectivity verification: When a valid key is provided, the backend validates real connectivity against the Gemini API endpoint. If the key is missing or quota is exhausted, user-friendly error banners and guidance are displayed without crashing the UI.

---

## 7. Cross-Device Pairing (Windows + Android)

To pair your Android smartphone with the NEXORA AI Windows desktop:

1. Launch NEXORA AI on your Windows host.
2. In the Windows app, open **Settings** > **Paired Devices** > Click **Add Device (Generate Pairing QR)**.
3. Launch the NEXORA AI Companion app on your Android device (connected to the **same local Wi-Fi network**).
4. Tap **Scan Pairing QR** and scan the QR code displayed on your PC screen.
5. The devices will execute mutual cryptographic authentication using an ephemeral HMAC-SHA256 handshake.
6. Once connected, your phone appears under **Active Connected Devices** on both screens.
7. *Note*: Never assume a physical device is paired until the live handshake succeeds over local Wi-Fi.

---

## 8. Release Security & Compliance Commitments

- **No Secrets Bundled**: Scanned with zero private keys, certificates, or `.env` files.
- **No GitHub Actions Triggered**: electron-builder is configured with `--publish never` and `publish: []`.
- **No External Releases Published**: All artifacts are generated strictly to local host output directories (`desktop-app/release-builds/` and `android-app/app/build/outputs/`).
- **Excluded Scope**: Gmail and Google Calendar OAuth integrations remain excluded per owner instructions.
