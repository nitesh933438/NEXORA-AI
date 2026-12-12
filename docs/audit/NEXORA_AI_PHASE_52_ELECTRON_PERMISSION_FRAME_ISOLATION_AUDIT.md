# NEXORA AI Phase 52 — Electron Permission Request Frame Isolation Audit

**Status:** Source remediation committed; CI verification pending.  
**Scope:** Electron default-session permission check and request handlers.

## Finding

**PH52-01 — Medium: permission requests were evaluated against the top-level WebContents URL.**

The permission request handler used `webContents.getURL()` rather than Electron's per-request `details.requestingUrl`. A permission request initiated by an embedded subframe could therefore be evaluated using the trusted top-level NEXORA page URL. The permission-check handler also did not reject an explicitly identified subframe.

Electron documents that permission requests can originate in subframes and that the request's `requestingUrl` must be used. Its permission-check details also expose `isMainFrame`.

## Remediation

- Permission request handler now evaluates `details.requestingUrl` and `details.isMainFrame`, not the top-level WebContents URL.
- Permission-check handler uses the requesting frame URL when supplied and passes frame status into the shared policy.
- Shared permission policy rejects explicit subframe requests and empty requesting URLs.
- Added regression cases for subframe denial and missing requesting URL.
- Existing permission allowlist and trusted local-origin restrictions remain in place.

## Files changed

- `desktop-app/src/main.ts`
- `desktop-app/src/security.ts`
- `desktop-app/tests/desktop_tests.test.ts`

## Verification boundary

The source changes are committed directly to `main`. Windows and Android CI results for the Phase 52 commits must be checked before marking this phase verified. No installer build acceptance, physical-device validation, or live deployment is claimed here.
