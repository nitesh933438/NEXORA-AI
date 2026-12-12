# NEXORA AI Phase 53 — Desktop Backend Shutdown & Restart Reliability

## Scope
Audit and harden Electron desktop backend process termination, restart sequencing, and application shutdown.

## Finding
The previous Windows shutdown path launched `taskkill /T /F` without awaiting its completion, immediately cleared the supervised child reference, and allowed the restart handler to launch a replacement backend immediately. This could overlap the old and new backend process trees and cause a port-binding conflict. The previous `before-quit` handler also initiated asynchronous termination without coordinating Electron's quit lifecycle.

## Changes
- Backend shutdown now captures the exact child process and detaches it from crash supervision before termination, preventing intentional exits from entering crash-recovery logic.
- Windows shutdown awaits the `taskkill` process-tree command's completion before allowing a restart to proceed.
- Non-Windows shutdown sends SIGTERM and waits for child exit; a bounded timeout escalates to SIGKILL.
- A shared in-flight shutdown promise prevents overlapping stop operations from independently terminating the same child.
- Restart now awaits shutdown and aborts rather than starting a replacement if termination reports failure or the app is quitting.
- The Electron `before-quit` event is temporarily prevented; the app resumes quitting only after backend shutdown settles.
- Added a regression test that checks restart ordering, awaited taskkill completion, and coordinated quit handling.
- Closed a child-exit race by checking exit state again after event listeners are registered.

## Verification
- Source changes committed directly to `main`.
- Desktop regression test added. Windows CI and Android CI results are pending for the latest source commit.
- No installer/package build, live deployment, or physical-device testing was started, consistent with the project finalization sequence.

## Commits
- `898ba16463c203d6d1d0c31f712d7f8e05e1bc58` — coordinated shutdown/restart implementation.
- `cb856391c9d0a066a311d28b3d4c1b4c606203ca` — regression test.
- `c41ed2f19fd4de8f82dc77af7e61ff3cd0903e98` — exit-event race closure.

## Files
- `desktop-app/src/main.ts`
- `desktop-app/tests/desktop_tests.test.ts`
- `docs/audit/NEXORA_AI_PHASE_53_DESKTOP_BACKEND_SHUTDOWN_RESTART_AUDIT.md`
