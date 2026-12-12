# NEXORA AI — Phase 39 Voice, Action Execution & Automation Safety Audit

**Date:** 2026-12-09  
**Branch:** main  
**Audit type:** Source-code review with targeted security fixes  
**Status:** Fixes committed; current-HEAD CI and runtime acceptance pending.

## Scope inspected

- `backend/app/mobile_pairing.py`: allowlisted mobile voice parser, command reservation/replay handling, explicit confirmation, execution dispatch, device scopes and Emergency Stop.
- `backend/app/main.py`: mobile voice API request schema and route wiring.
- `backend/app/automation_engine.py`: approval-gated immediate execution, scheduler slot claiming, emergency-stop pause and workflow result handling.
- `backend/app/automation_planner.py`: structured step allowlist, unsafe parameter rejection, parameter-bound server approvals and atomic single-use approval consumption.
- `tests/test_p6_mobile_pairing_and_companion.py`: existing device isolation, scope, replay, explicit confirmation, cancellation and Emergency Stop tests.
- `android-app/.../PairingModels.kt` and voice controller integration: Android request/confirmation contract.
- Matching `release-staging` backend and test mirrors.

## Findings and remediation

### V39-01 — Client boolean could bypass the persisted voice confirmation flow
**Severity:** High  
**Evidence:** The initial mobile voice submission accepted `confirm: bool`; when true, a mutating parsed intent entered execution instead of being persisted as `awaiting_confirmation`. This made a client-supplied boolean act as authorization, bypassing the intended command-ID confirmation route.

**Fix committed:**
- Removed the `confirm` field from the backend request schema.
- Removed the route forwarding of `req.confirm`.
- Removed the boolean parameter from `submit_mobile_voice_command`.
- Every mutating intent is now always persisted as `awaiting_confirmation`.
- Execution continues only through the authenticated, device-bound `/{command_id}/confirm` endpoint, which verifies ownership, state and optional parameter digest.
- Removed the unused `confirm` field from the Android request DTO.
- Applied the same fix to release-staging backend sources.

**Regression coverage added:** The existing mobile confirmation integration test now submits a mutating command with legacy JSON `confirm: true`, asserts it remains `awaiting_confirmation`, verifies that no task was created, and cancels the pending command. The release-staging test mirror was updated too.

### V39-02 — Voice system-status response overclaimed backend health
**Severity:** Medium  
**Evidence:** The read-only `CHECK_SYSTEM_STATUS` intent returned the hardcoded string `backend_status: healthy` without running a comprehensive dependency health check.

**Fix committed:** The response now says `backend_status: reachable`, accurately describing that the authenticated API route handled the request. It does not claim database, agent or dependency health. The same correction was applied to release-staging.

## Controls confirmed present in inspected source

- Mobile command parser is allowlisted and rejects unsafe shell/code patterns and sensitive credential-like input.
- Paired mobile credentials have read-only/app-operation scope ceilings; sensitive desktop scopes are not granted to phones.
- Cross-device command submission and confirmation are denied.
- Request IDs are reserved transactionally to prevent replay.
- Mutating voice intents require a separate persisted confirmation step.
- Desktop launch requests from mobile queue a primary-PC approval request and explicitly report that the action has not executed.
- Emergency Stop blocks mobile voice submission/confirmation and scheduler ticks.
- Automation planner uses structured allowlisted step types, rejects shell/code execution categories, binds approvals to canonical parameters and consumes approvals atomically as single-use records.
- Scheduler creates an approval request rather than autonomously executing approval-gated scheduled jobs.

## Remaining risks / verification work

1. Run backend mobile-pairing integration suite including the new forged-`confirm` regression test.
2. Run Android unit tests and lint after removing the obsolete DTO property.
3. Run Windows and Android current-HEAD CI after the security changes.
4. Add or confirm tests for scheduler DST/timezone transitions, missed slots, restart recovery, lease expiry, and approval expiry/rejection.
5. Exercise actual mobile-to-desktop approval and Emergency Stop races on physical devices during the final hardware-validation phase.
6. Review whether system-health workflow should report a distinct degraded outcome when database integrity fails; the current workflow records integrity details, but its run status semantics need a dedicated test.
7. Perform a broader threat-model review before enabling public remote access.

## Commit evidence

- `095d96028bd8070bc9d4fdb7a002b814344b304f` — remove client confirmation flag from API contract.
- `f0c112df33572a4de2285522229d8158f7174424` — enforce two-step server-side confirmation and honest reachability status.
- `861d12f5a0d55b834e1f1604f2c11c7015c5c1c6` — add regression coverage for legacy `confirm: true`.
- `ae4523be23618ec2fb367a515963cecfcf0336b4`, `7ac6a9bc60b9a777a74aacbd39a76ea0aa249d36`, `871a5ff62086325de5197703325d20b7aac49aee`, `b74a0edc6d4b49d67476b0dc780ac8848803ca58` — align release-staging and Android DTO.

## Phase 39 verdict

Two concrete correctness/security issues were found and fixed in source. The regression test is committed but has **not yet been reported as passing on current HEAD**. Phase 39 remains **implementation-complete / verification-pending**, not production-certified. No build, installation, public deployment or device testing was initiated.
