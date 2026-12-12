# NEXORA AI v1.0.0 — Phase 20: Unified Windows + Android Release Engineering Report

**Product:** NEXORA AI v1.0.0 (Windows 11 x64 Desktop & Android Companion Ecosystem)  
**Assessment Date:** 2026-12-07  
**Build & Verification Host:** Linux `x86_64` AI Studio Container (Python 3.11, Node.js 20, OpenJDK 17, Gradle 8.4, Android SDK 34)

---

## 1. Unified Release Pipeline Architecture

A unified multi-runner GitHub Actions release orchestration workflow was created at **`/.github/workflows/unified-release.yml`**, integrating `/.github/workflows/windows-release.yml`, `/.github/workflows/android-release.yml`, `/desktop-app/build_windows_release.ps1`, and `/android-app/app/build.gradle.kts`:

1. **Job 1 — `windows-release` (`runs-on: windows-latest`):**
   - Runs backend unit tests and the Phase 9.1A standalone security verification suite (`tests/verify_phase_9_1a_standalone.py`).
   - Compiles the standalone FastAPI backend (`desktop-app/dist-backend/nexora_backend.exe`) via PyInstaller and verifies its Windows PE (`MZ` / `0x4D 0x5A`) header.
   - Compiles the React/Vite production frontend (`frontend/dist/`) and Electron TypeScript (`desktop-app/dist/src/*.js`) and executes all frontend and desktop unit tests.
   - Enforces fail-closed Windows Authenticode signing (`WIN_CSC_LINK` & `WIN_CSC_KEY_PASSWORD`) unless `allow_unsigned_release=true` is explicitly selected, packages the Windows x64 NSIS installer and portable executable via `electron-builder --win --x64 --publish never`, verifies PE headers and `Get-AuthenticodeSignature`, and labels unsigned builds with `-unsigned.exe`.
2. **Job 2 — `android-release` (`runs-on: ubuntu-latest`):**
   - Enforces fail-closed production keystore injection (`NEXORA_KEYSTORE_BASE64`, `NEXORA_KEYSTORE_PASSWORD`, `NEXORA_KEY_ALIAS`, `NEXORA_KEY_PASSWORD`) via `:app:verifyReleaseSigningConfig` in `android-app/app/build.gradle.kts` (never falling back to debug signing), or builds explicitly labeled `-unsigned.apk` and `-unsigned.aab` artifacts when `allow_unsigned_release=true` is set.
   - Runs `testDebugUnitTest` (29 tests), `testReleaseUnitTest` (29 tests), and `:app:lint`.
   - Builds the debug APK, R8-minified + resource-shrunk release APK, and release AAB, verifies package identity via `aapt2 dump badging` and cryptographic signatures via `apksigner verify` and `jarsigner -verify`, and wipes temporary keystore files.
3. **Job 3 — `unified-package` (`runs-on: ubuntu-latest`, `needs: [windows-release, android-release]`):**
   - Collects verified Windows and Android outputs into `release-artifacts/NEXORA-AI-v1.0.0-RELEASE/`, generates `release-artifacts/manifests/NEXORA-AI-v1.0.0-release-manifest.json` and `release-artifacts/checksums/SHA256SUMS.txt`, verifies every hash with `sha256sum -c`, and uploads the unified release bundle without public publication.

---

## 2. Complete Unified Artifact Inventory & State Matrix

All states below strictly distinguish **`CONFIGURED`**, **`BUILT`**, **`SIGNED`**, **`VERIFIED`**, and **`BLOCKED`**:

