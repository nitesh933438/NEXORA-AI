$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$Backend = Join-Path $Root 'backend'
$Frontend = Join-Path $Root 'frontend'
$VenvPython = Join-Path $Backend '.venv\Scripts\python.exe'

if (-not (Test-Path -LiteralPath $VenvPython)) {
    throw "Backend virtual environment missing at '$VenvPython'. Run .\INSTALL-WINDOWS.ps1 first."
}
if (-not (Test-Path -LiteralPath (Join-Path $Backend '.env'))) {
    throw "backend/.env is missing. Run .\INSTALL-WINDOWS.ps1 and set your GEMINI_API_KEY."
}
if (-not (Test-Path -LiteralPath (Join-Path $Frontend 'node_modules'))) {
    throw "Frontend dependencies are missing. Run .\INSTALL-WINDOWS.ps1 first."
}

$BackendPort = '8000'
if ($env:NEXORA_PORT) {
    $BackendPort = $env:NEXORA_PORT.Trim()
} elseif (Test-Path -LiteralPath (Join-Path $Backend '.env')) {
    $PortLine = Get-Content -LiteralPath (Join-Path $Backend '.env') | Where-Object { $_ -match '^\s*NEXORA_PORT\s*=' } | Select-Object -First 1
    if ($PortLine -match '^\s*NEXORA_PORT\s*=\s*([^\r\n#]+)') {
        $ParsedPort = $Matches[1].Trim().Trim('"', "'")
        if ($ParsedPort) { $BackendPort = $ParsedPort }
    }
}

# Start Backend on resolved port (default 8000)
$BackendEscaped = $Backend.Replace("'", "''")
$PythonEscaped = $VenvPython.Replace("'", "''")
$BackendCommand = "Set-Location -LiteralPath '$BackendEscaped'; & '$PythonEscaped' -m uvicorn app.main:app --reload --host 127.0.0.1 --port $BackendPort"

# Start Frontend on port 3000
$FrontendEscaped = $Frontend.Replace("'", "''")
$FrontendCommand = "Set-Location -LiteralPath '$FrontendEscaped'; npm run dev -- --host 127.0.0.1 --port 3000"

Write-Host "Starting NEXORA AI Backend (Port $BackendPort)..." -ForegroundColor Cyan
Start-Process powershell.exe -ArgumentList @('-NoExit', '-ExecutionPolicy', 'Bypass', '-Command', $BackendCommand)
Start-Sleep -Seconds 2

Write-Host "Starting NEXORA AI Frontend (Port 3000)..." -ForegroundColor Cyan
Start-Process powershell.exe -ArgumentList @('-NoExit', '-ExecutionPolicy', 'Bypass', '-Command', $FrontendCommand)
Start-Sleep -Seconds 3

# Open browser tabs
Start-Process "http://127.0.0.1:$BackendPort/health"
Start-Process 'http://127.0.0.1:3000'

Write-Host "`nNEXORA AI services launched successfully!" -ForegroundColor Green
Write-Host "Frontend: http://127.0.0.1:3000" -ForegroundColor White
Write-Host "Backend:  http://127.0.0.1:$BackendPort (Health: /health, Docs: /docs)" -ForegroundColor White
