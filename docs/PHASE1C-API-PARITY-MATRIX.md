# NEXORA AI — Phase 1C API Parity Matrix

**Generated**: Phase 1C (FastAPI API Parity & Operational Endpoints)
**Authoritative FastAPI Entrypoint**: `backend/app/main.py`
**Existing Dev Middleware (Preserved Unchanged in Phase 1C)**: `frontend/vite.config.ts`, `frontend/taskEnginePlugin.ts`, `frontend/proactiveEnginePlugin.ts`

---

## 1. Executive Summary & Counts

- **Existing FastAPI HTTP Route Decorators (`backend/app/main.py` prior to Phase 1C)**: **86 HTTP routes** (plus 2 lifespan `@app.on_event` hooks: `startup` @ L336, `shutdown` @ L350; note `GET /{full_path:path}` @ L2190 is conditionally registered at runtime when `NEXORA_SERVE_FRONTEND=true` and `frontend/dist` exists).
- **Phase 1C Additions in `backend/app/main.py`**: **6 HTTP routes** (registered **before** `GET /{full_path:path}`):
  1. `GET /diagnostics` (`RequireAdminOps`) — sanitized operational health report
  2. `GET /system/backups` (`RequireAdminOps`) — list managed SQLite backups without OS paths
  3. `POST /system/backups` (`RequireAdminOps`) — create verified WAL-consistent SQLite backup
  4. `POST /system/backups/verify` (`RequireAdminOps`) — integrity-check confined `.db` backup file
  5. `GET /personal-memories/{memory_id}` (`RequireReadOnly`) — read single memory (numeric or legacy `pm_*`)
  6. `PATCH /personal-memories/{memory_id}` (`RequireAppOps`) — update memory (`content`, `category`, `scope`, `source_type`, `project_id`, `status`, `user_approval_status`, `metadata`)
- **Total FastAPI HTTP Routes After Phase 1C**: **92 HTTP routes** (91 API/root routes + 1 conditional SPA catch-all `/{full_path:path}` + 2 lifespan events).
- **Frontend API Consumers Audited**:
  - `frontend/src/utils/apiClient.ts` (`POST /auth/bootstrap`, Bearer/CSRF transport)
  - `frontend/src/App.tsx` (`/health`, `/conversations*`, `/memories*`, `/chat/stream`, `/agent/*`)
  - `frontend/src/components/TaskWorkspace.tsx` (`/tasks*`, `/projects*`, `/task-plans*`)
  - `frontend/src/components/ProactiveDashboard.tsx` (`/daily-briefing*`, `/proactive-suggestions*`, `/tasks`, `/focus-sessions*`, `/daily-review`, `/notifications*`, `/scheduler/status`)

---

## 2. Exact Parity Gaps Identified & Phase 1C Resolutions

