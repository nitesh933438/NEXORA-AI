# Android 16 / API 36 migration

This source snapshot upgrades the Android app build baseline to:

- `compileSdk = 36` and `targetSdk = 36`.
- Android Gradle Plugin `8.11.1` (supports API 36).
- Gradle Wrapper `8.13` (required by AGP 8.11).
- Kotlin Gradle Plugin and Compose compiler plugin `2.2.20`.
- JDK 17 remains the required toolchain.

The Compose compiler is now configured through the Kotlin Compose Gradle plugin rather than the Kotlin 1.9-era `kotlinCompilerExtensionVersion` setting.

`MainActivity` opts into edge-to-edge, and the app theme preserves transparent system bars while adapting status/navigation icon contrast. Material 3 `Scaffold` is used by the app's main screens and provides safe drawing insets to their content.

## Verification status

The source configuration has been updated coherently using the official AGP/API-level and Kotlin/AGP/Gradle compatibility tables. Both Android release workflows now explicitly install Android SDK Platform 36 and Build Tools 35.0.0 before invoking Gradle. A clean Android Gradle build, lint, emulator run, and physical-device acceptance must still be run on a machine with Android SDK Platform 36 and JDK 17. This source edit is not a claim that those build/runtime checks passed.
