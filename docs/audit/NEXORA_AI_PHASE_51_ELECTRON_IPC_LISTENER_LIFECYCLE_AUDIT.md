# NEXORA AI Phase 51 — Electron IPC Listener Lifecycle Audit

**Status:** Source fix committed; CI verification pending.  
**Scope:** Desktop preload event-subscription lifecycle and renderer cleanup.

## Finding

- **PH51-01 — Medium: IPC event listeners had no unsubscribe lifecycle.** The preload exposed an `on(channel, listener)` function that registered a wrapped `ipcRenderer.on` callback but returned no disposer. The React application registered the desktop visibility listener in an effect, yet its cleanup only removed the browser `visibilitychange` listener. React Strict Mode remounts and future effect re-runs could therefore leave duplicate IPC listeners attached, causing repeated callbacks and retained renderer closures.

## Remediation

- Added a reusable IPC subscription helper that returns an idempotent disposer and removes the exact registered callback.
- Updated preload `on` to return that disposer while retaining the exact event-channel allowlist and event-argument isolation.
- Updated the desktop renderer API type to describe the disposer.
- Updated the React visibility effect to invoke the disposer during cleanup.
- Added a regression test proving the exact handler is removed once even if the disposer is called repeatedly.

## Changed files

- `desktop-app/src/security.ts`
- `desktop-app/src/preload.ts`
- `desktop-app/src/renderer.d.ts`
- `desktop-app/tests/desktop_tests.test.ts`
- `frontend/src/App.tsx`

## Verification boundary

This phase is source-level remediation with automated CI verification pending. No final installer, physical-device acceptance, signing, or live deployment was performed. Those remain deferred until the complete product source work is finished.