| Platform | Artifact Filename | Canonical Relative Path | Physically Exists? | Exact Size (Bytes) | SHA-256 Checksum | Signing Status | State Classification |
| :--- | :--- | :--- | :--- | ---: | :--- | :--- | :--- |
| **Windows x64** | `NEXORA-AI-Setup-1.0.0-x64.exe` | `release-artifacts/NEXORA-AI-v1.0.0-RELEASE/windows/installer/NEXORA-AI-Setup-1.0.0-x64.exe` | **NO** | `N/A` | `N/A` | **Not Built** (Requires Windows x64 host or `windows-latest` CI runner) | **`CONFIGURED` / `BLOCKED` on Linux Host** |
| **Windows x64** | `NEXORA-AI-Portable-1.0.0-x64.exe` | `release-artifacts/NEXORA-AI-v1.0.0-RELEASE/windows/portable/NEXORA-AI-Portable-1.0.0-x64.exe` | **NO** | `N/A` | `N/A` | **Not Built** (Requires Windows x64 host or `windows-latest` CI runner) | **`CONFIGURED` / `BLOCKED` on Linux Host** |
| **Android** | `NEXORA-AI-1.0.0-android-debug.apk` | `release-artifacts/NEXORA-AI-v1.0.0-RELEASE/android/apk/NEXORA-AI-1.0.0-android-debug.apk` | **YES** | `76,226,579` | `32b7bef829238d306fba103aa2ce57643d6828d7f5f70e3255c11b047248d747` | **SIGNED** (`CN=Android Debug`, APK Signature Scheme v2) | **`BUILT` / `SIGNED` (Debug) / `VERIFIED`** |
| **Android** | `NEXORA-AI-1.0.0-android-release-unsigned.apk` | `release-artifacts/NEXORA-AI-v1.0.0-RELEASE/android/apk/NEXORA-AI-1.0.0-android-release-unsigned.apk` | **YES** | `64,978,529` | `efc8c602acb5f7a152faabee3225aa3079133517d519dead35223a80380f4ad8` | **UNSIGNED** (R8 Minified + Resource Shrunk; debug key excluded) | **`BUILT` / `VERIFIED` (Unsigned)** |
| **Android** | `NEXORA-AI-1.0.0-android-release-unsigned.aab` | `release-artifacts/NEXORA-AI-v1.0.0-RELEASE/android/aab/NEXORA-AI-1.0.0-android-release-unsigned.aab` | **YES** | `33,845,087` | `c9fde187fed4a68fe487a6516b39dc42a5307cdcbf9452214fad7e43095fe69a` | **UNSIGNED** (R8 Minified + Resource Shrunk; debug key excluded) | **`BUILT` / `VERIFIED` (Unsigned)** |
| **Android** | `NEXORA-AI-1.0.0-r8-mapping.txt` | `release-artifacts/NEXORA-AI-v1.0.0-RELEASE/android/aab/NEXORA-AI-1.0.0-r8-mapping.txt` | **YES** | `35,988,059` | `869b3d329c69c5157ba46c3a43b498a0725aa26c30ebf6e8239c03675f0a4b69` | **N/A** (R8 ProGuard Obfuscation Mapping) | **`BUILT` / `VERIFIED`** |
| **Android** | `NEXORA-AI-1.0.0-android-release.apk` | `release-artifacts/NEXORA-AI-v1.0.0-RELEASE/android/apk/NEXORA-AI-1.0.0-android-release.apk` | **NO** | `N/A` | `N/A` | **Not Signed** (Requires owner-controlled `NEXORA_KEYSTORE_PATH`) | **`CONFIGURED` / `BLOCKED` by Missing Owner Keystore** |
| **Android** | `NEXORA-AI-1.0.0-android-release.aab` | `release-artifacts/NEXORA-AI-v1.0.0-RELEASE/android/aab/NEXORA-AI-1.0.0-android-release.aab` | **NO** | `N/A` | `N/A` | **Not Signed** (Requires owner-controlled `NEXORA_KEYSTORE_PATH`) | **`CONFIGURED` / `BLOCKED` by Missing Owner Keystore** |

---

## 3. Unified Release Package Directory Layout (`release-artifacts/NEXORA-AI-v1.0.0-RELEASE/`)

Only physically existing, checksum-verified files are placed inside `release-artifacts/NEXORA-AI-v1.0.0-RELEASE/`:

