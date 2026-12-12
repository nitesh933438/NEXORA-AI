# NEXORA AI — Device Pairing Guide (Source-Level, Not Device-Validated)

This document describes the pairing flow suggested by the source tree. It is not evidence that a physical device has been paired successfully.

## Intended flow

1. Start the backend on the Windows host and configure its HTTPS/TLS endpoint using the supported setup procedure.
2. Open the Android companion app on the same trusted LAN.
3. Discover the host and initiate a pairing request.
4. Review the requested permissions on the host and explicitly approve or reject.
5. Store issued credentials using the Android secure-storage implementation.
6. Verify reconnection and revoke the device from the host when required.

## Required acceptance tests

- Verify certificate trust and hostname/IP validation; never disable TLS checks.
- Verify pairing approval is required and rejected requests cannot obtain usable credentials.
- Verify scoped authorization and token revocation.
- Restart both devices and verify expected reconnect behavior.
- Test on the actual supported Android version and Windows host.

**Current status:** source-level pairing foundations are present, but physical Wi-Fi/TLS pairing and device acceptance were not run in this audit. Do not treat the flow as production-certified.
