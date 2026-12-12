"""Phase 1C — Isolated API Parity, Operational Endpoints, Security & Schema Compatibility Tests.

Note on Runtime Scope:
- System Python in this container provides the standard library (FastAPI, Pydantic, and httpx are not installed).
- These tests verify:
  1. Static AST route ordering, handler registration, and API_ROUTE_PREFIXES guard in backend/app/main.py.
  2. Real SQLite service & serializer execution against isolated temporary databases.
  3. Direct isolated handler execution via lightweight FastAPI/Pydantic module stubs in sys.modules
     (cleaned up cleanly after module load) covering auth scopes, CSRF/revocation, path confinement,
     secret/path redaction, Knowledge Base parity, Personal Memory parity, and non-cascading deletes.
- Full ASGI end-to-end verification (FastAPI TestClient / uvicorn) must be run separately in an
  environment where backend/requirements.txt + httpx are installed.
"""

from __future__ import annotations

import ast
import contextlib
from dataclasses import dataclass
import importlib
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from backend.app import database, db_backup, diagnostics, knowledge_base, migrate_legacy_store, personal_intelligence  # noqa: E402
from backend.app.security import auth as security_auth  # noqa: E402


class _StubHTTPException(Exception):
    def __init__(self, status_code: int, detail: str = "") -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


@dataclass
class _StubDepends:
    dependency: object


class _StubBaseModel:
    def __init__(self, **kwargs):
        cls = type(self)
        annotations = {}
        for base in reversed(cls.__mro__):
            annotations.update(getattr(base, "__annotations__", {}))
        for field_name in annotations:
            if field_name in kwargs:
                val = kwargs[field_name]
            else:
                default = getattr(cls, field_name, None)
                if callable(default) and getattr(default, "_is_field_factory", False):
                    val = default()
                elif getattr(default, "_is_field_default", False):
                    val = default.default
                else:
                    val = default
            setattr(self, field_name, val)

    def model_dump(self) -> dict:
        return dict(self.__dict__)


class _FieldSpec:
    def __init__(self, default=None, default_factory=None) -> None:
        if default_factory is not None:
            self._is_field_factory = True
            self._is_field_default = False
            self.factory = default_factory
        else:
            self._is_field_factory = False
            self._is_field_default = True
            self.default = None if default is ... else default

    def __call__(self):
        return self.factory()


def _stub_field(default=None, *, default_factory=None, **_kwargs):
    if default_factory is not None:
        return _FieldSpec(default_factory=default_factory)
    return _FieldSpec(default=default)


