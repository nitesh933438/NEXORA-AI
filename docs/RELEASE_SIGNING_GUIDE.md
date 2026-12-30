# NEXORA AI — Production Signing Guide (Windows & Android)

> **Security Policy:** Never commit keystores (`.jks`, `.keystore`), signing certificates (`.pfx`, `.p12`), passwords, or API keys into source control. Store signing secrets in CI/CD secret vaults or offline hardware security modules. Gmail and Google Calendar integrations remain strictly excluded.

## 1. Android Release Signing (Play App Signing & Upload Keystore)

1. Generate an offline upload keystore (2048-bit or 4096-bit RSA, validity 10,000 days) on your Windows/macOS build host:
   ```powershell
   keytool -genkeypair -v `
     -keystore "$env:USERPROFILE\.nexora-secrets\nexora-upload.jks" `
     -alias nexora_upload `
     -keyalg RSA -keysize 4096 -validity 10000
   ```
2. Configure signing properties via environment variables or untracked `android-app/keystore.properties` (never committed):
   ```properties
   storeFile=C:/Users/<YOU>/.nexora-secrets/nexora-upload.jks
   storePassword=<STRONG_STORE_PASSWORD>
   keyAlias=nexora_upload
   keyPassword=<STRONG_KEY_PASSWORD>
   ```
3. Build release AAB / APK on the host with JDK 17 and Android SDK Platform 36:
   ```powershell
   cd android-app
   .\gradlew.bat bundleRelease assembleRelease
   ```
4. Verify APK signature with `apksigner`:
   ```powershell
   apksigner verify --verbose --print-certs android-app\app\build\outputs\apk\release\app-release.apk
   ```
5. Record the SHA-256 certificate digest in Google Play Console (Play App Signing).

## 2. Windows Desktop App & Installer Signing (Authenticode)

1. Obtain an EV or OV Code Signing Certificate (USB hardware token, Azure Trusted Signing, or cloud HSM).
2. Build the PyInstaller backend + Electron Windows package on the Windows host:
   ```powershell
   .\scripts\build-windows.ps1
   ```
3. Sign all executable artifacts (`NEXORA AI Setup *.exe`, `NEXORA AI.exe`, `desktop-agent.exe`, and `nexora-backend.exe`) with RFC 3161 timestamping:
   ```powershell
   signtool sign /tr http://timestamp.digicert.com /td sha256 /fd sha256 /a "desktop-app\release-builds\NEXORA AI Setup 1.0.0.exe"
   ```
4. Verify Authenticode chain & timestamp:
   ```powershell
   signtool verify /pa /v "desktop-app\release-builds\NEXORA AI Setup 1.0.0.exe"
   ```

## 3. Clean Release Archive Verification

Verify packaged source ZIP integrity before distributing:
```powershell
python package_release.py
Get-FileHash .\dist\NEXORA-AI-FINAL-RELEASE-SOURCE.zip -Algorithm SHA256
```
Compare output against `dist/NEXORA-AI-FINAL-RELEASE-SOURCE.zip.sha256`.