| Area | Pre-Phase 1C FastAPI Behavior | Vite Middleware / Frontend Expectation | Phase 1C Resolution |
| --- | --- | --- | --- |
| **Operational Diagnostics** | `GET /diagnostics` did not exist in `main.py`; `diagnostics.collect_diagnostics()` emitted raw host filesystem paths (`database.path`, `dist_dir`, `backups.directory`, `logging.directory`). | Admin diagnostic readiness required prior to Phase 1E cutover; secrets/tokens/host filesystem paths must never be exposed over HTTP. | Added `GET /diagnostics` (`RequireAdminOps`) before SPA catch-all, added `"diagnostics"` to `API_ROUTE_PREFIXES`, sanitized OS paths/raw errors via `sanitize_diagnostics_report()`, and logged `diagnostics_accessed` audit events. |
| **System Backups** | `GET /system/backups`, `POST /system/backups`, `POST /system/backups/verify` did not exist in `main.py`. | Controlled SQLite online backup & confined verification endpoints needed for local admin operations. | Added `GET /system/backups`, `POST /system/backups`, `POST /system/backups/verify` (`RequireAdminOps`), added `"system"` to `API_ROUTE_PREFIXES`, strictly confined `verify` to `.db` filenames inside `resolve_backup_dir()` via `resolve_confined_path()`, stripped host paths from responses, and audited every operation. |
| **Knowledge Base (`/knowledge`)** | Accepted `project` on `POST`/`GET` but ignored it completely; returned `tags` as CSV string, `category` instead of `topic`, `knowledge_type` instead of `source_type`; `GET`/`PATCH`/`DELETE /knowledge/{item_id}` required `item_id: int` (rejecting migrated `kb_*` IDs with `422`); didn't validate sensitive secrets in `knowledge_items`; `search_knowledge_base` missed `tags` column. | Vite returns `tags: string[]`, `topic`, `project`, `source_type`, searches `title/content/summary/tags`, filters by `topic` (case-insensitive) & `project`, enforces `isSensitiveMemory`, uses `kb_*` IDs. | Added additive SQLite columns `project` & `legacy_id` in `knowledge_base.py`, implemented `resolve_knowledge_item_id()` (supports numeric IDs, `knowledge_items.legacy_id`, and `legacy_migration_records`), normalized API payload to return `tags: list[str]`, `topic`, `category`, `project`, `source_type`, `knowledge_type`, `legacy_id`, added `project` & `tags` filtering/search, secret rejection (`400`), and changed `{item_id}` path param to `str`. |
| **Personal Memory (`/personal-memories`)** | `POST /personal-memories` ignored `scope` and `source_type`; lacked `metadata` persistence; lacked `GET/PATCH /personal-memories/{memory_id}`; `DELETE /personal-memories/{memory_id}` required `memory_id: int` (rejecting `pm_*` IDs). | Vite persists `id` (`pm_*`), `scope`, `source_type`, `status`, `confidence`, `project_id`. | Added additive SQLite columns `scope`, `source_type`, `metadata_json`, `legacy_id` in `personal_intelligence.py`, implemented `resolve_personal_memory_id()` (numeric ID, `personal_memories.legacy_id`, and `legacy_migration_records`), added `GET`/`PATCH /personal-memories/{memory_id}` + `str` ID support on `DELETE`, ensured `delete_personal_memory()` deletes only the targeted record without cascading deletions, and normalized API response (`status`, `scope`, `source_type`, `metadata`, `legacy_id` alongside existing fields). |
| **Active Project (`POST /projects/active`)** | FastAPI returned raw `str \| null` (`set_active_project_id()`). | `taskEnginePlugin.ts` returns `{ "active_project_id": string \| null }`. | Updated `POST /projects/active` in `main.py` to return `{ "active_project_id": active_id }`. |
| **SPA Catch-All Masking Guard** | `API_ROUTE_PREFIXES` lacked `"diagnostics"` and `"system"`. | Unknown subpaths under API prefixes must return API `404`, never SPA `index.html`. | Added `"diagnostics"` and `"system"` to `API_ROUTE_PREFIXES` in `main.py` before `serve_static_frontend_file()`. |

---

## 3. Complete FastAPI Route Inventory (All 86 Pre-Existing + 6 Phase 1C Routes)

### 3.1 Core, Auth, Security & Operational Endpoints

