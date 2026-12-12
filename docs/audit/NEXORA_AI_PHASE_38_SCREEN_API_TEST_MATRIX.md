# NEXORA AI — Phase 38 Screen-to-API-to-Test Capability Matrix

**Date:** 2026-12-09  
**Branch:** main  
**Baseline source audit:** Phase 37  
**Purpose:** Track visible workflows against their integration layer and required verification. This is a source-level map, not proof that every journey has passed runtime testing.

| Platform / screen | Integration present in source | Backend / service area | Test and validation evidence needed |
|---|---|---|---|
| Web AI Chat | Chat workspace, API client and streaming utility | FastAPI chat + SSE, Gemini provider, conversation persistence | Streaming/conversation tests; live provider call with private key; cancel/error/reconnect journey |
| Web Conversation History | ConversationHistory component integrated into App | Conversation CRUD/history API | Restore, pagination/empty state, delete/rename if supported; UI-to-API tests |
| Web Memory | Memory view and API integration | Memory and personal-intelligence APIs, SQLite | Memory CRUD/approval tests; verify refresh and persistence |
| Web Tasks / Projects | Task workspace and task planning UI | Task intelligence and task APIs | Task CRUD/planning tests; verify stale/error/empty states |
| Web Automation | Automation console | Automation engine, schedules, approvals and execution logs | Scheduler timezone/DST/restart/duplicate/approval-expiry tests |
| Web Voice | Browser voice hook, TTS utilities, voice state machine and intent router | Companion voice command endpoint where routed | Voice utility tests; browser permission, interruption, cancellation and real microphone checks |
| Windows Desktop | Electron shell, preload bridge, packaged dashboard/backend | Local FastAPI process and loopback desktop agent | Windows CI packaging/security checks passed on current HEAD; still require physical Windows startup/tray/shutdown/crash recovery |
| Android AI Assistant | Compose screen wired to VoiceViewModel, speech/TTS adapters and multimodal ViewModel | Pairing voice gateway, chat/companion API and multimodal API services | Android unit/lint CI passed on current HEAD; verify login/pairing, chat, microphone, TTS, upload and lifecycle on device |
| Android Tasks | Compose screen wired to ProactiveAssistantViewModel and ProactiveApiService | Proactive assistant, reminders and workflows | Verify preview/confirm, notification permission, refresh, offline/auth-expiry and Android notification delivery |
| Android Automation | Compose screen wired to AutomationViewModel | Automation schedules, approvals, paired-device state and emergency-stop state | Verify approval, scheduler status, stop behavior, reconnect and failure states |
| Android Pairing / Devices | Discovery, pairing and connected-device screens/ViewModels | Mobile pairing, network discovery and remote-control services | Verify challenge expiry, approval/redeem, revoke, LAN discovery and reconnect on real devices |
| Android Screen Viewing | WebRTC client and connected-device screen | Remote-control signaling / receive-only screen path | Verify real Wi-Fi/NAT behavior, disconnect, consent indicator and emergency stop |
| Android Multimodal | Attachment manager and upload ViewModel wiring | Multimodal upload/extraction service | Verify MIME/size limits, rejected files, upload progress, retry and extracted-content correctness |

## Current-HEAD CI evidence

The main HEAD used for the Phase 38 audit was commit **4ed0445815a8104388a4c9aa1518503ee945419b**.

- Windows Release Pipeline run **48320798399** (run number 54): completed successfully. Its job steps include backend unit/security suites, desktop lifecycle/security tests, Windows NSIS/portable packaging, packaged dashboard/runtime security verification, manifest/signature checks and artifact upload.
- Android Production Release Pipeline run **48320798544** (run number 54): completed successfully. Its job steps include Android debug/release unit tests and lint, release APK/AAB build, signing-mode verification, checksum/manifest generation and artifact upload.

These are CI results for that commit. They do not prove signed production release, physical hardware acceptance, live Gemini connectivity, or public deployment readiness.

## Remaining P0 verification

1. Execute the matrix on physical Windows and Android hardware after product source completion.
2. Add/confirm explicit API contract tests for every screen's success, empty, error, auth-expiry and offline states.
3. Add scheduler reliability tests for timezone/DST, restart recovery, leader election, missed slots and duplicate prevention.
4. Add voice safety tests for ambiguity, denial, explicit confirmation, cancellation, duplicate suppression and Emergency Stop.
5. Verify artifact signatures and release configuration only in the final release phase using owner-managed secrets; never place secrets in source or chat.

## Phase 38 conclusion

Documentation was reconciled against the Phase 37 source audit, the Phase 23 historical claims were marked superseded where contradicted by current source, and both Windows and Android CI workflows for the Phase 37 HEAD were confirmed successful. Product completeness remains **not yet proven** until the remaining integration/security audits and physical-device acceptance are complete.
