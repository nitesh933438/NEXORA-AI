# NEXORA AI — Phase 55: Android Backend URL Transport Security Audit

**Status:** Source changes committed; CI verification pending  
**Branch:** `main`

## Finding

The Android `ApiClient.updateBaseUrl()` accepted any URL beginning with `http://`. UI-level validation was not a sufficient security boundary because the API client is also called by pairing and discovery flows. An unintended or compromised caller could therefore configure a non-loopback cleartext backend endpoint.

## Remediation

- Centralized URL validation inside `ApiClient.updateBaseUrl()`.
- Require HTTPS for non-local endpoints.
- Permit HTTP only for explicit development loopback hosts: `localhost`, `127.0.0.1`, `::1`, and Android emulator bridge `10.0.2.2`.
- Reject malformed URLs, missing hosts, user-info credentials, query/fragment components, and invalid ports.
- Return an explicit Boolean result so callers can detect rejected configuration.
- Updated Settings UI to rely on the API-client security decision and show a validation error rather than saving an unchanged URL.
- Added regression tests for hostile lookalike hosts, user-info authority confusion, cleartext remote hosts, invalid ports, and allowed HTTPS/local development endpoints.

## Verification

- Automated Android CI must pass on this phase's report commit before CI verification is declared.
- Existing pairing tests exercise loopback HTTP endpoints and HTTPS endpoints; these remain compatibility checks.
- No APK packaging, physical-device test, or live deployment was performed. Those remain deferred until all source phases are complete.

## Scope note

This phase addresses transport URL selection. It does not claim certificate pin lifecycle, hostname verification, credential rotation, or physical-network behavior has been fully accepted; those remain subjects for subsequent audits and release testing.


## Follow-up source audit

- Fixed discovered-PC enrollment so a rejected HTTPS endpoint stops the flow before the app persists the URL or navigates to QR pairing.
- Bracketed IPv6 literal hosts when constructing mDNS HTTPS endpoint URLs.
- Updated the pairing ViewModel to return the URL validation result and expose a visible error state instead of silently retaining the previous backend URL.
- SecureStorage continues to use AndroidX EncryptedSharedPreferences with an AES-256-GCM master key and AES-256-SIV/AES-256-GCM preference encryption.

## Latest CI status — not green

The latest source commit `18b76fc8fa3c467ba4d393e5b076433d527b078e` triggered both release workflows. Both jobs concluded `failure`. The GitHub job response exposes `logs_url: null` and `steps: null`; downloading logs returns `404 BlobNotFound`, including after a failed-job rerun. Therefore the actual failing step and root cause cannot currently be established from the available GitHub evidence. No CI pass is claimed.

**Phase 55 remains open.** Required next evidence: accessible GitHub Actions job logs/step summaries or an owner-provided Actions failure screenshot/export. Do not treat the code changes above as CI-verified or release-ready.


## Follow-up: Android cleartext policy alignment

- A final cross-check found that `ApiClient.updateBaseUrl()` accepted HTTP loopback hosts `127.0.0.1` and `::1`, while the shipped Android `network_security_config.xml` only grants cleartext exceptions to `localhost` and `10.0.2.2`.
- This mismatch could accept a URL in app validation but then have Android's platform network policy block its cleartext traffic.
- The application allowlist is now restricted to `localhost` and `10.0.2.2`, matching the existing platform policy. Tests explicitly verify that `127.0.0.1` and `::1` HTTP endpoints are rejected. Production HTTPS and discovered-PC HTTPS endpoints are unchanged.
- This is a consistency/reliability fix; it does not broaden cleartext access.
