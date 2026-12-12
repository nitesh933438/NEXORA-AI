# NEXORA AI v1.0.0 — Phase 19: Android Production Release, Secure Signing & Distribution Report

**Product:** NEXORA AI v1.0.0 (Canonical Android Companion Application `android-app/`)  
**Assessment Date:** 2026-12-07  
**Build Environment:** Linux `x86_64`, OpenJDK 17, Gradle `8.4`, Android Gradle Plugin `8.2.0`, Kotlin `1.9.20`, Android SDK `34` (`/opt/android-sdk`)

---

## 1. Exact Modified Files in Phase 19

1. **`/android-app/app/build.gradle.kts`:**
   - Enabled production resource shrinking (`isShrinkResources = true`) alongside R8 code minification (`isMinifyEnabled = true`).
   - Hardened `signingConfigs` to require an existing keystore file (`file(keystorePath).isFile`) and explicitly enabled `enableV1Signing = true`, `enableV2Signing = true`, and `enableV3Signing = true`.
   - Registered the fail-closed `verifyReleaseSigningConfig` task wired to `packageRelease`, `packageReleaseBundle`, and `signReleaseBundle` so that running `assembleRelease` or `bundleRelease` without valid production signing credentials (`NEXORA_KEYSTORE_PATH`, `NEXORA_KEYSTORE_PASSWORD`, `NEXORA_KEY_ALIAS`, `NEXORA_KEY_PASSWORD`) fails immediately with a clear `GradleException` and never falls back to debug signing.
2. **`/.gitignore`:**
   - Added explicit rules excluding all keystore and private key formats (`*.jks`, `*.keystore`, `*.p12`, `*.pfx`, `*.pem`, `*.key`, `keystore.properties`, `**/keystore.properties`, `android-app/local.properties`).
3. **`/.github/workflows/android-release.yml`:**
   - Upgraded the CI workflow to enforce secret-backed keystore injection (`NEXORA_KEYSTORE_BASE64`, `NEXORA_KEYSTORE_PASSWORD`, `NEXORA_KEY_ALIAS`, `NEXORA_KEY_PASSWORD`), run unit tests and Android Lint, build production release APK and AAB, verify signatures using `apksigner verify --verbose --print-certs` and `jarsigner -verify -verbose -certs`, generate `release-artifacts/android/release/checksums.txt`, and securely wipe the temporary keystore.
4. **`/release-artifacts/android/release/checksums.txt`, `/release-artifacts/checksums/SHA256SUMS.txt`, & `/release-artifacts/manifests/release-manifest.json`:**
   - Updated with the exact byte sizes and SHA-256 checksums of the newly built R8-minified and resource-shrunk release artifacts.

---

## 2. Package Identity & Security Audit Results

Verified directly from source (`android-app/app/build.gradle.kts`, `AndroidManifest.xml`, `proguard-rules.pro`, `ApiClient.kt`, `SecureStorage.kt`, `network_security_config.xml`, `backup_rules.xml`, `data_extraction_rules.xml`) and binary inspection (`aapt2 dump badging`):

- **Production Application ID:** `com.nexora.ai` (Debug variant uses `com.nexora.ai.debug`)
- **Version Name & Code:** `versionName = "1.0.0"`, `versionCode = 1`
- **SDK Levels:** `minSdk = 26` (Android 8.0+), `targetSdk = 34` (Android 14), `compileSdk = 34`
- **R8 Minification & Resource Shrinking:** `isMinifyEnabled = true` (`:app:minifyReleaseWithR8`) and `isShrinkResources = true` (`:app:shrinkReleaseRes` & `:app:shrinkBundleReleaseResources`), preserving Retrofit/Gson models, WebRTC JNI classes, and `IceServerDeserializer` via `proguard-rules.pro`.
- **TLS Certificate Fingerprint Verification (`ApiClient.kt`):** Enforces 64-hex-character SHA-256 fingerprint normalization (`normalizeSha256Fingerprint()`), X.509 certificate validity date checks (`checkValidity()`), and constant-time leaf certificate SHA-256 digest matching (`validateServerCertificateChain()`).
- **Encrypted Credential Storage (`SecureStorage.kt`):** Persists bearer tokens and pinned server certificate fingerprints in `EncryptedSharedPreferences` (`nexora_secure_prefs`) backed by Android Keystore `MasterKey` (`AES256_GCM` / `AES256_SIV`).
- **Network & Backup Security (`network_security_config.xml`, `backup_rules.xml`, `data_extraction_rules.xml`):** Enforces `cleartextTrafficPermitted="false"` globally, trusts only system CAs by default, sets `android:allowBackup="false"`, and excludes `nexora_secure_prefs.xml` from cloud backup and device-to-device transfer.
- **Permissions (`AndroidManifest.xml`):** Only `INTERNET`, `ACCESS_NETWORK_STATE`, and `CAMERA` (with `android.hardware.camera` marked `required="false"`).

