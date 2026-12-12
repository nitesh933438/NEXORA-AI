# NEXORA AI — Phase 38: Production Signing & Physical Device Acceptance Runbook

**Baseline commit audited:** `a8537a9dab5faacac5fd0de892c26a5080a5b823`  
**Scope:** Owner-operated signing setup and hands-on device acceptance. This document does not contain signing credentials.

## 1. Current verified baseline

- Windows Release Pipeline: run [48242580934](https://github.com/nitesh933438/NEXORA-AI/actions/runs/48242580934) — success.
- Android Production Release Pipeline: run [48242580888](https://github.com/nitesh933438/NEXORA-AI/actions/runs/48242580888) — success.
- Both runs target commit `a8537a9dab5faacac5fd0de892c26a5080a5b823`.
- Windows artifact: `nexora-windows-x64-release-artifacts`, artifact ID `16254952655`.
- Android artifact: `nexora-android-production-release`, artifact ID `16255077493`.

These are CI artifacts. They are not yet a signed, device-accepted, published production release.

## 2. Android production signing — owner action required

The workflow reads these repository Actions secrets:

| Secret name | Expected value |
|---|---|
| `NEXORA_KEYSTORE_BASE64` | Base64 encoding of the Android upload/release keystore file |
| `NEXORA_KEYSTORE_PASSWORD` | Keystore password |
| `NEXORA_KEY_ALIAS` | Key alias inside the keystore |
| `NEXORA_KEY_PASSWORD` | Private-key password |

Owner procedure:
1. Create or select the permanent production signing key under the organization's documented key-custody policy.
2. Back up the keystore securely offline; restrict access and document recovery ownership.
3. Add the four values under GitHub repository **Settings → Secrets and variables → Actions → New repository secret**.
4. Never commit the keystore, passwords, base64 material, or local signing configuration.
5. Run **Android Production Release Pipeline** using **Run workflow** and leave `allow_unsigned_release=false`.
6. Confirm the signing verification step succeeds and the manifest reports `release_signed: true`.
7. Verify the APK with Android `apksigner verify --verbose --print-certs`; verify the AAB with `jarsigner -verify -verbose -certs`. Record certificate SHA-256 fingerprints in the controlled release record.
8. Retain the R8 mapping file securely with the exact release build.

The current workflow intentionally produces explicitly labeled unsigned artifacts on push when signing secrets are absent. That green verification build is not a signed production deliverable.

## 3. Windows Authenticode signing — owner action required

The Windows workflow reads:
- `WIN_CSC_LINK`: secure URL or supported electron-builder certificate reference for the code-signing certificate.
- `WIN_CSC_KEY_PASSWORD`: certificate private-key password.

Owner procedure:
1. Obtain a trusted code-signing certificate appropriate for the publisher identity and deployment model.
2. Store the certificate reference and password as repository Actions secrets; do not commit certificate files or passwords.
3. Trigger **Windows Release Pipeline**.
4. Confirm the installer and portable executable both report Authenticode status `Valid` in `windows-release-manifest.json`.
5. Verify publisher/subject, certificate chain, timestamp, and SHA-256 hashes on a clean Windows machine.
6. Reject the release if signing was skipped, the signature is invalid, or publisher identity is unexpected.

The current workflow treats signing as optional for CI packaging. Its successful build alone does not prove the outputs are signed.

## 4. Physical Windows acceptance checklist

Run on a clean supported Windows 10/11 x64 machine (not only the CI runner):
- [ ] Download artifact and verify SHA-256 against manifest/checksum.
- [ ] Verify Authenticode signature and publisher after signed build is available.
- [ ] Install using NSIS; launch app; verify first-run experience.
- [ ] Confirm backend starts, health/diagnostics are accurate, and logs contain no secrets.
- [ ] Sign in/out; expire/revoke credentials; verify re-authentication.
- [ ] Pair Android device; verify device revocation is enforced server-side.
- [ ] Exercise voice input/output, Hindi and English, wake word, and permission denial.
- [ ] Exercise automation approval boundaries and emergency stop.
- [ ] Exercise reconnect after Wi-Fi loss, app restart, and PC reboot.
- [ ] Uninstall; verify expected cleanup and no unexpected persistence.

## 5. Physical Android acceptance checklist

Use a real supported Android device:
- [ ] Install the signed release APK; verify package ID `com.nexora.ai`, version and signing certificate.
- [ ] Install/update behavior and app launch.
- [ ] Grant/deny microphone, camera, notifications and nearby-device permissions; verify graceful denial.
- [ ] Pair via QR and Wi-Fi discovery; verify TLS/pinning and server-side revoke.
- [ ] Hindi/English speech recognition and TTS; wake-word behavior within documented platform limits.
- [ ] Background/foreground transitions, battery restrictions and process recreation.
- [ ] Cross-device state sync and reconnect after network interruption.
- [ ] WebRTC session only after explicit consent; verify stop/revoke terminates session.
- [ ] Emergency stop blocks further protected actions.
- [ ] Upgrade from previous supported build and uninstall/reinstall behavior.
- [ ] Confirm no credentials or sensitive content leak into logs.

## 6. Cross-device acceptance

- [ ] Pair one Windows PC and one Android device to the same account.
- [ ] Verify commands and state updates are authorized, scoped and auditable.
- [ ] Disconnect either endpoint and verify bounded retry/recovery.
- [ ] Revoke a paired device and confirm it cannot reconnect using old credentials.
- [ ] Confirm WebRTC media permissions are explicit and revocable.
- [ ] Verify duplicate/replayed requests do not execute protected actions twice.

## 7. Release evidence to retain

For each release candidate, archive:
- Git commit SHA and both workflow run URLs.
- Exact artifact ZIPs, artifact IDs, SHA-256 values and generated manifests.
- Android signing certificate fingerprint and verification output.
- Windows Authenticode signer, chain, timestamp and verification output.
- Device model, OS version, test date, tester, pass/fail, and sanitized logs.
- Known limitations and explicit release approval.

## 8. Go/no-go criteria

**GO only when all are true:**
1. Both platform pipelines pass on the same release commit.
2. Android APK/AAB are signed with the approved production key and cryptographically verified.
3. Windows installer and portable executable have valid trusted Authenticode signatures.
4. Checksums match the downloaded binaries and manifests.
5. Critical physical-device and cross-device acceptance tests pass.
6. No unresolved critical/high security or data-loss defect remains.
7. Release owner explicitly approves publication.

Until then the status remains **CI verified / production release pending**.

## 9. Security boundary

Do not paste private keys, keystore files, passwords, certificate exports, or base64-encoded private material into chat, issues, commits, or logs. The release owner must configure them directly as GitHub Actions secrets and maintain secure offline backups.