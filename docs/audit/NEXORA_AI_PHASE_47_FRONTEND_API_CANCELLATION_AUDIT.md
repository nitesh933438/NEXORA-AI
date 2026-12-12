# NEXORA AI — Phase 47 Frontend API Integration & Cancellation Audit

**Date:** 2026-12-09  
**Branch:** `main`  
**Status:** Source fixes committed; CI verification pending.

## Scope

Reviewed the React frontend API client, in-memory authentication bootstrap, protected request headers, 401 refresh/retry behavior, and the streaming chat caller's AbortController integration.

## Finding PH47-01 — Request cancellation did not cover authentication bootstrap wait

**Severity:** Medium  
**Area:** Frontend API lifecycle / request cancellation

The shared `apiFetch()` helper awaited `bootstrapAuth()` before issuing the protected request, but did not observe the individual caller's `AbortSignal` during that wait. A user cancelling a chat, upload, or other request while a first-time/shared authentication bootstrap was pending could remain waiting for the bootstrap to settle before the cancellation was surfaced.

The bootstrap promise is intentionally shared between concurrent requests for the same API origin. Aborting the shared bootstrap directly would incorrectly cancel unrelated requests, so cancellation must be scoped to the individual caller.

## Resolution

- Added an abort-aware wait wrapper around the shared bootstrap promise.
- A caller's abort now rejects its own `apiFetch()` promptly with an `AbortError`.
- The shared bootstrap itself remains alive for other callers and may populate the in-memory session cache.
- Added abort-state checks before protected request dispatch and before retry dispatch after a 401 refresh.
- Added a frontend regression test that holds bootstrap pending, aborts one protected request, and asserts no protected request is dispatched.

## Existing behavior retained

- Session credentials remain in JavaScript memory only.
- Concurrent ordinary bootstrap calls continue to deduplicate.
- CSRF and bearer headers continue to be attached.
- A protected request still performs at most one refresh/retry after HTTP 401.
- Public `/health` remains exempt from authentication bootstrap.

## Commits

- `567301820e37d4d717ead900dbf6fd69377c727e` — request-scoped cancellation while waiting for shared auth bootstrap.
- `14c8d6f599d6673286b1812a8dbaec35f34079fc` — frontend cancellation regression test.

## Related Phase 46 CI correction

The first Phase 46 Windows run exposed a regression-test defect: the AST test expected `validate_production_secrets` to be an attribute call, while it is a direct function call. The product startup-order change was not the failing assertion. The test was corrected in commit `d71b046d9b7aeb22738c386b9389eb4a34492956`.

## Verification boundaries

- Phase 46 correction CI and Phase 47 CI are running; no green result is claimed yet.
- No live production API/provider test, physical-device test, production signing, deployment, or launch was performed.
- No final application build or live deployment was performed.
