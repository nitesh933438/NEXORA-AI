# NEXORA AI Phase 49 — Windows Desktop Lifecycle & Backend Supervision Audit

**Status:** Source fix committed; CI verification pending.  
**Scope:** Electron main-process backend supervision, restart races, shutdown behavior, and IPC boundary review.

## Finding PH49-01 — Stale backend exit event can clear the replacement process (Medium)

The desktop supervisor previously attached its exit handler through the mutable `backendProcess` variable and unconditionally set that variable to `null`. During a user-requested backend restart, the old child is stopped and a replacement is spawned immediately. If the old child's delayed `exit` event arrives after the replacement is assigned, the old handler can clear the replacement reference. That can leave a live child unsupervised and allow a later restart to create a competing backend.

### Fix

- Capture each spawned child in an immutable local variable.
- Bind stdout, stderr, error, and exit handlers to that exact child.
- Before mutating the supervisor's current-process reference or scheduling crash recovery, verify that the exiting child is still the current child.
- Ignore stale exit events while still closing that child's log stream.

### Regression coverage

Added a deterministic test proving an old child cannot be treated as the active replacement, while the active child's own exit remains recognized.

## Existing safeguards reviewed

- Electron renderer runs with `contextIsolation: true`, `nodeIntegration: false`, and `sandbox: true`.
- Preload exposes explicit invoke/send/event channel allowlists.
- Main-window navigation and external URL handling use explicit origin/scheme checks.
- Backend launch binds to loopback and stores database/log paths under the application user-data directory.
- Crash recovery is bounded by the existing crash tracker.

## Follow-up / release gate

The IPC review confirms channel allowlisting and navigation restrictions, but source-level CI does not replace a packaged Windows runtime test. Sender/frame-origin authorization and full process-tree shutdown behavior remain explicit follow-up checks before production certification. No installer build, signing, physical-device test, or live deployment is performed in this phase.
