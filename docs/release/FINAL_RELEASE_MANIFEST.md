# NEXORA AI — Reviewed Source Package Manifest

**Package:** `NEXORA-AI-FINAL-ENGINEERING-REVIEW-2026-12-13.zip`  
**Source:** User-uploaded `nexora-ai.zip`  
**Audit date:** 2026-12-13  
**Status:** Cleaned source handoff; not a production-certified release.

## Included

- `backend/` — FastAPI source and server-side AI foundations
- `frontend/` — React/Vite source and PWA assets
- `desktop-app/` — Electron shell and packaging configuration
- `android-app/` — Kotlin/Jetpack Compose source and Gradle wrapper
- `desktop-agent/`, `browser-agent/` — constrained local agent foundations
- `tests/` — backend, frontend, desktop and Android test sources
- `docs/`, release reports, setup scripts and configuration templates

## Excluded

- `.gradle` caches, `node_modules`, Python bytecode/cache, build outputs
- `android-app/local.properties` (machine-specific Android SDK path)
- `release-staging/` duplicate source snapshot
- Nested release ZIP
- Runtime logs and local databases
- Placeholder certificate/key files in `backend/certs/`
- Real API keys, private signing keys, tokens and local secrets

The Gradle wrapper JAR is retained because it is required to bootstrap Gradle.

## Verification evidence

See `docs/release/FINAL_ENGINEERING_COMPLETION_REPORT_2026-12-13.md`.

## 2026-12-13 engineering updates

- Gemini defaults migrated to `gemini-4-hydrogen` with active Gemini 3.x/4 fallback IDs.
- Retired Gemini 2.5 model IDs are rejected by backend model validation.
- Targeted regression evidence: 132 passed, 1 skipped; full suite, frontend, Android and Windows release builds remain unverified.

## Final archive details

- Final ZIP: `NEXORA-AI-FINAL-ENGINEERING-REVIEW-2026-12-13.zip`
- Archive entries: 415 files
- Uncompressed source size: 5,704,276 bytes uncompressed
- ZIP CRC verification: passed
- SHA-256 checksum is supplied in the adjacent `.zip.sha256` sidecar file.
