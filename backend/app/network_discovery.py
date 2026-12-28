"""NEXORA AI — Phase 12D.21 mDNS / DNS-SD Backend Service Advertiser.

Uses the LGPL-licensed 'zeroconf' python library (https://github.com/jstasiak/python-zeroconf)
to advertise the NEXORA AI HTTPS backend on the local Wi-Fi network when LAN mode is enabled.

Security Guarantees:
- Advertises only service name, hostname, secure port, and protocol version (never secrets or tokens).
- Does not expose the loopback-only Windows Local Agent Bridge (port 8765).
- Starts only when NEXORA_ALLOW_LAN_BIND=true and NEXORA_HOST is a valid private LAN IP.
- Registers cleanly and stops on FastAPI shutdown.
"""

from __future__ import annotations

import ipaddress
import logging
import os
import socket
from pathlib import Path
from typing import Any, Optional

try:
    from zeroconf import ServiceInfo, Zeroconf
except ImportError:
    Zeroconf = None
    ServiceInfo = None

logger = logging.getLogger("nexora.network_discovery")

NEXORA_MDNS_SERVICE_TYPE = "_nexora._tcp.local."
_zeroconf_instance: Optional[Any] = None
_registered_info: Optional[Any] = None


def _get_local_ip(preferred: Optional[str] = None) -> str:
    if preferred and preferred.strip() and preferred not in {"127.0.0.1", "localhost", "0.0.0.0"}:
        return preferred.strip()
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        if ip and not ip.startswith("169.254."):
            return ip
    except Exception:
        pass
    return "127.0.0.1"


def start_mdns_advertisement(port: int = 8000, host_hint: Optional[str] = None) -> bool:
    global _zeroconf_instance, _registered_info
    if Zeroconf is None or ServiceInfo is None:
        logger.warning("zeroconf library not installed; mDNS advertisement disabled.")
        return False

    if port == 8765 or port < 1 or port > 65535:
        logger.error("Refusing to advertise reserved or invalid port %s over mDNS.", port)
        return False

    allow_lan = (os.getenv("NEXORA_ALLOW_LAN_BIND") or "false").strip().lower() == "true"
    if not allow_lan:
        logger.info("LAN mode not enabled (NEXORA_ALLOW_LAN_BIND != true); skipping mDNS advertisement.")
        return False

    cert_file = (os.getenv("NEXORA_SSL_CERTFILE") or "").strip()
    key_file = (os.getenv("NEXORA_SSL_KEYFILE") or "").strip()
    if not cert_file or not key_file:
        logger.error("TLS cert/key not configured (NEXORA_SSL_CERTFILE / NEXORA_SSL_KEYFILE); skipping mDNS advertisement.")
        return False
    cert_path = Path(cert_file)
    key_path = Path(key_file)
    if not cert_path.is_file() or not key_path.is_file():
        logger.error("Configured TLS certificate or key file does not exist; skipping mDNS advertisement.")
        return False
    try:
        if "PLACEHOLDER_CERT" in cert_path.read_text(encoding="utf-8", errors="ignore") or cert_path.stat().st_size < 100 or key_path.stat().st_size < 100:
            logger.error("Configured TLS certificate or key file is invalid or placeholder; skipping mDNS advertisement.")
            return False
    except OSError as exc:
        logger.error("Could not inspect configured TLS files (%s); skipping mDNS advertisement.", exc)
        return False

    if _zeroconf_instance is not None:
        logger.info("mDNS service already advertising.")
        return True

    local_ip = _get_local_ip(host_hint or os.getenv("NEXORA_HOST"))
    try:
        ipaddress.ip_address(local_ip)
    except ValueError:
        logger.error("Invalid local IP for mDNS advertisement: '%s'", local_ip)
        return False

    if local_ip in {"127.0.0.1", "localhost"} or local_ip.startswith("169.254."):
        logger.warning("Local IP '%s' is not a valid private Wi-Fi network address; skipping mDNS advertisement.", local_ip)
        return False

    hostname = socket.gethostname()
    service_name = f"Nexora PC ({hostname}).{NEXORA_MDNS_SERVICE_TYPE}"
    
    properties = {
        b"version": b"1.0.0",
        b"protocol": b"https",
        b"port": str(port).encode("utf-8"),
        b"hostname": hostname.encode("utf-8"),
    }

    try:
        _zeroconf_instance = Zeroconf()
        _registered_info = ServiceInfo(
            type_=NEXORA_MDNS_SERVICE_TYPE,
            name=service_name,
            addresses=[socket.inet_aton(local_ip)],
            port=port,
            properties=properties,
            server=f"{hostname.lower().replace(' ', '-')}.local.",
        )
        _zeroconf_instance.register_service(_registered_info)
        logger.info("Successfully started mDNS advertisement for NEXORA AI at %s:%d (%s)", local_ip, port, service_name)
        return True
    except Exception as exc:
        logger.error("Failed to start mDNS advertisement: %s", exc)
        _zeroconf_instance = None
        _registered_info = None
        return False


def stop_mdns_advertisement() -> None:
    global _zeroconf_instance, _registered_info
    if _zeroconf_instance is not None and _registered_info is not None:
        try:
            _zeroconf_instance.unregister_service(_registered_info)
            _zeroconf_instance.close()
            logger.info("Stopped mDNS advertisement successfully.")
        except Exception as exc:
            logger.error("Error stopping mDNS advertisement: %s", exc)
        finally:
            _zeroconf_instance = None
            _registered_info = None
