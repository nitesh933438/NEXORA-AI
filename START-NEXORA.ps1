$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Write-Host "NEXORA AI quick start" -ForegroundColor Cyan
Write-Host "Open two PowerShell windows at project root:`n"
$BackendPort = if ($env:NEXORA_PORT) { $env:NEXORA_PORT.Trim() } else { '8000' }
Write-Host "Window 1 (Backend - FastAPI Port $BackendPort):" -ForegroundColor Yellow
Write-Host "  Set-Location '$Root\backend'"
Write-Host '  .\.venv\Scripts\Activate.ps1'
Write-Host "  uvicorn app.main:app --reload --host 127.0.0.1 --port $BackendPort"
Write-Host ""
Write-Host "Window 2 (Frontend - Vite Port 3000):" -ForegroundColor Yellow
Write-Host "  Set-Location '$Root\frontend'"
Write-Host '  npm run dev'
Write-Host "`nOr simply run .\RUN-NEXORA.ps1 from the project root." -ForegroundColor Green
