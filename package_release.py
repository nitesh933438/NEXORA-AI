"""NEXORA AI Release Packaging & SHA-256 Checksum Generator (Phase 7.1).

Packages a clean source release archive (NEXORA-AI-FINAL-RELEASE-SOURCE.zip by default) containing:
- Source code (backend, frontend src, desktop-app, desktop-agent, browser-agent, android-app)
- PowerShell installation, startup, and native build scripts
- Environment templates (.env.example, backend/.env.example, frontend/.env.example)
- Documentation and automated test suites
- Excludes real .env files, SQLite databases, keys/certificates, logs, virtual environments, node_modules, and build caches.

Manifest integrity guarantee:
- Reads existing repository BUILD-MANIFEST.json metadata so release/verification statuses are never overwritten.
- Writes an accurate embedded BUILD-MANIFEST.json inside the ZIP with exact zip_file, packaging_status,
  packaged_at_utc, and files_count, WITHOUT misleading zero/pending placeholders or self-referential
  SHA-256 / compressed size_bytes fields.
- Writes the authoritative final SHA-256 checksum to the detached .sha256 sidecar and the detached
  host-side dist/BUILD-MANIFEST.json (with exact size_bytes, sha256, and files_count).
"""

from __future__ import annotations

import hashlib
import json
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


DEFAULT_ZIP_FILENAME = "NEXORA-AI-FINAL-RELEASE-SOURCE.zip"


def _load_base_manifest(repo_root: Path) -> dict[str, Any]:
    """Load existing BUILD-MANIFEST.json so verified release statuses are preserved."""
    manifest_path = repo_root / "BUILD-MANIFEST.json"
    if manifest_path.is_file():
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
    return {
        "project": "NEXORA AI",
        "version": "1.0.0",
        "audit_date": "2026-12-27",
        "package": "Clean Windows & Android Production Source Release",
        "release_status": "SOURCE_VERIFIED_HOST_BUILD_PENDING",
        "source_verification": {
            "status": "PASSED_WITH_ENV_SKIPS",
            "environment": "headless_debian_linux",
            "notes": "See repository FINAL_ACCEPTANCE_MATRIX.md for exact pass/fail/skip totals. FastAPI/TestClient (69), live Gemini (1), and PowerShell/JDK 17/SDK 36 native host checks are environment-dependent.",
        },
        "native_build_verification": {
            "status": "PENDING_WINDOWS_HOST",
            "windows_exe": "pending",
            "android_apk": "pending",
            "android_aab": "pending",
            "powershell_runtime": "pending_windows_host_or_pwsh",
            "native_binaries_included": False,
        },
        "physical_device_acceptance": {
            "status": "PENDING_PHYSICAL_DEVICES",
            "windows_local_agent_actions": "pending",
            "android_qr_pairing_and_mdns_tls": "pending",
            "webrtc_screen_share_and_remote_control": "pending",
            "voice_mic_and_tts": "pending",
            "live_gemini_api": "pending_external_api_key",
        },
        "excluded_integrations": ["gmail", "google_calendar"],
        "gmail_calendar_excluded": True,
        "gmail_calendar_in_release_gates": False,
        "native_binaries_included": False,
    }


def _build_embedded_manifest(
    base_manifest: dict[str, Any],
    zip_filename: str,
    files_count: int,
    packaged_at_utc: str,
) -> dict[str, Any]:
    """Create the embedded BUILD-MANIFEST.json with no zero/pending placeholders or self-referential hash."""
    embedded = dict(base_manifest)
    # Never embed self-referential or stale archive hash / compressed size inside the ZIP itself.
    embedded.pop("sha256", None)
    embedded.pop("size_bytes", None)
    embedded["manifest_scope"] = "embedded_archive_manifest"
    embedded["zip_file"] = zip_filename
    embedded["packaging_status"] = "PACKAGED"
    embedded["packaged_at_utc"] = packaged_at_utc
    embedded["files_count"] = files_count
    embedded["native_binaries_included"] = False
    embedded["checksum_location"] = f"{zip_filename}.sha256"
    embedded["checksum_note"] = (
        f"A ZIP archive cannot embed its own SHA-256 checksum or final compressed byte size without "
        f"circular self-reference. Verify archive integrity and final size using the detached "
        f"{zip_filename}.sha256 sidecar and the detached host-side BUILD-MANIFEST.json."
    )
    return embedded


def _build_detached_manifest(
    embedded_manifest: dict[str, Any],
    zip_filename: str,
    size_bytes: int,
    sha256_hex: str,
) -> dict[str, Any]:
    """Create the detached host-side BUILD-MANIFEST.json containing authoritative size and SHA-256."""
    detached = dict(embedded_manifest)
    detached["manifest_scope"] = "detached_release_manifest"
    detached["zip_file"] = zip_filename
    detached["size_bytes"] = size_bytes
    detached["sha256"] = sha256_hex
    detached["checksum_note"] = (
        f"Authoritative archive size and SHA-256 checksum match {zip_filename}.sha256. "
        f"The embedded BUILD-MANIFEST.json inside the ZIP intentionally omits sha256 and size_bytes "
        f"to avoid circular self-reference."
    )
    return detached


