# NEXORA AI — Web, Windows Desktop & Android Companion

NEXORA AI is a local-first personal AI workspace built from a React/Vite web dashboard, FastAPI backend, SQLite persistence, Electron Windows desktop shell, and Kotlin/Jetpack Compose Android companion.

> **Release status:** Development source is present across these components, but NEXORA AI is not approved as a production/live release. Do not expose the local backend or desktop agent directly to the public internet. A green CI run is necessary evidence for the exact commit, but it does not replace real Windows/Android device, microphone, camera, network-transition, or end-to-end acceptance.

## Current source scope and boundaries

| Area | Source implementation | Validation boundary |
|---|---|---|
| AI chat | Gemini-backed FastAPI chat/streaming and web/Android assistant interfaces | Requires an owner-managed Gemini API key, network and quota; live provider journey remains unverified |
| Conversations, memory and knowledge | SQLite persistence, conversation/history, memory and knowledge APIs with web UI | Single local workspace model; full multi-user identity and semantic/vector recall quality are not established |
| Voice | Browser speech recognition/synthesis, voice state machine, Android speech adapters | Browser/OS language support varies; wake-word remains prototype-grade, not a production always-on keyword model |
| Tasks, proactive assistant and automation | Backend task/reminder/scheduler modules, approval gates, web and Android integrations | DST, restart, duplicate suppression, notification lifecycle and real-device journeys require acceptance testing |
| Pairing and devices | Backend challenge-based pairing, scoped credentials/revocation, Android discovery and pairing UI | Physical Wi-Fi discovery, TLS trust and reconnect flows remain to be accepted on hardware |
| Multimodal | Backend file processing and Android attachment/upload/analysis source | File type/size limits and complete upload journeys need integration validation |
| Windows desktop | Electron shell, packaged backend/dashboard, loopback local-agent foundations | Windows lifecycle, packaging, permissions and real-device workflows remain to be accepted |
| Screen sharing and remote operations | WebRTC receive-only viewing and consent/scope-gated operation foundations | Not unrestricted remote PC control; no production public remote gateway is approved |
| Browser agent | Constrained HTTPS-allowlisted prototype | Not general-purpose browser automation |

## Supported source targets

- Web/PWA: responsive dashboard with desktop sidebar, mobile bottom navigation, dark/light theme, and offline app-shell fallback.
- Windows desktop: x64 NSIS installer and portable executable are configured.
- Android: Kotlin/Compose app source; min SDK 26 (Android 8.0), compile/target SDK 36. API 36 toolchain migration is in source; clean Gradle build and device acceptance are pending.
- Native iOS and macOS/Linux desktop packaging are not currently configured.

The presence of a screen, API route, workflow, or source module does not by itself prove that the complete user journey works on every device.

## Design and device acceptance

The product completion work must cover phone portrait/landscape, tablets, laptop and wide desktop; keyboard and touch use; safe-area insets; large text; screen-reader labels; focus visibility; dark/light theme consistency; and reduced-motion preferences. Android needs visual/interaction parity and deliberate transitions. These checks must be verified at real viewport sizes and on physical devices before claiming all-device readiness.

## Development and security

For local development only, use the scripts and configuration in the repository. Keep .env files, API keys, certificates, keystores and databases private. Never paste secrets into chat, screenshots, source files or public GitHub issues.

See:
- [Product roadmap and capability boundaries](docs/PRODUCT-ROADMAP.md)
- [Voice control capabilities](docs/VOICE-CONTROL-CAPABILITIES.md)
- [Security notes](SECURITY-NOTES.md)
- [Manual test checklist](docs/TEST-CHECKLIST.md)
- [Finalization master plan](docs/release/NEXORA_AI_FINALIZATION_MASTER_PLAN.md)
- [Full archive and cross-platform product audit](docs/audit/NEXORA_AI_FULL_ARCHIVE_CROSS_PLATFORM_PRODUCT_AUDIT_2026-12-10.md)

## CI and release status

Always inspect the Actions runs for the exact current `main` commit. At audit commit `c9b6691069b36863edd72099694e38d7a00e852f`, both Windows and Android workflow jobs were reported failed before any job steps were returned, and downloadable job logs were unavailable. This does not establish a source build/test failure; the runner/startup issue remains unresolved. Do not describe CI as green until the exact current commit has successful, inspectable runs.

Production Android signing requires owner-managed keystore secrets. Windows Authenticode signing requires an owner-managed certificate. Never send signing secrets in chat. Public gateway deployment, staged rollout, monitoring, rollback rehearsal and independent security review are separate release gates.

## Product completion order

Finish source/product and design work first. Then run clean frontend, desktop and Android builds; obtain green current-HEAD CI; perform physical Windows/Android acceptance; complete security review; and only then prepare signing and live deployment. Final installation, signing, and live launch remain deferred until the product work is complete and the owner explicitly approves that stage.

## Independent ZIP review — 2026-12-11

The supplied source archive was independently rechecked. The Python suite passed **346 tests with 1 skipped** after archive-only placeholder certificate/key files were removed from the clean working copy. The original ZIP had one security packaging test failure caused by those placeholder files.

Important release limitations:
- Third-party OAuth connectors (including Gmail/Calendar) were not found in the inspected source. Device pairing and cross-device sync are separate capabilities.
- Android source now targets API 36 with AGP 8.11.1, Gradle 8.13, and Kotlin/Compose plugin 2.2.20. A clean Gradle build, lint, emulator run, and physical-device acceptance are still required before Play submission.
- The cleaned working copy adds a persisted in-app Android theme selector (system/light/dark), shared indigo/violet colors and rounded shapes, and fade/slide screen transitions. These Kotlin changes still require a clean Android build and physical-device validation.
- Wake-word remains prototype-grade. Browser and desktop agents are constrained/allowlisted, not unrestricted general computer control.
- Native iOS, macOS and Linux packages are not configured.
- The supplied archive contains no actual APK/AAB/EXE/MSI binaries. Owner-managed signing, clean platform builds, current-main CI and physical-device acceptance remain open.

See `docs/audit/NEXORA_AI_PHASE_9_FINAL_RELEASE_AUDIT.md` for the evidence, exact test counts, and remediation priorities. This source snapshot is not approved for production deployment.
