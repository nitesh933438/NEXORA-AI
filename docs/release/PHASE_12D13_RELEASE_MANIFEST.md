# NEXORA AI — Phase 12D.13 Release Manifest

- **Manifest Date (UTC):** `2026-12-06` (`2026-12-05T22:53:00-08:00`)
- **Phase:** `Phase 12D.13 — Cross-Platform Release Handoff & Hardware Testing Preparation`
- **Canonical Android Project:** `android-app/`
- **Hardware & Live Runtime Acceptance Status:** **`PENDING HARDWARE VERIFICATION`** (Blocked in container environment: no physical Android device, no Android emulator/KVM, no running Windows 11 desktop host).

---

## 1. Live On-Disk Verified Repository Artifacts (Phase 12D.13)

Every path, byte size, and SHA-256 checksum in the table below was directly verified on disk during Phase 12D.13 using `stat -c "%s %n"` and `sha256sum`:

| Artifact Path | Size (Bytes) | Verified SHA-256 Checksum | Status |
| :--- | ---: | :--- | :--- |
| `NEXORA-AI-RELEASE.zip` | `594,092` | `1346494110870b33c9ca88a0e615d0288a3e17d06798372c79192d9a8cc6668f` | Present & matches `NEXORA-AI-RELEASE.zip.sha256` |
| `BUILD-MANIFEST.json` | `2,081` | `cb3215465d38f0042b901d1031f2e36e2e63b9b02b02034a5e33d2e93d5a2bbf` | Present & verified |
| `android-app/gradlew` | `8,692` | `fc977a94723af68aaffa4e5d60496fb4aeed1884b6b19e5e2f2fd7612673313d` | Present & executable (`0755`) |
| `android-app/gradlew.bat` | `2,868` | `8e327fcb99d29ce0fe3ee2fec6e6a25de815a2df83a6a44a553dea89ffc92955` | Present & verified (Gradle 8.4 Windows wrapper) |
| `android-app/gradle/wrapper/gradle-wrapper.jar` | `63,721` | `0336f591bc0ec9aa0c9988929b93ecc916b3c1d52aed202c7381db144aa0ef15` | Present & verified (Official Gradle 8.4 wrapper JAR) |
| `android-app/gradle/wrapper/gradle-wrapper.properties` | `250` | `27d72993a6890cbc1583f332ebbd13cb8412f0a7dbeb24943e2f7ee14601201d` | Present (`gradle-8.4-bin.zip`) |
| `android-app/build.gradle.kts` | `242` | `5768ac4c4445188295300f4882603b329ac5a62d5d9b7eabab1c4dca67dab503` | Present (`AGP 8.2.0`, `Kotlin 1.9.20`) |
| `android-app/app/build.gradle.kts` | `4,474` | `77399399b08f0fe49efcd5445d78a9f317f195c1dcc14e3c1044c03bb159493e` | Present (`compileSdk=34`, `minSdk=26`, `targetSdk=34`, `webrtc-sdk:125.6422.07`) |
| `android-app/app/proguard-rules.pro` | `792` | `233681e70686a29c2a71bca8968915125f9f4292639868646e4f8327f351bead` | Present (R8 WebRTC + Gson keep rules) |
| `android-app/gradle.properties` | `164` | `033f2111a30e074d73f2c8ebc52779ecb3cc40ac812bb44661a3f5f7e1e76280` | Present & verified |
| `android-app/settings.gradle.kts` | `327` | `d979db644218257c9f54ecb578645ba75008999abccfaf7a29fc16d2b137e45a` | Present (`rootProject.name = "NexoraAI"`, `:app`) |
| `INSTALL-WINDOWS.ps1` | `3,511` | `10bc7dbef30d754093e1b568a05cf088187fd091ab6b190e5e54a9477a583066` | Present & verified |
| `RUN-NEXORA.ps1` | `2,470` | `0e3e0baf03b9812ed199fcb747dfb2b0e211e00cd20628ae95e3143c22153f05` | Present & verified |
| `START-NEXORA.ps1` | `762` | `dd12df3a1c2c69059ee32e5023482e090d6b3d05ed9a965c7f2579f22406ad67` | Present & verified |
| `CHECK-NEXORA.ps1` | `2,580` | `8dd9e1320ed3523a2e941be48085e10cb3d9ea6014e4151c975278922974a1e9` | Present & verified |
| `package_release.py` | `3,335` | `da484e89e3a15689cafcc2ff6fdc4c6054d3c62e445a84541c309aaf4baf82ad` | Present & verified |
| `backend/run_production.py` | `5,110` | `6ed5af00b04912fcc121e9c130e9264497e3e95a221abd2efa2d359e98f3f927` | Present & verified |
| `desktop-agent/agent.py` | `92,197` | `152b472bd8c16ccbf080f80633b84395f72915b365fa25e5acda34e191a855d2` | Present & verified |

---

## 2. Android APK Artifact Status (`app-debug.apk` & `app-release-unsigned.apk`)

