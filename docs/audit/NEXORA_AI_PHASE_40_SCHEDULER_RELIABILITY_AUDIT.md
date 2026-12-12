# NEXORA AI — Phase 40 Scheduler Reliability, Timezone, Duplicate Execution & Recovery Audit

**Status:** Source fixes committed; Windows and Android CI run 71 passed successfully.  
**Branch:** `main`  
**Audited implementation:** `backend/app/automation_engine.py`  
**Regression suite:** `tests/test_p27_automation_engine.py`

## Executive Summary

Phase 40 identified and corrected three scheduler correctness/reliability gaps in the current `main` implementation:

1. Cron day-of-month/day-of-week matching used AND semantics when both fields were restricted, rather than standard cron OR semantics.
2. Local-time minute arithmetic made daylight-saving transitions dependent on wall-clock arithmetic and could mishandle nonexistent or repeated local times.
3. A process crash after a scheduler slot was claimed but before the job's next-run timestamp was advanced could leave the unique slot permanently blocking that due job.

The fixes are committed on `main`. Automated regression cases have been added. GitHub Actions for the resulting HEAD were observed in progress; both pipelines completed successfully on the Phase 40 implementation commit.

## Findings and Remediation

### P40-01 — Cron day-field semantics

**Severity:** High  
**Finding:** When both day-of-month and day-of-week were restricted, the previous matcher required both fields to match. Standard five-field cron semantics treat the two fields as alternatives when both are restricted.

**Remediation:** The matcher now treats day-of-month and day-of-week as OR when both are restricted, and uses the restricted field when the other field represents the full wildcard set.

**Regression coverage:** A schedule such as `0 9 1 * 1` now matches the first day of the month OR Monday; a day-of-month-only schedule remains restricted to the first day.

### P40-02 — DST-safe cron evaluation

**Severity:** High  
**Finding:** Incrementing timezone-aware local datetimes across daylight-saving transitions can create nonexistent local wall times and ambiguous repeated times.

**Remediation:** Cron candidates are now traversed on the UTC timeline and converted to the configured IANA timezone for field matching. A spring-forward wall time that does not exist is skipped. During fall-back, both actual UTC instants corresponding to a repeated local wall time remain distinct eligible slots.

**Regression coverage:** America/New_York spring-forward and fall-back boundaries for 2026.

### P40-03 — Orphaned scheduler-slot recovery

**Severity:** High  
**Finding:** The scheduler atomically inserts a unique slot before executing or advancing a job. If the process terminates after the insert, the old slot can remain while `next_run_at_utc` still points to that due slot. A later tick sees the existing unique slot and skips the job indefinitely.

**Remediation:** Startup recovery now finds claimed/approval/misfire slots that still correspond to the job's overdue current slot. It marks them with an explicit recovered status, advances the next scheduled time from the recovery instant, and clears the stale lease. One-shot jobs are disabled after recovery rather than being repeatedly reconsidered. Completed jobs whose next-run timestamp has already advanced are not modified.

**Approval safety:** Recovered approval-waiting slots are marked for review; recovery does not execute an approval-gated workflow.

**Regression coverage:** Simulates a process crash after a slot claim and verifies the slot is marked `recovered_interrupted`, the next run is advanced, and the lease is cleared.

## Existing Controls Reviewed

- SQLite `BEGIN IMMEDIATE` protects slot-claim transactions.
- `UNIQUE(job_id, slot_key)` prevents a second scheduler worker from claiming the same scheduled slot.
- Misfire grace handling prevents stale `skip_expired` work from causing a catch-up burst.
- Approval-gated scheduled jobs request server-side approval and are not executed unattended.
- Scheduler pause state is persisted in SQLite.
- Emergency Stop is checked before scheduler tick processing.
- Startup recovery marks orphaned running automation runs as failed.

## Commits

- `9d02e358de3f4eb6b13fec337c1d85a869eac5cc` — cron day-field and UTC/DST evaluation fix.
- `cc673cafbbb5b8ee7de53dac7069849d4d023910` — cron day-field and DST regression tests.
- `000fa66f5a64792b14bc1da6ffac62c12b607ca0` — orphaned scheduler-slot recovery.
- `602b1a58aa19d329136273399118d83b2b29a1dd` — restart-recovery regression test.

## Verification Status and Limitations

- The new cron/DST and restart-recovery regression cases were included in the commit under CI run 71.
- Windows Release Pipeline — run `48334125709`, run number 71: **success**.
- Android Production Release Pipeline — run `48334125609`, run number 71: **success**.
- Both workflows completed with successful build jobs.
- No physical Android/Windows device validation was performed.
- No final installer/APK/AAB release build, signing, or live deployment was performed.
- The older `release-staging/backend/app/automation_engine.py` is a legacy implementation and does not contain the current persistent timezone-aware scheduler; Phase 40 changes target the current `main` scheduler implementation.

## Phase 40 Verdict

**Implementation complete; CI verification pending.** The cron semantics, DST calculation, and crash-recovery gaps have targeted fixes and regression coverage. Do not treat Phase 40 as production-certified until the current-HEAD Windows and Android CI runs complete successfully and the later planned release/device acceptance gates are performed.
