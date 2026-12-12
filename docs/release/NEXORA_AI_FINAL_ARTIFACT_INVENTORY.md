# NEXORA AI v1.0.0 — Final Release Artifact Inventory

**Inspection Date:** 2026-12-07  
**Inspection Mode:** Read-Only Physical Filesystem & Checksum Audit (No source code modified, no rebuilds performed)

---

## 1. Requested Artifact Inventory (1–7)

| # | Artifact | Exact Relative Path | Physically Exists? | Size (Bytes) | Actual SHA-256 Checksum | Manifest Verification (`release-artifacts/checksums/SHA256SUMS.txt`) | Signing Status | Version |
| :- | :--- | :--- | :--- | ---: | :--- | :--- | :--- | :--- |
| **1** | **Windows x64 Installer (`.exe`)** | `release-artifacts/windows/installer/` *(directory exists, no `.exe` inside)* | **NO** | `0` (Missing) | `N/A` | Not listed in `SHA256SUMS.txt` (`release-manifest.json` records `CONFIGURED_NOT_BUILT_ON_LINUX_HOST`) | **Not Built / Unpackaged** | `1.0.0` (Configured) |
| **2** | **Windows Portable Build (`.exe`)** | `release-artifacts/windows/portable/` *(directory exists, no `.exe` inside)* | **NO** | `0` (Missing) | `N/A` | Not listed in `SHA256SUMS.txt` (`release-manifest.json` records `CONFIGURED_NOT_BUILT_ON_LINUX_HOST`) | **Not Built / Unpackaged** | `1.0.0` (Configured) |
| **3** | **Android Debug APK** | `release-artifacts/android/debug/NEXORA-AI-1.0.0-android-debug.apk` *(also copied at `release-artifacts/hardware-test/app-debug.apk` & `release-artifacts/hardware-test/NEXORA-AI-android-debug.apk`)* | **YES** | `76,226,579` | `32b7bef829238d306fba103aa2ce57643d6828d7f5f70e3255c11b047248d747` | **VERIFIED (`OK`)** — Exact match against `release-artifacts/checksums/SHA256SUMS.txt` & `release-artifacts/hardware-test/SHA256SUMS.txt` | **Debug-Signed** (Android SDK debug keystore) | `1.0.0` (`versionCode = 1`, `com.nexora.ai.debug`) |
| **4** | **Android Release APK** | `release-artifacts/android/release/NEXORA-AI-1.0.0-android-release-unsigned.apk` | **YES** | `65,017,409` | `64bd23d5b9f6708fb955f06544316d6ec63c91e346d12ff883a1c08948f01dc8` | **VERIFIED (`OK`)** — Exact match against `release-artifacts/checksums/SHA256SUMS.txt` | **Unsigned** (R8-minified production APK; debug key excluded) | `1.0.0` (`versionCode = 1`, `com.nexora.ai`) |
| **5** | **Android App Bundle (`.aab`)** | `release-artifacts/android/release/NEXORA-AI-1.0.0-android-release-unsigned.aab` | **YES** | `33,890,207` | `2bdb09218ccfe2f7290f8f4a451bcd45a6381dd080fc4a51be16e9915886ecb2` | **VERIFIED (`OK`)** — Exact match against `release-artifacts/checksums/SHA256SUMS.txt` | **Unsigned** (R8-minified production bundle) | `1.0.0` (`versionCode = 1`, `com.nexora.ai`) |
| **6** | **Release ZIP** | `NEXORA-AI-RELEASE.zip` | **YES** | `594,092` | `1346494110870b33c9ca88a0e615d0288a3e17d06798372c79192d9a8cc6668f` | **Not in `SHA256SUMS.txt`** (Earlier source-code archive created at `2026-12-07 12:14:20 UTC` containing pre-Phase 14.9 source snapshots) | **Unsigned** (Source ZIP archive) | Pre-freeze source snapshot (`frontend/package.json` inside ZIP is `0.0.0`) |
| **7** | **SHA-256 Checksum Manifest** | `release-artifacts/checksums/SHA256SUMS.txt` *(plus `release-artifacts/hardware-test/SHA256SUMS.txt` and `release-artifacts/manifests/release-manifest.json`)* | **YES** | `553` (`174` for hardware-test; `3,931` for `release-manifest.json`) | `ff9c8227a2e32a63db4ae398061dcc924b9d4b44d629033dae59db88d11c0fec` | **VERIFIED (`4/4 OK`)** — `sha256sum -c release-artifacts/checksums/SHA256SUMS.txt` passes for all 4 listed Android release files | **Unsigned** (Plaintext SHA-256 manifest) | `1.0.0` |

