"""Phase 12D.18 — Secure LAN TLS & Firewall Setup Script for Windows 11 FastAPI.

Automates:
1. Self-signed or local CA TLS certificate generation (cert.pem, key.pem) with SANs for localhost and local LAN IPs.
2. Windows Firewall narrow inbound rule creation for HTTPS traffic (port 8000).
3. Secure Uvicorn TLS execution instructions.
"""

from __future__ import annotations

import argparse
import ipaddress
import os
import subprocess
import sys
from pathlib import Path


def generate_local_tls_cert(cert_dir: Path, ip_hint: str = "192.168.1.150") -> tuple[Path, Path]:
    validated_ip = str(ipaddress.ip_address(ip_hint.strip()))
    cert_dir.mkdir(parents=True, exist_ok=True)
    cert_path = cert_dir / "cert.pem"
    key_path = cert_dir / "key.pem"

    if cert_path.exists() and key_path.exists():
        cert_text = cert_path.read_text(encoding="utf-8", errors="ignore")
        if "PLACEHOLDER_CERT" not in cert_text and cert_path.stat().st_size > 100 and key_path.stat().st_size > 100:
            print(f"Existing TLS certificate found at {cert_path}")
            return cert_path, key_path
        print("Existing TLS certificate appears invalid or placeholder; regenerating...")

    print(f"Generating local TLS certificate for localhost, 127.0.0.1 and LAN IP {validated_ip}...")
    subj = "/CN=NEXORA-AI-Local-LAN/O=NexoraAI/C=US"
    san = f"DNS:localhost,IP:127.0.0.1,IP:{validated_ip}"

    cmd = [
        "openssl",
        "req",
        "-x509",
        "-newkey",
        "rsa:2048",
        "-nodes",
        "-keyout",
        str(key_path),
        "-out",
        str(cert_path),
        "-days",
        "365",
        "-subj",
        subj,
        "-addext",
        f"subjectAltName={san}",
    ]

    try:
        subprocess.run(cmd, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        print(f"Successfully generated TLS certificate: {cert_path} and {key_path}")
    except (subprocess.SubprocessError, FileNotFoundError) as exc:
        print(f"ERROR: OpenSSL TLS certificate generation failed: {exc}", file=sys.stderr)
        print("Install OpenSSL (e.g. via Git for Windows or winget install ShiningLight.OpenSSL.Light) and re-run.", file=sys.stderr)
        raise RuntimeError(f"OpenSSL certificate generation failed: {exc}") from exc

    return cert_path, key_path


def configure_windows_firewall(port: int = 8000) -> None:
    if port == 8765 or port < 1 or port > 65535:
        raise ValueError(f"Refusing to open reserved or invalid port {port} in Windows Firewall.")
    if os.name != "nt":
        print("Skipping Windows Firewall configuration (non-Windows platform).")
        return

    rule_name = f"NEXORA-AI-HTTPS-LAN-{port}"
    print(f"Configuring Windows Firewall narrow inbound rule '{rule_name}' for TCP port {port}...")
    ps_script = (
        f"$name = '{rule_name}'; "
        "if (-not (Get-NetFirewallRule -DisplayName $name -ErrorAction SilentlyContinue)) { "
        f"New-NetFirewallRule -DisplayName $name -Direction Inbound -Protocol TCP -LocalPort {int(port)} "
        "-Action Allow -Profile Domain,Private -Description 'NEXORA AI Secure LAN HTTPS Traffic' | Out-Null; "
        "Write-Host 'Created rule.' } else { Write-Host 'Rule already exists.' }"
    )
    powershell_cmd = ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_script]
    try:
        res = subprocess.run(powershell_cmd, capture_output=True, text=True)
        if res.returncode == 0:
            print(f"Windows Firewall rule '{rule_name}' ready. {res.stdout.strip()}")
        else:
            print(f"Windows Firewall rule output: {res.stdout.strip()} {res.stderr.strip()}")
    except Exception as exc:
        print(f"Failed to configure Windows Firewall automatically: {exc}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="NEXORA Secure LAN TLS & Firewall Setup")
    parser.add_argument("--ip", default="192.168.1.150", help="Local LAN IP address for certificate SAN")
    parser.add_argument("--port", type=int, default=8000, help="HTTPS port (1-65535, excluding reserved 8765)")
    args = parser.parse_args()

    try:
        validated_ip = str(ipaddress.ip_address(args.ip.strip()))
    except ValueError as exc:
        print(f"ERROR: Invalid IP address '{args.ip}': {exc}", file=sys.stderr)
        sys.exit(1)

    if args.port == 8765 or args.port < 1 or args.port > 65535:
        print(f"ERROR: Invalid or reserved port {args.port}. Port 8765 is reserved for the loopback desktop agent.", file=sys.stderr)
        sys.exit(1)

    root = Path(__file__).resolve().parent
    cert_d = root / "certs"
    try:
        generate_local_tls_cert(cert_d, ip_hint=validated_ip)
        configure_windows_firewall(port=args.port)
    except Exception as exc:
        print(f"ERROR: LAN TLS setup failed: {exc}", file=sys.stderr)
        sys.exit(1)
    print("\nNext step to run FastAPI with TLS:")
    print(f"uvicorn app.main:app --host {validated_ip} --port {args.port} --ssl-keyfile certs/key.pem --ssl-certfile certs/cert.pem")

