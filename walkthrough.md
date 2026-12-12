# Security Summary

During Phase 14.9 production hardening and cross-platform release readiness verification, a full-repository security audit was conducted across the FastAPI backend (`backend/`), Windows Local Agent (`desktop-agent/`), Electron desktop wrapper (`desktop-app/`), React frontend (`frontend/`), and Android companion app (`android-app/`).

### Key Vulnerabilities & Integration Weaknesses Remediated
1. **Volatile Android TLS Certificate Pinning (`android-app/.../NexoraApplication.kt`, `ApiClient.kt`, `PcDiscoveryScreen.kt`):**
   - **Finding:** `NexoraApplication.kt` constructed `ApiClient` without passing `secureStorage`, causing user-pinned SHA-256 server certificate fingerprints to be held only in volatile memory and lost on app restart. Additionally, selecting an mDNS-discovered PC in `PcDiscoveryScreen.kt` bypassed TLS fingerprint verification.
   - **Remediation:** Passed `secureStorage = secureStorage` to `ApiClient`, added strict 64-hex-character SHA-256 fingerprint normalization (`normalizeSha256Fingerprint()`), extracted X.509 chain validation (`validateServerCertificateChain()`) enforcing certificate expiration dates (`checkValidity()`) prior to digest comparison, and added a mandatory TLS SHA-256 fingerprint verification dialog in `PcDiscoveryScreen.kt`.
2. **Unencrypted LAN Binding & mDNS Port Exposure (`backend/run_production.py`, `backend/app/network_discovery.py`, `backend/app/main.py`):**
   - **Finding:** `run_production.py` permitted non-loopback LAN binding (`NEXORA_ALLOW_LAN_BIND=true`) without verifying that TLS certificate and key files (`NEXORA_SSL_CERTFILE`, `NEXORA_SSL_KEYFILE`) were configured and existed on disk.
   - **Remediation:** Enforced a hard startup check in `run_production.py` (`resolve_bind_address()`) that raises a `RuntimeError` if LAN binding is requested without valid TLS certificate/key files, wired mDNS startup/shutdown into `backend/app/main.py`, and explicitly blocked port `8765` (loopback Windows Local Agent port) from ever being advertised over mDNS.
3. **Packaged Desktop Data Isolation & Electron Hardening (`backend/app/database.py`, `backend/app/logging_config.py`, `desktop-app/src/security.ts`, `desktop-app/src/main.ts`):**
   - **Finding:** `backend/app/database.py` ignored `NEXORA_DATA_DIR`, risking SQLite write failures or unsafe fallback paths when running inside packaged Electron installations. Electron security policies (`ALLOWED_IPC_CHANNELS`, external URL scheme validation, and packaged-mode navigation origin confinement) lacked isolated unit test coverage.
   - **Remediation:** Updated `resolve_db_path()` and `resolve_log_dir()` to isolate database and log files inside `NEXORA_DATA_DIR` (`%APPDATA%`), and extracted Electron security enforcement into `desktop-app/src/security.ts` with 6 deterministic unit tests.

### Dependency Audit Notes
- `bun audit` identified transitive advisories in build/dev tooling (`vite` dev server path traversal/fs.deny advisories and `electron-builder` -> `tar` archive extraction advisories). The production runtime does not expose the Vite dev server (`run_production.py` and Electron packaged mode serve static compiled assets or bind to localhost), and `tar` is only invoked at build time by `electron-builder`.

---

## PoC Verification

All security fixes were verified through automated regression tests reproducing the attack vectors and confirming rejection:

1. **Android TLS Pinning & Certificate Expiration (`android-app/app/src/test/java/com/nexora/ai/ApiClientTest.kt`):**
   - Executed via `sh android-app/gradlew -p android-app testDebugUnitTest --no-daemon --console=plain` (**29/29 tests passed**).
   - Verified that `validateServerCertificateChain()` accepts a self-signed certificate only when its SHA-256 fingerprint matches the stored pin, throws `SSLPeerUnverifiedException` when a server certificate is replaced (MITM/mismatch), and throws `CertificateExpiredException` for expired certificates even when their SHA-256 fingerprint matches the stored pin.
2. **Backend LAN TLS Enforcement, mDNS Port 8765 Guard & Data Directory Isolation (`tests/test_p14_9_release_readiness.py`):**
   - Executed via `python3 -m unittest tests/test_p14_9_release_readiness.py` (**4/4 tests passed**).
   - Verified that `run_production.resolve_bind_address()` raises `RuntimeError` when `NEXORA_ALLOW_LAN_BIND=true` and `NEXORA_HOST=0.0.0.0` without TLS certificates, `start_mdns_advertisement(port=8765)` returns `False`, and `resolve_db_path()` / `resolve_log_dir()` isolate paths under `NEXORA_DATA_DIR`.
3. **End-to-End Security Regression Audit (`tests/verify_phase_9_1a_standalone.py` & `desktop-app/tests/desktop_tests.test.ts`):**
   - Executed via `python3 tests/verify_phase_9_1a_standalone.py` (**10/10 security domains passed**) and `npm --prefix desktop-app test` (**6/6 desktop security & lifecycle tests passed**).
   - Confirmed rejection of unauthenticated/tampered/expired/revoked bearer tokens, cross-origin and DNS-rebinding attacks against the Windows Local Agent (`127.0.0.1:8765`), path traversal (`../`) and null-byte file access, SSRF against loopback/cloud-metadata IPs, and disallowed Electron IPC channels or `javascript:`/`file:` external URLs.
