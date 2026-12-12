"""NEXORA AI Release Packaging & SHA-256 Checksum Generator (Phase 7.1).

Packages a clean Windows release archive (NEXORA-AI-RELEASE.zip) containing:
- Source code (backend, frontend src, desktop-agent, browser-agent)
- PowerShell installation and startup scripts (INSTALL-WINDOWS.ps1, RUN-NEXORA.ps1, START-NEXORA.ps1, CHECK-NEXORA.ps1)
- Environment templates (.env.example, backend/.env.example, frontend/.env.example)
- Documentation (README-HINGLISH.md, FINAL-RELEASE-STATUS-HINGLISH.md, SECURITY-NOTES.md, DEPLOYMENT-ARCHITECTURE.md, docs/*)
- Excludes real .env files, SQLite databases, logs, virtual environments, node_modules, and build caches.
- Generates a SHA-256 checksum file (NEXORA-AI-RELEASE.zip.sha256).
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import zipfile
from datetime import datetime, timezone
from pathlib import Path


def generate_release_zip() -> tuple[Path, str, list[str]]:
    repo_root = Path(__file__).resolve().parent
    dist_dir = repo_root / "dist"
    dist_dir.mkdir(parents=True, exist_ok=True)

    zip_filename = "NEXORA-AI-RELEASE.zip"
    zip_path = dist_dir / zip_filename

    excluded_dirs = {
        ".git",
        ".venv",
        "venv",
        "__pycache__",
        "node_modules",
        "dist",
        "backups",
        "logs",
        ".pytest_cache",
        ".oxlint",
    }

    excluded_files = {
        ".env",
        ".DS_Store",
        "Thumbs.db",
        "nexora.db",
        "nexora.sqlite3",
        "test_nexora.db",
    }

    included_paths: list[str] = []

    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for item in repo_root.rglob("*"):
            if item.name in excluded_files or item.suffix in {".db", ".sqlite", ".sqlite3", ".pyc"}:
                continue
            if any(part in excluded_dirs for part in item.parts):
                continue
            if zip_path in item.parents or item == zip_path:
                continue

            rel_path = item.relative_to(repo_root)
            if item.is_file():
                zf.write(item, rel_path)
                included_paths.append(str(rel_path))

    # Calculate SHA-256 checksum
    sha256_hash = hashlib.sha256()
    with zip_path.open("rb") as f:
        for byte_block in iter(lambda: f.read(65536), b""):
            sha256_hash.update(byte_block)
    checksum = sha256_hash.hexdigest()

    checksum_path = dist_dir / f"{zip_filename}.sha256"
    checksum_path.write_text(f"{checksum}  {zip_filename}\n", encoding="utf-8")

    manifest = {
        "project": "NEXORA AI",
        "version": "1.4.2",
        "package": "Clean Windows Production Source Release",
        "packaged_at_utc": datetime.now(timezone.utc).isoformat(),
        "zip_file": zip_filename,
        "size_bytes": zip_path.stat().st_size,
        "sha256": checksum,
        "files_count": len(included_paths),
    }
    manifest_path = dist_dir / "BUILD-MANIFEST.json"
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    return zip_path, checksum, included_paths


if __name__ == "__main__":
    zpath, sum_val, files = generate_release_zip()
    print(f"Successfully generated release ZIP: {zpath}")
    print(f"SHA-256 Checksum: {sum_val}")
    print(f"Packaged files count: {len(files)}")
