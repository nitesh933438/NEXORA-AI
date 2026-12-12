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

    spec_content = f"""# -*- mode: python ; coding: utf-8 -*-

block_cipher = None

a = Analysis(
    ['{entry_script.as_posix()}'],
    pathex=['{backend_dir.as_posix()}', '{root.as_posix()}'],
    binaries=[],
    datas=[
        ('{(backend_dir / "app").as_posix()}', 'app'),
    ],
    hiddenimports=[
        'app.main',
        'app.network_discovery',
        'app.database',
        'app.logging_config',
        'app.automation_engine',
        'app.automation_planner',
        'app.mobile_pairing',
        'app.remote_control',
        'app.task_intelligence',
        'app.proactive_intelligence',
        'app.personal_intelligence',
        'app.knowledge_base',
        'app.research_engine',
        'app.ai_provider',
        'app.conversation_intelligence',
        'app.multimodal',
        'app.smart_reminders',
        'app.security.rate_limit',
        'uvicorn.logging',
        'uvicorn.loops.auto',
        'uvicorn.protocols.http.auto',
        'uvicorn.protocols.websockets.auto',
        'uvicorn.lifespan.on',
        'fastapi',
        'pydantic',
        'sqlite3',
        'zeroconf',
        'cryptography',
        'dotenv',
        'google.genai',
        'email.mime',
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
