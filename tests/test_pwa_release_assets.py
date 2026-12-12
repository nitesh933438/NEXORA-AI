import json
import struct
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PUBLIC = ROOT / "frontend" / "public"


def test_pwa_manifest_is_valid_and_has_required_install_metadata():
    manifest = json.loads((PUBLIC / "manifest.webmanifest").read_text(encoding="utf-8"))
    assert manifest["name"].startswith("NEXORA AI")
    assert manifest["display"] == "standalone"
    assert manifest["start_url"] == "/"
    assert manifest["theme_color"] == "#071326"
    assert {icon["sizes"] for icon in manifest["icons"]} >= {"192x192", "512x512"}


def test_all_manifest_icons_exist_and_match_declared_dimensions():
    manifest = json.loads((PUBLIC / "manifest.webmanifest").read_text(encoding="utf-8"))
    for icon in manifest["icons"]:
        path = PUBLIC / icon["src"].lstrip("/")
        assert path.is_file()
        header = path.read_bytes()[:24]
        assert header[:8] == bytes([137, 80, 78, 71, 13, 10, 26, 10])
        width, height = struct.unpack(">II", header[16:24])
        expected = int(icon["sizes"].split("x")[0])
        assert (width, height) == (expected, expected)


def test_service_worker_does_not_cache_api_or_mutating_requests():
    worker = (PUBLIC / "sw.js").read_text(encoding="utf-8")
    assert 'if (request.method !== "GET") return;' in worker
    assert 'url.pathname.startsWith("/api/")' in worker
    assert "caches.match(request)" in worker


def test_production_service_worker_registration_is_guarded():
    source = (ROOT / "frontend" / "src" / "main.tsx").read_text(encoding="utf-8")
    assert "import.meta.env.PROD" in source
    assert "navigator.serviceWorker.register('/sw.js')" in source


class TestPwaReleaseAssets(unittest.TestCase):
    def test_pwa_manifest_is_valid_and_has_required_install_metadata(self):
        test_pwa_manifest_is_valid_and_has_required_install_metadata()

    def test_all_manifest_icons_exist_and_match_declared_dimensions(self):
        test_all_manifest_icons_exist_and_match_declared_dimensions()

    def test_service_worker_does_not_cache_api_or_mutating_requests(self):
        test_service_worker_does_not_cache_api_or_mutating_requests()

    def test_production_service_worker_registration_is_guarded(self):
        test_production_service_worker_registration_is_guarded()


if __name__ == "__main__":
    unittest.main()