### 2.1 Current Phase 12D.13 On-Disk Presence
- `android-app/app/build/outputs/apk/debug/app-debug.apk`: **`ABSENT ON DISK IN PHASE 12D.13`**
- `android-app/app/build/outputs/apk/release/app-release-unsigned.apk`: **`ABSENT ON DISK IN PHASE 12D.13`**
- **Forensic Explanation:** Between Phase 12D.12 (`2026-12-05T12:15-08:00`) and Phase 12D.13 (`2026-12-05T22:41-08:00` / `2026-12-06T06:41:00Z`), the AI Studio container hibernated and cold-booted. Because `.gitignore` excludes `build/` (lines 36 and 69), `android-app/app/build/` was not persisted across the container cold-boot, and ephemeral system packages installed outside `/app/applet` (`/opt/android-sdk` and OpenJDK 17) were reset to the base container image. Gradle 8.4 execution history metadata in `android-app/.gradle/8.4/` remains present on disk.

### 2.2 Historical Phase 12D.11 / 12D.12 Verified Build Record (Prior to Container Reset)
For release traceability, the table below records the exact APK metrics verified via `sha256sum`, `aapt2 dump badging`, and `apksigner verify` in Phase 12D.11 and Phase 12D.12 prior to the container cold-boot, alongside the deterministic metadata configured in `android-app/app/build.gradle.kts`:

| Property | Debug APK (`app-debug.apk`) | Release APK (`app-release-unsigned.apk`) |
| :--- | :--- | :--- |
| **Canonical Output Path** | `android-app/app/build/outputs/apk/debug/app-debug.apk` | `android-app/app/build/outputs/apk/release/app-release-unsigned.apk` |
| **Phase 12D.13 Live Disk Status** | **Not present on disk** (regenerate via `.\gradlew.bat assembleDebug`) | **Not present on disk** (regenerate via `.\gradlew.bat assembleRelease`) |
| **Phase 12D.12 Verified Size** | `75,435,376` bytes (`72 MB`) | `65,004,697` bytes (`62 MB`) |
| **Phase 12D.12 Verified SHA-256** | `d16b3a1b8e5d6cf51dfb48bd48db9b3502da8df710c8dd27e75f0a597a7f5787` | `af90f059f028b022414ace4b3ab12ad707faf22afae27aa7966f5067ed8d6929` |
| **Application / Package ID** | `com.nexora.ai.debug` (`applicationIdSuffix = ".debug"`) | `com.nexora.ai` |
| **Version Code / Version Name** | `versionCode = 1`, `versionName = "1.0.0"` | `versionCode = 1`, `versionName = "1.0.0"` |
| **SDK Levels** | `compileSdk = 34`, `minSdk = 26`, `targetSdk = 34` | `compileSdk = 34`, `minSdk = 26`, `targetSdk = 34` |
| **Signing Status** | Debug-signed (`CN=Android Debug`, APK Signature Scheme v2) | **Unsigned** (`Missing META-INF/MANIFEST.MF`; no production keystore configured) |
| **Minification / Shrinking** | `isMinifyEnabled = false`, `isDebuggable = true` | `isMinifyEnabled = true` (R8 enabled with `proguard-rules.pro`) |

---

## 3. Windows Desktop Packaging Status

- **Native Windows Installer (`.exe` / `.msi` / Electron):** **`NOT IMPLEMENTED / DOES NOT EXIST`**
- **Verification Details:**
  - Inspected root `package.json`, `frontend/package.json`, `desktop-agent/`, and `package_release.py`.
  - No Electron dependency (`electron`, `electron-builder`, `electron-forge`), NSIS, WiX, Inno Setup, or PyInstaller configuration exists anywhere in the repository.
  - Windows distribution is delivered as a clean source release archive (`NEXORA-AI-RELEASE.zip`, `594,092` bytes, SHA-256 `1346494110870b33c9ca88a0e615d0288a3e17d06798372c79192d9a8cc6668f`) equipped with PowerShell setup and launch automation (`INSTALL-WINDOWS.ps1`, `RUN-NEXORA.ps1`, `START-NEXORA.ps1`, `CHECK-NEXORA.ps1`), an installable Chromium/Edge PWA shell (`frontend/`), a standalone production ASGI runner (`backend/run_production.py`), and the loopback-only Python Windows Local Agent Bridge (`desktop-agent/agent.py`).

---

## 4. Release Hygiene & Secret Audit Summary

- **`.env` and Secret Files on Disk:** Only template files exist (`.env.example`, `backend/.env.example`, `frontend/.env.example`, and matching templates in `release-staging/`). Zero `.env` files exist on disk or inside `NEXORA-AI-RELEASE.zip`.
- **Signing Keys & Certificates:** Zero `.keystore`, `.jks`, `.p12`, `.pfx`, `.pem`, or `.key` files exist in the repository or inside `NEXORA-AI-RELEASE.zip`. Release signing in `android-app/app/build.gradle.kts` reads credentials strictly from external environment variables (`NEXORA_KEYSTORE_PATH`, `NEXORA_KEYSTORE_PASSWORD`, `NEXORA_KEY_ALIAS`, `NEXORA_KEY_PASSWORD`) or Gradle properties at build time.
- **Databases & Runtime State:** Zero `.db`, `.sqlite`, `.sqlite3`, `.wal`, `.shm`, or `.nexora-store.json` files exist on disk or inside `NEXORA-AI-RELEASE.zip`.
- **Static Pattern Scan:** Repository-wide regex scan for Google API keys (`AIza...`), OpenAI/Anthropic keys (`sk-...`), GitHub tokens (`ghp_...`), and PEM private key headers returned **0 matches**.
