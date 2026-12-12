# NEXORA AI — Update Notes (2026-12-05)

## Implemented in this update

- Sidebar navigation is now an independent vertical scroll region; the sidebar footer remains separate.
- Added a five-destination mobile quick-navigation bar (Home, Chat, Voice, Devices, Settings) for screens at or below 700px.
- Added safe-area-aware bottom spacing for mobile devices.
- Added visible keyboard focus outlines and reduced-motion handling.
- Added deterministic local voice navigation for exact English/Hinglish phrases to existing app pages.
- Updated capability/security documentation to distinguish existing local session authentication from full user identity and remote-access infrastructure.
- Added product roadmap and voice-capability inventory.
- Removed the uploaded runtime log from the distributable archive; no database or `.env` file is included.

## Verification performed in this packaging environment

- Python `compileall` for backend, desktop-agent and browser-agent: PASS.
- Python tests: 151 PASS, 1 deselected (the deselected test requires external DNS resolution; this environment could not resolve public test hosts).
- Full unfiltered Python suite: 151 PASS, 1 FAIL due the same environment-dependent public DNS resolution check in `tests/test_p6_live_search_and_reader.py::test_02_safe_external_url_validation`. No product code was changed for this network-dependent result.
- TypeScript/TSX syntax parsing: PASS for 23 source files. This is not a full TypeScript typecheck.
- Frontend production build: NOT VERIFIED. npm dependency installation timed out because package registry access was unavailable in this environment.
- Gemini live API, browser microphone, physical desktop agent, native mobile, remote pairing and live remote desktop: NOT TESTED.

## Explicitly not implemented by this update

- Native Android/iOS applications.
- QR device pairing or a remote gateway.
- Live remote screen streaming or mouse/keyboard injection.
- General natural-language command execution across desktop, browser and mobile.
- Cross-platform native desktop agents for macOS/Linux.

These remain roadmap items and must not be presented as working features.
