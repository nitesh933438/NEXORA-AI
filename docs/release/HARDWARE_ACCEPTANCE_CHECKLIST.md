# NEXORA AI — HARDWARE ACCEPTANCE CHECKLIST

**Date:** December 13, 2026  
**Auditor / Engineering Lead:** Principal Systems Engineer  
**Target Hardware:** Physical Windows 11 PC & Physical Android Phone (API 26+)  
**Evaluation Standard:** Zero fabrication, verified physical hardware testing only.  

---

## 1. HARDWARE TESTING STATUS SUMMARY

*Note: Automated unit tests and DSP mock tests pass completely in the Linux CI environment. The items below represent the formal physical device test matrix to be executed when physical hardware is connected.*

| Status Legend | Definition |
| :--- | :--- |
| **PASS** | Formally tested on actual physical hardware with positive evidence. |
| **FAIL** | Tested on physical hardware and produced a blocking defect. |
| **BLOCKED** | Cannot execute due to missing external credential, device connection, or missing hardware. |
| **NOT TESTED** | Hardware test plan prepared; awaiting physical device execution. |

---

## 2. PHYSICAL DEVICE TEST MATRIX

### Section A: Windows 11 Desktop Installation & Host Hardware
| ID | Test Item | Platform | Status | Hardware Evidence / Expected Result |
| :--- | :--- | :--- | :--- | :--- |
| W1 | NSIS Setup installer execution | Windows 11 x64 | **NOT TESTED** | `NEXORA-AI-Setup-1.0.0-x64.exe` installs cleanly to `%LOCALAPPDATA%`, creates Start Menu and Desktop shortcuts. |
| W2 | Standalone Portable executable launch | Windows 11 x64 | **NOT TESTED** | `NEXORA-AI-Portable-1.0.0-x64.exe` launches directly from USB drive without administrator privileges. |
| W3 | Backend process supervision & cleanup | Windows 11 x64 | **NOT TESTED** | Launching Electron spawns `nexora_backend.exe`; quitting Electron terminates the entire process tree without orphan processes. |
| W4 | Windows System Tray integration | Windows 11 x64 | **NOT TESTED** | App minimizes to Windows Notification Area; double-clicking tray icon restores window. |
| W5 | App lifecycle & sleep/resume recovery | Windows 11 x64 | **NOT TESTED** | After PC resumes from sleep, backend reconnects and SQLite database integrity is preserved. |

### Section B: Physical Audio Hardware & Voice Processing
| ID | Test Item | Platform | Status | Hardware Evidence / Expected Result |
| :--- | :--- | :--- | :--- | :--- |
| A1 | Physical microphone input capture | Windows / Android | **NOT TESTED** | User speaks "Hey Nexora"; waveform visualizer animates and transcript is captured. |
| A2 | Physical speaker TTS output | Windows / Android | **NOT TESTED** | Assistant response plays audibly through default audio output device with natural inflection. |
| A3 | Multilingual speech (Hindi / Hinglish / English) | Windows / Android | **NOT TESTED** | Accurate recognition and synthesized pronunciation for: (1) Hindi, (2) Hinglish ("aaj ki briefing batao"), (3) English. |
| A4 | Real-time verbal barge-in interruption | Windows / Android | **NOT TESTED** | User says "Stop" while assistant is actively speaking; playback halts within 250ms and audio focus releases. |
| A5 | Acoustic ambient noise rejection | Windows / Android | **NOT TESTED** | Fan noise, typing, or low ambient background noise does not falsely trigger wake-word or barge-in. |

### Section C: Android Companion Native Hardware & Sensors
| ID | Test Item | Platform | Status | Hardware Evidence / Expected Result |
| :--- | :--- | :--- | :--- | :--- |
| M1 | APK sideload & clean launch | Android 8+ | **NOT TESTED** | `app-release.apk` installs and launches with splash screen and Jetpack Compose theme. |
| M2 | System theme following (Dark / Light) | Android 8+ | **NOT TESTED** | Toggling Android system dark mode updates app UI colors dynamically; manual override persists in settings. |
| M3 | Physical Camera QR barcode scan | Android 8+ | **NOT TESTED** | CameraX preview opens and decodes Windows pairing QR code instantaneously. |
| M4 | Background notification delivery | Android 8+ | **NOT TESTED** | Task reminder notifications appear in Android notification drawer with sound and vibration. |
| M5 | Mobile voice command submission | Android 8+ | **NOT TESTED** | User taps mic on Android companion, speaks command, and command executes on paired Windows PC. |

### Section D: Cross-Device LAN TLS Pairing & Hardware Synchronization
| ID | Test Item | Platform | Status | Hardware Evidence / Expected Result |
| :--- | :--- | :--- | :--- | :--- |
| S1 | Local network discovery (Zeroconf / mDNS) | Windows + Android | **NOT TESTED** | Android discovers Windows desktop endpoint on same Wi-Fi subnet without typing IP. |
| S2 | Mutual TLS handshake on private IP | Windows + Android | **NOT TESTED** | Communication between devices enforces TLS with certificate pinning (`SETUP-LAN-SECURE.bat`). |
| S3 | Desktop user approval gate | Windows + Android | **NOT TESTED** | Android pairing request pops up confirmation on Windows HUD; rejecting blocks device. |
| S4 | Task & reminder synchronization | Windows + Android | **NOT TESTED** | Creating a task on Android reflects on Windows desktop task workspace within 1 second. |
| S5 | Immediate device session revocation | Windows + Android | **NOT TESTED** | Revoking Android device from Windows HUD immediately rejects subsequent Android API requests with HTTP 401/403. |

### Section E: Emergency Stop & Safety Guardrails
| ID | Test Item | Platform | Status | Hardware Evidence / Expected Result |
| :--- | :--- | :--- | :--- | :--- |
| E1 | Global Emergency Stop hotkey | Windows 11 x64 | **NOT TESTED** | Pressing `Ctrl + Shift + Esc` (or clicking top bar red button) halts active automation immediately. |
| E2 | Companion voice automation freeze | Android 8+ | **NOT TESTED** | While Emergency Stop is active, mobile voice commands return HTTP 423 Locked. |
| E3 | Deny-by-default unapproved actions | Windows + Android | **NOT TESTED** | Sensitive system actions require two-step user confirmation on Windows desktop before execution. |

---

## 3. PHYSICAL ACCEPTANCE SIGN-OFF

| Role | Sign-off Status | Date | Notes |
| :--- | :--- | :--- | :--- |
| Lead Windows QA Engineer | **PENDING PHYSICAL LAB TESTING** | — | Awaiting physical Windows 11 test rig. |
| Lead Android QA Engineer | **PENDING PHYSICAL LAB TESTING** | — | Awaiting physical Android test phone. |
| Security Lead | **SOURCE CODE AUDIT PASSED** | 2026-12-13 | Packaging hygiene and zero-credential guarantees verified. |
| Principal Architect | **CONDITIONALLY APPROVED** | 2026-12-13 | Codebase and automated tests approved for hardware handoff. |