| # | Method | Path | FastAPI Handler (Line Ref Pre/Post) | Permission Dependency | Request Schema | Response Schema | Frontend Consumer | Vite Middleware Parity | Status |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | `GET` | `/` | `home` | Public | None | `{application, message, version, tools_enabled, auth_enabled}` | None (direct probe) | Vite serves SPA `index.html` | Exact (FastAPI root JSON; SPA via catch-all) |
| 2 | `GET` | `/health` | `health` | Public | None | `{status, service, version, database, ai_configured, model, tools, timestamp, memories_count, conversations_count, auth_enabled}` | `App.tsx` | `vite.config.ts` | Parity |
| 3 | `POST` | `/auth/bootstrap` | `api_auth_bootstrap` | Public (`verify_local_bootstrap_request`) | `AuthBootstrapRequest` (optional) | `{token, token_id, csrf_token, scopes, expires_at, expires_in_seconds, client_label}` + `Set-Cookie` | `apiClient.ts` | `vite.config.ts` | Parity |
| 4 | `GET` | `/auth/status` | `api_auth_status` | `RequireReadOnly` | None | `{authenticated, token_id, scopes, auth_method, client_label, expires_at}` | Token/session verification | `vite.config.ts` | Parity |
| 5 | `POST` | `/auth/revoke` | `api_auth_revoke` | `RequireAppOps` (`ADMIN_CONFIG_OPS` for `revoke_all` or foreign token) | `AuthRevokeRequest` (optional) | `{revoked, token_id}` or `{revoked, revoked_count}` | Session management | `vite.config.ts` | Parity |
| 6 | `GET` | `/security/audit-log` | `api_get_security_audit_log` | `RequireAdminOps` | Query `limit: int (1..200)` | `{events: [...]}` | Admin/security audit | `vite.config.ts` | Parity |
| 7 | `GET` | `/diagnostics` | `api_get_diagnostics` (**Phase 1C**) | `RequireAdminOps` | Query `probe_local_agent: bool` | Sanitized diagnostics report (OS paths redacted, no secrets/tokens) | None yet (Admin ops) | FastAPI-only operational | **Added in Phase 1C** |
| 8 | `GET` | `/system/backups` | `api_list_system_backups` (**Phase 1C**) | `RequireAdminOps` | None | `{backups: [{filename, size_bytes, created_at_utc, sha256, table_count, integrity_ok}], count, backup_location}` | None yet (Admin ops) | FastAPI-only operational | **Added in Phase 1C** |
| 9 | `POST` | `/system/backups` | `api_create_system_backup` (**Phase 1C**) | `RequireAdminOps` | `BackupCreateRequest` (optional) | `{status, filename, metadata_file, verification, pruned_backups}` | None yet (Admin ops) | FastAPI-only operational | **Added in Phase 1C** |
| 10 | `POST` | `/system/backups/verify` | `api_verify_system_backup` (**Phase 1C**) | `RequireAdminOps` | `BackupVerifyRequest {filename}` | `{status, filename, integrity_ok, quick_check_ok, journal_mode, table_count, tables, row_counts, size_bytes, sha256}` | None yet (Admin ops) | FastAPI-only operational | **Added in Phase 1C** |
| 11 | `POST` | `/files/validate-access` | `api_validate_file_access` | `RequireFileOps` | `FileAccessValidationRequest {relative_path, operation}` | `{allowed, operation, canonical_relative_path}` | File access guard | `vite.config.ts` | Parity |

### 3.2 Agent Tools & Windows Local Agent Bridge

| # | Method | Path | FastAPI Handler | Permission Dependency | Request Schema | Response Schema | Frontend Consumer | Vite Middleware Parity | Status |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 12 | `GET` | `/tools` | `list_registered_tools` | `RequireReadOnly` | None | `[{name, label, description, permission_boundary, requires_human_approval, timeout_seconds}]` | Diagnostic/inspection | `vite.config.ts` | Parity |
| 13 | `GET` | `/agent/status` | `get_windows_agent_status` | `RequireReadOnly` | Query `probe: bool` | Agent UI status snapshot | `App.tsx` | `vite.config.ts` | Parity |
| 14 | `POST` | `/agent/connect` | `connect_windows_agent` | `RequireDeviceOps` | None | Agent UI status snapshot | `App.tsx` | `vite.config.ts` | Parity |
| 15 | `POST` | `/agent/disconnect` | `disconnect_windows_agent` | `RequireDeviceOps` | None | Agent UI status snapshot | `App.tsx` | `vite.config.ts` | Parity |
| 16 | `POST` | `/agent/emergency-stop` | `emergency_stop_windows_agent` | `RequireDeviceOps` | `EmergencyStopRequest` (optional) | Agent UI status snapshot (`emergency_stopped: true`) | `App.tsx` | `vite.config.ts` | Parity |
| 17 | `POST` | `/agent/approval` | `set_windows_agent_approval` | `RequireDeviceOps` | `AgentApprovalRequest {approved, tools, duration_seconds}` | Agent UI status snapshot (`423` if emergency stopped) | `App.tsx` | `vite.config.ts` | Parity |

### 3.3 Conversations, Legacy Memories & Chat

