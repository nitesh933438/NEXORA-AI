@echo off
REM NEXORA AI - Phase 12D.18 Secure LAN TLS & Firewall Setup Script
echo NEXORA AI - Secure Wireless Setup (Windows CMD)

if "%~1"=="" (
    echo Usage: %~nx0 ^<LAN-IP-ADDRESS^>
    echo Example: %~nx0 192.168.1.150
    exit /b 1
)

python "%~dp0backend\setup_lan_tls.py" --ip "%~1" --port 8000
if errorlevel 1 (
    echo.
    echo [ERROR] Secure LAN TLS setup failed. Review messages above.
    exit /b 1
)
echo.
echo Setup completed. Verify the TLS SHA-256 fingerprint on your Android device before pairing.

