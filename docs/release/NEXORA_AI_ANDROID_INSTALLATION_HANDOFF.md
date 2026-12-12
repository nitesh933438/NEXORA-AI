# NEXORA AI v1.0.0 — Phase 17: Android Debug APK Installation Handoff

**Handoff Date:** 2026-12-07  
**Verification Mode:** Read-Only Binary Inspection (`stat`, `sha256sum`, `aapt2 dump badging`, `apksigner verify`) & Export Staging (Zero source code or APK modifications)

---

## 1. Binary Verification Summary (Tasks 1–6)

| Verification Item | Tool / Command Used | Verified Result | Status |
| :--- | :--- | :--- | :--- |
| **1. Physical Existence & Size** | `stat -c "%s %y %n"` | `release-artifacts/android/debug/NEXORA-AI-1.0.0-android-debug.apk` exists (`76,226,579` bytes / `72.69 MiB`, built `2026-12-07 16:51:10 UTC`) | **VERIFIED** |
| **2. SHA-256 Checksum Match** | `sha256sum` | Expected: `32b7bef829238d306fba103aa2ce57643d6828d7f5f70e3255c11b047248d747`<br>Calculated: `32b7bef829238d306fba103aa2ce57643d6828d7f5f70e3255c11b047248d747` | **EXACT MATCH** |
| **3. Package ID & Version Metadata** | `aapt2 dump badging` | Package ID: `com.nexora.ai.debug`<br>Version Name: `1.0.0`<br>Version Code: `1`<br>Application Label: `Nexora AI` | **VERIFIED** |
| **4. APK Signing Certificate** | `apksigner verify --verbose --print-certs` | `Verifies` (`APK Signature Scheme v2: true`)<br>Signer #1 DN: `C=US, O=Android, CN=Android Debug`<br>Cert SHA-256: `9868796b40369aae4403d98b11f3a4a1f93de616fd584d31ad70a6603712f2c2`<br>Key Algorithm: `RSA 2048-bit` | **VERIFIED (Debug-Signed)** |
| **5. SDK Compatibility (`minSdk` / `targetSdk`)** | `aapt2 dump badging` | `minSdk`: `26` (Android 8.0+)<br>`targetSdk`: `34` (Android 14)<br>`compileSdk`: `34` | **VERIFIED** |
| **6. Installability Confirmation** | `aapt2` + `apksigner` | Signed with APK Signature Scheme v2 (required for `targetSdk 34` on Android 11–15). Directly installable via `adb install` or Android Package Installer without further signing. Note: Not installed or tested on physical hardware from inside this container. | **CONFIRMED INSTALLABLE** |

---

## 2. Raw Verification Tool Output

### 2.1 `aapt2 dump badging` Output
```text
package: name='com.nexora.ai.debug' versionCode='1' versionName='1.0.0' platformBuildVersionName='14' platformBuildVersionCode='34' compileSdkVersion='34' compileSdkVersionCodename='14'
sdkVersion:'26'
targetSdkVersion:'34'
uses-permission: name='android.permission.INTERNET'
uses-permission: name='android.permission.ACCESS_NETWORK_STATE'
uses-permission: name='android.permission.CAMERA'
uses-permission: name='com.nexora.ai.debug.DYNAMIC_RECEIVER_NOT_EXPORTED_PERMISSION'
application-label:'Nexora AI'
```

### 2.2 `apksigner verify --verbose --print-certs` Output
```text
Verifies
Verified using v1 scheme (JAR signing): false
Verified using v2 scheme (APK Signature Scheme v2): true
Verified using v3 scheme (APK Signature Scheme v3): false
Verified using v3.1 scheme (APK Signature Scheme v3.1): false
Verified using v4 scheme (APK Signature Scheme v4): false
Verified for SourceStamp: false
Number of signers: 1
Signer #1 certificate DN: C=US, O=Android, CN=Android Debug
Signer #1 certificate SHA-256 digest: 9868796b40369aae4403d98b11f3a4a1f93de616fd584d31ad70a6603712f2c2
Signer #1 certificate SHA-1 digest: 43803f0a7162a1176c68e70c3a2d325e7503a0ba
Signer #1 certificate MD5 digest: 86255bde59271074860c00a98ded740b
Signer #1 key algorithm: RSA
Signer #1 key size (bits): 2048
Signer #1 public key SHA-256 digest: cad07809a6685cb59615f08eae843dd1351617d890fb446208d94dad33c1a48c
Signer #1 public key SHA-1 digest: 4cfdc134a54a2671afb42c0ee34a02e019b1001f
Signer #1 public key MD5 digest: d9d5f8087b5aa9f83ae6c9bd88ee0834
```