### Additional Supporting Artifacts Present in `release-artifacts/`
- `release-artifacts/android/release/NEXORA-AI-1.0.0-r8-mapping.txt` — **Physically Exists:** `YES` | **Size:** `35,988,059` bytes | **SHA-256:** `869b3d329c69c5157ba46c3a43b498a0725aa26c30ebf6e8239c03675f0a4b69` | **Manifest Check:** `OK`
- `release-artifacts/manifests/release-manifest.json` — **Physically Exists:** `YES` | **Size:** `3,931` bytes | **SHA-256:** `2b4d90bddfc9094937f4ec7d022a7001ed265727314dcf782e1d1db9d2ffbc50`
- `release-artifacts/hardware-test/SHA256SUMS.txt` — **Physically Exists:** `YES` | **Size:** `174` bytes | **SHA-256:** `eb894f632222382820863a022101146b78f8d6574896a41835195a7e636370cc`

---

## 2. Verification of Packaging, Signing, CI Execution & Downloadability

### 2.1 Did Windows Packaging Actually Complete?
- **NO.** While Electron TypeScript compilation (`desktop-app/dist/main.js`, `preload.js`, `security.js`), frontend production bundling (`frontend/dist/`), and PyInstaller spec generation (`desktop-app/nexora_backend.spec`, `1,643` bytes) completed, **neither `nexora_backend.exe` nor the Windows NSIS installer / portable `.exe` binaries were generated**.
- **Reason:** The current build environment is a Linux `x86_64` container; PyInstaller and `electron-builder` require a Windows host (or the GitHub Actions `windows-latest` runner) to compile native Windows PE `.exe` binaries and NSIS installers. Both `release-artifacts/windows/installer/` and `release-artifacts/windows/portable/` are empty directories (`0` files).

### 2.2 Did Android Release Signing Complete?
- **NO.** Only the **Debug APK** (`NEXORA-AI-1.0.0-android-debug.apk`) is signed (using the standard Android SDK debug keystore).
- Both production release artifacts (`NEXORA-AI-1.0.0-android-release-unsigned.apk` and `NEXORA-AI-1.0.0-android-release-unsigned.aab`) are **UNSIGNED** because no production release keystore (`NEXORA_KEYSTORE_PATH` / `NEXORA_KEYSTORE_BASE64`) was present in the environment, and debug signing was intentionally not substituted for release signing. An unsigned release APK cannot be installed on an Android device until signed with `apksigner` / `jarsigner` using a user-supplied release keystore.

### 2.3 Did the Release Workflow Actually Execute?
- **NO.** The GitHub Actions workflow files (`.github/workflows/windows-release.yml` and `.github/workflows/android-release.yml`) exist as configuration files on disk, but **no GitHub Actions CI workflow has executed** (there is not even a `.git` repository initialized in `/app/applet`). All existing Android artifacts were built locally inside this Linux container via `./gradlew`.

### 2.4 Are the Generated Files Downloadable from the Current Environment?
- **YES (via AI Studio Workspace Export / File Tree), with caveats:**
  - Any file physically present in the workspace (`/app/applet/release-artifacts/...` and `/app/applet/NEXORA-AI-RELEASE.zip`) can be downloaded through the AI Studio code/file explorer or project ZIP export.
  - They are **not** served over HTTP by the Vite frontend dev server on port 3000 because `release-artifacts/` is outside `frontend/public/` and `frontend/dist/`.