| # | Method | Path | FastAPI Handler | Permission Dependency | Request Schema | Response Schema | Frontend Consumer | Vite Middleware Parity | Status |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 18 | `GET` | `/conversations` | `list_conversations` | `RequireReadOnly` | Query `q: Optional[str]` | `[{id, title, created_at, updated_at, message_count, last_message}]` | `App.tsx` | `vite.config.ts` | Parity |
| 19 | `POST` | `/conversations` (`201`) | `create_conversation` | `RequireAppOps` | `ConversationCreateRequest` (optional) | `{id, title, created_at, updated_at, message_count, last_message}` | API parity | `vite.config.ts` | Parity |
| 20 | `GET` | `/conversations/{conversation_id}` | `get_conversation` | `RequireReadOnly` | Path `conversation_id: str` | `{id, title, created_at, updated_at, message_count, last_message}` | API parity | `vite.config.ts` | Parity |
| 21 | `GET` | `/conversations/{conversation_id}/messages` | `get_messages` | `RequireReadOnly` | Path `conversation_id: str` | `[{id, role, content, created_at}]` | `App.tsx` | `vite.config.ts` | Parity |
| 22 | `PATCH` | `/conversations/{conversation_id}` | `update_conversation` | `RequireAppOps` | `ConversationUpdateRequest {title}` | `{id, title, created_at, updated_at, message_count, last_message}` | `App.tsx` | `vite.config.ts` | Parity |
| 23 | `DELETE` | `/conversations/{conversation_id}` | `delete_conversation` | `RequireAppOps` | Path `conversation_id: str` | `{deleted: true, conversation_id}` | `App.tsx` | `vite.config.ts` | Parity |
| 24 | `GET` | `/memories` | `list_memories` | `RequireReadOnly` | None | `[{id, content, created_at}]` | `App.tsx` | `vite.config.ts` | Parity |
| 25 | `POST` | `/memories` | `add_memory` | `RequireAppOps` | `MemoryRequest {content}` | `{id, content}` | `App.tsx` | `vite.config.ts` | Parity |
| 26 | `DELETE` | `/memories/{memory_id}` | `delete_memory` | `RequireAppOps` | Path `memory_id: int` | `{deleted: true, id}` | `App.tsx` | `vite.config.ts` | Parity |
| 27 | `POST` | `/chat/stream` | `chat_stream` | `RequireAppOps` | `ChatRequest {message, conversation_id, research_mode}` | `text/event-stream` (`start`, `agent_status`, `research_*`, `tool_*`, `chunk`, `done`, `error`) | `App.tsx` | `vite.config.ts` | Parity (async hardening in Phase 1D) |
| 28 | `POST` | `/chat` | `chat` | `RequireAppOps` | `ChatRequest {message, conversation_id, research_mode}` | `{reply, model, conversation_id, title, timestamp, tool_calls_count}` | Legacy sync clients | `vite.config.ts` | Parity |

### 3.4 Projects, Tasks & Task Plans (`frontend/taskEnginePlugin.ts`)

