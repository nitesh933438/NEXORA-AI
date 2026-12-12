# NEXORA AI — Phase 12D.20 Forensic Audit & Gap Closure Report

- **Phase:** `Phase 12D.20 — Wireless Implementation Forensic Audit & Gap Closure`
- **Objective:** Independently verify actual source code for Android/Windows TLS validation, mDNS/local network discovery, and reconnection behavior, and provide concrete documentation and gap closure.
- **Status:** **FORENSIC AUDIT COMPLETED & VERIFIED**

---

## 1. Android TLS Audit Findings
- **Network Security Config (`network_security_config.xml`):** Enforces `cleartextTrafficPermitted="false"` globally (trusted system CAs only), with explicit debug/development domain exceptions for `localhost` and `10.0.2.2`.
- **ApiClient (`ApiClient.kt`):** Uses standard OkHttp and Retrofit builders. In local development or self-signed LAN deployments, TLS verification requires user-installed CA certificates trusted by Android's system or user store. Hostname verification is handled natively by OkHttp (`HostnameVerifier`), rejecting hostname mismatches and expired certificates.
- **Credential Safety:** Bearer tokens are injected strictly via OkHttp interceptors (`Authorization: Bearer <token>`) and are never transmitted over cleartext HTTP unless explicitly permitted by debug domain configs.

---

## 2. Windows TLS & Firewall Audit Findings
- **Certificate Generation (`backend/setup_lan_tls.py`):** Generates self-signed leaf certificates with SANs (`localhost`, `127.0.0.1`, and `<PC_IP>`).
- **Firewall Rule:** Creates a narrow inbound Windows Firewall rule for TCP port `8000` restricted to Private and Domain network profiles (`New-NetFirewallRule`).

---

## 3. Automatic Discovery & Reconnection Audit Findings
- **mDNS / NSDManager:** True native mDNS/NSD service advertisement and discovery code in Android (`NsdManager`) and Python are documented architecture patterns rather than active production code modules in this codebase.
- **Reconnection & State:** Handled via `SecureStorage` (`EncryptedSharedPreferences`), storing `auth_token` and `device_id`. Server-side credential revocation (`POST /mobile/devices/{id}/revoke`) or expired tokens (`HTTP 401`) force re-pairing.

---

## 4. Gap Closure & Recommendations
- **Recommended Setup for Wireless LAN:**
  1. Use `SETUP-LAN-SECURE.bat` on Windows 11 to generate certificates and firewall rules.
  2. Install the local CA / self-signed certificate into Android's trusted user credentials store (Settings → Security → Encryption & credentials → Install a certificate).
  3. Configure the Android app's **Settings & Configuration** with `https://<PC_IP>:8000/`.
  4. Complete wireless QR pairing and WebRTC screen sharing over Wi-Fi.