---

## 3. Exact Build & Verification Commands Executed

### 3.1 Unit Tests, Debug APK & Android Lint
```bash
sh android-app/gradlew -p android-app testDebugUnitTest testReleaseUnitTest assembleDebug lint --no-daemon --console=plain
```
- **Result:** `BUILD SUCCESSFUL in 58s` (73 actionable tasks).
- **Unit Test Counts:**
  - `testDebugUnitTest`: **29 Passed, 0 Failed** (`ApiClientTest`: 6, `PairingQrParserTest`: 5, `PairingViewModelTest`: 4, `RemoteViewModelTest`: 7, `VoiceCommandViewModelTest`: 7).
  - `testReleaseUnitTest`: **29 Passed, 0 Failed** (58 total unit test executions across Debug and Release variants).
- **Lint Result:** `:app:lintDebug` and `:app:lint` completed with zero fatal errors (`android-app/app/build/reports/lint-results-debug.html`).

### 3.2 Fail-Closed Release Signing Verification (Without Keystore Credentials)
```bash
sh android-app/gradlew -p android-app assembleRelease --no-daemon --console=plain
```
- **Result:** Failed closed as designed at `:app:verifyReleaseSigningConfig`:
  ```text
  > Task :app:verifyReleaseSigningConfig FAILED
  FAILURE: Build failed with an exception.
  * What went wrong:
  Execution failed for task ':app:verifyReleaseSigningConfig'.
  > Production release signing blocked: Missing required signing credentials [NEXORA_KEYSTORE_PATH, NEXORA_KEYSTORE_PASSWORD, NEXORA_KEY_ALIAS, NEXORA_KEY_PASSWORD]. Refusing to fall back to debug signing or emit an unverified production artifact. Provide owner-controlled keystore credentials via environment variables, or pass -Pnexora.allowUnsignedRelease=true for explicitly unsigned R8 verification.
  ```

### 3.3 Explicit Unsigned R8 + Resource-Shrinking Release Build Verification
```bash
sh android-app/gradlew -p android-app assembleRelease bundleRelease -Pnexora.allowUnsignedRelease=true --no-daemon --console=plain
```
- **Result:** `BUILD SUCCESSFUL in 25s` (58 actionable tasks; `:app:minifyReleaseWithR8`, `:app:shrinkReleaseRes`, `:app:optimizeReleaseResources`, `:app:shrinkBundleReleaseResources`, `:app:assembleRelease`, and `:app:bundleRelease` all succeeded).

---

## 4. Actual Signing Status, Artifact Sizes & SHA-256 Checksums

Because no owner-controlled production keystore exists in this environment — and in strict compliance with Phase 19 rules (*"Never use debug signing for production"*, *"Never invent keystore credentials"*, *"Do not claim a production-signed artifact exists unless signing was actually completed"*) — the generated release APK and AAB are **UNSIGNED** and are truthfully named with the `-unsigned` suffix:

| Artifact Path | Variant / Format | Signing Status | Exact Size (Bytes) | SHA-256 Checksum |
| :--- | :--- | :--- | ---: | :--- |
| `release-artifacts/android/debug/NEXORA-AI-1.0.0-android-debug.apk` | Debug APK (`com.nexora.ai.debug`) | **Debug-Signed** (`CN=Android Debug`, v2 scheme) | `76,226,579` | `32b7bef829238d306fba103aa2ce57643d6828d7f5f70e3255c11b047248d747` |
| `release-artifacts/android/release/NEXORA-AI-1.0.0-android-release-unsigned.apk` | Release APK (`com.nexora.ai`, R8 + resource-shrunk) | **UNSIGNED** (`apksigner verify`: `Missing META-INF/MANIFEST.MF`) | `64,978,529` | `efc8c602acb5f7a152faabee3225aa3079133517d519dead35223a80380f4ad8` |
| `release-artifacts/android/release/NEXORA-AI-1.0.0-android-release-unsigned.aab` | Release AAB (`com.nexora.ai`, R8 + resource-shrunk) | **UNSIGNED** (`jarsigner -verify`: `jar is unsigned`) | `33,845,087` | `c9fde187fed4a68fe487a6516b39dc42a5307cdcbf9452214fad7e43095fe69a` |
| `release-artifacts/android/release/NEXORA-AI-1.0.0-r8-mapping.txt` | R8 ProGuard Obfuscation Map | N/A | `35,988,059` | `869b3d329c69c5157ba46c3a43b498a0725aa26c30ebf6e8239c03675f0a4b69` |
| `release-artifacts/android/release/checksums.txt` | Release SHA-256 Manifest | N/A | `324` | Contains verified SHA-256 hashes of the 3 release files above |

