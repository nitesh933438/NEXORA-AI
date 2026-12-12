# NEXORA AI — Remaining External Requirements

**Updated:** 2026-12-13

1. **Gemini runtime credential:** Provision a valid `GEMINI_API_KEY` only in the backend host's secure environment. Never place it in frontend source, ZIP files, screenshots, or chat. Default model is now `gemini-4-hydrogen`; active fallbacks are configured in the backend template.
2. **Frontend build environment:** Install Node dependencies in a host with npm registry access, then run TypeScript build, Vite production build, and lint.
3. **Android release environment:** Install Android SDK Platform 36 and JDK 17/compatible toolchain, run Gradle checks and tests, then use the owner's private signing keystore to create and verify signed APK/AAB.
4. **Windows release environment:** Build installer/portable artifacts on a Windows runner; verify Electron packaging and test on a physical Windows 11 device.
5. **Physical hardware:** Pair an Android phone and Windows host over the intended trusted LAN/TLS flow; test microphone/screen permissions, reconnect, revocation, and Emergency Stop.
6. **Google OAuth:** Gmail/Calendar connectors are not implemented in this source snapshot. If required, implement provider adapters and register OAuth client credentials, scopes, consent and token encryption.
7. **Full test suite:** Re-run all 347 collected Python tests in a runtime with sufficient execution time; current evidence covers targeted groups only.
8. **GitHub remote:** Verify latest commit and uploaded ZIP using an authenticated Git checkout; archive-only inspection cannot prove remote push state.
9. **Production operations:** Configure production secrets, HTTPS, allowed origins, monitoring, backups, restore drills, incident response and an independent security review.
