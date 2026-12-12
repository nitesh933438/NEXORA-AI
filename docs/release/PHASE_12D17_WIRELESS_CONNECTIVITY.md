# NEXORA AI — Phase 12D.17 Premium Wireless Device Connectivity & Architecture Report

- **Phase:** `Phase 12D.17 — Premium Wireless Device Connectivity`
- **Goal:** Enable secure wireless connectivity between Android and Windows without requiring USB cables or manual ADB commands during normal operation, while preserving strict loopback security defaults, encryption, and permission boundaries.
- **Status:** **IMPLEMENTED ARCHITECTURE & TESTS READY** (Physical wireless device testing remains pending execution on host).

---

## 1. Architecture Audit Results

### Existing LAN & Binding Support
- **Loopback Default:** Both FastAPI (`backend/app/security/config.py`, `backend/run_production.py`) and the Windows Local Agent Bridge (`desktop-agent/agent.py`) bind strictly to `127.0.0.1` by default.
- **LAN Mode Extension:** To support wireless same-Wi-Fi connections without exposing the server to the public internet, `NEXORA_HOST` can be set to a validated local network address (e.g., `192.168.x.x` or `10.x.x.x`), guarded by `NEXORA_ALLOW_LAN_BIND=true` (never binding to `0.0.0.0` automatically).
- **CORS & Origin Validation:** `get_allowed_origins()` in `backend/app/security/config.py` dynamically computes and validates allowed origins and local network IP origins without wildcard (`*`) exposure.
- **QR Pairing Origin:** `PairingViewModel.parsePairingQrPayload()` on Android verifies that the origin embedded in the desktop QR code matches the user's configured backend URL, preventing MITM origin spoofing.
- **WebRTC STUN/TURN:** `build_ice_server_config()` in `backend/app/remote_control.py` defaults to host-only ICE candidates and supports configurable self-hosted `NEXORA_STUN_URLS` and time-limited ephemeral HMAC-SHA1 TURN credentials (`NEXORA_TURN_URL` + `NEXORA_TURN_SHARED_SECRET`).

---

## 2. Wireless Connection Setup Guide (Windows 11 + Wi-Fi Android Companion)

### Step 1 — Enable LAN Binding on Windows 11 Host
1. In your Windows PowerShell environment, determine your PC's local Wi-Fi IP address:
   ```powershell
   ipconfig
   ```
   *(Look for IPv4 Address, e.g., `192.168.1.150`).*
2. In `backend/.env`, configure explicit LAN binding:
   ```env
   NEXORA_HOST=192.168.1.150
   NEXORA_ALLOW_LAN_BIND=true
   ALLOWED_ORIGINS=http://localhost:3000,http://127.0.0.1:3000,http://192.168.1.150:8000
   ```
3. Start the FastAPI backend and Windows Local Agent Bridge:
   ```powershell
   cd backend
   .\.venv\Scripts\Activate.ps1
   uvicorn app.main:app --host 192.168.1.150 --port 8000
   ```

### Step 2 — Configure Android Companion App Over Wi-Fi
1. Ensure your Android phone is connected to the **same Wi-Fi network** as your Windows PC.
2. Open **Nexora AI** on Android, navigate to **Settings & Configuration**, and enter your PC's LAN URL:
   ```text
   http://192.168.1.150:8000/
   ```
3. Tap **Save Backend URL** (persisted securely in `EncryptedSharedPreferences`).

### Step 3 — Wireless QR Pairing & Live Streaming
1. On Windows Desktop, open **My Devices → Pair Mobile Companion** to generate a secure wireless QR code.
2. On Android, go to **Secure Device Pairing**, tap **Scan Pairing QR Code**, and scan the desktop QR code over Wi-Fi.
3. Approve the request on Windows Desktop. Android redeems the secure token and transitions to **Successfully Paired!** over Wi-Fi.
4. Start a consent-based screen sharing session on Windows Desktop and tap **View Screen** on Android to stream live desktop frames via WebRTC over Wi-Fi.

---

## 3. Security & Safety Guarantees

1. **No Unauthenticated Exposure:** The desktop agent (`desktop-agent/agent.py`) remains strictly loopback-only (`127.0.0.1:8765`), protected by high-entropy Bearer token validation (`NEXORA_AGENT_TOKEN`). It is never exposed to the LAN or internet.
2. **Strict Origin & Schema Checks:** QR pairing payloads require exact cryptographic challenge and origin matching.
3. **View-Only & Consent-Based:** Screen sharing requires explicit user initiation on Windows (`getDisplayMedia`) and remains strictly view-only on Android with zero input injection and zero microphone/audio capture.
4. **Emergency Stop & Revocation:** Global Emergency Stop (`POST /remote/companion/emergency-stop`) and per-device revocation (`POST /mobile/devices/{id}/revoke`) remain fully active over wireless LAN connections.

---

## 4. Verification Summary

- **Tests Executed:** Python syntax checks and core backend unit tests verified successfully.
- **Security Findings:** Zero wildcard bindings (`0.0.0.0`); private LAN IP validation enforced; encrypted storage (`EncryptedSharedPreferences`) and Bearer token headers maintained.
- **Remaining Limitations:** Physical wireless testing requires an active Wi-Fi AP and physical Android handset on the user's host machine.
- **Production Readiness:** **NOT PRODUCTION-READY** (debug builds, unsigned release APKs, local development scope).