---

## 5. How the Owner Can Generate a Production Keystore & Sign the Release on a Trusted Machine

### Step 1 — Generate an Owner-Controlled Production Keystore (Offline on a Trusted Machine)
Run `keytool` (included with JDK 17+) on your secure workstation and store the `.jks` file outside the Git repository:
```bash
keytool -genkeypair -v \
  -keystore ~/secure-keys/nexora-release.jks \
  -storetype JKS \
  -keyalg RSA \
  -keysize 4096 \
  -validity 10000 \
  -alias nexora-release
```

### Step 2 — Option A: Build Production-Signed APK & AAB Directly via Gradle
```bash
export NEXORA_KEYSTORE_PATH="$HOME/secure-keys/nexora-release.jks"
export NEXORA_KEYSTORE_PASSWORD="<YOUR_KEYSTORE_PASSWORD>"
export NEXORA_KEY_ALIAS="nexora-release"
export NEXORA_KEY_PASSWORD="<YOUR_KEY_PASSWORD>"

sh android-app/gradlew -p android-app assembleRelease bundleRelease --no-daemon --console=plain
```
When these four environment variables are set, `:app:verifyReleaseSigningConfig` passes and Gradle outputs the signed `app-release.apk` (v1+v2+v3 signed) and signed `app-release.aab`.

### Step 2 — Option B: Sign the Existing Unsigned Release APK & AAB Directly
To sign `NEXORA-AI-1.0.0-android-release-unsigned.apk` and `NEXORA-AI-1.0.0-android-release-unsigned.aab` without recompiling:
```bash
# 1. Align and sign the Release APK (v1 + v2 + v3 schemes)
zipalign -v -p 4 \
  release-artifacts/android/release/NEXORA-AI-1.0.0-android-release-unsigned.apk \
  release-artifacts/android/release/NEXORA-AI-1.0.0-android-release-aligned.apk

apksigner sign \
  --ks ~/secure-keys/nexora-release.jks \
  --ks-key-alias nexora-release \
  --v1-signing-enabled true \
  --v2-signing-enabled true \
  --v3-signing-enabled true \
  --out release-artifacts/android/release/NEXORA-AI-1.0.0-android-release.apk \
  release-artifacts/android/release/NEXORA-AI-1.0.0-android-release-aligned.apk

rm -f release-artifacts/android/release/NEXORA-AI-1.0.0-android-release-aligned.apk
apksigner verify --verbose --print-certs release-artifacts/android/release/NEXORA-AI-1.0.0-android-release.apk

# 2. Sign and verify the Release AAB
cp release-artifacts/android/release/NEXORA-AI-1.0.0-android-release-unsigned.aab \
   release-artifacts/android/release/NEXORA-AI-1.0.0-android-release.aab

jarsigner -verbose -sigalg SHA256withRSA -digestalg SHA-256 \
  -keystore ~/secure-keys/nexora-release.jks \
  release-artifacts/android/release/NEXORA-AI-1.0.0-android-release.aab \
  nexora-release

jarsigner -verify -verbose -certs release-artifacts/android/release/NEXORA-AI-1.0.0-android-release.aab
```

---

## 6. CI/CD Workflow Status & Remaining Blockers

- **CI Workflow Status (`.github/workflows/android-release.yml`):** `CONFIGURED` (Not executed on GitHub Actions from inside this container because no `.git` remote or GitHub Secrets are connected here). When pushed to GitHub with `NEXORA_KEYSTORE_BASE64`, `NEXORA_KEYSTORE_PASSWORD`, `NEXORA_KEY_ALIAS`, and `NEXORA_KEY_PASSWORD` configured in repository secrets, the workflow builds, signs, verifies (`apksigner verify` + `jarsigner -verify`), and uploads `NEXORA-AI-1.0.0-android-release.apk`, `NEXORA-AI-1.0.0-android-release.aab`, `checksums.txt`, and `android-release-manifest.json`.
- **Remaining Blockers for Production Signed Distribution:**
  1. **Owner Production Keystore Required:** Producing the final signed `NEXORA-AI-1.0.0-android-release.apk` and `NEXORA-AI-1.0.0-android-release.aab` requires the owner's private keystore credentials (`NEXORA_KEYSTORE_PATH`, `NEXORA_KEYSTORE_PASSWORD`, `NEXORA_KEY_ALIAS`, `NEXORA_KEY_PASSWORD`).
  2. **Physical Device Hardware QA:** End-to-end Wi-Fi mDNS discovery, TLS fingerprint pinning dialog, CameraX QR pairing, and view-only WebRTC screen streaming must be executed on a physical Android phone paired with a Windows 11 PC.
