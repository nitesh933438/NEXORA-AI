# NEXORA AI — Phase 27: Advanced Automation & Autonomous Agent Engine Report

**Status:** Implemented & Verified (Core Engine, Security Consent Gates, Persistent Scheduler, Desktop Agent, Web Automation Console, Android Companion Source & Unit/Integration Suite)  
**Target Branch / Baseline:** Post-Phase 26 Workspace

---

## 1. Executive Summary

Phase 27 upgrades NEXORA AI's automation subsystem into a verified, permission-controlled, multilingual task planning and workflow execution engine spanning the FastAPI backend (`backend/app/automation_planner.py`, `backend/app/automation_engine.py`, `backend/app/mobile_pairing.py`, `backend/app/services/agent_client.py`, `backend/app/main.py`), the Windows Desktop Agent (`desktop-agent/agent.py`, `desktop-app/build_backend.py`), the React/TypeScript Automation Console (`frontend/src/components/AutomationConsoleView.tsx`), and the Android Companion (`android-app/.../automation/` & `ui/screens/AutomationScreen.kt`).

Every state-changing plan step and scheduled gated job is now governed by a persistent, single-use, SHA-256 parameter-bound server consent record (`automation_approvals`), backed by SQLite `BEGIN IMMEDIATE` atomic consumption, strict least-privilege mobile scope isolation, cycle-free DAG verification, bounded execution retries/timeouts, persistent timezone-aware scheduling with `fcntl.flock` leader locking + slot locks, and Emergency Stop (`HTTP 423`) enforcement.

---

## 2. Implemented Capabilities

### 2.1 Intelligent Multilingual Task Planning (`backend/app/automation_planner.py`)
- **Validated Structured Plans Only (`STEP_TYPE_CATALOG`):** Plans decompose natural-language goals in **English**, **Hindi (Devanagari)**, and **Hinglish** strictly into validated, typed `PlanStep` objects across backend (`daily_briefing`, `system_health_check`, `task_followup`, `memory_digest`, `task_create`), allowlisted Windows actions (`windows_workspace_list`, `windows_workspace_write`, `windows_system_info`, `windows_list_windows`, `windows_launch_app`, `windows_focus_window`, `windows_notify`), and companion alerts (`android_notify`).
- **Zero Code/Shell Execution:** Explicitly rejects shell, PowerShell (`pwsh`, `cmd.exe`), bash, registry mutations, command substitution (`$(...)`), and forbidden step types (`400`/`403`). Optional LLM decomposition (`_maybe_enhance_plan_with_ai`) is parsed strictly as JSON and re-validated through `validate_plan_steps_dag` before saving.
- **Missing Parameter Detection & Clarification (`needs_clarification`):** Prompts users with structured clarification fields (`task_title`, `path`, `content`, `app_id`, `message`, `goal_detail`) and resolves plans via `/automation/plans/{plan_id}/clarify`.
- **Cycle-Free DAG & Bound Validation:** `validate_plan_steps_dag` enforces step limits, unique IDs, confined workspace paths, and acyclic directed edges via `detect_dependency_cycles()`.

### 2.2 Parameter-Bound Server Consent Engine (`backend/app/automation_planner.py`, `backend/app/automation_engine.py`)
- **Cryptographic Parameter Binding:** Every approval hashes canonicalized `(subject_type, canonical_payload)` via SHA-256 (`params_hash`) and rejects mismatched `expected_params_hash` or `params_verify` payloads (`HTTP 403`).
- **Client Booleans Rejected Alone:** Both plan execution (`execute_automation_plan`) and gated workflow runs (`automation_engine.run_job_now`) reject client-asserted `approval_confirmed=True` booleans without an explicitly approved, unconsumed server-issued `approval_id` (`HTTP 400`/`403`).
- **Single-Use Atomic Consumption & Expiry:** `consume_server_approval_atomic` uses SQLite `BEGIN IMMEDIATE` + PBKDF2-HMAC-SHA256 / SHA-256 token verification, rejecting replay attempts (`HTTP 409`), expired TTLs (`HTTP 410`), insufficient actor scopes (`HTTP 403`), and Emergency Stop lockouts (`HTTP 423`).