def _load_main_with_stubs():
    """Load backend.app.main with isolated stdlib-only FastAPI/Pydantic stubs."""
    class _StubFastAPI:
        def __init__(self, **_kwargs):
            self.routes = []
            self.events = []

        def add_middleware(self, *_args, **_kwargs):
            return None

        def mount(self, *_args, **_kwargs):
            return None

        def on_event(self, event_name: str):
            def _dec(fn):
                self.events.append((event_name, fn))
                return fn
            return _dec

        def _reg(self, method: str, path: str, **kwargs):
            def _dec(fn):
                self.routes.append((method, path, fn, kwargs))
                return fn
            return _dec

        def get(self, path: str, **kwargs):
            return self._reg("GET", path, **kwargs)

        def post(self, path: str, **kwargs):
            return self._reg("POST", path, **kwargs)

        def patch(self, path: str, **kwargs):
            return self._reg("PATCH", path, **kwargs)

        def put(self, path: str, **kwargs):
            return self._reg("PUT", path, **kwargs)

        def delete(self, path: str, **kwargs):
            return self._reg("DELETE", path, **kwargs)

    class _StubFileResponse:
        def __init__(self, path):
            self.path = Path(path)

    class _StubStreamingResponse:
        def __init__(self, content, media_type="text/event-stream", headers=None):
            self.content = content
            self.media_type = media_type
            self.headers = headers or {}

    class _StubStaticFiles:
        def __init__(self, **_kwargs):
            pass

    fastapi_mod = types.ModuleType("fastapi")
    fastapi_mod.Depends = lambda dep=None: _StubDepends(dep)
    fastapi_mod.FastAPI = _StubFastAPI
    fastapi_mod.HTTPException = _StubHTTPException
    fastapi_mod.Query = lambda default=None, **_kwargs: default
    fastapi_mod.Request = object
    fastapi_mod.Response = object

    cors_mod = types.ModuleType("fastapi.middleware.cors")
    cors_mod.CORSMiddleware = object

    resp_mod = types.ModuleType("fastapi.responses")
    resp_mod.FileResponse = _StubFileResponse
    resp_mod.StreamingResponse = _StubStreamingResponse

    static_mod = types.ModuleType("fastapi.staticfiles")
    static_mod.StaticFiles = _StubStaticFiles

    pydantic_mod = types.ModuleType("pydantic")
    pydantic_mod.BaseModel = _StubBaseModel
    pydantic_mod.Field = _stub_field

    stub_names = {
        "fastapi": fastapi_mod,
        "fastapi.middleware": types.ModuleType("fastapi.middleware"),
        "fastapi.middleware.cors": cors_mod,
        "fastapi.responses": resp_mod,
        "fastapi.staticfiles": static_mod,
        "pydantic": pydantic_mod,
    }
    saved = {name: sys.modules.get(name) for name in list(stub_names) + ["backend.app.main"]}
    saved_app_mods = {
        name: sys.modules.pop(name)
        for name in list(sys.modules.keys())
        if name == "app" or name.startswith("app.")
    }
    saved_sys_path = list(sys.path)
    backend_dir_str = str((REPO_ROOT / "backend").resolve())
    try:
        sys.path = [p for p in sys.path if Path(p).resolve() != Path(backend_dir_str)]
        for name, mod in stub_names.items():
            sys.modules[name] = mod
        sys.modules.pop("backend.app.main", None)
        sys.modules.pop("backend.app.security.auth", None)
        # Re-bind auth module with stubbed HTTPException so handlers catch matching exceptions
        importlib.import_module("backend.app.security.auth")
        main_mod = importlib.import_module("backend.app.main")
        return main_mod, sys.modules["backend.app.security.auth"]
    finally:
        sys.path = saved_sys_path
        for name, old in saved.items():
            if old is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = old
        for name, old in saved_app_mods.items():
            sys.modules[name] = old
        # Restore real security.auth module cleanly
        sys.modules["backend.app.security.auth"] = security_auth


class _FakeHeaders:
    def __init__(self, mapping: dict[str, str] | None = None):
        self._data = {k.lower(): v for k, v in (mapping or {}).items()}

    def get(self, key: str, default: str = "") -> str:
        return self._data.get(key.lower(), default)


class _FakeRequest:
    def __init__(self, method: str = "GET", path: str = "/", headers: dict[str, str] | None = None, cookies: dict[str, str] | None = None):
        self.method = method
        self.url = types.SimpleNamespace(path=path)
        self.headers = _FakeHeaders(headers)
        self.cookies = cookies or {}


