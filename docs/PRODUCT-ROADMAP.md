# NEXORA AI — Product Blueprint & Evidence-Based Roadmap

This document separates implemented source integrations from constrained capabilities and release goals. A screen, route, or CI build alone is not proof of a complete end-to-end user journey.

## Product goal

Build a voice-first personal AI workspace across Windows, web and Android. Preserve keyboard, mouse and touch control alongside voice. Sensitive actions must remain permission-gated, confirmed where appropriate, cancellable and auditable.

## Current source foundation (reviewed in Phase 37)

- React/Vite frontend and FastAPI backend with SQLite persistence.
- Gemini-backed chat/streaming, conversation persistence, memory, knowledge, research, task and proactive-assistant modules.
- Browser speech recognition/synthesis, voice conversation state machine, limited deterministic local navigation, and an explicitly prototype-grade acoustic wake-word detector.
- Android Compose AI Assistant, Tasks and Automation screens with ViewModel/API integration; Android speech recognition/TTS adapters and multimodal attachment upload wiring.
- Persistent automation scheduling model for cron, interval and one-shot jobs, including locking/recovery and approval enforcement.
- Challenge-based mobile pairing with scoped device credentials and revocation controls.
- Electron Windows desktop shell, packaged dashboard/backend and loopback agent foundations.
- WebRTC receive-only screen viewing and consent/scope-gated remote-operation foundations.

**Evidence boundary:** Phase 37 was a targeted source audit. It did not execute every UI-to-API path on physical Windows/Android hardware. Treat listed integrations as present in source, not as hardware-accepted or production-certified.

## Capability constraints and unproven areas

- Gemini is the established provider path; multi-provider fallback and true supervisor/worker multi-agent orchestration are not established.
- Wake-word detection is a prototype, not a trained production always-on keyword model.
- Voice execution is allowlisted and permission-scoped; it is not unrestricted general computer control.
- Remote input and sensitive device actions require scoped authorization/consent and dedicated end-to-end validation.
- Semantic/vector retrieval quality is not established by the source review.
- Public remote access requires a separately designed and reviewed production gateway. Do not expose local backend or agent directly to the internet.
- Android/Windows runtime behavior, network transitions, audio permissions, notification behavior, screen streaming and lifecycle recovery remain physical-device validation items.

## Remaining product work — priority order

| Priority | Workstream | Required evidence |
|---|---|---|
| P0 | Screen-to-API-to-test capability matrix | Every visible screen/action mapped to its ViewModel/API, permission, automated test and known limitation |
| P0 | Voice action safety matrix | Allowlisted intents, denied/ambiguous requests, confirmation, duplicate suppression, cancellation and Emergency Stop tests |
| P0 | Android integration reliability | Auth expiry, offline/reconnect, upload failures/limits, app lifecycle, microphone/TTS and notifications |
| P0 | Windows runtime reliability | Packaged startup, backend readiness, dashboard routing, tray, shutdown, crash recovery and loopback-only behavior |
| P0 | Scheduler reliability | DST/timezone, missed slots, restart recovery, leader election, duplicate prevention and approval expiry |
| P1 | AI architecture review | Provider abstraction/fallback decision, tool boundaries, retrieval semantics, cost and latency limits |
| P1 | Security/privacy review | Threat model, TLS, gateway, rate limits, replay defense, secret lifecycle, retention and incident response |
| P2 | Product polish | Empty/loading/error states, accessibility, responsive QA, onboarding and diagnostics |
| P2 | Release operations | Signing, clean reproducible builds, SBOM/provenance, staged deployment, monitoring and rollback rehearsal |

## Release gates

1. Source feature completion and evidence-backed capability audit.
2. Automated tests and current-HEAD CI green.
3. Physical Windows and Android end-to-end acceptance.
4. Security/privacy review and production configuration.
5. Owner-managed signing and artifact integrity verification.
6. Staged live deployment, monitoring and rollback rehearsal.
7. Explicit owner approval before public launch.

## Safety rules

- Never execute arbitrary shell commands from voice or model output.
- Never perform file deletion, purchase, message sending, shutdown or remote input without explicit confirmation and scoped authorization.
- Emergency Stop must block action dispatch immediately and return truthful state.
- Never simulate success when a device, service or action did not actually complete.
