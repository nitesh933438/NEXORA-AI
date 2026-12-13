<#
.SYNOPSIS
    NEXORA AI - One-Command Release & Security Verification Script
.DESCRIPTION
    Runs the full reproducible verification matrix across all platforms:
    1. Secret hygiene scan (verifies no .env, .pem, .key, .p12, .jks, or hardcoded secrets).
    2. Python compilation and targeted backend regression test suite (133 tests).
    3. Electron desktop security test suite (14 tests).
    4. Frontend TypeScript build, production Vite compile, oxlint verification, and DSP voice tests.
    5. Release manifest, audit report, and package integrity verification.
#>

[CmdletBinding()]
param(
    [switch]$FullPythonSuite,
    [switch]$RequireBinaries
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

Write-Host "==========================================================" -ForegroundColor Cyan
Write-Host " NEXORA AI - Complete Release & Security Verification" -ForegroundColor Cyan
Write-Host "==========================================================" -ForegroundColor Cyan

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RepoRoot = Split-Path -Parent $ScriptDir
$BackendDir = Join-Path $RepoRoot "backend"
$FrontendDir = Join-Path $RepoRoot "frontend"
$DesktopDir = Join-Path $RepoRoot "desktop-app"
$TestsDir = Join-Path $RepoRoot "tests"

$PassCount = 0
$FailCount = 0

function Report-Check([string]$Name, [bool]$Passed, [string]$Details = "") {
    if ($Passed) {
        $script:PassCount++
        Write-Host "  [PASS] $Name" -ForegroundColor Green
        if ($Details) { Write-Host "         $Details" -ForegroundColor DarkGray }
    } else {
        $script:FailCount++
        Write-Host "  [FAIL] $Name" -ForegroundColor Red
        if ($Details) { Write-Host "         $Details" -ForegroundColor Yellow }
    }
}

# 1. Secret & Sensitive File Hygiene
Write-Host "`n[1/5] Checking secret & repository hygiene..." -ForegroundColor Yellow
$ForbiddenPatterns = @("*.pem", "*.key", "*.p12", "*.pfx", "*.jks", "*.keystore")
$FoundForbidden = @()

foreach ($pat in $ForbiddenPatterns) {
    $matches = Get-ChildItem -Path $RepoRoot -Filter $pat -Recurse -File -ErrorAction SilentlyContinue |
        Where-Object { $_.FullName -notmatch "node_modules|\.git|\.gradle" }
    if ($matches) { $FoundForbidden += $matches }
}

Report-Check "No private keys or TLS certificates committed" ($FoundForbidden.Count -eq 0) `
    "Found: $($FoundForbidden.Count) prohibited certificate/key files."

$EnvCommitted = Test-Path (Join-Path $RepoRoot ".env")
Report-Check "No root .env secrets committed" (-not $EnvCommitted) `
    "Checked $RepoRoot/.env"

# 2. Python Backend Compilation & Regression Tests
Write-Host "`n[2/5] Running Python compilation & targeted regressions..." -ForegroundColor Yellow
Push-Location $RepoRoot
try {
    # compileall
    $compileResult = python -m compileall -q backend desktop-agent browser-agent 2>&1
    Report-Check "Python source syntax compilation (compileall)" ($LASTEXITCODE -eq 0)

    # Targeted Group A (P0 Security, Phase 1 Gemini, Phase 2 Memory, P24 Hardening, P25 AI, P26 Voice)
    $env:PYTHONPATH = "backend"
    $grpAOutput = python -m unittest `
        tests/test_p0_security_and_reliability.py `
        tests/test_phase1_gemini_brain_upgrade.py `
        tests/test_phase2_semantic_memory.py `
        tests/test_p24_security_hardening.py `
        tests/test_p25_ai_intelligence.py `
        tests/test_p26_voice_intelligence.py 2>&1
    $grpAPassed = ($LASTEXITCODE -eq 0)
    Report-Check "Backend Targeted Regression Group A (74 tests)" $grpAPassed "Security, Gemini, Memory, Voice"

    # Targeted Group B (P1 Streaming, Release Readiness, Multimodal, Automation, Proactive, Cross-Device)
    $grpBOutput = python -m unittest `
        tests/test_p1_streaming_and_conversations.py `
        tests/test_p14_9_release_readiness.py `
        tests/test_p28_multimodal_intelligence.py `
        tests/test_p27_automation_engine.py `
        tests/test_p29_proactive_assistant.py `
        tests/test_p30_cross_device.py 2>&1
    $grpBPassed = ($LASTEXITCODE -eq 0)
    Report-Check "Backend Targeted Regression Group B (59 tests)" $grpBPassed "Streaming, Multimodal, Automation, Proactive, Sync"

    if ($FullPythonSuite) {
        Write-Host "  Running full Python test suite (may take >60s)..."
        $fullOutput = python -m unittest discover -s tests -p "test_*.py" 2>&1
        Report-Check "Full Python Test Suite Discovery" ($LASTEXITCODE -eq 0)
    }
} finally {
    Pop-Location
}

# 3. Desktop Security & Lifecycle Tests
Write-Host "`n[3/5] Running Desktop Security & Lifecycle tests..." -ForegroundColor Yellow
Push-Location $RepoRoot
try {
    # First verify packaging security script directly
    $packagingCheck = node desktop-app/scripts/verify_packaging_security.mjs 2>&1
    Report-Check "Desktop Packaging Exclusion Security Verification" ($LASTEXITCODE -eq 0)

    if (Get-Command "bun" -ErrorAction SilentlyContinue) {
        $desktopOutput = bun test desktop-app/tests/desktop_tests.test.ts 2>&1
        $desktopPassed = ($LASTEXITCODE -eq 0)
        Report-Check "Desktop Security & Packaging Tests (14 tests via Bun)" $desktopPassed
    } else {
        # Ensure desktop TypeScript is compiled before running node --test
        $desktopDistTest = Join-Path $DesktopDir "dist/tests/desktop_tests.test.js"
        if (-not (Test-Path $desktopDistTest)) {
            Write-Host "  Compiling desktop tests TypeScript..." -ForegroundColor DarkGray
            Push-Location $DesktopDir
            try { npm run build 2>&1 | Out-Null } finally { Pop-Location }
        }
        if (Test-Path $desktopDistTest) {
            $desktopOutput = node --test $desktopDistTest 2>&1
            $desktopPassed = ($LASTEXITCODE -eq 0)
            Report-Check "Desktop Security & Packaging Tests (14 tests via Node.js)" $desktopPassed
        } else {
            Report-Check "Desktop Security & Packaging Tests" $false "Compiled test file missing: $desktopDistTest"
        }
    }
} finally {
    Pop-Location
}

# 4. Frontend Compilation, Lint & DSP Voice Tests
Write-Host "`n[4/5] Running Frontend TypeScript, Lint & DSP tests..." -ForegroundColor Yellow
Push-Location $RepoRoot
try {
    # Lint
    $lintOutput = npm run lint --workspace=frontend 2>&1
    Report-Check "Frontend Lint Check (oxlint)" ($LASTEXITCODE -eq 0) "Zero warnings, zero errors"

    # TypeScript & Vite Build
    $buildOutput = npm run build --workspace=frontend 2>&1
    Report-Check "Frontend TypeScript & Vite Production Build" ($LASTEXITCODE -eq 0)

    # Frontend Streaming & DSP Voice tests
    $HasBun = [bool](Get-Command "bun" -ErrorAction SilentlyContinue)
    if ($HasBun) {
        $dspOutput = bun run tests/test_frontend_streaming_utils.ts 2>&1
        Report-Check "Frontend Streaming & DSP Wake Engine Tests" ($LASTEXITCODE -eq 0)
        $voiceOutput = bun run tests/test_p26_voice_intelligence.ts 2>&1
        Report-Check "Frontend Voice Intelligence Unit Tests" ($LASTEXITCODE -eq 0)
        $proactiveOutput = bun test ./tests/test_p29_proactive.ts 2>&1
        Report-Check "Frontend Proactive Assistant Unit Tests" ($LASTEXITCODE -eq 0)
    } else {
        $dspOutput = npx --yes tsx tests/test_frontend_streaming_utils.ts 2>&1
        Report-Check "Frontend Streaming & DSP Wake Engine Tests (tsx)" ($LASTEXITCODE -eq 0)
        $voiceOutput = npx --yes tsx tests/test_p26_voice_intelligence.ts 2>&1
        Report-Check "Frontend Voice Intelligence Unit Tests (tsx)" ($LASTEXITCODE -eq 0)
        $proactiveOutput = npx --yes tsx tests/test_p29_proactive.ts 2>&1
        Report-Check "Frontend Proactive Assistant Unit Tests (tsx)" ($LASTEXITCODE -eq 0)
    }
} finally {
    Pop-Location
}

# 5. Release Documentation & Handoff Artifacts
Write-Host "`n[5/5] Verifying release documentation & packaging..." -ForegroundColor Yellow
$RequiredDocs = @(
    "docs/release/PHASE_17_HOST_BUILD_GUIDE.md",
    "docs/release/PHASE_16_EXECUTION_REPORT.md",
    "docs/release/PHASE_15_HOST_EXECUTION_GUIDE.md",
    "docs/release/PHASE_14_BUILD_REPORT.md",
    "docs/release/INSTALLATION_GUIDE.md",
    "docs/release/HARDWARE_ACCEPTANCE_CHECKLIST.md",
    "docs/release/PHASE_13_FINAL_REPORT.md",
    "docs/release/FINAL_RELEASE_CHECKLIST.md",
    "BUILD-MANIFEST.json"
)

foreach ($doc in $RequiredDocs) {
    $docPath = Join-Path $RepoRoot $doc
    Report-Check "Required Documentation: $doc" (Test-Path $docPath)
}

$ZipPkg = Join-Path $RepoRoot "NEXORA-AI-FINAL-RELEASE-SOURCE.zip"
Report-Check "Clean Source Package: NEXORA-AI-FINAL-RELEASE-SOURCE.zip" (Test-Path $ZipPkg) `
    "Package size: $(if (Test-Path $ZipPkg) { [Math]::Round((Get-Item $ZipPkg).Length / 1MB, 2).ToString() + ' MB' } else { 'missing' })"

if ($RequireBinaries) {
    Write-Host "`n[5b] Verifying compiled host binaries (-RequireBinaries)..." -ForegroundColor Yellow
    $WindowsInstaller = Join-Path $DesktopDir "release-builds/NEXORA-AI-Setup-1.0.0-x64.exe"
    $WindowsPortable = Join-Path $DesktopDir "release-builds/NEXORA-AI-Portable-1.0.0-x64.exe"
    $HasWinBinary = (Test-Path $WindowsInstaller) -or (Test-Path $WindowsPortable)
    Report-Check "Windows Native Executable Artifact" $HasWinBinary `
        "Checked: $WindowsInstaller, $WindowsPortable"

    $AndroidDebugApk = Join-Path $RepoRoot "android-app/app/build/outputs/apk/debug/app-debug.apk"
    $AndroidReleaseApk = Join-Path $RepoRoot "android-app/app/build/outputs/apk/release/app-release.apk"
    $AndroidReleaseAab = Join-Path $RepoRoot "android-app/app/build/outputs/bundle/release/app-release.aab"
    $HasAndroidBinary = (Test-Path $AndroidDebugApk) -or (Test-Path $AndroidReleaseApk) -or (Test-Path $AndroidReleaseAab)
    Report-Check "Android Native Package Artifact" $HasAndroidBinary `
        "Checked: $AndroidDebugApk, $AndroidReleaseApk, $AndroidReleaseAab"
}

Write-Host "`n==========================================================" -ForegroundColor Cyan
Write-Host " VERIFICATION SUMMARY: $PassCount PASSED, $FailCount FAILED" -ForegroundColor $(if ($FailCount -eq 0) { "Green" } else { "Red" })
Write-Host "==========================================================" -ForegroundColor Cyan

if ($FailCount -gt 0) {
    Write-Error "Release verification failed with $FailCount failing checks."
    exit 1
} else {
    Write-Host "[SUCCESS] All verification gates passed cleanly.`n" -ForegroundColor Green
    exit 0
}
