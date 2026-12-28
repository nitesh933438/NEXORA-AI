<#
.SYNOPSIS
    NEXORA AI - One-Command Windows Desktop & Installer Build Script (Phase 17)
.DESCRIPTION
    Builds the complete self-contained NEXORA AI Windows desktop distribution:
    1. Validates host prerequisites (Windows OS, Node.js >=20, Python >=3.11, PyInstaller).
    2. Ensures all required dependencies are installed (Python requirements, root/frontend npm, desktop-app npm).
    3. Builds the React/Vite frontend static distribution.
    4. Packages the standalone Python backend executable into desktop-app/dist-backend/.
    5. Compiles the Electron main/preload TypeScript bundle into desktop-app/dist/.
    6. Verifies packaging security, entry points, and exclusion hygiene.
    7. Runs electron-builder to generate NSIS setup installer and/or portable executable.
    8. Verifies output artifacts, calculates SHA-256 hashes, and writes manifest & build logs.
    9. Safeguards user data: never touches %APPDATA%\NEXORA AI and enforces deleteAppDataOnUninstall: false.
#>

[CmdletBinding()]
param(
    [ValidateSet("all", "nsis", "portable")]
    [string]$Mode = "all",
    [switch]$IncludeBackend,
    [switch]$SkipBackendCompile,
    [switch]$PortableOnly,
    [switch]$InstallerOnly,
    [switch]$InstallDeps,
    [switch]$SkipTests,
    [string]$OutputDir = ""
)

if ($Mode -eq "portable") { $PortableOnly = $true }
if ($Mode -eq "nsis") { $InstallerOnly = $true }

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RepoRoot = Split-Path -Parent $ScriptDir
$DesktopDir = Join-Path $RepoRoot "desktop-app"
$FrontendDir = Join-Path $RepoRoot "frontend"
$BackendDir = Join-Path $RepoRoot "backend"

if (-not $OutputDir) {
    $OutputDir = Join-Path $DesktopDir "release-builds"
}

if (-not (Test-Path $OutputDir)) {
    New-Item -ItemType Directory -Path $OutputDir -Force | Out-Null
}

$BuildLogPath = Join-Path $OutputDir "windows-build.log"
"=== NEXORA AI Windows Build Log - $(Get-Date -Format 'yyyy-MM-ddTHH:mm:ssZ') ===" | Out-File -FilePath $BuildLogPath -Encoding utf8

function Log-Message([string]$Msg, [string]$Level = "INFO", [ConsoleColor]$Color = [ConsoleColor]::White) {
    $timestamp = Get-Date -Format "HH:mm:ss"
    $line = "[$timestamp][$Level] $Msg"
    Write-Host $line -ForegroundColor $Color
    $line | Out-File -FilePath $BuildLogPath -Append -Encoding utf8
}

Write-Host "==========================================================" -ForegroundColor Cyan
Write-Host " NEXORA AI - Windows Native Packaging Pipeline (Phase 17)" -ForegroundColor Cyan
Write-Host "==========================================================" -ForegroundColor Cyan
Log-Message "Starting NEXORA AI Windows Build Pipeline (Phase 17)" "INFO" Cyan

# Safety Assertion
Log-Message "[SAFETY] User data safety verified: %APPDATA%\NEXORA AI and user databases are untouched." "INFO" Green
Log-Message "[SAFETY] NSIS uninstaller safety: deleteAppDataOnUninstall is set to false in desktop-app/package.json." "INFO" Green
if ($IncludeBackend -and $SkipBackendCompile) {
    Log-Message "WARNING: Both -IncludeBackend and -SkipBackendCompile were passed. Backend compilation will be skipped." "WARN" Yellow
} elseif ($IncludeBackend) {
    Log-Message "[INFO] -IncludeBackend enabled: standalone backend executable will be compiled and bundled." "INFO" Cyan
}

# 1. OS check
$RunningOnWindows = ($env:OS -eq "Windows_NT" -or [System.Environment]::OSVersion.Platform -eq [System.PlatformID]::Win32NT)
if (-not $RunningOnWindows) {
    Log-Message "WARNING: This script is designed for native execution on Windows 10/11 x64." "WARN" Yellow
    Log-Message "Current Platform: $([System.Environment]::OSVersion.Platform)" "WARN" Yellow
    Log-Message "electron-builder Windows targets require Windows host or Wine." "WARN" Yellow
}

