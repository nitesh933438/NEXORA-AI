# NEXORA AI — Phase 46 Backend Startup Lifecycle & Resource Ordering Audit

**Date:** 2026-12-09  
**Branch:** `main`  
**Status:** Source fix committed; CI verification pending.

## Scope

Read-only inspection of the FastAPI startup/shutdown lifecycle, async runtime worker-pool allocation, streaming response ownership, and existing streaming regression coverage.

## Finding

### PH46-01 — Worker pools were allocated before startup validation and persistent-service initialization
**Severity:** Medium  
**Area:** Backend lifecycle / resource management

The startup hook previously called `async_runtime.startup()` before `validate_production_secrets()` and before database/schema initialization. If configuration validation or an early initialization step failed, FastAPI startup could abort while the async runtime had already created thread-pool executors. Since the application never completed startup, the normal shutdown lifecycle was not guaranteed to run, leaving resources allocated in a failed process initialization path.

## Resolution

- Moved async runtime startup until after production-secret validation, persistent schema initialization, cleanup/recovery, and scheduler initialization.
- This ensures common configuration and service-initialization failures occur before request/stream worker pools are allocated.
- Added `tests/test_phase46_startup_lifecycle.py`, an AST-based regression check asserting that production validation and all primary schema initialization calls precede async runtime startup.

## Existing lifecycle safeguards confirmed

- Streaming response slots are released idempotently.
- Abandoned, unstarted response slots have a reaper/finalizer path.
- Stream sessions cancel registered closable resources on disconnect/shutdown.
- Async blocking work checks disconnect and shutdown while awaiting worker completion.
- Application shutdown stops schedulers, cancels active runtime sessions/slots, and shuts down worker executors.

## Commits

- `310af3df9ff40c021acc5f2633cba4dde279edb8` — move worker allocation after validation.
- `147ef05219e54e4c157b81d9ef29f5cb3b89f0ad` — move worker allocation after service initialization.
- `4038733893016e588a7edd4a4859d3c3e14518a1` — add startup-order regression test.

## Verification boundaries

- CI for the Phase 46 commits is pending; no green result is claimed here.
- This audit does not claim live Uvicorn disconnect testing, real provider/network testing, physical-device acceptance, production signing, deployment, or launch approval.
- No final application build or live deployment was performed.
