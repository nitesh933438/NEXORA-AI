$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$Backend = Join-Path $Root 'backend'
$Frontend = Join-Path $Root 'frontend'

Write-Host "`nNEXORA AI - Windows setup" -ForegroundColor Cyan
Write-Host "Project root: $Root" -ForegroundColor DarkGray

# 1. Pre-flight tool validation with clear errors
$Python = if (Get-Command py -ErrorAction SilentlyContinue) { 'py' } elseif (Get-Command python -ErrorAction SilentlyContinue) { 'python' } else { $null }
if (-not $Python) {
    throw 'Python not found. Please install Python 3.11+ from https://www.python.org/ and enable "Add python.exe to PATH".'
}

# Verify Python version >= 3.11
$PyVerOk = & $Python -c "import sys; exit(0 if sys.version_info >= (3, 11) else 1)"
if ($LASTEXITCODE -ne 0) {
    throw 'Python 3.11 or newer is required. Please install or switch to Python 3.11+.'
}

if (-not (Get-Command node -ErrorAction SilentlyContinue)) {
    throw 'Node.js not found. Please install Node.js LTS (v20+ or v22+) from https://nodejs.org/.'
}
if (-not (Get-Command npm -ErrorAction SilentlyContinue)) {
    throw 'npm not found. Please ensure npm is installed and added to PATH.'
}

# 2. Virtual environment setup
$VenvDir = Join-Path $Backend '.venv'
$VenvPython = Join-Path $VenvDir 'Scripts\python.exe'
if (-not (Test-Path -LiteralPath $VenvPython)) {
    Write-Host '[1/4] Creating backend virtual environment...' -ForegroundColor Yellow
    if ($Python -eq 'py') {
        & py -3 -m venv "$VenvDir"
    } else {
        & python -m venv "$VenvDir"
    }
} else {
    Write-Host '[1/4] Existing backend virtual environment found.' -ForegroundColor Green
}

# 3. Backend package installation
Write-Host '[2/4] Installing backend dependencies...' -ForegroundColor Yellow
& "$VenvPython" -m pip install --upgrade pip --quiet
& "$VenvPython" -m pip install -r (Join-Path $Backend 'requirements.txt')

# 4. Safe environment configuration (preserve existing .env files)
$BackendEnv = Join-Path $Backend '.env'
$BackendEnvTemplate = Join-Path $Backend '.env.example'
$RootEnvTemplate = Join-Path $Root '.env.example'
if (-not (Test-Path -LiteralPath $BackendEnv)) {
    if (Test-Path -LiteralPath $BackendEnvTemplate) {
        Copy-Item -LiteralPath $BackendEnvTemplate -Destination $BackendEnv
    } elseif (Test-Path -LiteralPath $RootEnvTemplate) {
        Copy-Item -LiteralPath $RootEnvTemplate -Destination $BackendEnv
    }
    Write-Host '[3/4] Created backend/.env from template.' -ForegroundColor Yellow
    Write-Host 'Open backend/.env and add your Gemini API key to GEMINI_API_KEY.' -ForegroundColor Yellow
} else {
    Write-Host '[3/4] Existing backend/.env preserved.' -ForegroundColor Green
}

$FrontendEnv = Join-Path $Frontend '.env'
$FrontendEnvTemplate = Join-Path $Frontend '.env.example'
if (-not (Test-Path -LiteralPath $FrontendEnv)) {
    if (Test-Path -LiteralPath $FrontendEnvTemplate) {
        Copy-Item -LiteralPath $FrontendEnvTemplate -Destination $FrontendEnv
    }
}

# 5. Frontend package installation
Write-Host '[4/4] Installing frontend dependencies...' -ForegroundColor Yellow
Push-Location -LiteralPath $Frontend
try {
    if (Test-Path 'package-lock.json') {
        npm ci
    } else {
        npm install
    }
} finally {
    Pop-Location
}

Write-Host "`nSetup complete!" -ForegroundColor Green
Write-Host 'Next steps:' -ForegroundColor Cyan
Write-Host '  1. Edit backend/.env and set GEMINI_API_KEY=your_key_here'
Write-Host '  2. Run .\RUN-NEXORA.ps1 to start NEXORA AI'
