# NEXORA AI Phase 50 — Electron IPC Sender Authorization Audit

**Status:** Source changes committed; CI verification pending.  
**Scope:** Main-process IPC sender identity, frame authorization, and renderer trust boundaries.

## Finding PH50-01 — IPC channel allowlists did not authenticate the sender (High)

The preload restricted channel names, but main-process IPC handlers accepted calls without independently verifying that the caller was the active NEXORA BrowserWindow's trusted top-level frame. A compromised or unexpected renderer/frame could potentially invoke otherwise allowlisted operations.

## Fix

- Added a main-process trust check requiring the IPC sender to equal the current main BrowserWindow's WebContents.
- Require the sender frame to be the top-level main frame.
- Validate the frame URL against the packaged backend origin or explicitly configured development origin.
- Apply the check to all invoke handlers; unauthorized invokes reject.
- Apply the same check to window-control send handlers; unauthorized sends are ignored.
- Keep preload channel allowlists as a separate defense-in-depth layer.

## Regression coverage

Added positive and negative tests for the trusted packaged renderer, unrelated WebContents, subframes, external origins, and untrusted file URLs.

## Remaining release checks

This is source-level sender authorization and automated test coverage. Packaged Windows runtime validation, navigation race testing, and security review of all renderer-exposed API semantics remain release gates. No signing, final deployment, or device testing is performed in this phase.
