"""NEXORA AI - Self-Contained Backend Packaging Script.
Builds a standalone backend executable using PyInstaller from backend/run_production.py,
including all FastAPI, Uvicorn, SQLite, cryptography, and zeroconf dependencies.
"""

import sys
import subprocess
from pathlib import Path


def main():
    print("NEXORA AI - Backend Packaging Script")
    root = Path(__file__).resolve().parent.parent
    backend_dir = root / "backend"
    print(f"Backend directory: {backend_dir}")

    spec_path = root / "desktop-app" / "nexora_backend.spec"
    entry_script = backend_dir / "run_production.py"
    if not entry_script.is_file():
        print(f"Error: Required entry script not found: {entry_script}")
        sys.exit(1)

    spec_content = """# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path

block_cipher = None

# Dynamically resolve paths relative to SPECPATH so the spec is fully portable across Windows and Linux
spec_dir = Path(SPECPATH).resolve()
repo_root = spec_dir.parent
backend_dir = repo_root / "backend"
entry_script = backend_dir / "run_production.py"

a = Analysis(
    [str(entry_script)],
    pathex=[str(backend_dir), str(repo_root)],
    binaries=[],
    datas=[
        (str(backend_dir / "app"), "app"),
    ],

    hiddenimports=[
        'app.main',
        'app.agent_tools',
        'app.ai_provider',
        'app.async_runtime',
        'app.automation_engine',
        'app.automation_planner',
        'app.conversation_intelligence',
        'app.conversations',
        'app.cross_device_sync',
        'app.database',
        'app.db_backup',
        'app.diagnostics',
        'app.knowledge_base',
        'app.logging_config',
        'app.memory',
        'app.migrate_legacy_store',
        'app.mobile_pairing',
        'app.multimodal',
        'app.network_discovery',
        'app.observability',
        'app.personal_intelligence',
        'app.proactive_intelligence',
        'app.remote_control',
        'app.research_engine',
        'app.semantic_memory',
        'app.smart_reminders',
        'app.task_intelligence',
        'app.version',
        'app.web_reader',
        'app.security',
        'app.security.auth',
        'app.security.config',
        'app.security.path_guard',
        'app.security.rate_limit',
        'app.services',
        'app.services.agent_client',
        'uvicorn',
        'uvicorn.logging',
        'uvicorn.loops',
        'uvicorn.loops.auto',
        'uvicorn.protocols',
        'uvicorn.protocols.http',
        'uvicorn.protocols.http.auto',
        'uvicorn.protocols.websockets',
        'uvicorn.protocols.websockets.auto',
        'uvicorn.lifespan',
        'uvicorn.lifespan.on',
        'fastapi',
        'pydantic',
        'sqlite3',
        'zeroconf',
        'cryptography',
        'dotenv',
        'google.genai',
        'email.mime',
        'email.mime.text',
        'email.mime.multipart',
        'multipart',
        'pypdf',
        'docx',
        'openpyxl',
        'PIL',
        'pytesseract',
        'zoneinfo',
    ],

    hookspath=[],
    hooksconfig={{}},
    runtime_hooks=[],
    excludes=[],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)
pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name='nexora_backend',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
"""
    spec_path.write_text(spec_content, encoding="utf-8")
    print(f"PyInstaller spec written to {spec_path}")

    if "--compile" in sys.argv:
        print("Compiling backend standalone executable via PyInstaller...")
        try:
            subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "PyInstaller",
                    str(spec_path),
                    "--noconfirm",
                    "--distpath",
                    str(root / "desktop-app" / "dist-backend"),
                ],
                check=True,
            )
            print("Backend standalone executable compiled successfully.")
        except Exception as exc:
            print(f"PyInstaller compilation failed: {exc}")
            sys.exit(1)


if __name__ == "__main__":
    main()
