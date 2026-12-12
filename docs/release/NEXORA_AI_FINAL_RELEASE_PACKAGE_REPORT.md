# NEXORA AI — Phase 15 Final Release Package Report

**Product:** NEXORA AI (Windows 11 Desktop & Android Companion Ecosystem)  
**Release Version:** `1.0.0`  
**Phase:** Phase 15 — Final Release Build, Packaging & Distribution Preparation  
**Report Date:** 2026-12-07  

---

## 1. Release Version & Version Freeze

A repository-wide version freeze at **`1.0.0`** was verified across all distribution manifests:

| Component | Manifest / File | Frozen Version | Notes |
| :--- | :--- | :--- | :--- |
| **Root Workspace** | `/package.json` | `1.0.0` | Canonical monorepo version |
| **React Frontend** | `/frontend/package.json` | `1.0.0` | Synchronized from `0.0.0` to `1.0.0` in Phase 15 |
| **Windows Electron App** | `/desktop-app/package.json` | `1.0.0` | `appId: com.nexora.ai.desktop`, `productName: NEXORA AI` |
| **Android Companion App** | `/android-app/app/build.gradle.kts` | `versionName = "1.0.0"`, `versionCode = 1` | `applicationId = "com.nexora.ai"` (`.debug` suffix on debug variant) |
| **FastAPI Backend Release** | `/backend/app/version.py` | `RELEASE_VERSION = "1.0.0"` | Internal tool schema constant `BACKEND_VERSION = "1.4.2"` and `AGENT_VERSION = "1.7.0"` preserved for backwards compatibility |
| **Source Revision** | Container Workspace Snapshot | `workspace-snapshot-2026-12-07` | No `.git` metadata directory is present in the container environment |

---

## 2. Build Environment

All local verification and Android release packaging commands were executed in the container build environment:

- **Host OS:** Linux x86_64 (Container Build Host)
- **Node.js & Bun:** Node.js `>=20.19.0`, Bun runtime & TypeScript `~5.5.3`
- **Python:** Python `3.11` (`/usr/bin/python3`)
- **Java / JDK:** OpenJDK 64-Bit Server VM `17`
- **Android Build System:** Gradle `8.4`, Android Gradle Plugin `8.2.0`, Kotlin `1.9.20`, `compileSdk = 34`, `minSdk = 26`, `targetSdk = 34` (Android SDK at `/opt/android-sdk`)

---

## 3. Exact Commands Executed

Every command listed below was executed and verified in this environment:

1. **Desktop TypeScript Build, Unit Tests & PyInstaller Spec Generation:**
   ```bash
   npm --prefix desktop-app run build
   npm --prefix desktop-app test
   python3 desktop-app/build_backend.py
   ```
2. **Frontend Production Build, TypeScript Lint & Unit Suites:**
   ```bash
   npm run build
   npm run lint
   bun run tests/test_frontend_streaming_utils.ts
   bun run tests/test_p7_webrtc_cleanup.ts
   ```
3. **Backend Unit Tests & Standalone Security Verification Suite:**
   ```bash
   python3 -m unittest tests/test_p14_9_release_readiness.py
   python3 tests/verify_phase_9_1a_standalone.py
   ```
4. **Android Debug & Release Unit Tests, Debug APK, Release APK, and Release AAB Builds:**
   ```bash
   sh android-app/gradlew -p android-app testDebugUnitTest testReleaseUnitTest assembleDebug assembleRelease bundleRelease --no-daemon --console=plain
   ```
5. **Release Directory Staging & SHA-256 Checksum Generation:**
   ```bash
   sha256sum release-artifacts/android/debug/NEXORA-AI-1.0.0-android-debug.apk \
     release-artifacts/android/release/NEXORA-AI-1.0.0-android-release-unsigned.apk \
     release-artifacts/android/release/NEXORA-AI-1.0.0-android-release-unsigned.aab \
     release-artifacts/android/release/NEXORA-AI-1.0.0-r8-mapping.txt \
     > release-artifacts/checksums/SHA256SUMS.txt
   ```

---

## 4. Windows Installer Status (`NSIS x64`)

