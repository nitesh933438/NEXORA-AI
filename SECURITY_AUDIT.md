# NEXORA AI — Security Audit

**Audit Date:** 2026-12-27  
**Scope:** Full-repository static review, targeted fix verification, and automated security regression suites.

## 1. Confirmed Issues Fixed in This Audit

| Severity | Component | Finding | Remediation | Verification |
| :--- | :--- | :--- | :--- | :--- |
| High | `backend/app/main.py` & `backend/app/cross_device_sync.py` | `GET /cross-device/overview` ignored auth exceptions; query used `SELECT * FROM paired_devices` (exposing `credential_hash`) and exposed raw WebRTC SDP/ICE fields. | Required either valid paired-device credential or authenticated primary session (`read_only`); selected only safe public columns; scoped device/session lists to calling paired device; removed raw SDP/ICE from overview. | Targeted Python verification script passed (`CHECK_2_CROSS_DEVICE_AUTHZ_AND_REDACTION_OK`). |
| High | `backend/app/cross_device_sync.py` & `backend/app/main.py` | `update_webrtc_session` did not verify the calling paired device belonged to the session (`initiator_device_id` or `peer_device_id`). | Enforced session participant check raising `PermissionError`, mapped to HTTP `403`. | Targeted Python verification script confirmed non-participant rejected (`PermissionError`). |
| High | `backend/app/main.py` | Catch-all SPA route `GET /{full_path:path}` was registered before `GET /cross-device/*`, shadowing those API endpoints. | Added `"cross-device"` to `API_ROUTE_PREFIXES` and moved SPA catch-all route registration to the end of `main.py`. | Source order assertion passed (`CHECK_3_ROUTE_ORDER_OK`). |
| Medium | `backend/setup_lan_tls.py` & `SETUP-LAN-SECURE.bat` | Fallback wrote fake `PLACEHOLDER_CERT` / `PLACEHOLDER_KEY` files when OpenSSL failed; lacked strict IP/port validation; batch script called wrong path from repo root. | Removed placeholder fallback (fails non-zero), validated IP via `ipaddress.ip_address()`, blocked port `8765`, hardened PowerShell firewall invocation, and fixed batch path + empty-arg check. | Subprocess checks confirmed invalid IP and port `8765` exit non-zero (`CHECK_4_TLS_SCRIPT_VALIDATION_OK`). |
| Medium | `backend/app/network_discovery.py` | mDNS advertisement did not require both TLS cert and key files to be set and non-placeholder before advertising `https`. | Changed check to fail closed unless both `NEXORA_SSL_CERTFILE` and `NEXORA_SSL_KEYFILE` are configured, exist on disk, exceed 100 bytes, and are not placeholders. | Stubbed zeroconf test confirmed missing cert/key, port `8765`, and placeholder cert return `False` (`CHECK_1_MDNS_FAIL_CLOSED_OK`). |
| Medium | `android-app/.../ApiClient.kt` & `PcDiscoveryScreen.kt` | mDNS TLS verification dialog pre-filled the *old* base URL's pinned fingerprint instead of the *selected* PC's origin pin; discovery deduped by host alone. | Added `getPinnedFingerprintForEndpoint(endpointUrl)` and deduplicated discovered PCs by `(host, port, serviceName)`. | Verified in source review (Android Gradle compilation requires Windows/SDK 36 host). |

## 2. Verified Security Controls Preserved
- **Authentication & Scopes:** HMAC-SHA256 signed tokens, constant-time comparisons, SQLite revocation, CSRF enforcement for cookie mutations, least-privilege scopes (`paired_devices` never receive admin/file/sensitive scopes).
- **Windows Local Agent (`127.0.0.1:8765`):** Token-protected loopback bridge, DNS-rebinding & Origin rejection, human approval gates, Emergency Stop locking (`423`).
- **Path Confinement & SSRF:** Canonical path checks blocking `../`, null bytes, and dangerous extensions; SSRF protection verified offline (deterministic DNS mocks) for localhost, RFC1918 private networks, IPv6 loopback, cloud metadata IPs, DNS failure, and mixed public/private DNS results.
- **Electron Packaging & Runtime:** `sandbox: true`, `contextIsolation: true`, `nodeIntegration: false`, inlined IPC allowlists, `deleteAppDataOnUninstall: false`, packaging security exclusion checker passes.
- **Android Storage & TLS:** `EncryptedSharedPreferences` (`AES256_SIV` / `AES256_GCM`), origin-scoped SHA-256 certificate pinning, cleartext blocked except `localhost` and `10.0.2.2`.
- **Gmail & Calendar Exclusion:** Zero Google Workspace OAuth scopes or endpoints included; intentionally excluded and not release gates.

## 3. Dependency Audit Transparency (`bun audit`)
- `bun audit` reported 10 advisories in dev/build dependencies:
  - `vite@5.4.21` (1 critical dev-server network exposure advisory, 1 high, 6 moderate, 1 low)
  - `esbuild@0.21.5` (1 moderate)
- **Risk Context:** These affect the local development server/bundler rather than the production FastAPI runtime or packaged Electron static files. Avoid binding the Vite dev server to untrusted public networks. Plan a coordinated Vite 6+ upgrade with full frontend/Electron regression testing on a maintenance branch.

## 4. Secret Hygiene Scan
- Source release packager (`package_release.py`) excludes `.env`, `.env.*` (except `.env.example`), `*.key`, `*.pem`, `*.p12`, `*.pfx`, `*.jks`, `*.keystore`, `*.crt`, `*.csr`, `*.der`, `*.db`, `certs/`, `uploads/`, `logs/`, `.gradle/`, `local.properties`, and compiled binaries/nested ZIPs.
