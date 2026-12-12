$ErrorActionPreference = 'Continue'
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$Backend = Join-Path $Root 'backend'
$Frontend = Join-Path $Root 'frontend'
$VenvPython = Join-Path $Backend '.venv\Scripts\python.exe'
$Failed = $false
function Check-Item($Label, $Ok, $Hint = '') {
    if ($Ok) { Write-Host "[PASS] $Label" -ForegroundColor Green }
    else { Write-Host "[FAIL] $Label $Hint" -ForegroundColor Red; $script:Failed = $true }
}
Write-Host "`nNEXORA AI - Local readiness check" -ForegroundColor Cyan
Check-Item 'Project files' ((Test-Path (Join-Path $Backend 'app\main.py')) -and (Test-Path (Join-Path $Frontend 'package.json')))
Check-Item 'Python launcher' ((Get-Command py -ErrorAction SilentlyContinue) -or (Get-Command python -ErrorAction SilentlyContinue))
Check-Item 'Node.js' (Get-Command node -ErrorAction SilentlyContinue)
Check-Item 'npm' (Get-Command npm -ErrorAction SilentlyContinue)
Check-Item 'Backend virtual environment' (Test-Path $VenvPython) 'Run .\INSTALL-WINDOWS.ps1'
$EnvFile = Join-Path $Backend '.env'
$KeyConfigured = $false
if (Test-Path $EnvFile) {
    $KeyLine = Get-Content $EnvFile | Where-Object { $_ -match '^\s*GEMINI_API_KEY\s*=' } | Select-Object -First 1
    if ($KeyLine -and $KeyLine -notmatch 'YOUR_|PASTE_') { $KeyConfigured = $true }
}
Check-Item 'Gemini API key configured in backend/.env' $KeyConfigured 'Add a new key locally; never paste it into chat.'
if (Test-Path $VenvPython) {
    & $VenvPython -m compileall -q (Join-Path $Backend 'app')
    Check-Item 'Backend Python syntax' ($LASTEXITCODE -eq 0)
    & $VenvPython -m pip show fastapi *> $null
    Check-Item 'FastAPI installed' ($LASTEXITCODE -eq 0)
    & $VenvPython -m pip show google-genai *> $null
    Check-Item 'Google GenAI SDK installed' ($LASTEXITCODE -eq 0)
}
$NodeModules = Join-Path $Frontend 'node_modules'
$RootNodeModules = Join-Path $Root 'node_modules'
$HasVite = (Test-Path (Join-Path $NodeModules '.bin\vite.cmd')) -or (Test-Path (Join-Path $NodeModules 'vite')) -or (Test-Path (Join-Path $RootNodeModules '.bin\vite.cmd'))
Check-Item 'Frontend dependencies installed' $HasVite 'Run .\INSTALL-WINDOWS.ps1'
if ($HasVite) {
    Push-Location $Frontend
    npm run build
    Check-Item 'Frontend production build' ($LASTEXITCODE -eq 0)
    Pop-Location
}
Write-Host ''
if ($Failed) { Write-Host 'Readiness check has failures. Fix them before calling this a complete installation.' -ForegroundColor Yellow; exit 1 }
Write-Host 'Local checks passed. Live Gemini and physical device tests must still be performed.' -ForegroundColor Green