| # | Method | Path | FastAPI Handler | Permission Dependency | Request Schema | Response Schema | Frontend Consumer | Vite Middleware Parity | Status |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 29 | `GET` | `/projects` | `api_list_projects` | `RequireReadOnly` | Query `status: Optional[str]` | `{active_project_id, projects}` | `TaskWorkspace.tsx` | `taskEnginePlugin.ts` | Parity |
| 30 | `POST` | `/projects` (`201`) | `api_create_project` | `RequireAppOps` | `ProjectCreateRequest` | Project object | `TaskWorkspace.tsx` | `taskEnginePlugin.ts` | Parity |
| 31 | `GET` | `/projects/{project_id}/task-summary` | `api_project_task_summary` | `RequireReadOnly` | Path `project_id: str` | `{project, total_tasks, counts, progress_percent, ready_tasks, blocked_tasks, phase_groups, next_recommended_action}` | `TaskWorkspace.tsx` | `taskEnginePlugin.ts` | Parity |
| 32 | `POST` | `/projects/active` | `api_set_active_project` | `RequireAppOps` | `ActiveProjectUpdateRequest {project_id}` | `{active_project_id}` | API parity | `taskEnginePlugin.ts` | **Reconciled in Phase 1C** |
| 33 | `POST` | `/tasks` (`201`) | `api_create_task` | `RequireAppOps` | `TaskCreateRequest` | Hydrated Task object | `TaskWorkspace.tsx` | `taskEnginePlugin.ts` | Parity |
| 34 | `GET` | `/tasks` | `api_list_tasks` | `RequireReadOnly` | Query `project_id, status, priority, plan_id, q, limit` | `[Task, ...]` | `TaskWorkspace.tsx`, `ProactiveDashboard.tsx` | `taskEnginePlugin.ts` | Parity |
| 35 | `GET` | `/tasks/ready` | `api_ready_tasks` | `RequireReadOnly` | Query `project_id` | `[Task, ...]` | API parity | `taskEnginePlugin.ts` | Parity |
| 36 | `GET` | `/tasks/blocked` | `api_blocked_tasks` | `RequireReadOnly` | Query `project_id` | `[Task, ...]` | API parity | `taskEnginePlugin.ts` | Parity |
| 37 | `GET` | `/tasks/upcoming` | `api_upcoming_tasks` | `RequireReadOnly` | Query `within_hours: int` | `[Task, ...]` | `TaskWorkspace.tsx` | `taskEnginePlugin.ts` | Parity |
| 38 | `GET` | `/tasks/{task_id}` | `api_get_task` | `RequireReadOnly` | Path `task_id: str` | Hydrated Task object | API parity | `taskEnginePlugin.ts` | Parity |
| 39 | `PATCH` | `/tasks/{task_id}` | `api_update_task` | `RequireAppOps` | `TaskUpdateRequest` | Hydrated Task object | `TaskWorkspace.tsx` | `taskEnginePlugin.ts` | Parity |
| 40 | `DELETE` | `/tasks/{task_id}` | `api_delete_task` | `RequireAppOps` | Path `task_id: str` | `{deleted: true, task_id}` | `TaskWorkspace.tsx` | `taskEnginePlugin.ts` | Parity |
| 41 | `POST` | `/tasks/{task_id}/complete` | `api_complete_task` | `RequireAppOps` | `TaskCompleteRequest` (optional) | Hydrated Task object | `TaskWorkspace.tsx` | `taskEnginePlugin.ts` | Parity |
| 42 | `POST` | `/tasks/{task_id}/cancel` | `api_cancel_task` | `RequireAppOps` | Path `task_id: str` | Hydrated Task object | `TaskWorkspace.tsx` | `taskEnginePlugin.ts` | Parity |
| 43 | `POST` | `/tasks/{task_id}/approve` | `api_approve_task` | `RequireAppOps` | `TaskApproveRequest` (optional) | Hydrated Task object | `TaskWorkspace.tsx` | `taskEnginePlugin.ts` | Parity |
| 44 | `POST` | `/tasks/{task_id}/cancel-execution` | `api_cancel_task_execution` | `RequireAppOps` | Path `task_id: str` | `{task_id, cancellation_requested}` | `TaskWorkspace.tsx` | `taskEnginePlugin.ts` | Parity |
| 45 | `POST` | `/tasks/{task_id}/retry` | `api_retry_task` | `RequireAppOps` | Path `task_id: str` | Hydrated Task object | `TaskWorkspace.tsx` | `taskEnginePlugin.ts` | Parity |
| 46 | `GET` | `/tasks/{task_id}/history` | `api_task_history` | `RequireReadOnly` | Path `task_id: str` | `[TaskRun, ...]` | `TaskWorkspace.tsx` | `taskEnginePlugin.ts` | Parity |
| 47 | `POST` | `/tasks/{task_id}/execute` | `api_execute_task_stream` | `RequireAppOps` | Path `task_id: str` | `text/event-stream` (`task_*` events) | `TaskWorkspace.tsx` | `taskEnginePlugin.ts` | Parity |
| 48 | `GET` | `/task-plans` | `api_list_task_plans` | `RequireReadOnly` | Query `project_id, status` | `[TaskPlan, ...]` | `TaskWorkspace.tsx` | `taskEnginePlugin.ts` | Parity |
| 49 | `GET` | `/task-plans/{plan_id}` | `api_get_task_plan` | `RequireReadOnly` | Path `plan_id: str` | TaskPlan object | API parity | `taskEnginePlugin.ts` | Parity |
| 50 | `POST` | `/task-plans/validate` | `api_validate_task_plan` | `RequireAppOps` | `dict[str, Any]` | `{valid: true, plan}` | API parity | `taskEnginePlugin.ts` | Parity |
| 51 | `POST` | `/task-plans/generate` (`201`) | `api_generate_task_plan` | `RequireAppOps` | `TaskPlanGenerateRequest` | TaskPlan object | API parity | `taskEnginePlugin.ts` | Parity |
| 52 | `POST` | `/task-plans/generate/stream` | `api_generate_task_plan_stream` | `RequireAppOps` | `TaskPlanGenerateRequest` | `text/event-stream` (`task_plan_*`) | `TaskWorkspace.tsx` | `taskEnginePlugin.ts` | Parity |
| 53 | `POST` | `/task-plans/{plan_id}/approve` | `api_approve_task_plan` | `RequireAppOps` | `TaskPlanApproveRequest` (optional) | `{plan, created_tasks, created_count}` | `TaskWorkspace.tsx` | `taskEnginePlugin.ts` | Parity |
| 54 | `POST` | `/task-plans/{plan_id}/reject` | `api_reject_task_plan` | `RequireAppOps` | Path `plan_id: str` | Rejected TaskPlan object | `TaskWorkspace.tsx` | `taskEnginePlugin.ts` | Parity |