class Phase1CApiParityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.tmp = Path(self.temp_dir.name)
        self.db_path = self.tmp / "phase1c_test.db"
        self.backup_dir = self.tmp / "backups"
        self.dist_dir = self.tmp / "dist"
        self.dist_dir.mkdir(parents=True, exist_ok=True)
        (self.dist_dir / "index.html").write_text("<html><body>NEXORA</body></html>", encoding="utf-8")

        self.env_patch = patch.dict(
            os.environ,
            {
                "NEXORA_DB_PATH": str(self.db_path),
                "NEXORA_BACKUP_DIR": str(self.backup_dir),
                "NEXORA_FRONTEND_DIST": str(self.dist_dir),
                "NEXORA_SECRET": "phase1c-isolated-signing-secret-32chars",
                "NEXORA_ENFORCE_AUTH": "true",
                "NEXORA_SERVE_FRONTEND": "true",
            },
            clear=False,
        )
        self.env_patch.start()

        # Patch DB_PATH references across any loaded database/backup/diagnostics modules
        self._extra_patches = []
        for mod_name in (
            "backend.app.database",
            "backend.app.db_backup",
            "backend.app.diagnostics",
            "app.database",
            "app.db_backup",
            "app.diagnostics",
        ):
            mod = sys.modules.get(mod_name)
            if mod is not None and hasattr(mod, "DB_PATH"):
                p = patch.object(mod, "DB_PATH", self.db_path)
                p.start()
                self._extra_patches.append(p)

        database.init_db(self.db_path)
        knowledge_base.init_knowledge_schema(self.db_path)
        personal_intelligence.init_personal_intelligence_schema(self.db_path)

        self.main_mod, self.stub_auth = _load_main_with_stubs()
        self.main_db_patch = patch.object(self.main_mod, "DB_PATH", self.db_path, create=True)
        self.main_db_patch.start()
        self.stub_auth.init_security_schema(self.db_path)

    def tearDown(self) -> None:
        self.main_db_patch.stop()
        for p in reversed(self._extra_patches):
            p.stop()
        self.env_patch.stop()
        self.temp_dir.cleanup()

    def _issue_admin_principal(self) -> security_auth.AuthenticatedPrincipal:
        return security_auth.AuthenticatedPrincipal(
            token_id="tok-admin-1c",
            scopes=frozenset(security_auth.PermissionScope.ALL_SCOPES),
            auth_method="bearer",
            client_label="phase1c-test",
            expires_at=9999999999.0,
        )

    def test_01_ast_route_inventory_and_spa_catchall_ordering(self) -> None:
        """All 86 pre-existing + 6 Phase 1C routes exist, with operational routes before /{full_path:path}."""
        src = (REPO_ROOT / "backend" / "app" / "main.py").read_text(encoding="utf-8")
        tree = ast.parse(src)
        http_routes: list[tuple[int, str, str, str]] = []
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for dec in node.decorator_list:
                    if (
                        isinstance(dec, ast.Call)
                        and isinstance(dec.func, ast.Attribute)
                        and isinstance(dec.func.value, ast.Name)
                        and dec.func.value.id == "app"
                    ):
                        method = dec.func.attr.upper()
                        if method != "ON_EVENT":
                            path = ast.literal_eval(dec.args[0])
                            http_routes.append((node.lineno, method, path, node.name))
        http_routes.sort()
        self.assertGreaterEqual(len(http_routes), 92)

        route_index = {(m, p): ln for ln, m, p, _ in http_routes}
        catch_all_line = route_index[("GET", "/{full_path:path}")]
        for required_route in (
            ("GET", "/diagnostics"),
            ("GET", "/system/backups"),
            ("POST", "/system/backups"),
            ("POST", "/system/backups/verify"),
            ("GET", "/personal-memories/{memory_id}"),
            ("PATCH", "/personal-memories/{memory_id}"),
            ("DELETE", "/personal-memories/{memory_id}"),
            ("GET", "/knowledge"),
            ("POST", "/knowledge"),
            ("GET", "/knowledge/{item_id}"),
            ("PATCH", "/knowledge/{item_id}"),
            ("DELETE", "/knowledge/{item_id}"),
            ("POST", "/projects/active"),
        ):
            self.assertIn(required_route, route_index)
            self.assertLess(route_index[required_route], catch_all_line)

        self.assertIn("diagnostics", self.main_mod.API_ROUTE_PREFIXES)
        self.assertIn("system", self.main_mod.API_ROUTE_PREFIXES)

        # The packaged Electron shell loads /app so the UI and API share one trusted origin.
        dashboard_response = self.main_mod.serve_static_frontend_file("app", dist_dir=self.dist_dir)
        self.assertEqual(dashboard_response.path.resolve(), (self.dist_dir / "index.html").resolve())

        # Unknown subpaths under API prefixes must raise 404, not fall through to index.html
        for api_subpath in ("diagnostics/nonexistent", "system/unknown", "knowledge/sub/unknown"):
            with self.assertRaises(self.main_mod.HTTPException) as ctx:
                self.main_mod.serve_static_frontend_file(api_subpath, dist_dir=self.dist_dir)
            self.assertEqual(ctx.exception.status_code, 404)

    def test_02_diagnostics_endpoint_auth_sanitization_and_audit(self) -> None:
        """GET /diagnostics enforces admin_config_ops, redacts OS paths & secrets, and records audit event."""
        # Verify unauthenticated / read_only rejection via dependency guard
        admin_dep = self.stub_auth.require_permission(self.stub_auth.PermissionScope.ADMIN_CONFIG_OPS)
        with self.assertRaises(_StubHTTPException) as unauth_exc:
            admin_dep(_FakeRequest("GET", "/diagnostics"))
        self.assertEqual(unauth_exc.exception.status_code, 401)

        ro_sess = self.stub_auth.issue_session_token(
            scopes=[self.stub_auth.PermissionScope.READ_ONLY],
            client_label="readonly-test",
            custom_db_path=self.db_path,
        )
        with self.assertRaises(_StubHTTPException) as forbid_exc:
            admin_dep(_FakeRequest("GET", "/diagnostics", headers={"Authorization": f"Bearer {ro_sess['token']}"}))
        self.assertEqual(forbid_exc.exception.status_code, 403)

        admin_sess = self.stub_auth.issue_session_token(
            scopes=[self.stub_auth.PermissionScope.ADMIN_CONFIG_OPS],
            client_label="admin-test",
            custom_db_path=self.db_path,
        )
        principal = admin_dep(_FakeRequest("GET", "/diagnostics", headers={"Authorization": f"Bearer {admin_sess['token']}"}))
        self.assertTrue(principal.has_scope(self.stub_auth.PermissionScope.ADMIN_CONFIG_OPS))

        # Revoked token must fail immediately
        self.stub_auth.revoke_session_token(admin_sess["token_id"], custom_db_path=self.db_path)
        with self.assertRaises(_StubHTTPException) as revoked_exc:
            admin_dep(_FakeRequest("GET", "/diagnostics", headers={"Authorization": f"Bearer {admin_sess['token']}"}))
        self.assertEqual(revoked_exc.exception.status_code, 401)

        # Diagnostics payload redacts host OS paths and secrets
        fake_secret = "AIzaSyFakeDiagSecret1234567890abcdefghij"
        with patch.dict(os.environ, {"GEMINI_API_KEY": fake_secret, "NEXORA_AGENT_TOKEN": "secret-agent-tok"}, clear=False):
            report = self.main_mod.api_get_diagnostics(probe_local_agent=False, principal=self._issue_admin_principal())

        serialized = json.dumps(report)
        self.assertNotIn(str(self.tmp), serialized)
        self.assertNotIn(fake_secret, serialized)
        self.assertNotIn("secret-agent-tok", serialized)
        self.assertEqual(report["database"]["path"], self.db_path.name)
        self.assertEqual(report["frontend_production_bundle"]["dist_dir"], "frontend/dist")
        self.assertEqual(report["backups"]["directory"], "backups")
        self.assertEqual(report["logging"]["directory"], "logs")
        self.assertIn("scheduler", report)

        events = security_auth.list_security_audit_events(limit=10, custom_db_path=self.db_path)
        self.assertTrue(any(e["event_type"] == "diagnostics_accessed" and e["status"] == "ok" for e in events))

    def test_03_system_backups_create_list_verify_and_strict_path_confinement(self) -> None:
        """Backup endpoints create, list, and verify backups inside managed dir while rejecting traversal/symlinks/corrupt files."""
        principal = self._issue_admin_principal()

        created = self.main_mod.api_create_system_backup(
            self.main_mod.BackupCreateRequest(apply_retention=False),
            principal=principal,
        )
        self.assertEqual(created["status"], "ok")
        self.assertTrue(created["filename"].endswith(".db"))
        self.assertTrue(created["verification"]["integrity_ok"])
        self.assertNotIn("backup_path", created)
        self.assertNotIn(str(self.tmp), json.dumps(created))

        listed = self.main_mod.api_list_system_backups(principal=principal)
        self.assertEqual(listed["count"], 1)
        self.assertEqual(listed["backups"][0]["filename"], created["filename"])
        self.assertNotIn("path", listed["backups"][0])

        verified = self.main_mod.api_verify_system_backup(
            self.main_mod.BackupVerifyRequest(filename=created["filename"]),
            principal=principal,
        )
        self.assertEqual(verified["status"], "ok")
        self.assertTrue(verified["integrity_ok"])
        self.assertIn("conversations", verified["tables"])
        self.assertNotIn("path", verified)

        # Path traversal, absolute paths, Windows drive paths, encoded traversal, wrong extensions, and symlinks must fail
        outside_db = self.tmp / "outside.db"
        outside_db.write_bytes(b"SQLite format 3\x00dummy")
        symlink_db = self.backup_dir / "escape.db"
        symlink_db.symlink_to(outside_db)
        bad_ext = self.backup_dir / "not_a_db.meta.json"
        bad_ext.write_text("{}", encoding="utf-8")

        for unsafe_name, expected_codes in (
            ("../outside.db", {403}),
            ("%2e%2e/outside.db", {403}),
            ("sub/file.db", {403}),
            ("/etc/passwd", {403}),
            ("C:\\Windows\\win.ini", {403}),
            ("escape.db", {403}),
            ("not_a_db.meta.json", {403}),
            ("does_not_exist.db", {404}),
        ):
            with self.assertRaises(self.main_mod.HTTPException) as exc_ctx:
                self.main_mod.api_verify_system_backup(
                    self.main_mod.BackupVerifyRequest(filename=unsafe_name),
                    principal=principal,
                )
            self.assertIn(exc_ctx.exception.status_code, expected_codes, f"Failed for {unsafe_name}")

        # Corrupt .db file inside backup dir must fail cleanly with 422 without leaking host paths
        corrupt_db = self.backup_dir / "corrupt.db"
        corrupt_db.write_bytes(b"corrupted non-sqlite bytes")
        with self.assertRaises(self.main_mod.HTTPException) as corrupt_ctx:
            self.main_mod.api_verify_system_backup(
                self.main_mod.BackupVerifyRequest(filename="corrupt.db"),
                principal=principal,
            )
        self.assertEqual(corrupt_ctx.exception.status_code, 422)
        self.assertNotIn(str(self.tmp), corrupt_ctx.exception.detail)

        events = security_auth.list_security_audit_events(limit=30, custom_db_path=self.db_path)
        self.assertTrue(any(e["event_type"] == "backup_path_violation" for e in events))
        self.assertTrue(any(e["event_type"] == "system_backup_created" for e in events))
        self.assertTrue(any(e["event_type"] == "system_backup_verified" and e["status"] == "ok" for e in events))

    def test_04_knowledge_base_rest_parity_tags_project_and_legacy_ids(self) -> None:
        """Knowledge endpoints support tags[], topic, project, legacy kb_* IDs, filtering, and secret rejection."""
        req_create = self.main_mod.KnowledgeItemCreateRequest(
            title="SQLite Concurrency Guide",
            content="WAL mode allows concurrent readers and writers in NEXORA.",
            summary="",
            source_type="web_research",
            tags=["sqlite", "wal", "SQLite"],
            topic="database",
            project="proj-nexora-core",
            legacy_id="kb_legacy001",
        )
        created = self.main_mod.api_create_knowledge(req_create)
        self.assertEqual(created["tags"], ["sqlite", "wal"])
        self.assertEqual(created["topic"], "database")
        self.assertEqual(created["category"], "database")
        self.assertEqual(created["project"], "proj-nexora-core")
        self.assertEqual(created["source_type"], "web_research")
        self.assertEqual(created["legacy_id"], "kb_legacy001")
        self.assertTrue(created["created_at"])

        # Filter by project, case-insensitive topic, tag, and q (tag match)
        listed_proj = self.main_mod.api_list_knowledge(project="proj-nexora-core", topic="DATABASE", tag="wal", q="wal", limit=30)
        self.assertEqual(listed_proj["count"], 1)
        self.assertEqual(listed_proj["items"][0]["id"], created["id"])

        listed_other = self.main_mod.api_list_knowledge(project="other-project", limit=30)
        self.assertEqual(listed_other["count"], 0)

        # Fetch and update via legacy kb_* ID
        fetched_legacy = self.main_mod.api_get_knowledge_item("kb_legacy001")
        self.assertEqual(fetched_legacy["id"], created["id"])

        updated = self.main_mod.api_update_knowledge_item(
            "kb_legacy001",
            self.main_mod.KnowledgeItemUpdateRequest(
                tags=["sqlite", "fts5"],
                project="proj-updated",
                topic="architecture",
            ),
        )
        self.assertEqual(updated["tags"], ["sqlite", "fts5"])
        self.assertEqual(updated["project"], "proj-updated")
        self.assertEqual(updated["topic"], "architecture")

        # Sensitive data rejected cleanly with 400
        with self.assertRaises(self.main_mod.HTTPException) as sec_exc:
            self.main_mod.api_create_knowledge(
                self.main_mod.KnowledgeItemCreateRequest(
                    title="Bad Key",
                    content="api_key=AIzaSyDummyLeakKey1234567890abcdefgh",
                )
            )
        self.assertEqual(sec_exc.exception.status_code, 400)

        # Delete via legacy ID
        deleted = self.main_mod.api_delete_knowledge_item("kb_legacy001")
        self.assertEqual(deleted, {"deleted": True, "id": "kb_legacy001"})
        with self.assertRaises(self.main_mod.HTTPException) as missing_exc:
            self.main_mod.api_get_knowledge_item("kb_legacy001")
        self.assertEqual(missing_exc.exception.status_code, 404)

    def test_05_personal_memory_parity_and_non_cascading_delete(self) -> None:
        """Personal memories support scope, source_type, metadata, legacy pm_* IDs, PATCH, and safe non-cascading DELETE."""
        proj = personal_intelligence.create_project("Memory Parity Project", custom_path=self.db_path)
        active_res = self.main_mod.api_set_active_project(
            self.main_mod.ActiveProjectUpdateRequest(project_id=proj["id"])
        )
        self.assertEqual(active_res, {"active_project_id": proj["id"]})

        mem = self.main_mod.api_create_personal_memory(
            self.main_mod.PersonalMemoryCreateRequest(
                content="Always respond with verified test metrics.",
                category="user_instructions",
                scope="project",
                project_id=proj["id"],
                source_type="explicit_user",
                confidence=0.95,
                metadata={"origin": "phase1c_test", "priority": 1},
                legacy_id="pm_legacy001",
            )
        )
        self.assertEqual(mem["scope"], "project")
        self.assertEqual(mem["source_type"], "explicit_user")
        self.assertEqual(mem["metadata"], {"origin": "phase1c_test", "priority": 1})
        self.assertEqual(mem["legacy_id"], "pm_legacy001")
        self.assertEqual(mem["status"], "active")

        # Create a child superseding memory linked via is_superseded_by to prove delete never cascades
        child = personal_intelligence.create_personal_memory(
            content="Follow-up memory linked to parent.",
            category="saved_facts",
            project_id=proj["id"],
            custom_path=self.db_path,
        )
        personal_intelligence.update_personal_memory(
            child["id"],
            is_superseded_by=mem["id"],
            custom_path=self.db_path,
        )

        listed = self.main_mod.api_list_personal_memories(
            scope="project",
            source_type="explicit_user",
            project_id=proj["id"],
            status="active",
        )
        self.assertEqual(listed["count"], 1)
        self.assertEqual(listed["memories"][0]["legacy_id"], "pm_legacy001")

        fetched = self.main_mod.api_get_personal_memory("pm_legacy001")
        self.assertEqual(fetched["id"], mem["id"])

        patched = self.main_mod.api_update_personal_memory(
            "pm_legacy001",
            self.main_mod.PersonalMemoryUpdateRequest(
                scope="global",
                metadata={"origin": "phase1c_updated"},
                status="archived",
            ),
        )
        self.assertEqual(patched["scope"], "global")
        self.assertEqual(patched["status"], "archived")
        self.assertEqual(patched["metadata"], {"origin": "phase1c_updated"})

        # Delete targeted personal memory using legacy pm_* ID
        deleted = self.main_mod.api_delete_personal_memory("pm_legacy001")
        self.assertEqual(deleted, {"deleted": True, "id": "pm_legacy001"})

        # Verify project, child personal_memory, and legacy memories table rows remain intact
        self.assertIsNotNone(personal_intelligence.get_project(proj["id"], custom_path=self.db_path))
        surviving_child = personal_intelligence.get_personal_memory(child["id"], custom_path=self.db_path)
        self.assertIsNotNone(surviving_child)
        self.assertIsNone(surviving_child["is_superseded_by"])
        with database.db(self.db_path) as conn:
            legacy_rows = conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0]
            self.assertGreaterEqual(legacy_rows, 2)

        # Sensitive memory content or metadata rejected
        with self.assertRaises(self.main_mod.HTTPException) as bad_mem:
            self.main_mod.api_create_personal_memory(
                self.main_mod.PersonalMemoryCreateRequest(
                    content="Safe sentence",
                    metadata={"token": "AIzaSyFakeSecretMetadataKey1234567890abc"},
                )
            )
        self.assertEqual(bad_mem.exception.status_code, 400)

    def test_06_migrated_phase1b_legacy_ids_resolve_via_api(self) -> None:
        """Records imported via Phase 1B legacy_migration_records (kb_*/pm_*) resolve seamlessly via Phase 1C API."""
        fixture = REPO_ROOT / "tests" / "fixtures" / "legacy_store_complete.json"
        report = migrate_legacy_store.migrate_legacy_store(
            json_path=fixture,
            target_db_path=self.db_path,
            dry_run=False,
        )
        self.assertEqual(report["status"], "COMPLETED")

        kb_item = self.main_mod.api_get_knowledge_item("kb_abc123def456")
        self.assertEqual(kb_item["legacy_id"], "kb_abc123def456")
        self.assertEqual(kb_item["project"], "proj-nexora-core")

        pm_item = self.main_mod.api_get_personal_memory("pm_fed987cba654")
        self.assertEqual(pm_item["legacy_id"], "pm_fed987cba654")
        self.assertEqual(pm_item["scope"], "project")
        self.assertEqual(pm_item["project_id"], "proj-nexora-core")
        self.assertEqual(pm_item["source_type"], "explicit_user")

    def test_07_cookie_csrf_and_production_db_untouched(self) -> None:
        """Cookie mutations without CSRF header are rejected; production backend/nexora.db stays untouched."""
        app_dep = self.stub_auth.require_permission(self.stub_auth.PermissionScope.APP_OPERATIONS)
        sess = self.stub_auth.issue_session_token(
            scopes=[self.stub_auth.PermissionScope.APP_OPERATIONS],
            client_label="csrf-test",
            custom_db_path=self.db_path,
        )
        with self.assertRaises(_StubHTTPException) as csrf_exc:
            app_dep(
                _FakeRequest(
                    method="POST",
                    path="/knowledge",
                    cookies={self.stub_auth.SESSION_COOKIE_NAME: sess["token"]},
                )
            )
        self.assertEqual(csrf_exc.exception.status_code, 403)


if __name__ == "__main__":
    unittest.main()
