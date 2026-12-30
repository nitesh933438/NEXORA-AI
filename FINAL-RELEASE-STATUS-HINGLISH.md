# NEXORA AI — Final Build & Setup Guide (Simple Hinglish)

Yeh guide **current audited source code** ke hisaab se verified hai. Is Linux container me Windows `.exe` aur Android `.apk`/`.aab` build nahi kiye gaye — neeche diye exact commands apne **Windows 10/11 PC** par run karein.

---

## 1. Windows PC par Kya-Kya Install Hona Chahiye (Prerequisites)
- **Node.js 20 LTS+** (`node -v`)
- **Python 3.11+** (`python --version`, install karte waqt *Add python.exe to PATH* tick karein)
- **PyInstaller** (`pip install pyinstaller` — script auto-install bhi kar deta hai)
- **Android Build ke liye:**
  - **Eclipse Temurin JDK 17** (recommended) ya JDK 21 — **Java 26 se AGP 8.11.1 / Gradle 8.13 fail hota hai!**
  - `JAVA_HOME` aur `PATH` dono **ek hi JDK 17** folder ko point karne chahiye (`java -version` aur `javac -version` same version dikhayein).
  - **Android Studio / Android SDK** with **Platform 36** (`platforms;android-36`) aur **Build-Tools** (`build-tools;35.0.0` ya `36.0.0`).
  - `ANDROID_HOME` environment variable set karein (e.g. `%LOCALAPPDATA%\Android\Sdk`).

---

## 2. Java 26 vs javac 17 Problem Ka Instant Fix (PowerShell)
Agar pehle `java -version` me `26.x` aur `javac -version` me `17.x` dikha tha, toh build se pehle us PowerShell window me yeh run karein:
```powershell
$env:JAVA_HOME = "C:\Program Files\Eclipse Adoptium\jdk-17" # apna actual JDK 17 path dalein
$env:PATH = "$env:JAVA_HOME\bin;$env:PATH"
java -version
javac -version
```
Ab hamara updated `scripts\build-android.ps1` khud verify karta hai ki `java.exe` aur `javac.exe` **same JDK folder** se aa rahe hain aur version **17 se 21** ke beech hai. Agar `JAVA_HOME` me Java 26 hoga toh script auto-installed JDK 17 dhoond kar warning ke saath use karega, ya clean error dekar ruk jayega.

---

## 3. Exact Build Commands (Repo Root se Run Karein)

### A. Windows Desktop EXE + Installer + Backend
```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\build-windows.ps1 -Mode all -IncludeBackend
```
Expected outputs (`desktop-app\release-builds\`):
- `NEXORA-AI-Setup-1.0.0-x64.exe`
- `NEXORA-AI-Portable-1.0.0-x64.exe`
- `windows-build-manifest.json` + `windows-build.log`

### B. Android Debug APK (Beginner ke liye Best — Koi Keystore Nahi Chahiye)
```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\build-android.ps1 -Target debug
```
Expected output:
- `android-app\app\build\outputs\apk\debug\app-debug.apk` (`DEBUG_DEV_ONLY`)

### C. Android Unsigned Release APK (Sirf Testing / Evaluation ke liye)
```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\build-android.ps1 -Target apk -AllowUnsigned
```
> **Zaroori Note:** Unsigned APK production-signed release nahi hota — sirf testing/evaluation ke liye hai.

### D. Android Signed Production APK + AAB
Apne owner keystore credentials set karein (git ya docs me kabhi commit na karein):
```powershell
$env:NEXORA_KEYSTORE_PATH = "C:\path\to\your-release-key.jks"
$env:NEXORA_KEYSTORE_PASSWORD = "YOUR_STORE_PASSWORD"
$env:NEXORA_KEY_ALIAS = "YOUR_ALIAS"
$env:NEXORA_KEY_PASSWORD = "YOUR_KEY_PASSWORD"
powershell -ExecutionPolicy Bypass -File .\scripts\build-android.ps1 -Target all
```

### E. Full Release Verification (Binaries banne ke baad)
```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\verify-release.ps1 -RequireBinaries
```

---

## 4. Android-to-Windows Secure Wi-Fi Pairing
1. Windows PC par OpenSSL install hona chahiye (e.g. Git for Windows ya `winget install ShiningLight.OpenSSL.Light`).
2. Repo root se run karein (apna PC LAN IP dalein):
   ```bat
   SETUP-LAN-SECURE.bat 192.168.1.150
   ```
3. Backend ko HTTPS ke saath start karein (`NEXORA_ALLOW_LAN_BIND=true`, `NEXORA_SSL_CERTFILE`, `NEXORA_SSL_KEYFILE`).
4. Android app me **Find NEXORA PCs (Wi-Fi)** kholein, PC select karein, **64-character SHA-256 TLS fingerprint** verify karein, aur QR code scan karke pair karein.

---

## 5. Zaroori Notes
- `GEMINI_API_KEY` ko sirf `backend\.env` me rakhein (kabhi frontend ya git me na dalein).
- **Source verification vs native/device status:** Source tests PASS (367 ran, 366 passed, 1 env-dependent skip: live `GEMINI_API_KEY`, FastAPI/TestClient ke saare 69 tests execute hokar pass ho chuke hain), jabki Windows/Android native builds aur physical-device tests abhi Windows/Android host par PENDING hain.
- **Gmail aur Google Calendar** owner directive ke mutabik intentionally excluded hain aur release gate ka hissa nahi hain.
- Purani audit details ke liye dekhein: `COMPLETE_SOURCE_AUDIT.md`, `FEATURE_IMPLEMENTATION_MATRIX.md`, `SECURITY_AUDIT.md`, `FINAL_ACCEPTANCE_MATRIX.md`, aur `walkthrough.md`.