### 3.5 Proactive Intelligence, Focus Sessions, Daily Review & Notifications (`frontend/proactiveEnginePlugin.ts`)

| # | Method | Path | FastAPI Handler | Permission Dependency | Request Schema | Response Schema | Frontend Consumer | Vite Middleware Parity | Status |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 55 | `GET` | `/daily-briefing` | `api_get_daily_briefing` | `RequireReadOnly` | Query `timezone, use_llm` | DailyBriefing object | `ProactiveDashboard.tsx` | `proactiveEnginePlugin.ts` | Parity |
| 56 | `POST` | `/daily-briefing/refresh` | `api_refresh_daily_briefing` | `RequireAppOps` | `BriefingRefreshRequest` (optional) | DailyBriefing object | API parity | `proactiveEnginePlugin.ts` | Parity |
| 57 | `GET` | `/daily-priorities` | `api_get_daily_priorities` | `RequireReadOnly` | Query `limit, timezone` | Priorities list/payload | API parity | `proactiveEnginePlugin.ts` | Parity |
| 58 | `GET` | `/project-health` | `api_get_project_health` | `RequireReadOnly` | Query `project_id, timezone` | Project health items | API parity | `proactiveEnginePlugin.ts` | Parity |
| 59 | `GET` | `/deadline-risks` | `api_get_deadline_risks` | `RequireReadOnly` | Query `timezone` | Risk summary & alerts | API parity | `proactiveEnginePlugin.ts` | Parity |
| 60 | `GET` | `/next-best-action` | `api_get_next_best_action` | `RequireReadOnly` | Query `timezone` | NextBestAction object | API parity | `proactiveEnginePlugin.ts` | Parity |
| 61 | `GET` | `/proactive-suggestions` | `api_get_proactive_suggestions` | `RequireReadOnly` | Query `refresh, include_inactive, mark_viewed, timezone` | `[Suggestion, ...]` | `ProactiveDashboard.tsx` | `proactiveEnginePlugin.ts` | Parity |
| 62 | `POST` | `/proactive-suggestions/{suggestion_id}/accept` | `api_accept_proactive_suggestion` | `RequireAppOps` | `SuggestionAcceptRequest` (optional) | Accepted Suggestion (+ optional task) | `ProactiveDashboard.tsx` | `proactiveEnginePlugin.ts` | Parity |
| 63 | `POST` | `/proactive-suggestions/{suggestion_id}/dismiss` | `api_dismiss_proactive_suggestion` | `RequireAppOps` | Path `suggestion_id: str` | Dismissed Suggestion | `ProactiveDashboard.tsx` | `proactiveEnginePlugin.ts` | Parity |
| 64 | `GET` | `/daily-review` | `api_get_daily_review` | `RequireReadOnly` | Query `review_date, timezone` | DailyReview payload | `ProactiveDashboard.tsx` | `proactiveEnginePlugin.ts` | Parity |
| 65 | `POST` | `/daily-review` | `api_save_daily_review` | `RequireAppOps` | `DailyReviewSaveRequest` | Saved DailyReview payload | `ProactiveDashboard.tsx` | `proactiveEnginePlugin.ts` | Parity |
| 66 | `GET` | `/daily-reviews` | `api_list_daily_reviews` | `RequireReadOnly` | Query `limit: int` | `[DailyReview, ...]` | API parity | `proactiveEnginePlugin.ts` | Parity |
| 67 | `GET` | `/focus-sessions` | `api_list_focus_sessions` | `RequireReadOnly` | Query `limit: int` | `[FocusSession, ...]` | `ProactiveDashboard.tsx` | `proactiveEnginePlugin.ts` | Parity |
| 68 | `GET` | `/focus-sessions/active` | `api_get_active_focus_session` | `RequireReadOnly` | None | `{active_session}` | `ProactiveDashboard.tsx` | `proactiveEnginePlugin.ts` | Parity |
| 69 | `POST` | `/focus-sessions/start` (`201`) | `api_start_focus_session` | `RequireAppOps` | `FocusStartRequest` | FocusSession object | `ProactiveDashboard.tsx` | `proactiveEnginePlugin.ts` | Parity |
| 70 | `POST` | `/focus-sessions/{session_id}/pause` | `api_pause_focus_session` | `RequireAppOps` | Path `session_id: str` | FocusSession object | `ProactiveDashboard.tsx` | `proactiveEnginePlugin.ts` | Parity |
| 71 | `POST` | `/focus-sessions/{session_id}/resume` | `api_resume_focus_session` | `RequireAppOps` | Path `session_id: str` | FocusSession object | `ProactiveDashboard.tsx` | `proactiveEnginePlugin.ts` | Parity |
| 72 | `POST` | `/focus-sessions/{session_id}/end` | `api_end_focus_session` | `RequireAppOps` | `FocusEndRequest` (optional) | FocusSession object | `ProactiveDashboard.tsx` | `proactiveEnginePlugin.ts` | Parity |
| 73 | `GET` | `/scheduler/status` | `api_get_scheduler_status` | `RequireReadOnly` | None | Scheduler status dict | `ProactiveDashboard.tsx` | `proactiveEnginePlugin.ts` | Parity |
| 74 | `GET` | `/notifications/preferences` | `api_get_notification_preferences` | `RequireReadOnly` | None | Preferences dict | `ProactiveDashboard.tsx` | `proactiveEnginePlugin.ts` | Parity |
| 75 | `PUT` | `/notifications/preferences` | `api_update_notification_preferences` | `RequireAdminOps` | `NotificationPreferencesUpdateRequest` | `{preferences, scheduler_status}` | `ProactiveDashboard.tsx` | `proactiveEnginePlugin.ts` | Parity |
| 76 | `GET` | `/notifications` | `api_list_notifications` | `RequireReadOnly` | Query `unread_only, limit` | `[Notification, ...]` | `ProactiveDashboard.tsx` | `proactiveEnginePlugin.ts` | Parity |
| 77 | `POST` | `/notifications/{notification_id}/read` | `api_mark_notification_read` | `RequireAppOps` | Path `notification_id: str` | Notification dict | `ProactiveDashboard.tsx` | `proactiveEnginePlugin.ts` | Parity |
| 78 | `POST` | `/notifications/read-all` | `api_mark_all_notifications_read` | `RequireAppOps` | None | `{marked_read}` | `ProactiveDashboard.tsx` | `proactiveEnginePlugin.ts` | Parity |
| 79 | `GET` | `/proactive/stream` | `api_proactive_stream` | `RequireReadOnly` | Query `force_refresh, timezone` | `text/event-stream` | API parity | `proactiveEnginePlugin.ts` | Parity |
| 80 | `POST` | `/daily-briefing/stream` | `api_proactive_stream` | `RequireAppOps` | Query `force_refresh, timezone` | `text/event-stream` | `ProactiveDashboard.tsx` | `proactiveEnginePlugin.ts` | Parity |

