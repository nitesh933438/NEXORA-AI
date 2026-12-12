# NEXORA AI — Master Implementation Plan

This plan describes the remaining work required to move from the current local-first assistant foundation to the requested cross-device personal AI operating assistant.

## Milestone 1 — Build and release baseline
- Pin and install frontend dependencies reproducibly.
- Run TypeScript type-check, lint and production build.
- Add CI checks for Python tests and frontend build.
- Produce a reproducible release manifest and checksums.
- Test install/start/stop scripts on a clean Windows environment.

Acceptance: all automated checks pass from a clean checkout and the app starts using documented steps.

## Milestone 2 — Device identity and pairing
- Device registry with stable random device IDs, labels, platform metadata and revocation.
- Short-lived one-time pairing challenge with expiry and attempt limits.
- QR payload contains only an opaque, short-lived pairing reference; never a long-lived secret.
- Pairing approval must be confirmed on the already-authenticated primary device.
- Issue a separate revocable credential per device; store only credential hashes server-side.
- Add device list, rename, revoke, last-seen and audit views.

Acceptance: pairing, expiry, replay rejection, rate limiting, revocation and recovery tests pass.

## Milestone 3 — Secure companion transport
- Explicit LAN-only mode first; remote access disabled by default.
- TLS and authenticated device credentials.
- Origin checks, request signing / nonce replay defense, rate limits and bounded payloads.
- No direct unauthenticated inbound ports or automatic router configuration.
- Emergency stop and revoke-all-device-credentials controls.

Acceptance: security tests and LAN integration tests pass; no action runs without the required permission.

## Milestone 4 — Mobile companion experience
- Installable responsive PWA first, then native Android/iOS only if needed.
- QR pairing UI, connection status, permissions, notifications and device management.
- Reconnect handling and visible offline state.
- Platform permission prompts explained in plain language.

Acceptance: physical Android and iOS testing on supported devices.

## Milestone 5 — Remote desktop capabilities
- Screen streaming with explicit user-initiated sharing and visible indicator.
- Input control disabled by default; enable per session and per capability.
- Sensitive actions require confirmation on the controlling device and/or host.
- File transfer uses a confined workspace, file-size limits and malware-safe handling.
- Never allow silent camera/microphone capture or hidden remote control.

Acceptance: permission, session timeout, disconnect, audit and emergency-stop tests pass on real hardware.

## Milestone 6 — Voice command execution
- Intent parser with explicit action schemas, confidence thresholds and confirmation policy.
- Read-only intents can be low-friction; file/system/device mutations require confirmation.
- Hindi, English and Hinglish phrase coverage with ambiguity handling.
- Wake-word engine evaluated separately from browser speech recognition.
- Push-to-talk and emergency stop remain available.

Acceptance: recorded test corpus, false-activation tests, command authorization tests and physical microphone tests pass.

## Milestone 7 — Automation and integrations
- Workflow builder with dry-run, approval gates, schedules, retries and audit history.
- Sandboxed tool execution and strict allowlists.
- Optional email/calendar integrations only after the user connects and grants permissions.
- No arbitrary shell command execution from model-generated text.

Acceptance: deterministic workflow tests and permission-boundary tests pass.

## Milestone 8 — Production hardening
- Threat model, dependency scanning, secret management, backup/restore drills.
- Database migration and rollback tests.
- Observability with secret/PII redaction.
- Load, resilience and recovery testing.
- Signed release artifacts and documented upgrade/rollback.

Acceptance: release checklist complete and independent security review performed.

## Non-negotiable safety defaults
- Local-only until secure remote transport is independently verified.
- Least-privilege scopes per device.
- Per-device revocation and global emergency stop.
- No hidden recording or unattended sensitive actions.
- Preserve existing user data and backups during upgrades.