- **Status:** `CONFIGURED` (Pre-build TypeScript compilation, frontend production bundle, and PyInstaller spec verified; native `.exe` generation `BLOCKED` on Linux container host).
- **Verified Pre-Build Components:**
  - `/desktop-app/dist/main.js`, `/desktop-app/dist/preload.js`, `/desktop-app/dist/security.js` compiled via `tsc`.
  - `/desktop-app/nexora_backend.spec` (`1,643` bytes) generated via `python3 desktop-app/build_backend.py`, targeting `/backend/run_production.py`.
  - `/desktop-app/package.json` configured with `appId: "com.nexora.ai.desktop"`, `target: ["nsis", "portable"]`, `extraResources` bundling `dist-backend`, `backend`, and `frontend/dist`, and NSIS options (`oneClick: false`, `allowToChangeInstallationDirectory: true`, `createDesktopShortcut: true`, `deleteAppDataOnUninstall: false`).
- **Why No `.exe` Exists in `release-artifacts/windows/installer/`:**
  - PyInstaller cannot cross-compile a Windows PE executable (`nexora_backend.exe`) from Linux, and `electron-builder --win` requires the Windows backend binary to package the installer. Per strict release rules, `release-artifacts/windows/installer/` contains no fabricated files. Running `.github/workflows/windows-release.yml` on `windows-latest` produces the real NSIS installer.

---

## 5. Windows Portable Build Status (`Portable x64`)

- **Status:** `CONFIGURED` (`BLOCKED` on Linux container host for native `.exe` output).
- **Configuration:** Configured in `/desktop-app/package.json` under `build.win.target: ["nsis", "portable"]` and automated in `/.github/workflows/windows-release.yml` (`npx electron-builder --win --x64 --publish never`).

---

## 6. Android APK Status (Debug & Release)

- **Debug APK (`VERIFIED` & Generated):**
  - Staged Path: `release-artifacts/android/debug/NEXORA-AI-1.0.0-android-debug.apk`
  - Application ID: `com.nexora.ai.debug` (`versionCode = 1`, `versionName = "1.0.0"`)
  - Signed with standard Android debug key for immediate ADB/device installation and QA testing.
- **Production Release APK (`VERIFIED` & Generated — Unsigned):**
  - Staged Path: `release-artifacts/android/release/NEXORA-AI-1.0.0-android-release-unsigned.apk`
  - Application ID: `com.nexora.ai` (`versionCode = 1`, `versionName = "1.0.0"`)
  - Built via `:app:assembleRelease` with R8 code shrinking, obfuscation (`isMinifyEnabled = true`), `proguard-rules.pro`, and `:app:lintVitalRelease` passing cleanly.

---

## 7. Android AAB Status (Production App Bundle)

- **Production Release AAB (`VERIFIED` & Generated — Unsigned):**
  - Staged Path: `release-artifacts/android/release/NEXORA-AI-1.0.0-android-release-unsigned.aab`
  - Built via `:app:bundleRelease` with R8 minification (`:app:minifyReleaseWithR8`) and resource shrinking.
- **R8 Obfuscation Mapping File (`VERIFIED` & Generated):**
  - Staged Path: `release-artifacts/android/release/NEXORA-AI-1.0.0-r8-mapping.txt`

---

## 8. Signing Status & Production Signing Instructions

| Artifact | Signing Status | Details |
| :--- | :--- | :--- |
| **`NEXORA-AI-1.0.0-android-debug.apk`** | **Debug-Signed** | Signed with Android SDK debug keystore for local QA testing only. |
| **`NEXORA-AI-1.0.0-android-release-unsigned.apk`** | **Unsigned** | Debug signing was strictly excluded from the `release` build type. Requires production keystore signing before installation. |
| **`NEXORA-AI-1.0.0-android-release-unsigned.aab`** | **Unsigned** | Requires `jarsigner` or Gradle release signing config before Google Play upload. |
| **Windows NSIS & Portable `.exe`** | **Configured via CI Secrets** | Uses `WIN_CSC_LINK` and `WIN_CSC_KEY_PASSWORD` in `.github/workflows/windows-release.yml`. |