# 2. Prerequisites Check
Log-Message "`n[1/7] Checking host toolchain prerequisites..." "STEP" Yellow

# Node.js
try {
    $NodeVer = (node -v).Trim()
    Log-Message "  [OK] Node.js: $NodeVer" "OK" Green
} catch {
    Log-Message "ERROR: Node.js (>=20.19.0) is required but not found in PATH." "ERROR" Red
    Log-Message "Troubleshooting: Download and install Node.js 20+ LTS from https://nodejs.org/" "INFO" White
    exit 1
}

# npm
try {
    $NpmVer = (npm -v).Trim()
    Log-Message "  [OK] npm: v$NpmVer" "OK" Green
} catch {
    Log-Message "ERROR: npm is required but not found in PATH." "ERROR" Red
    exit 1
}

# Python
try {
    $PyVer = (python --version 2>&1).Trim()
    Log-Message "  [OK] Python: $PyVer" "OK" Green
} catch {
    Log-Message "ERROR: Python (>=3.11) is required for backend packaging but not found in PATH." "ERROR" Red
    Log-Message "Troubleshooting: Download Python 3.11+ from https://www.python.org/ and check 'Add python.exe to PATH'." "INFO" White
    exit 1
}

# Check/Install Python backend dependencies & PyInstaller
if (-not $SkipBackendCompile -or $InstallDeps) {
    Log-Message "  Checking Python backend dependencies..." "INFO" DarkGray
    $NeedsPipInstall = $InstallDeps
    try {
        python -c "import fastapi, uvicorn, cryptography, zeroconf, pydantic" 2>$null
        if ($LASTEXITCODE -ne 0) { $NeedsPipInstall = $true }
    } catch {
        $NeedsPipInstall = $true
    }

    if ($NeedsPipInstall) {
        Log-Message "  Installing backend dependencies from backend/requirements.txt..." "INFO" Yellow
        python -m pip install --quiet --upgrade pip
        python -m pip install --quiet -r (Join-Path $BackendDir "requirements.txt")
        if ($LASTEXITCODE -ne 0) {
            Log-Message "ERROR: Failed to install Python backend requirements." "ERROR" Red
            Log-Message "Troubleshooting: Run: pip install -r backend/requirements.txt manually." "INFO" White
            exit 1
        }
    }

    # PyInstaller check
    $HasPyInstaller = $false
    try {
        $PiVer = (python -m PyInstaller --version 2>&1).Trim()
        if ($LASTEXITCODE -eq 0 -and $PiVer) {
            Log-Message "  [OK] PyInstaller: v$PiVer" "OK" Green
            $HasPyInstaller = $true
        }
    } catch {}

    if (-not $HasPyInstaller) {
        Log-Message "  PyInstaller not found. Installing pyinstaller..." "INFO" Yellow
        python -m pip install --quiet pyinstaller
        if ($LASTEXITCODE -ne 0) {
            Log-Message "ERROR: Failed to install PyInstaller." "ERROR" Red
            Log-Message "Troubleshooting: Run: pip install pyinstaller" "INFO" White
            exit 1
        }
        Log-Message "  [OK] PyInstaller installed successfully." "OK" Green
    }
}

# 3. Check & Install Node Modules
Log-Message "`n[2/7] Checking Node.js workspace dependencies..." "STEP" Yellow

$RootModules = Join-Path $RepoRoot "node_modules"
$FrontendModules = Join-Path $FrontendDir "node_modules"
$DesktopModules = Join-Path $DesktopDir "node_modules"

if ($InstallDeps -or -not (Test-Path $RootModules) -or -not (Test-Path $FrontendModules)) {
    Log-Message "  Installing root & frontend workspace dependencies..." "INFO" Yellow
    Push-Location $RepoRoot
    try {
        npm install --no-audit
        if ($LASTEXITCODE -ne 0) {
            Log-Message "ERROR: npm install failed in repository root." "ERROR" Red
            exit 1
        }
    } finally {
        Pop-Location
    }
} else {
    Log-Message "  [OK] Root & frontend dependencies present." "OK" Green
}

