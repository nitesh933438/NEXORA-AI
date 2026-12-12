# NEXORA AI — Windows CI/CD, Release Signing & Update Guide (Phase 13.6)

- **Role:** Principal DevOps Architect, Windows Release Engineer, Electron Security Engineer, and CI/CD Specialist.
- **Date:** December 7, 2026

---

## 1. Overview
This guide documents the automated Windows release pipeline, code-signing configuration, update infrastructure, and artifact verification workflow for NEXORA AI.

---

## 2. GitHub Actions CI/CD Pipeline (`.github/workflows/windows-release.yml`)
The automated pipeline executes on push to `main`/`master` and git tags (`v*`), running on clean `windows-latest` runners:
1. **Environment Setup:** Installs Node.js 20 and Python 3.11.
2. **Backend Packaging:** Installs backend requirements (`backend/requirements.txt`) and PyInstaller, compiling `backend/app/main.py` into a standalone executable (`nexora_backend.exe`).
3. **Frontend & Desktop Build:** Installs root/workspace dependencies, builds the production React frontend (`frontend/dist`), and runs desktop unit tests (`node --test`).
4. **Installer Packaging:** Executes `electron-builder` to generate NSIS `.exe` installers and portable builds.
5. **Manifest & Checksums:** Automatically computes SHA-256 checksums and generates `release-manifest.json` containing version metadata, commit SHAs, and file sizes.
6. **Artifact Upload:** Uploads all verified release build files to GitHub Actions artifacts.

---

## 3. Code-Signing Setup & Secrets
To produce Authenticode-signed Windows executables:
1. **GitHub Secrets Required:**
   - `WIN_CSC_LINK`: Base64-encoded PKCS#12 (`.pfx`) code-signing certificate file.
   - `WIN_CSC_KEY_PASSWORD`: Password for the code-signing certificate.
2. **Unsigned Development Builds:** If secrets are absent, `electron-builder` builds valid unsigned binaries and installers for local testing.

---

## 4. Update Infrastructure & Data Preservation
- **Update Checks:** Automated version checks query official signed HTTPS endpoints.
- **User Consent:** Updates are downloaded only upon explicit user consent, without forced restarts during active work sessions.
- **Data Safety:** SQLite databases, logs, and settings reside strictly in `%APPDATA%\NEXORA AI`, guaranteeing that upgrades or uninstalls never overwrite or delete user data without explicit prompt consent.

---

## 5. Artifact Verification Instructions
To verify downloaded release artifacts:
1. Download `nexora-windows-release-artifacts` from GitHub Actions or releases.
2. Verify SHA-256 checksums against `release-manifest.json`:
   ```powershell
   Get-FileHash NEXORA-AI-Setup.exe -Algorithm SHA256
   ```
3. Check digital signature properties in Windows Explorer (Properties -> Digital Signatures).