### Exact Android Production Signing Requirements
To build a signed release APK/AAB directly via Gradle, supply your private production keystore via environment variables (never commit the keystore to Git):
```bash
export NEXORA_KEYSTORE_PATH="/secure/path/to/nexora-release.jks"
export NEXORA_KEYSTORE_PASSWORD="<YOUR_KEYSTORE_PASSWORD>"
export NEXORA_KEY_ALIAS="<YOUR_KEY_ALIAS>"
export NEXORA_KEY_PASSWORD="<YOUR_KEY_PASSWORD>"
sh android-app/gradlew -p android-app assembleRelease bundleRelease --no-daemon
```
Alternatively, to sign the generated `NEXORA-AI-1.0.0-android-release-unsigned.apk` using Android SDK Build-Tools (`zipalign` + `apksigner`):
```bash
/opt/android-sdk/build-tools/34.0.0/zipalign -v -p 4 \
  release-artifacts/android/release/NEXORA-AI-1.0.0-android-release-unsigned.apk \
  release-artifacts/android/release/NEXORA-AI-1.0.0-android-release-aligned.apk

/opt/android-sdk/build-tools/34.0.0/apksigner sign \
  --ks /secure/path/to/nexora-release.jks \
  --ks-key-alias "<YOUR_KEY_ALIAS>" \
  --out release-artifacts/android/release/NEXORA-AI-1.0.0-android-release-signed.apk \
  release-artifacts/android/release/NEXORA-AI-1.0.0-android-release-aligned.apk

/opt/android-sdk/build-tools/34.0.0/apksigner verify --verbose \
  release-artifacts/android/release/NEXORA-AI-1.0.0-android-release-signed.apk
```

---

## 9. Artifact Sizes

All sizes below reflect real generated files in `release-artifacts/`:

| Artifact Path | Exact Size (Bytes) | Human-Readable Size |
| :--- | ---: | ---: |
| `release-artifacts/android/debug/NEXORA-AI-1.0.0-android-debug.apk` | `76,226,579` | `72.69 MiB` |
| `release-artifacts/android/release/NEXORA-AI-1.0.0-android-release-unsigned.apk` | `65,017,409` | `62.01 MiB` |
| `release-artifacts/android/release/NEXORA-AI-1.0.0-android-release-unsigned.aab` | `33,890,207` | `32.32 MiB` |
| `release-artifacts/android/release/NEXORA-AI-1.0.0-r8-mapping.txt` | `35,988,059` | `34.32 MiB` |
| `desktop-app/nexora_backend.spec` | `1,643` | `1.60 KiB` |

---

## 10. SHA-256 Checksums

Recorded in `release-artifacts/checksums/SHA256SUMS.txt` and `release-artifacts/manifests/release-manifest.json`:

```text
32b7bef829238d306fba103aa2ce57643d6828d7f5f70e3255c11b047248d747  release-artifacts/android/debug/NEXORA-AI-1.0.0-android-debug.apk
64bd23d5b9f6708fb955f06544316d6ec63c91e346d12ff883a1c08948f01dc8  release-artifacts/android/release/NEXORA-AI-1.0.0-android-release-unsigned.apk
2bdb09218ccfe2f7290f8f4a451bcd45a6381dd080fc4a51be16e9915886ecb2  release-artifacts/android/release/NEXORA-AI-1.0.0-android-release-unsigned.aab
869b3d329c69c5157ba46c3a43b498a0725aa26c30ebf6e8239c03675f0a4b69  release-artifacts/android/release/NEXORA-AI-1.0.0-r8-mapping.txt
```

---

## 11. Security Verification

1. **Zero Development Secrets in Artifacts:**
   - Verified via `tests/verify_phase_9_1a_standalone.py` (`secret_leaks: []`, `storage_token_leaks: []`) and `desktop-app/package.json` resource filters (`!**/__pycache__/**`, `!**/*.db`, `!**/.env`, `!**/logs/**`).
2. **HTTPS & TLS Enforcement:**
   - `backend/run_production.py` refuses LAN binding (`NEXORA_ALLOW_LAN_BIND=true`) unless valid TLS certificate and key files exist on disk (`tests/test_p14_9_release_readiness.py`).
   - Android `network_security_config.xml` enforces `cleartextTrafficPermitted="false"` globally for all non-loopback domains and trusts only system CAs by default.