---

## 3. User-Downloadable Export Locations (Task 7)

The untouched binary (`76,226,579` bytes, SHA-256: `32b7bef829238d306fba103aa2ce57643d6828d7f5f70e3255c11b047248d747`) has been copied to three clearly named export paths for convenient retrieval:

1. **Workspace Root (Top-Level File in File Explorer):**
   - `NEXORA-AI-1.0.0-android-debug.apk`
2. **Dedicated Release Export Directory:**
   - `release-artifacts/export/NEXORA-AI-1.0.0-android-debug.apk`
3. **Canonical Release Artifact Path:**
   - `release-artifacts/android/debug/NEXORA-AI-1.0.0-android-debug.apk`
4. **Static Web Server Download Path:**
   - `frontend/public/downloads/NEXORA-AI-1.0.0-android-debug.apk` (served at `/downloads/NEXORA-AI-1.0.0-android-debug.apk` by the preview web server)

All copies were re-verified with `sha256sum`:
```text
32b7bef829238d306fba103aa2ce57643d6828d7f5f70e3255c11b047248d747  ./NEXORA-AI-1.0.0-android-debug.apk
32b7bef829238d306fba103aa2ce57643d6828d7f5f70e3255c11b047248d747  release-artifacts/export/NEXORA-AI-1.0.0-android-debug.apk
32b7bef829238d306fba103aa2ce57643d6828d7f5f70e3255c11b047248d747  release-artifacts/android/debug/NEXORA-AI-1.0.0-android-debug.apk
32b7bef829238d306fba103aa2ce57643d6828d7f5f70e3255c11b047248d747  frontend/public/downloads/NEXORA-AI-1.0.0-android-debug.apk
```

---

## 4. Exact Download & Installation Instructions (Task 8)

### Step A — Download the APK from AI Studio Build
- **Option 1 (Direct File Download from Code Tab):**
  1. Switch to the **Code** tab in the AI Studio Build interface.
  2. In the left file tree, locate **`NEXORA-AI-1.0.0-android-debug.apk`** at the root of the workspace (or inside `release-artifacts/export/NEXORA-AI-1.0.0-android-debug.apk`).
  3. Right-click (or click the file menu icon next to) `NEXORA-AI-1.0.0-android-debug.apk` and select **Download**.
- **Option 2 (Full Project ZIP Export):**
  1. Click the **Download / Export Project (ZIP)** button in the top toolbar of AI Studio Build.
  2. Extract the downloaded project ZIP on your computer and locate `NEXORA-AI-1.0.0-android-debug.apk` in the root folder.
- **Option 3 (Browser URL Download):**
  1. Append `/downloads/NEXORA-AI-1.0.0-android-debug.apk` to your active AI Studio preview URL in your browser to download the static file directly.

### Step B — Verify Integrity Before Installing
On your computer, verify the downloaded file's SHA-256 checksum:
- **Windows PowerShell:**
  ```powershell
  Get-FileHash .\NEXORA-AI-1.0.0-android-debug.apk -Algorithm SHA256
  ```
- **Linux / macOS:**
  ```bash
  sha256sum NEXORA-AI-1.0.0-android-debug.apk
  ```
Confirm the output equals:
`32b7bef829238d306fba103aa2ce57643d6828d7f5f70e3255c11b047248d747`

### Step C — Install onto Your Physical Android Phone
- **Via USB & ADB (Recommended):**
  ```bash
  adb install -r NEXORA-AI-1.0.0-android-debug.apk
  ```
- **Via Direct Phone Transfer:**
  Copy `NEXORA-AI-1.0.0-android-debug.apk` to your Android phone over USB or local file share, open it in the Android **Files** app, allow installation from your file manager if prompted, and tap **Install** (if Google Play Protect prompts "App built for testing / unknown developer", tap **More details -> Install anyway**).