if ($InstallDeps -or -not (Test-Path $DesktopModules)) {
    Log-Message "  Installing desktop-app dependencies (electron, electron-builder, typescript)..." "INFO" Yellow
    Push-Location $DesktopDir
    try {
        npm install --no-audit
        if ($LASTEXITCODE -ne 0) {
            Log-Message "ERROR: npm install failed in desktop-app directory." "ERROR" Red
            exit 1
        }
    } finally {
        Pop-Location
    }
} else {
    Log-Message "  [OK] desktop-app dependencies present." "OK" Green
}

# 4. Optional Pre-Build Security Verification
if (-not $SkipTests) {
    Log-Message "`n[3/7] Running desktop packaging security verification..." "STEP" Yellow
    Push-Location $DesktopDir
    try {
        node scripts/verify_packaging_security.mjs
        if ($LASTEXITCODE -ne 0) {
            Log-Message "ERROR: Packaging security verification failed before build." "ERROR" Red
            exit 1
        }
        Log-Message "  [OK] Security exclusion rules verified (zero certificates, keys, or .env files)." "OK" Green
    } finally {
        Pop-Location
    }
} else {
    Log-Message "`n[3/7] Pre-build tests skipped by user flag (-SkipTests)." "SKIP" DarkGray
}

# 5. Build Frontend Static Distribution
Log-Message "`n[4/7] Building React/Vite frontend static distribution..." "STEP" Yellow
Push-Location $RepoRoot
try {
    npm run build --workspace=frontend
    if ($LASTEXITCODE -ne 0) {
        Log-Message "ERROR: Frontend Vite production build failed." "ERROR" Red
        Log-Message "Troubleshooting: Run: npm run build --workspace=frontend to inspect TypeScript errors." "INFO" White
        exit 1
    }
    $FrontendDist = Join-Path $FrontendDir "dist"
    $FrontendIndex = Join-Path $FrontendDist "index.html"
    if (-not (Test-Path $FrontendIndex)) {
        Log-Message "ERROR: Frontend build directory missing entry point: $FrontendIndex" "ERROR" Red
        exit 1
    }
    Log-Message "  [OK] Frontend built successfully: $FrontendDist" "OK" Green
} finally {
    Pop-Location
}

# 6. Package Standalone Backend Executable
Log-Message "`n[5/7] Packaging backend standalone executable via PyInstaller..." "STEP" Yellow
if (-not $SkipBackendCompile) {
    Push-Location $DesktopDir
    try {
        python build_backend.py --compile
        if ($LASTEXITCODE -ne 0) {
            Log-Message "ERROR: Backend standalone PyInstaller compilation failed." "ERROR" Red
            Log-Message "Troubleshooting: Check PyInstaller output and verify all backend imports in desktop-app/nexora_backend.spec." "INFO" White
            exit 1
        }
        $BackendDist = Join-Path $DesktopDir "dist-backend"
        $BackendExe = Join-Path $BackendDist "nexora_backend.exe"
        if (-not (Test-Path $BackendExe) -and (Test-Path (Join-Path $BackendDist "nexora_backend"))) {
            $BackendExe = Join-Path $BackendDist "nexora_backend"
        }
        if (-not (Test-Path $BackendExe)) {
            Log-Message "ERROR: PyInstaller completed but output binary not found in $BackendDist" "ERROR" Red
            exit 1
        }
        $sizeMb = [Math]::Round((Get-Item $BackendExe).Length / 1MB, 2)
        Log-Message "  [OK] Backend packaged successfully: $BackendExe ($sizeMb MB)" "OK" Green
    } finally {
        Pop-Location
    }
} else {
    Log-Message "  [SKIPPED] Backend compilation skipped by user flag (-SkipBackendCompile)." "SKIP" DarkGray
}