### 3.6 Knowledge Base, Personal Memories, Research & SPA Catch-All

| # | Method | Path | FastAPI Handler | Permission Dependency | Request Schema | Response Schema | Frontend Consumer | Vite Middleware Parity | Status |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 81 | `GET` | `/knowledge` | `api_list_knowledge` | `RequireReadOnly` | Query `q, topic, project, source_type, tag, limit` | `{items: [NormalizedKnowledge], count}` | API parity | `vite.config.ts` | **Reconciled in Phase 1C** |
| 82 | `POST` | `/knowledge` | `api_create_knowledge` | `RequireAppOps` | `KnowledgeItemCreateRequest` | Normalized Knowledge item (`tags: list[str]`, `topic`, `project`, `source_type`, `legacy_id`) | API parity | `vite.config.ts` | **Reconciled in Phase 1C** |
| 83 | `GET` | `/knowledge/{item_id}` | `api_get_knowledge_item` | `RequireReadOnly` | Path `item_id: str` (numeric or `kb_*`) | Normalized Knowledge item | API parity | `vite.config.ts` | **Reconciled in Phase 1C** |
| 84 | `PATCH` | `/knowledge/{item_id}` | `api_update_knowledge_item` | `RequireAppOps` | Path `item_id: str`, `KnowledgeItemUpdateRequest` | Normalized Knowledge item | API parity | `vite.config.ts` | **Reconciled in Phase 1C** |
| 85 | `DELETE` | `/knowledge/{item_id}` | `api_delete_knowledge_item` | `RequireAppOps` | Path `item_id: str` (numeric or `kb_*`) | `{deleted: true, id}` | API parity | `vite.config.ts` | **Reconciled in Phase 1C** |
| 86 | `GET` | `/personal-memories` | `api_list_personal_memories` | `RequireReadOnly` | Query `category, project_id, scope, source_type, status, limit` | `{memories: [NormalizedPersonalMemory], count}` | API parity | `vite.config.ts` | **Reconciled in Phase 1C** |
| 87 | `POST` | `/personal-memories` | `api_create_personal_memory` | `RequireAppOps` | `PersonalMemoryCreateRequest` (`scope`, `source_type`, `metadata`, `legacy_id`) | Normalized PersonalMemory | API parity | `vite.config.ts` | **Reconciled in Phase 1C** |
| 88 | `GET` | `/personal-memories/{memory_id}` | `api_get_personal_memory` (**Phase 1C**) | `RequireReadOnly` | Path `memory_id: str` (numeric or `pm_*`) | Normalized PersonalMemory | API parity | FastAPI enhancement | **Added in Phase 1C** |
| 89 | `PATCH` | `/personal-memories/{memory_id}` | `api_update_personal_memory` (**Phase 1C**) | `RequireAppOps` | Path `memory_id: str`, `PersonalMemoryUpdateRequest` | Normalized PersonalMemory | API parity | FastAPI enhancement | **Added in Phase 1C** |
| 90 | `DELETE` | `/personal-memories/{memory_id}` | `api_delete_personal_memory` | `RequireAppOps` | Path `memory_id: str` (numeric or `pm_*`) | `{deleted: true, id}` (non-cascading single-record delete) | API parity | FastAPI enhancement | **Reconciled in Phase 1C** |
| 91 | `POST` | `/research/run` | `api_run_research` | `RequireAppOps` | `ResearchRunRequest {query, max_queries, max_sources}` | `{question, query, subqueries, sources, sources_count, live_search_available, ...}` | API parity | `vite.config.ts` | Parity |
| 92 | `GET` | `/{full_path:path}` | `serve_spa_or_404` | Public (conditional on `dist/`) | Path `full_path: str` | Static asset / `index.html` or `404` for `API_ROUTE_PREFIXES` | Browser SPA | Vite dev server | Guarded with `"diagnostics"`, `"system"` |

---

## 4. Verification Classification Note

- **Executed in container (Python 3.11 stdlib)**: Syntax compilation, service-layer SQLite parity, additive schema checks, security redaction, backup path confinement, and isolated stubbed-FastAPI handler verification (`tests/test_phase1c_api_parity.py`).
- **Requires live ASGI runtime (`backend/requirements.txt` + `httpx`)**: Live FastAPI `TestClient` / `uvicorn` end-to-end HTTP routing, Pydantic validation, dependency injection ordering, and CORS middleware execution.