3. **Android SHA-256 Certificate Pinning & Encrypted Storage:**
   - `ApiClient.kt` normalizes 64-hex-character SHA-256 fingerprints, verifies certificate expiration dates (`checkValidity()`), validates leaf certificate SHA-256 digests (`validateServerCertificateChain()`), and persists pins in `EncryptedSharedPreferences` (`AES256_SIV` / `AES256_GCM`). Verified across 6 unit tests in `ApiClientTest.kt` on both Debug and Release builds.
4. **Android Backup & Data-Extraction Hardening:**
   - `AndroidManifest.xml` enforces `android:allowBackup="false"`, `android:fullBackupContent="@xml/backup_rules"`, and `android:dataExtractionRules="@xml/data_extraction_rules"`, excluding `nexora_secure_prefs.xml` from cloud backup and device-to-device transfer.
5. **Electron IPC & Navigation Security:**
   - `contextIsolation: true`, `nodeIntegration: false`, `sandbox: true`, 6-channel IPC allowlist (`ALLOWED_IPC_CHANNELS`), `http:`/`https:` external URL filter, and packaged-mode local origin confinement verified by `npm --prefix desktop-app test` (6/6 tests passed).
6. **Backend Auth, Device Pairing, Consent & Local Agent Isolation:**
   - Header-only bearer authentication, single-use short-TTL QR pairing tokens, explicit action allowlisting, canonical path confinement, SSRF protection, physical Emergency Stop (`423 Locked`), and loopback-only Local Agent binding (`127.0.0.1:8765`, blocked from mDNS) all passed in `tests/verify_phase_9_1a_standalone.py`.

---

## 12. CI/CD Status

- **Windows Release Pipeline (`.github/workflows/windows-release.yml`):**
  - **Status:** `CONFIGURED` (Not executed in GitHub Actions during this local container session).
  - Runs on `windows-latest`, executes backend unit tests + `verify_phase_9_1a_standalone.py`, compiles `nexora_backend.exe` via PyInstaller, builds the frontend and Electron TypeScript, runs desktop unit tests, builds the x64 NSIS installer and portable `.exe`, supports optional `WIN_CSC_LINK` signing, and generates `SHA256SUMS-windows.txt` + `windows-release-manifest.json`.
- **Android Release Pipeline (`.github/workflows/android-release.yml`):**
  - **Status:** `CONFIGURED` (All underlying Gradle tasks `testDebugUnitTest`, `testReleaseUnitTest`, `assembleDebug`, `assembleRelease`, and `bundleRelease` were executed locally and passed).
  - Runs on `ubuntu-latest` with JDK 17, supports optional secret-backed keystore signing (`NEXORA_KEYSTORE_BASE64`, `NEXORA_KEYSTORE_PASSWORD`, `NEXORA_KEY_ALIAS`, `NEXORA_KEY_PASSWORD`), generates `SHA256SUMS-android.txt` + `android-release-manifest.json`, and wipes temporary keystore files after build.

---

## 13. External Dependencies

- **Backend (`backend/requirements.txt`):** `fastapi>=0.110,<1`, `uvicorn>=0.27,<1`, `pydantic>=2.6,<3`, `httpx>=0.27,<1`, `python-multipart>=0.0.9,<1`, `google-genai>=0.3,<2`, `zeroconf>=0.131,<1`, `cryptography>=42,<46`.
- **Frontend (`frontend/package.json`):** `react@^18.3.1`, `react-dom@^18.3.1`, `lucide-react@^1.70.0`, `vite@^5.4.2`, `typescript@~5.5.3`.
- **Desktop (`desktop-app/package.json`):** `electron@^33.0.0`, `electron-builder@^25.1.8`, `typescript@^5.0.0`.
- **Android (`android-app/app/build.gradle.kts`):** Jetpack Compose BOM `2023.10.01`, Material3 `1.2.0`, Navigation Compose `2.7.6`, Security Crypto `1.1.0-alpha06`, Retrofit `2.9.0`, OkHttp `4.12.0`, CameraX `1.3.1`, ML Kit Barcode Scanning `17.2.0`, WebRTC Android SDK (`io.github.webrtc-sdk:android:125.6422.07`).

