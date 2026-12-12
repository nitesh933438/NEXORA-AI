# NEXORA AI — Voice Control Capabilities

## Available in source

- Browser microphone input through supported browser speech recognition APIs.
- Browser speech synthesis for assistant responses.
- Push-to-talk, auto-send, hands-free settings and voice conversation state management.
- Android voice UI/ViewModel integration with Android SpeechRecognizer and TextToSpeech adapters; microphone permission lifecycle is represented in the Android UI.
- Backend companion voice-command endpoint for scoped, transcribed command handling.
- Deterministic local navigation for the exact phrases listed below.
- Acoustic wake-word DSP prototype, explicitly not a trained neural keyword-spotting model.

**Validation boundary:** Android and Windows audio behavior still requires physical-device testing. Browser/OS language support, microphone permission, background behavior and TTS voice availability vary by platform.

## Local navigation phrases

| Destination | Accepted phrases |
|---|---|
| Overview | open dashboard, dashboard kholo, overview kholo, home kholo |
| Daily Assistant | open daily assistant, daily assistant kholo, briefing kholo |
| AI Chat | open chat, open ai chat, chat kholo, ai chat kholo |
| Tasks & Workflows | open tasks, tasks kholo, open projects, projects kholo, workflows kholo |
| Voice Assistant | open voice assistant, voice assistant kholo, voice mode kholo |
| My Devices | open devices, devices kholo, my devices kholo, device manager kholo |
| Automation | open automation, automation kholo |
| Developer Mode | open developer mode, developer mode kholo, developer kholo |
| Memory | open memory, memory kholo, memories kholo |
| Settings | open settings, settings kholo, setting kholo |

These phrases are exact matches after lowercasing and basic punctuation/whitespace normalization. They are not general natural-language understanding.

## Action boundaries

- Voice intent coverage is allowlisted; do not claim arbitrary PC control.
- Launching/closing apps, mouse/keyboard injection, file operations, power actions and arbitrary browser/workflow execution must not be inferred from a conversational response.
- Remote input and sensitive device operations remain scoped and consent-gated.
- Require explicit confirmation for sensitive/destructive actions, record an audit event, support cancellation and report actual success/failure.
- Emergency Stop must block action dispatch immediately.

## Remaining validation

- Verify microphone permission denial/recovery, interruption/barge-in and TTS lifecycle on physical Android and Windows devices.
- Verify Hindi, English and Hinglish recognition quality across supported OS/browser versions.
- Verify Android app background/foreground transitions and audio focus behavior.
- Verify cancellation and Emergency Stop under active/queued voice workflows.
