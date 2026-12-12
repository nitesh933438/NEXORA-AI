@echo off
REM NEXORA AI - Phase 12D.18 Secure LAN TLS & Firewall Setup Script
echo NEXORA AI - Secure Wireless Setup (Windows PowerShell / CMD)

python setup_lan_tls.py --ip %1 --port 8000
echo.
echo Setup completed. Ensure your Android device trusts the local certificate or CA.