```text
release-artifacts/NEXORA-AI-v1.0.0-RELEASE/
├── windows/
│   ├── installer/          (Empty on Linux container host — populated by windows-latest CI or build_windows_release.ps1)
│   └── portable/           (Empty on Linux container host — populated by windows-latest CI or build_windows_release.ps1)
├── android/
│   ├── apk/
│   │   ├── NEXORA-AI-1.0.0-android-debug.apk             (76,226,579 bytes | Debug-Signed)
│   │   └── NEXORA-AI-1.0.0-android-release-unsigned.apk  (64,978,529 bytes | Unsigned R8 + Resource-Shrunk)
│   └── aab/
│       ├── NEXORA-AI-1.0.0-android-release-unsigned.aab  (33,845,087 bytes | Unsigned R8 + Resource-Shrunk)
│       └── NEXORA-AI-1.0.0-r8-mapping.txt                (35,988,059 bytes | R8 Obfuscation Map)
├── manifests/
│   └── NEXORA-AI-v1.0.0-release-manifest.json
├── checksums/
│   └── SHA256SUMS.txt
└── documentation/
    ├── NEXORA_AI_ANDROID_INSTALLATION_HANDOFF.md
    ├── NEXORA_AI_ANDROID_PRODUCTION_RELEASE_REPORT.md
    ├── NEXORA_AI_FINAL_ARTIFACT_INVENTORY.md
    ├── NEXORA_AI_FINAL_PRODUCT_COMPLETENESS_AND_RELEASE_READINESS.md
    ├── NEXORA_AI_FINAL_RELEASE_PACKAGE_REPORT.md
    ├── NEXORA_AI_UNIFIED_RELEASE_ENGINEERING_REPORT.md
    ├── NEXORA_AI_V1_FINAL_HARDWARE_QA_AND_DEPLOYMENT_READINESS.md
    └── NEXORA_AI_WINDOWS_NATIVE_RELEASE_BUILD_REPORT.md
```

---

## 4. SHA-256 Checksum Verification Evidence

Executed command:
```bash
sha256sum -c release-artifacts/checksums/SHA256SUMS.txt
```
Exact verification output (`8/8 OK`):
```text
release-artifacts/android/debug/NEXORA-AI-1.0.0-android-debug.apk: OK
release-artifacts/android/release/NEXORA-AI-1.0.0-android-release-unsigned.apk: OK
release-artifacts/android/release/NEXORA-AI-1.0.0-android-release-unsigned.aab: OK
release-artifacts/android/release/NEXORA-AI-1.0.0-r8-mapping.txt: OK
release-artifacts/NEXORA-AI-v1.0.0-RELEASE/android/apk/NEXORA-AI-1.0.0-android-debug.apk: OK
release-artifacts/NEXORA-AI-v1.0.0-RELEASE/android/apk/NEXORA-AI-1.0.0-android-release-unsigned.apk: OK
release-artifacts/NEXORA-AI-v1.0.0-RELEASE/android/aab/NEXORA-AI-1.0.0-android-release-unsigned.aab: OK
release-artifacts/NEXORA-AI-v1.0.0-RELEASE/android/aab/NEXORA-AI-1.0.0-r8-mapping.txt: OK
```

---

## 5. CI/CD Validation Status & Remaining Requirements

- **CI Execution Status:** `CONFIGURED_NOT_EXECUTED`. Because the AI Studio container workspace has no `.git` repository or outbound GitHub Actions runner credentials, `.github/workflows/unified-release.yml` has not executed on remote GitHub runners. No workflow run URL or remote job log is fabricated.
- **Local Verification Completed in Container:**
  - Backend unit tests (161 passed) + Phase 9.1A standalone security audit (10/10 passed).
  - Frontend production build (`npm run build`), lint (`npm run lint`), streaming/Mel-DSP tests, and WebRTC cleanup tests (all passed).
  - Electron desktop TypeScript build (`dist/src/*.js`), 256×256 `assets/icon.ico` validation, PyInstaller spec (`nexora_backend.spec`), and 6/6 desktop security & lifecycle unit tests (all passed).
  - Android debug & release unit tests (58/58 passed), Android Lint, fail-closed release signing check (`:app:verifyReleaseSigningConfig`), and R8 + resource-shrunk release packaging (all passed).
- **Remaining Requirements for Final Signed Production Distribution:**
  1. **Run Windows Native Packaging:** Execute `powershell -ExecutionPolicy Bypass -File .\desktop-app\build_windows_release.ps1` on a Windows 11 x64 machine or run `.github/workflows/unified-release.yml` on GitHub Actions (`windows-latest`) to produce `NEXORA-AI-Setup-1.0.0-x64.exe` and `NEXORA-AI-Portable-1.0.0-x64.exe`.
  2. **Sign Android Production Artifacts with Owner Keystore:** Provide `NEXORA_KEYSTORE_BASE64`, `NEXORA_KEYSTORE_PASSWORD`, `NEXORA_KEY_ALIAS`, and `NEXORA_KEY_PASSWORD` in GitHub Actions Secrets (or sign `NEXORA-AI-1.0.0-android-release-unsigned.apk` and `.aab` locally with `apksigner` / `jarsigner`) to produce the production-signed `NEXORA-AI-1.0.0-android-release.apk` and `NEXORA-AI-1.0.0-android-release.aab`.
