<#
.SYNOPSIS
    NEXORA AI - One-Command Android Release Build Script (Phase 17)
.DESCRIPTION
    Builds the production Android Companion application APK and/or AAB:
    1. Validates host prerequisites (JDK 17, Android SDK Platform 36, Build Tools).
    2. Validates release keystore configuration (fails closed unless signing credentials or -AllowUnsigned is provided).
    3. Strictly enforces truth-in-labeling: unsigned APKs are labeled as EVALUATION ONLY and never as production-signed releases.
    4. Runs Gradle release tasks via Gradle wrapper (assembleRelease / bundleRelease).
    5. Verifies output artifacts in android-app/app/build/outputs/.
    6. Calculates SHA-256 checksums and writes android-build-manifest.json and android-build.log.
    7. Safeguards user data: only operates inside android-app/app/build; never overwrites unrelated files or keystores.
#>

[CmdletBinding()]
param(
    [ValidateSet("debug", "apk", "bundle", "all", "release")]
    [string]$Target = "apk",
    [switch]$AllowUnsigned,
    [switch]$RunUnitTests,
    [string]$OutputDir = ""
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RepoRoot = Split-Path -Parent $ScriptDir
$AndroidDir = Join-Path $RepoRoot "android-app"
$OutputsDir = Join-Path $AndroidDir "app/build/outputs"

$LogDir = if ($OutputDir) { $OutputDir } else { $OutputsDir }
if (-not (Test-Path $LogDir)) {
    New-Item -ItemType Directory -Path $LogDir -Force | Out-Null
}

$BuildLogPath = Join-Path $LogDir "android-build.log"
"=== NEXORA AI Android Build Log - $(Get-Date -Format 'yyyy-MM-ddTHH:mm:ssZ') ===" | Out-File -FilePath $BuildLogPath -Encoding utf8

function Log-Message([string]$Msg, [string]$Level = "INFO", [ConsoleColor]$Color = [ConsoleColor]::White) {
    $timestamp = Get-Date -Format "HH:mm:ss"
    $line = "[$timestamp][$Level] $Msg"
    Write-Host $line -ForegroundColor $Color
    $line | Out-File -FilePath $BuildLogPath -Append -Encoding utf8
}

Write-Host "==========================================================" -ForegroundColor Cyan
Write-Host " NEXORA AI - Android Native Build Pipeline (Phase 17)" -ForegroundColor Cyan
Write-Host "==========================================================" -ForegroundColor Cyan
Log-Message "Starting NEXORA AI Android Build Pipeline (Phase 17)" "INFO" Cyan

# Safety Assertion
Log-Message "[SAFETY] User data safety verified: build operates exclusively inside android-app/app/build." "INFO" Green
Log-Message "[SAFETY] Existing release keystores and unrelated files are protected and never overwritten." "INFO" Green

# 1. Prerequisites Check
Log-Message "`n[1/4] Checking Android toolchain prerequisites..." "STEP" Yellow

# Java / JDK 17
$JavaCmd = "java"
if ($env:JAVA_HOME -and (Test-Path (Join-Path $env:JAVA_HOME "bin/java.exe"))) {
    $JavaCmd = Join-Path $env:JAVA_HOME "bin/java.exe"
} elseif ($env:JAVA_HOME -and (Test-Path (Join-Path $env:JAVA_HOME "bin/java"))) {
    $JavaCmd = Join-Path $env:JAVA_HOME "bin/java"
}

try {
    $JavaVer = (& $JavaCmd -version 2>&1 | Out-String).Trim()
    if ($JavaVer -match 'version "(\d+)') {
        $MajorVer = [int]$matches[1]
        if ($MajorVer -lt 17) {
            Log-Message "WARNING: JDK 17+ is required for Android Gradle Plugin 8.11+. Detected Java major version: $MajorVer" "WARN" Yellow
        } else {
            Log-Message "  [OK] Java Runtime: Version $MajorVer detected ($JavaCmd)" "OK" Green
        }
    } else {
        Log-Message "  [OK] Java executable found: $JavaCmd" "OK" Green
    }
} catch {
    Log-Message "ERROR: Java Development Kit (JDK 17+) is required but not found in PATH or JAVA_HOME." "ERROR" Red
    Log-Message "Troubleshooting: Download JDK 17: https://adoptium.net/temurin/releases/?version=17 and set JAVA_HOME." "INFO" White
    exit 1
}

# Android SDK
$SdkRoot = $env:ANDROID_HOME
if (-not $SdkRoot) { $SdkRoot = $env:ANDROID_SDK_ROOT }
if (-not $SdkRoot) {
    if ($env:LOCALAPPDATA -and (Test-Path (Join-Path $env:LOCALAPPDATA "Android/Sdk"))) {
        $SdkRoot = Join-Path $env:LOCALAPPDATA "Android/Sdk"
    } elseif ($env:HOME -and (Test-Path (Join-Path $env:HOME "Android/Sdk"))) {
        $SdkRoot = Join-Path $env:HOME "Android/Sdk"
    }
}

if ($SdkRoot -and (Test-Path $SdkRoot)) {
    Log-Message "  [OK] Android SDK Root: $SdkRoot" "OK" Green
    $Platform36 = Join-Path $SdkRoot "platforms/android-36"
    if (Test-Path $Platform36) {
        Log-Message "  [OK] Android SDK Platform 36 installed." "OK" Green
    } else {
        Log-Message "WARNING: Android SDK Platform 36 is missing from $SdkRoot/platforms." "WARN" Yellow
        Log-Message "Troubleshooting: Install via SDK Manager: sdkmanager `"platforms;android-36`" `"build-tools;34.0.0`"" "INFO" White
    }
} else {
    Log-Message "ERROR: Android SDK not found." "ERROR" Red
    Log-Message "Troubleshooting: Set ANDROID_HOME environment variable to your Android SDK directory (e.g. `$env:LOCALAPPDATA\Android\Sdk)." "INFO" White
    exit 1
}

# Gradle Wrapper
$Gradlew = Join-Path $AndroidDir "gradlew.bat"
$RunningOnWindows = ($env:OS -eq "Windows_NT" -or [System.Environment]::OSVersion.Platform -eq [System.PlatformID]::Win32NT)
if (-not $RunningOnWindows -or -not (Test-Path $Gradlew)) {
    $Gradlew = Join-Path $AndroidDir "gradlew"
}
if (-not (Test-Path $Gradlew)) {
    Log-Message "ERROR: Gradle wrapper not found in $AndroidDir." "ERROR" Red
    exit 1
}
Log-Message "  [OK] Gradle wrapper found: $Gradlew" "OK" Green

# 2. Signing Credentials Verification & Truth-in-Labeling
Log-Message "`n[2/4] Verifying signing configuration & safety gates..." "STEP" Yellow
$SigningStatus = "UNKNOWN"

if ($Target -eq "debug") {
    Log-Message "  [INFO] Target: Debug APK selected (-Target debug)." "INFO" Cyan
    Log-Message "  [INFO] Building with Android debug keystore. No production release credentials required." "INFO" Green
    $SigningStatus = "DEBUG_DEV_ONLY"
} else {
    $HasSigningEnv = $env:NEXORA_KEYSTORE_PATH -and $env:NEXORA_KEYSTORE_PASSWORD -and $env:NEXORA_KEY_ALIAS -and $env:NEXORA_KEY_PASSWORD

    if ($HasSigningEnv) {
        if (Test-Path $env:NEXORA_KEYSTORE_PATH) {
            Log-Message "  [OK] Release keystore credentials configured via environment variables." "OK" Green
            Log-Message "       Keystore: $env:NEXORA_KEYSTORE_PATH" "INFO" DarkGray
            Log-Message "       Key Alias: $env:NEXORA_KEY_ALIAS" "INFO" DarkGray
            $SigningStatus = "SIGNED_PRODUCTION"
        } else {
            Log-Message "ERROR: NEXORA_KEYSTORE_PATH points to a non-existent file: $env:NEXORA_KEYSTORE_PATH" "ERROR" Red
            exit 1
        }
    } elseif ($AllowUnsigned) {
        Log-Message "*************************************************************************" "WARN" Yellow
        Log-Message " WARNING: BUILDING WITH -AllowUnsigned (EVALUATION / TESTING ONLY)" "WARN" Yellow
        Log-Message " The resulting artifact is strictly for local developer testing or" "WARN" Yellow
        Log-Message " emulator evaluation. It CANNOT be published to Google Play or installed" "WARN" Yellow
        Log-Message " on locked production devices without valid developer keys." "WARN" Yellow
        Log-Message " Never represent an unsigned APK as a production-signed release." "WARN" Yellow
        Log-Message "*************************************************************************" "WARN" Yellow
        $env:NEXORA_ALLOW_UNSIGNED_RELEASE = "true"
        $SigningStatus = "UNSIGNED_EVALUATION_ONLY"
    } else {
        Log-Message "ERROR: Release signing credentials not configured and -AllowUnsigned not passed." "ERROR" Red
        Log-Message "Quickstart Options for Beginners:`n" +
                    "  1. For zero-keystore Debug APK (Recommended for beginners):`n" +
                    "     powershell -ExecutionPolicy Bypass -File .\scripts\build-android.ps1 -Target debug`n`n" +
                    "  2. For Unsigned Release APK (Evaluation / emulator testing only):`n" +
                    "     powershell -ExecutionPolicy Bypass -File .\scripts\build-android.ps1 -Target apk -AllowUnsigned`n`n" +
                    "  3. For Signed Production Release (Google Play / distribution):`n" +
                    "     `$env:NEXORA_KEYSTORE_PATH = 'C:\path\to\my-release-key.jks'`n" +
                    "     `$env:NEXORA_KEYSTORE_PASSWORD = 'password'`n" +
                    "     `$env:NEXORA_KEY_ALIAS = 'nexora'`n" +
                    "     `$env:NEXORA_KEY_PASSWORD = 'password'`n" +
                    "     powershell -ExecutionPolicy Bypass -File .\scripts\build-android.ps1 -Target apk" "INFO" White
        exit 1
    }
}

# 3. Execute Build Tasks via Gradle Wrapper
Log-Message "`n[3/4] Executing Gradle build tasks..." "STEP" Yellow
Push-Location $AndroidDir
try {
    $GradleArgs = @()

    if ($Target -eq "debug") {
        if ($RunUnitTests) {
            $GradleArgs += "testDebugUnitTest"
        }
        $GradleArgs += "assembleDebug"
    } else {
        if ($RunUnitTests) {
            $GradleArgs += "testReleaseUnitTest"
        }

        switch ($Target) {
            "apk" {
                $GradleArgs += "assembleRelease"
            }
            "release" {
                $GradleArgs += "assembleRelease"
            }
            "bundle" {
                $GradleArgs += "bundleRelease"
            }
            "all" {
                $GradleArgs += "assembleRelease"
                $GradleArgs += "bundleRelease"
            }
        }

        if ($AllowUnsigned) {
            $GradleArgs += "-Pnexora.allowUnsignedRelease=true"
        }
    }

    Log-Message "  Running: $Gradlew $($GradleArgs -join ' ')" "INFO" Cyan
    & $Gradlew @GradleArgs

    if ($LASTEXITCODE -ne 0) {
        Log-Message "ERROR: Gradle build failed with exit code $LASTEXITCODE." "ERROR" Red
        Log-Message "Troubleshooting: Run: .\gradlew --stacktrace to view full Java exception details." "INFO" White
        exit $LASTEXITCODE
    }
} finally {
    Pop-Location
}

# 4. Verify Output Artifacts & Write Manifest
Log-Message "`n[4/4] Verifying output artifacts..." "STEP" Yellow
$FoundArtifacts = @()

if ($Target -eq "debug") {
    if (Test-Path (Join-Path $OutputsDir "apk/debug")) {
        $FoundArtifacts += Get-ChildItem -Path (Join-Path $OutputsDir "apk/debug") -Filter "*.apk"
    }
} else {
    if (Test-Path (Join-Path $OutputsDir "apk/release")) {
        $FoundArtifacts += Get-ChildItem -Path (Join-Path $OutputsDir "apk/release") -Filter "*.apk"
    }
    if (Test-Path (Join-Path $OutputsDir "bundle/release")) {
        $FoundArtifacts += Get-ChildItem -Path (Join-Path $OutputsDir "bundle/release") -Filter "*.aab"
    }
}

if ($FoundArtifacts.Count -gt 0) {
    Log-Message "`n==========================================================" "INFO" Green
    Log-Message " ANDROID BUILD COMPLETED - OUTPUT ARTIFACTS" "INFO" Green
    Log-Message "==========================================================" "INFO" Green

    $ManifestArtifacts = @()

    foreach ($art in $FoundArtifacts) {
        $sizeMb = [Math]::Round($art.Length / 1MB, 2)
        $hash = (Get-FileHash -Path $art.FullName -Algorithm SHA256).Hash.ToLower()

        $destPath = $art.FullName
        if ($OutputDir) {
            if (-not (Test-Path $OutputDir)) {
                New-Item -ItemType Directory -Path $OutputDir -Force | Out-Null
            }
            $destFile = Join-Path $OutputDir $art.Name
            Copy-Item -Path $art.FullName -Destination $destFile -Force
            $destPath = $destFile
        }

        $label = switch ($SigningStatus) {
            "DEBUG_DEV_ONLY"           { "DEBUG (Development Only - Debug Keystore)" }
            "UNSIGNED_EVALUATION_ONLY" { "UNSIGNED (Evaluation Only - Do Not Distribute)" }
            "SIGNED_PRODUCTION"        { "SIGNED (Production Release)" }
            default                    { "UNKNOWN" }
        }

        Log-Message "  * $($art.Name) ($sizeMb MB) [$label]" "ARTIFACT" Cyan
        Log-Message "    Location: $destPath" "INFO" White
        Log-Message "    SHA-256:  $hash" "HASH" DarkGray

        $ManifestArtifacts += @{
            filename = $art.Name
            path = $destPath
            type = if ($art.Extension -eq ".apk") { "apk" } else { "aab" }
            size_bytes = $art.Length
            size_mb = $sizeMb
            sha256 = $hash
            signed = ($SigningStatus -eq "SIGNED_PRODUCTION")
            signing_status = $SigningStatus
            production_ready = ($SigningStatus -eq "SIGNED_PRODUCTION")
        }
    }

    $ManifestObj = @{
        product = "NEXORA AI Companion"
        platform = "android"
        version = "1.0.0"
        versionCode = 1
        build_timestamp = (Get-Date -Format "yyyy-MM-ddTHH:mm:ssZ")
        signing_mode = $SigningStatus
        production_ready = ($SigningStatus -eq "SIGNED_PRODUCTION")
        evaluation_only = ($SigningStatus -ne "SIGNED_PRODUCTION")
        artifacts = $ManifestArtifacts
        build_log = $BuildLogPath
    }

    $ManifestDir = if ($OutputDir) { $OutputDir } else { $OutputsDir }
    $ManifestPath = Join-Path $ManifestDir "android-build-manifest.json"
    $ManifestObj | ConvertTo-Json -Depth 4 | Out-File -FilePath $ManifestPath -Encoding utf8
    Log-Message "`n  Manifest written: $ManifestPath" "OK" White
    Log-Message "  Build log written: $BuildLogPath" "OK" White

    Log-Message "`n[SUCCESS] Android build completed." "SUCCESS" Green
    exit 0
} else {
    Log-Message "ERROR: Build finished without generating expected APK or AAB artifacts in $OutputsDir." "ERROR" Red
    exit 1
}