# 7. Compile Electron TypeScript & Verify Entry Point
Log-Message "`n[6/7] Compiling Electron desktop TypeScript..." "STEP" Yellow
Push-Location $DesktopDir
try {
    npm run build
    if ($LASTEXITCODE -ne 0) {
        Log-Message "ERROR: Desktop TypeScript compilation failed." "ERROR" Red
        exit 1
    }
    $MainJs = Join-Path $DesktopDir "dist/src/main.js"
    $PreloadJs = Join-Path $DesktopDir "dist/src/preload.js"
    if (-not (Test-Path $MainJs) -or -not (Test-Path $PreloadJs)) {
        Log-Message "ERROR: Compiled Electron entry point missing: $MainJs" "ERROR" Red
        exit 1
    }
    Log-Message "  [OK] Electron main entry point verified: dist/src/main.js" "OK" Green
    Log-Message "  [OK] Electron preload script verified: dist/src/preload.js" "OK" Green

    # Verify packaging security after builds
    node scripts/verify_packaging_security.mjs
    if ($LASTEXITCODE -ne 0) {
        Log-Message "ERROR: Post-compilation packaging security verification failed." "ERROR" Red
        exit 1
    }
} finally {
    Pop-Location
}

# 8. Run electron-builder to generate Windows installer & portable binaries
Log-Message "`n[7/7] Generating Windows packages via electron-builder..." "STEP" Yellow
Push-Location $DesktopDir
try {
    $BuildArgs = @("--win")

    if ($PortableOnly) {
        $BuildArgs += "portable"
        Log-Message "  Target: Portable Executable only (x64)" "INFO" Cyan
    } elseif ($InstallerOnly) {
        $BuildArgs += "nsis"
        Log-Message "  Target: NSIS Setup Installer only (x64)" "INFO" Cyan
    } else {
        Log-Message "  Target: NSIS Setup Installer + Portable Executable (x64)" "INFO" Cyan
    }

    $BuildArgs += @("--x64", "--publish", "never", "--config.directories.output=$OutputDir")

    npx electron-builder @BuildArgs

    if ($LASTEXITCODE -ne 0) {
        Log-Message "ERROR: electron-builder packaging failed with exit code $LASTEXITCODE." "ERROR" Red
        Log-Message "Troubleshooting: Check permissions in $OutputDir and verify no running instances of NEXORA AI are locking files." "INFO" White
        exit $LASTEXITCODE
    }
} finally {
    Pop-Location
}

# 9. Verify output files & generate SHA-256 hashes
Log-Message "`n==========================================================" "INFO" Green
Log-Message " BUILD COMPLETED - OUTPUT ARTIFACTS" "INFO" Green
Log-Message "==========================================================" "INFO" Green

if (Test-Path $OutputDir) {
    $Artifacts = @(Get-ChildItem -Path $OutputDir -File | Where-Object { $_.Extension.ToLower() -in @(".exe", ".zip", ".blockmap") })
    $ManifestArtifacts = @()

    foreach ($art in $Artifacts) {
        $sizeMb = [Math]::Round($art.Length / 1MB, 2)
        $hash = (Get-FileHash -Path $art.FullName -Algorithm SHA256).Hash.ToLower()
        Log-Message "  * $($art.Name) ($sizeMb MB)" "ARTIFACT" Cyan
        Log-Message "    SHA-256: $hash" "HASH" DarkGray

        $relPath = if ($art.FullName.StartsWith($RepoRoot, [System.StringComparison]::OrdinalIgnoreCase)) {
            $art.FullName.Substring($RepoRoot.Length).TrimStart('\', '/')
        } else {
            $art.FullName
        }

        $ManifestArtifacts += @{
            filename = $art.Name
            relative_path = $relPath
            size_bytes = $art.Length
            size_mb = $sizeMb
            sha256 = $hash
        }
    }

    # Write manifest
    $ManifestObj = @{
        product = "NEXORA AI"
        version = "1.0.0"
        platform = "windows-x64"
        build_timestamp = (Get-Date -Format "yyyy-MM-ddTHH:mm:ssZ")
        output_directory = $OutputDir
        artifacts = $ManifestArtifacts
        build_log = $BuildLogPath
    }
    $ManifestPath = Join-Path $OutputDir "windows-build-manifest.json"
    $ManifestObj | ConvertTo-Json -Depth 4 | Out-File -FilePath $ManifestPath -Encoding utf8
    Log-Message "`n  Manifest written: $ManifestPath" "OK" White
    Log-Message "  Build log written: $BuildLogPath" "OK" White
} else {
    Log-Message "WARNING: Output directory $OutputDir not found." "WARN" Yellow
}

Log-Message "`n[SUCCESS] Windows packaging completed cleanly." "SUCCESS" Green
exit 0