---

## 14. Installation Instructions

### Windows 11 Desktop
1. Generate or download `NEXORA-AI-1.0.0-Windows-Setup.exe` (or portable `.exe`) from the `.github/workflows/windows-release.yml` pipeline and verify its SHA-256 hash against `SHA256SUMS-windows.txt`.
2. Run the NSIS installer, select your installation directory, and launch **NEXORA AI** from the desktop or Start Menu shortcut.
3. On first launch, Electron automatically initializes `%APPDATA%\nexora-desktop\database\nexora.db` and `%APPDATA%\nexora-desktop\logs\`, starts the bundled backend, and verifies `/health/ready`.
4. To enable Android Wi-Fi pairing, run `python backend/setup_lan_tls.py` to generate your local SAN TLS certificate and display its 64-character SHA-256 fingerprint.

### Android Companion App
1. Verify the APK checksum using `sha256sum -c release-artifacts/checksums/SHA256SUMS.txt`.
2. For QA/testing, install the debug APK via ADB:
   ```bash
   adb install -r release-artifacts/android/debug/NEXORA-AI-1.0.0-android-debug.apk
   ```
   For production deployment, sign `NEXORA-AI-1.0.0-android-release-unsigned.apk` with your release keystore using `apksigner` (see Section 8) and install the signed APK.
3. Open **NEXORA AI** on Android -> tap **Find NEXORA PCs (Wi-Fi)** -> select your PC -> verify and pin the 64-character SHA-256 TLS certificate fingerprint -> scan the pairing QR code displayed on your Windows PC.

---

## 15. Upgrade and Rollback Instructions

### Windows 11 Upgrade & Rollback
- **Upgrade:** Run the newer `NEXORA-AI-<version>-Windows-Setup.exe` installer directly over the existing installation. Because `deleteAppDataOnUninstall: false` is enforced in `desktop-app/package.json` and SQLite/logs reside in `%APPDATA%\nexora-desktop\`, all conversations, memories, knowledge base documents, and device pairings are preserved, and `preflight_startup()` applies idempotent schema migrations automatically.
- **Rollback:**
  1. Before upgrading, back up `%APPDATA%\nexora-desktop\database\nexora.db`.
  2. Uninstall the current version from Windows Installed Apps (which leaves `%APPDATA%\nexora-desktop\` intact).
  3. Restore the backed-up `nexora.db` if needed and run the previous `NEXORA-AI-1.0.0-Windows-Setup.exe` installer.

### Android Upgrade & Rollback
- **Upgrade:** Install the newer signed APK carrying a higher `versionCode` (`adb install -r <new-release.apk>`). Encrypted preferences (`nexora_secure_prefs.xml`) and pinned TLS certificate fingerprints are preserved across same-signer upgrades.
- **Rollback:** Android prevents downgrading `versionCode` in place without uninstalling. To roll back, revoke the device token from the Windows PC dashboard (or tap **Disconnect** in Android Settings), uninstall the app, install the `1.0.0` APK, and re-pair via QR code.

---

## 16. Remaining Hardware Verification Requirements

Before public distribution, execute the physical hardware acceptance suite (`release-artifacts/hardware-test/HARDWARE_ACCEPTANCE_CHECKLIST.md`) on a real Windows 11 PC and physical Android phone connected to the same Wi-Fi LAN:

1. **Windows 11 Installer & Cold Start QA:** Verify NSIS installer execution, Windows Defender SmartScreen signature behavior, automatic backend startup, and `%APPDATA%` SQLite persistence across reboot.
2. **Physical Wi-Fi mDNS & TLS Pinning QA:** Verify `_nexora._tcp.local.` mDNS discovery across the Wi-Fi router, SHA-256 fingerprint pin enrollment on Android, and rejection of mismatched TLS certificates.
3. **Live CameraX QR Pairing & View-Only WebRTC Streaming:** Verify physical camera QR scanning, single-use token exchange, live desktop screen streaming over LAN WebRTC, and sub-second physical Emergency Stop termination.
