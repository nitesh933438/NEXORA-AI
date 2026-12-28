$ErrorActionPreference = "Stop"

Write-Host "=== NEXORA AI v1.0.0 — Windows 11 x64 Native Release Builder ===" -ForegroundColor Cyan

$RootDir = Split-Path -Parent $PSScriptRoot
Set-Location $RootDir

Write-Host "[1/6] Installing Python Backend & PyInstaller Dependencies..."
python -m pip install --upgrade pip
pip install -r backend/requirements.txt
pip install pyinstaller

Write-Host "[2/6] Running Backend Unit & Standalone Security Verification Suites..."
$env:PYTHONPATH = "backend"
python -m unittest discover -s tests -p "test_*.py"
python tests/verify_phase_9_1a_standalone.py

Write-Host "[3/6] Compiling Standalone FastAPI Backend (nexora_backend.exe) via PyInstaller..."
Push-Location desktop-app
python build_backend.py --compile
if (!(Test-Path "dist-backend/nexora_backend.exe")) {
    throw "PyInstaller failed to produce desktop-app/dist-backend/nexora_backend.exe"
}
Pop-Location

Write-Host "[4/6] Building Production React/Vite Frontend & Electron TypeScript..."
npm install
Push-Location frontend
npm install
npm run lint
npm run build
Pop-Location

Push-Location desktop-app
npm install
npm run build
npm test
npm run verify-packaging

Write-Host "[5/6] Packaging Windows x64 NSIS Installer & Portable Executable via electron-builder..."
npx electron-builder --win --x64 --publish never
node scripts/verify_packaging_security.mjs --target release-builds/win-unpacked/resources --require-target
Pop-Location

Write-Host "[6/6] Staging Release Artifacts & Generating SHA-256 Manifest..."
New-Item -ItemType Directory -Force -Path "release-artifacts/windows/installer" | Out-Null
New-Item -ItemType Directory -Force -Path "release-artifacts/windows/portable" | Out-Null
New-Item -ItemType Directory -Force -Path "release-artifacts/windows/manifests" | Out-Null

$InstallerSrc = "desktop-app/release-builds/NEXORA-AI-Setup-1.0.0-x64.exe"
$PortableSrc  = "desktop-app/release-builds/NEXORA-AI-Portable-1.0.0-x64.exe"
$InstallerDst = "release-artifacts/windows/installer/NEXORA-AI-Setup-1.0.0-x64.exe"
$PortableDst  = "release-artifacts/windows/portable/NEXORA-AI-Portable-1.0.0-x64.exe"

Copy-Item $InstallerSrc $InstallerDst -Force
Copy-Item $PortableSrc $PortableDst -Force

$Artifacts = @()
foreach ($Target in @(
    @{ path = $InstallerDst; type = "nsis-installer" },
    @{ path = $PortableDst;  type = "portable-executable" }
)) {
    $Item = Get-Item $Target.path
    $Hash = (Get-FileHash $Item.FullName -Algorithm SHA256).Hash.ToLower()
    $Sig  = Get-AuthenticodeSignature $Item.FullName
    "$Hash  $($Item.Name)" | Out-File -FilePath "$($Item.FullName).sha256" -Encoding utf8
    $Artifacts += @{
        filename = $Item.Name
        relative_path = $Target.path
        type = $Target.type
        size_bytes = $Item.Length
        sha256 = $Hash
        signed = ($Sig.Status -eq "Valid")
        signature_status = $Sig.Status.ToString()
    }
}

$Manifest = @{
    product = "NEXORA AI"
    platform = "windows-x64"
    version = "1.0.0"
    timestamp = (Get-Date -Format "yyyy-MM-ddTHH:mm:ssZ")
    artifacts = $Artifacts
}
$Manifest | ConvertTo-Json -Depth 5 | Out-File -FilePath "release-artifacts/windows/manifests/windows-release-manifest.json" -Encoding utf8

Write-Host "SUCCESS: Windows x64 release artifacts staged in release-artifacts/windows/" -ForegroundColor Green
