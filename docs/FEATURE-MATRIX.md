# NEXORA AI — Evidence-Based Feature Matrix
Audit baseline: 2026-12-11 (cleaned user-supplied ZIP; no Git metadata). Source presence is distinguished from full end-to-end verification.

| Capability | Source status | Connected surfaces | Remaining proof / boundary |
|---|---|---|---|
| React + TypeScript + Vite dashboard | Implemented in source | Web/PWA, Electron renderer | Clean production build and viewport/accessibility QA pending |
| Responsive navigation | Implemented in source | Desktop sidebar; mobile bottom nav | Tablet, landscape, zoom and small viewport acceptance pending |
| Dark/light theme | Implemented in web source; Android manual system/light/dark selector added in cleaned working copy | Web/PWA, Electron renderer, Android Compose | Android selector and route transitions still need a clean Gradle build and physical-device validation; contrast audit pending |
| Gemini chat and SSE | Implemented in source | FastAPI, web chat, Android assistant service | Live API key/quota and end-to-end network journey pending |
| Conversation history and SQLite | Implemented in source | Backend and web UI | Multi-user identity is not established |
| Memory and knowledge | Implemented in source | Backend and web UI; agent tools | Retrieval quality and real-user retention/privacy acceptance pending |
| Browser voice and TTS | Implemented in source | Web/PWA and Electron renderer | Browser/OS support, microphone permission and device testing pending |
| Android speech adapters | Implemented in source | Android Compose | Real microphone, lifecycle, language and TTS acceptance pending |
| Wake-word | Prototype | Browser-side voice foundation | Not a trained production always-on wake-word system |
| Tasks and project intelligence | Implemented in source | Backend and web UI | Full UI-to-API journey and failure-state QA pending |
| Proactive assistant and reminders | Implemented in source | Backend, web UI, Android services/screens | Notification permissions, background execution and physical-device behavior pending |
| Automation scheduler | Implemented in source with safety gates | Backend, web UI, Android automation UI | DST, restart recovery, duplicate and approval-expiry acceptance pending |
| Mobile pairing and device credentials | Implemented in source | Backend and Android | Physical Wi-Fi discovery, TLS pin trust, reconnect and revocation acceptance pending |
| Third-party app integrations (OAuth, Gmail, Calendar, etc.) | Not implemented in inspected source | No OAuth routes, connector registry, or provider adapters found | Implement actual OAuth/PKCE provider flows and end-to-end tests before claiming universal app integration |
| Multimodal file workflows | Implemented in source | Backend, web and Android source | File size/type limits and end-to-end upload/analysis testing pending |
| Windows Electron desktop | Implemented/configured in source | Electron shell, backend, renderer | Windows x64 build, packaging, lifecycle and hardware acceptance pending |
| Windows local agent | Constrained source implementation | Electron and backend bridge | Allowlisted/approval-gated foundation; not unrestricted computer control |
| Browser agent | Prototype | Agent module | Not general-purpose browser automation |
| Screen sharing | Constrained source implementation | WebRTC remote module and Android client source | Receive-only viewing foundation; real network/device acceptance pending |
| Remote operations | Constrained source implementation | Consent/scope-gated backend and client source | Not unrestricted remote control; production public gateway not approved |
| Native iOS app | Not implemented | — | PWA/browser support must not be described as native iOS |
| macOS/Linux desktop packaging | Not configured | — | Current Electron release targets Windows x64 |
| Full multi-user identity/RBAC | Not established | Local bootstrap/session foundations | Account lifecycle and multi-user authorization remain product gaps |
| Production deployment and independent security certification | Not completed | Release workflows/docs | Owner-approved gateway, signing, pen test, monitoring and rollback required |

## Verification snapshot

- Python source compilation passed for backend, desktop-agent and browser-agent in the supplied archive.
- Complete Python suite: 346 passed, 0 failed, 1 skipped after removing archive-only placeholder certificate/key files from the cleaned working copy. The original ZIP had 345 passed, 1 failed, 1 skipped because those placeholder files violated the certificate-packaging test.
- Independent SSRF verification was not fully green because the offline environment could not resolve its public-hostname positive test; the SSRF guard must remain fail-closed and the test should mock DNS.
- Frontend production build/lint, Android Gradle build, Windows installer build, live Gemini, third-party OAuth, and physical-device acceptance were not performed in this archive audit.
- Current-main CI at audit commit `c9b6691069b36863edd72099694e38d7a00e852f`: both platform jobs failed before steps were reported; logs were unavailable. Root cause remains unresolved.

The Phase 9 independent review supersedes older claims of complete OAuth integration and complete production readiness. Do not upgrade any row to “fully verified” until its implementation, tests, build, and relevant device/integration acceptance all pass.