def generate_release_zip(zip_filename: str = DEFAULT_ZIP_FILENAME) -> tuple[Path, str, list[str]]:
    repo_root = Path(__file__).resolve().parent
    dist_dir = repo_root / "dist"
    dist_dir.mkdir(parents=True, exist_ok=True)

    zip_path = dist_dir / zip_filename

    excluded_dirs = {
        ".git",
        ".venv",
        "venv",
        "__pycache__",
        "node_modules",
        "dist",
        "dist-backend",
        "release-builds",
        "release-artifacts",
        "release-staging",
        ".gradle",
        "build",
        "backups",
        "logs",
        "uploads",
        "temp_uploads",
        "certs",
        ".pytest_cache",
        ".oxlint",
        ".aistudio",
    }

    excluded_files = {
        ".env",
        ".env.production",
        ".env.local",
        ".DS_Store",
        "Thumbs.db",
        "nexora.db",
        "nexora.sqlite3",
        "test_nexora.db",
        "local.properties",
        "keystore.properties",
        "google-services.json",
        "coturn.conf",
        "NEXORA-AI-FINAL-RELEASE-SOURCE.zip",
        "NEXORA-AI-FINAL-RELEASE-SOURCE.zip.sha256",
        "NEXORA-AI-RELEASE.zip",
        "NEXORA-AI-RELEASE.zip.sha256",
        zip_filename,
        f"{zip_filename}.sha256",
    }

    excluded_suffixes = {
        ".db",
        ".db-wal",
        ".db-shm",
        ".sqlite",
        ".sqlite3",
        ".pyc",
        ".key",
        ".pem",
        ".p12",
        ".pfx",
        ".jks",
        ".keystore",
        ".crt",
        ".csr",
        ".der",
        ".apk",
        ".aab",
        ".exe",
        ".log",
    }

    file_entries: list[tuple[Path, Path]] = []
    for item in sorted(repo_root.rglob("*")):
        if not item.is_file():
            continue
        rel_path = item.relative_to(repo_root)
        if any(part in excluded_dirs for part in rel_path.parts[:-1]):
            continue
        lower_name = item.name.lower()
        if item.name in excluded_files or (lower_name.startswith(".env.") and not lower_name.endswith(".example")):
            continue
        if "service-account" in lower_name or "service_account" in lower_name:
            continue
        if item.suffix.lower() in excluded_suffixes:
            continue
        if zip_path in item.parents or item == zip_path:
            continue
        # Never package existing zip copies inside frontend/public
        if rel_path.as_posix().startswith("frontend/public/NEXORA-AI"):
            continue
        file_entries.append((item, rel_path))

    rel_posix_set = {rel.as_posix() for _, rel in file_entries}
    total_files_count = len(file_entries) + (0 if "BUILD-MANIFEST.json" in rel_posix_set else 1)

    packaged_at_utc = datetime.now(timezone.utc).isoformat()
    base_manifest = _load_base_manifest(repo_root)
    embedded_manifest = _build_embedded_manifest(
        base_manifest=base_manifest,
        zip_filename=zip_filename,
        files_count=total_files_count,
        packaged_at_utc=packaged_at_utc,
    )
    embedded_manifest_bytes = (json.dumps(embedded_manifest, indent=2) + "\n").encode("utf-8")

    included_paths: list[str] = []
    wrote_manifest = False

    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for item, rel_path in file_entries:
            rel_posix = rel_path.as_posix()
            if rel_posix == "BUILD-MANIFEST.json":
                zf.writestr(rel_posix, embedded_manifest_bytes)
                wrote_manifest = True
            else:
                zf.write(item, rel_path)
            included_paths.append(rel_posix)

        if not wrote_manifest:
            zf.writestr("BUILD-MANIFEST.json", embedded_manifest_bytes)
            included_paths.append("BUILD-MANIFEST.json")

    assert len(included_paths) == total_files_count, (
        f"Manifest files_count mismatch: expected {total_files_count}, wrote {len(included_paths)}"
    )

    # Calculate final detached SHA-256 checksum
    sha256_hash = hashlib.sha256()
    with zip_path.open("rb") as f:
        for byte_block in iter(lambda: f.read(65536), b""):
            sha256_hash.update(byte_block)
    checksum = sha256_hash.hexdigest()

    checksum_path = dist_dir / f"{zip_filename}.sha256"
    checksum_path.write_text(f"{checksum}  {zip_filename}\n", encoding="utf-8")

    detached_manifest = _build_detached_manifest(
        embedded_manifest=embedded_manifest,
        zip_filename=zip_filename,
        size_bytes=zip_path.stat().st_size,
        sha256_hex=checksum,
    )
    manifest_path = dist_dir / "BUILD-MANIFEST.json"
    manifest_path.write_text(json.dumps(detached_manifest, indent=2) + "\n", encoding="utf-8")

    return zip_path, checksum, included_paths


if __name__ == "__main__":
    zpath, sum_val, files = generate_release_zip()
    print(f"Successfully generated release ZIP: {zpath}")
    print(f"SHA-256 Checksum: {sum_val}")
    print(f"Packaged files count: {len(files)}")
