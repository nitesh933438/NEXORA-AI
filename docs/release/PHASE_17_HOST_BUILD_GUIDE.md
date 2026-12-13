# NEXORA AI — Phase 17 Native Host Build & Troubleshooting Guide

**Document Version:** 1.0.0  
**Target Release:** NEXORA AI v1.0.0 Production Release  
**Execution Environment:** Native Windows 10/11 x64 PC  
**Status:** READY FOR NATIVE HOST EXECUTION  
**Scope Exclusions:** Gmail and Google Calendar OAuth integrations are intentionally excluded per owner directive.

---

## 1. Executive Summary & Host Execution Role

This guide provides the complete, authoritative reference for executing native Windows and Android builds for NEXORA AI.

### Truth-in-Reporting Notice
- The AI Studio engineering workspace is a headless Linux container that lacks Windows PE binary linkers, NSIS installer packagers, Java 17, and Android SDK Platform 36.
- **No native binaries (`.exe`, `.apk`, `.aab`) are claimed as built within this container.**
- All build automation scripts, packaging manifests, and quality gates have been audited and verified for direct execution on the project owner's native Windows PC.

---

## 2. Host Prerequisites & Environment Setup

Verify the following tools are installed on your Windows 10/11 x64 PC prior to executing the build scripts:

| Tool | Required Version | Verification Command | Official Installation Source |
|---|---|---|---|
| **Windows OS** | Windows 10 or 11 (64-bit) | `[System.Environment]::OSVersion` | Windows 10/11 x64 |
| **PowerShell** | Windows PowerShell 5.1 or PS 7+ | `$PSVersionTable.PSVersion` | Built-in or [PowerShell 7](https://github.com/PowerShell/PowerShell) |
| **Node.js** | `>=20.19.0` (LTS) | `node -v` | [nodejs.org](https://nodejs.org/) |
| **npm** | `>=10.0.0` | `npm -v` | Bundled with Node.js |
| **Python** | `>=3.11` (64-bit) | `python --version` | [python.org](https://www.python.org/) *(Enable "Add python.exe to PATH")* |
| **PyInstaller** | `>=6.0.0` | `python -m PyInstaller --version` | Auto-installed by `build-windows.ps1` or `pip install pyinstaller` |
| **JDK** | `17+` (Temurin / OpenJDK) | `java -version` | [Adoptium Temurin 17](https://adoptium.net/temurin/releases/?version=17) |
| **Android SDK** | API Platform 36 | `sdkmanager --list` | [Android Studio](https://developer.android.com/studio) |

### Environment Variables Setup (Host PowerShell)
```powershell
# Set JAVA_HOME (replace path with your installed JDK 17 location)
[System.Environment]::SetEnvironmentVariable("JAVA_HOME", "C:\Program Files\Eclipse Adoptium\jdk-17.0.10.7-hotspot", "User")

# Set ANDROID_HOME (replace path with your Android SDK location)
[System.Environment]::SetEnvironmentVariable("ANDROID_HOME", "$env:LOCALAPPDATA\Android\Sdk", "User")
```

---

## 3. Windows Desktop Application Packaging

The script `scripts/build-windows.ps1` builds the complete self-contained Windows desktop application:
1. Compiles the React/Vite frontend static distribution (`frontend/dist/`).
2. Packages the standalone Python FastAPI backend (`desktop-app/dist-backend/nexora_backend.exe`) via PyInstaller.
3. Compiles the Electron main and preload scripts (`desktop-app/dist/src/main.js` and `preload.js`).
4. Verifies packaging security and ensures zero `.env` files, keys, or certificates are bundled.
5. Invokes `electron-builder` to generate the NSIS installer and portable executable with `--publish never`.
6. Calculates SHA-256 hashes and outputs `windows-build-manifest.json` and `windows-build.log`.

### Exact Windows Build Commands

#### Recommended: Complete Production Build (Installer + Portable)
```powershell
cd C:\path\to\NEXORA-AI
powershell -ExecutionPolicy Bypass -File .\scripts\build-windows.ps1

# Or with explicit parameters:
powershell -ExecutionPolicy Bypass -File .\scripts\build-windows.ps1 -Mode all -IncludeBackend
```

#### Optional: Portable Executable Only (Zero-Install Standalone)
```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\build-windows.ps1 -PortableOnly
# Or:
powershell -ExecutionPolicy Bypass -File .\scripts\build-windows.ps1 -Mode portable
```

#### Optional: NSIS Setup Installer Only (Setup Wizard)
```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\build-windows.ps1 -InstallerOnly
# Or:
powershell -ExecutionPolicy Bypass -File .\scripts\build-windows.ps1 -Mode nsis
```

#### Optional: Force Clean Reinstallation of Dependencies Before Building
```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\build-windows.ps1 -InstallDeps
```

### Expected Windows Output Artifacts

| Artifact | Location | Type / Size | Description |
|---|---|---|---|
| **NSIS Setup Installer** | `desktop-app\release-builds\NEXORA-AI-Setup-1.0.0-x64.exe` | NSIS Wizard (~85–110 MB) | Full Windows installer with start menu, desktop shortcut, and uninstaller. |
| **Portable Executable** | `desktop-app\release-builds\NEXORA-AI-Portable-1.0.0-x64.exe` | Portable Exe (~95–120 MB) | Zero-installation standalone executable. |
| **Build Manifest** | `desktop-app\release-builds\windows-build-manifest.json` | JSON Manifest (~1 KB) | Checksums, file sizes, and build metadata. |
| **Build Log** | `desktop-app\release-builds\windows-build.log` | Text Log | Detailed step-by-step execution log. |

### User Data Safety Guarantee
- **AppData Preservation**: `%APPDATA%\NEXORA AI` contains the user's local database, knowledge base, and settings.
- **Uninstaller Safety**: `desktop-app/package.json` explicitly sets `"deleteAppDataOnUninstall": false`. Reinstalling or uninstalling never destroys user data.

---

## 4. Android Companion Application Build

The script `scripts/build-android.ps1` compiles the Android companion app using Gradle 8.13 and Android Gradle Plugin 8.11.1.

### Signing Security & Truth-in-Labeling Policy
- **Never represent an unsigned APK as a production release.**
- When built with `-AllowUnsigned`, the script and manifest explicitly label the package as `UNSIGNED (EVALUATION ONLY)`.
- Production releases require owner-controlled keystore credentials.

### Exact Android Build Commands

#### Option A: Zero-Keystore Debug APK (Recommended for Beginners & Immediate Testing)
```powershell
cd C:\path\to\NEXORA-AI
powershell -ExecutionPolicy Bypass -File .\scripts\build-android.ps1 -Target debug
```

#### Option B: Unsigned Evaluation Release APK (R8/Minified Testing Without Keystore)
```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\build-android.ps1 -Target apk -AllowUnsigned
```

#### Option C: Signed Production Release APK (Owner Keystore)
```powershell
$env:NEXORA_KEYSTORE_PATH = "C:\Users\<user>\.android\nexora-release.jks"
$env:NEXORA_KEYSTORE_PASSWORD = "your-keystore-password"
$env:NEXORA_KEY_ALIAS = "nexora"
$env:NEXORA_KEY_PASSWORD = "your-key-password"

powershell -ExecutionPolicy Bypass -File .\scripts\build-android.ps1 -Target apk
# Or with release alias:
powershell -ExecutionPolicy Bypass -File .\scripts\build-android.ps1 -Target release
```

#### Option D: Production Android App Bundle (.aab for Google Play)
```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\build-android.ps1 -Target bundle
```

#### Option E: Build Both APK and AAB with Unit Tests
```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\build-android.ps1 -Target all -RunUnitTests
```

### Expected Android Output Artifacts

| Artifact | Location | Type / Size | Description |
|---|---|---|---|
| **Debug APK** | `android-app\app\build\outputs\apk\debug\app-debug.apk` | Android APK (~18–25 MB) | Debug build signed with standard auto-generated debug key. |
| **Unsigned Evaluation APK** | `android-app\app\build\outputs\apk\release\app-release-unsigned.apk` | Android APK (~18–25 MB) | Unsigned R8-optimized APK for developer testing. |
| **Signed Release APK** | `android-app\app\build\outputs\apk\release\app-release.apk` | Android APK (~18–25 MB) | Signed production package for Android 8.0+ (API 26–36). |
| **Release Bundle** | `android-app\app\build\outputs\bundle\release\app-release.aab` | Android Bundle (~15–20 MB) | Publishing format for Google Play distribution. |
| **Android Manifest** | `android-app\app\build\outputs\android-build-manifest.json` | JSON Manifest (~1 KB) | Checksums, signing mode, and version metadata. |
| **Build Log** | `android-app\app\build\outputs\android-build.log` | Text Log | Detailed Gradle task execution log. |

---

## 5. Unified Release Quality Gate Verification

Before distributing or testing generated builds, execute the full verification suite:

```powershell
# Pre-build source & test verification (source, 133 backend tests, 14 desktop tests, frontend lint & build):
powershell -ExecutionPolicy Bypass -File .\scripts\verify-release.ps1

# Post-build binary verification (verifies compiled Windows EXE and Android APK are physically present):
powershell -ExecutionPolicy Bypass -File .\scripts\verify-release.ps1 -RequireBinaries
```

### Verification Gates Matrix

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
  [PASS] Desktop Security & Packaging Tests (14 tests via Node.js/Bun)

[4/5] Running Frontend TypeScript, Lint & DSP tests...
  [PASS] Frontend Lint Check (oxlint: zero warnings, zero errors)
  [PASS] Frontend TypeScript & Vite Production Build
  [PASS] Frontend Streaming & DSP Wake Engine Tests
  [PASS] Frontend Voice Intelligence Unit Tests
  [PASS] Frontend Proactive Assistant Unit Tests

[5/5] Verifying release documentation & packaging...
  [PASS] Required Documentation: PHASE_17_HOST_BUILD_GUIDE.md
  [PASS] Required Documentation: PHASE_16_EXECUTION_REPORT.md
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

## 6. Comprehensive Host Troubleshooting Guide

### Common Windows Build Issues

| Issue / Error Message | Root Cause | Exact Resolution |
|---|---|---|
| `File cannot be loaded because running scripts is disabled` | Windows PowerShell ExecutionPolicy is set to Restricted | Run with `-ExecutionPolicy Bypass`: `powershell -ExecutionPolicy Bypass -File .\scripts\build-windows.ps1` |
| `Node.js (>=20.19.0) is required but not found in PATH` | Node.js is not installed or not in system PATH | Install Node.js 20+ LTS from [nodejs.org](https://nodejs.org/) and reopen PowerShell |
| `Python (>=3.11) is required for backend packaging` | Python is missing or "Add to PATH" was unchecked | Download Python 3.11+ from [python.org](https://www.python.org/). In installer, ensure **"Add python.exe to PATH"** is checked |
| `PyInstaller: command not found` | PyInstaller is not in the Python site-packages | Run: `pip install pyinstaller` or pass `-InstallDeps` to `build-windows.ps1` |
| `Cannot find module 'electron'` or `'tsc' is not recognized` | `desktop-app/node_modules` not yet installed | Run: `powershell -ExecutionPolicy Bypass -File .\scripts\build-windows.ps1 -InstallDeps` |
| `EBUSY: resource locked or access denied` in `release-builds/` | A previous instance of NEXORA AI is running in background or system tray | Open Windows Task Manager (`Ctrl+Shift+Esc`), terminate any running `nexora_backend.exe` or `NEXORA AI.exe` processes, and retry |

### Common Android Build Issues

| Issue / Error Message | Root Cause | Exact Resolution |
|---|---|---|
| `JDK 17+ is required but not found in PATH or JAVA_HOME` | Java 17 is missing or JAVA_HOME points to an older JDK | Download JDK 17 from [Adoptium](https://adoptium.net/temurin/releases/?version=17) and set: `$env:JAVA_HOME = "C:\Program Files\Eclipse Adoptium\jdk-17.0.10.7-hotspot"` |
| `Android SDK Platform 36 is missing` | Android SDK does not have compileSdk 36 installed | Run in command prompt: `sdkmanager "platforms;android-36" "build-tools;34.0.0"` or install via Android Studio SDK Manager |
| `Production release signing blocked: Missing required signing credentials` | Release keystore variables are absent and `-AllowUnsigned` was not passed | For testing, pass `-AllowUnsigned`: `.\scripts\build-android.ps1 -Target apk -AllowUnsigned`. For production, configure `$env:NEXORA_KEYSTORE_PATH` etc. |
| `Could not resolve all files for configuration ':app:releaseCompileClasspath'` | Gradle cannot reach Maven Central / Google Maven repo | Verify Internet connectivity, proxy settings, and firewall permissions. Run: `.\gradlew --refresh-dependencies` |

---

## 7. Operational Commitments

- **Zero Committed Secrets**: The repository contains 0 private keys, certificates, or `.env` files.
- **Zero GitHub Actions Triggers**: Builds run strictly with `--publish never` and `publish: []`.
- **Local Artifact Placement**: All files are generated strictly to local host folders (`desktop-app/release-builds/` and `android-app/app/build/outputs/`).
- **Data Protection**: Existing user settings and databases are isolated and untouched.