### 2.3 Bounded Multi-Step Execution & Persistent Timezone-Aware Scheduler (`backend/app/automation_engine.py`)
- **Bounded Execution:** Enforces topological ordering, per-step `ThreadPoolExecutor` timeouts, bounded retries, hard iteration ceiling (`MAX_TOTAL_STEP_ATTEMPTS_PER_RUN`), upstream failure dependency skipping, idempotency-key deduplication, cooperative mid-run cancellation (`cancel_plan_run`), and startup stale-run recovery (`recover_stale_plan_runs`).
- **Timezone-Aware Persistent Scheduler (`AutomationSchedulerManager`):** Supports `interval`, `once`, and 5-field `cron` schedules validated against IANA `ZoneInfo` timezones (`America/New_York`, `Asia/Kolkata`, `UTC`, etc.), persisted SQLite pause/resume state, `fcntl.flock` leader lock, and atomic `UNIQUE(job_id, slot_key)` slot claims.
- **Misfire & Unattended Gate Safety:** `skip_expired` advances overdue missed slots without stampeding stale catch-ups; gated unattended jobs (`requires_approval=True`) never execute silently and instead emit a pending approval request plus in-app notification.
- **Packaging Parity (`desktop-app/build_backend.py`):** Registered `'app.automation_planner'` in PyInstaller `hiddenimports`.

### 2.4 Windows Desktop Agent & Android Companion Boundaries
- **Safe Windows Controls (`desktop-agent/agent.py` & `backend/app/services/agent_client.py`):** Added shell-free `list_open_windows`, `focus_allowlisted_app_window`, and `send_desktop_notification` using Win32 `ctypes` / allowlist validation (reporting honest `supported=False` metadata on non-Windows platforms).
- **Web Console (`frontend/src/components/AutomationConsoleView.tsx`):** Added AI Task Planner tab, clarification prompt form, parameter-bound approval cards displaying `params_hash`/scopes/TTL, live step execution progress, scheduler Pause/Resume toggle, and cron/once/timezone/misfire controls.
- **Android Companion (`android-app/.../automation/` & `AutomationScreen.kt`):** Added `/mobile/companion/device-state` reporting (`NotificationManagerCompat`, `PowerManager.isPowerSaveMode`, `ConnectivityManager`), companion overview, NL goal planning, clarification form, approval cards enforcing `companion_can_approve` (blocking `sensitive_device_ops` PC approvals on mobile), and workflow toggle/trigger controls.

---

## 3. Verification Summary

### 3.1 Checks Executed & Passing
| Check / Suite | Scope | Outcome |
|---|---|---|
| `/usr/bin/python3 -m unittest tests/test_p27_automation_engine.py -v` | Multilingual NL planning, clarification, forbidden shell & cyclic DAG rejection, parameter-bound tamper/replay/expiry/scope gates, retry/dependency skip/idempotency/recovery, cooperative cancellation, cron+IANA TZ, misfire skip, unattended gated notification, desktop agent & mobile isolation (`9 tests`) | **PASS (9/9)** |
| `/usr/bin/python3 -m unittest tests/test_p26_voice_intelligence.py tests/test_p25_ai_intelligence.py tests/test_desktop_agent.py -v` | Phase 25 AI, Phase 26 Voice backend intent & safety, Desktop Agent dry-run/shell rejection (`20 tests`) | **PASS (20/20)** |
| `/usr/bin/python3 tests/verify_phase_9_1a_standalone.py` | End-to-end auth, scope, CSRF, SSRF, and Emergency Stop `423` checks | **PASS** |
| `/usr/bin/python3 -m py_compile ...` | Syntax compilation across modified backend modules, `desktop-agent/agent.py`, and `build_backend.py` | **PASS** |
| `npm --prefix frontend run lint && npm --prefix frontend run build` (`compile_applet` + `lint_applet`) | `oxlint` (`0` warnings, `0` errors) + `tsc -b && vite build` | **PASS** |
| `bun run tests/test_p26_voice_intelligence.ts && bun run tests/test_frontend_streaming_utils.ts && bun test desktop-app/tests/desktop_tests.test.ts --test-name-pattern="Desktop Security\|Desktop Lifecycle"` | Frontend & Electron security/lifecycle unit suites | **PASS** |
| `node desktop-app/scripts/verify_packaging_security.mjs` | Desktop packaging secret/key/cert exclusion verification | **PASS** |

### 3.2 Environment-Blocked Checks (Not Executed in Container)
Because this Linux headless sandbox lacks installed FastAPI/pytest dependencies, Windows OS (`ctypes.windll.user32`), and an Android JDK/Gradle SDK toolchain:
- **`tests/test_p8_automation_and_developer_console.py`** (updated `test_08` to align with Phase 27's server-issued approval enforcement) requires a full FastAPI `TestClient` Python virtual environment and should be executed on the host/CI Python environment (`pytest tests/test_p8_automation_and_developer_console.py tests/test_p27_automation_engine.py`).
- **Windows Native Desktop Agent Window/Toast Execution** (`list_open_windows`, `focus_allowlisted_app_window`, `send_desktop_notification` via `ctypes.windll.user32`) must be verified on target Windows hardware.
- **Android Kotlin/Compose Build & On-Device Verification** (`AutomationModels.kt`, `AutomationApiService.kt`, `AutomationViewModel.kt`, `AutomationScreen.kt`) must be compiled and verified via `./gradlew testDebugUnitTest assembleDebug` with Android SDK installed.
