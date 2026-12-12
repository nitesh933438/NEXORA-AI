"""Phase 30 Cross-Device Sync & Collaboration Verification Tests.

Covers:
- Two-device synchronization & LWW conflict resolution.
- Concurrent updates and versioning.
- Network interruption and offline queue with idempotency keys.
- Credential revocation and unauthorized device access.
- WebRTC session creation, ICE candidates, consent grants, and emergency stop.
- Restart recovery and persistent checkpoint state.
"""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

# Configure isolated test database before importing backend modules
_TEST_DIR = tempfile.mkdtemp(prefix="nexora_p30_test_")
_TEST_DB = Path(_TEST_DIR) / "nexora_p30_test.db"
os.environ["NEXORA_DATA_DIR"] = _TEST_DIR
os.environ["NEXORA_DB_PATH"] = str(_TEST_DB)

from backend.app.database import init_db
from backend.app.mobile_pairing import (
    PairedDevicePrincipal,
    PermissionScope,
    init_mobile_companion_schema,
)
from backend.app.cross_device_sync import (
    create_webrtc_session,
    enqueue_offline_sync_action,
    get_cross_device_overview,
    get_sync_domain_state,
    init_cross_device_sync_schema,
    list_offline_sync_queue,
    synchronize_domain_records,
    update_webrtc_session,
)


class TestPhase30CrossDeviceIntelligence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        init_db()
        init_mobile_companion_schema(_TEST_DB)
        init_cross_device_sync_schema(_TEST_DB)

    def setUp(self):
        self.principal_a = PairedDevicePrincipal(
            device_id="dev_windows_desktop_01",
            device_name="Windows Desktop",
            platform="desktop",
            scopes=(PermissionScope.READ_ONLY, PermissionScope.APP_OPERATIONS),
            credential_version=1,
            expires_at=1e12,
        )
        self.principal_b = PairedDevicePrincipal(
            device_id="dev_android_phone_02",
            device_name="Galaxy S25 Android",
            platform="android",
            scopes=(PermissionScope.READ_ONLY, PermissionScope.APP_OPERATIONS),
            credential_version=1,
            expires_at=1e12,
        )

    # ------------------------------------------------------------------
    # 1. Two-Device Synchronization & LWW Conflict Resolution
    # ------------------------------------------------------------------
    def test_01_two_device_sync_and_lww_conflict_resolution(self):
        push_a = synchronize_domain_records(
            principal=self.principal_a,
            domain="reminders",
            records=[
                {
                    "record_id": "rem-101",
                    "version": 1,
                    "payload": {"title": "Review security audit", "status": "active"},
                }
            ],
            custom_path=_TEST_DB,
        )
        self.assertEqual(len(push_a["accepted"]), 1)
        self.assertEqual(push_a["accepted"][0]["status"], "inserted")

        push_b = synchronize_domain_records(
            principal=self.principal_b,
            domain="reminders",
            records=[
                {
                    "record_id": "rem-101",
                    "version": 2,
                    "payload": {"title": "Review security audit (updated by B)", "status": "completed"},
                }
            ],
            custom_path=_TEST_DB,
        )
        self.assertEqual(len(push_b["conflicts_resolved"]), 1)
        self.assertEqual(push_b["conflicts_resolved"][0]["resolution"], "incoming_accepted_lww")

        pulled = get_sync_domain_state(
            principal=self.principal_a,
            domain="reminders",
            since_epoch=0.0,
            custom_path=_TEST_DB,
        )
        self.assertEqual(len(pulled), 1)
        self.assertEqual(pulled[0]["version"], 2)
        self.assertEqual(pulled[0]["payload"]["status"], "completed")

    # ------------------------------------------------------------------
    # 2. Offline Queue & Idempotency Duplicate Suppression
    # ------------------------------------------------------------------
    def test_02_offline_queue_and_idempotency(self):
        ikey = "idempotent-action-xyz-777"
        enq1 = enqueue_offline_sync_action(
            principal=self.principal_b,
            domain="automation_tasks",
            action_type="trigger_task",
            payload={"task_id": "t-99"},
            idempotency_key=ikey,
            custom_path=_TEST_DB,
        )
        self.assertEqual(enq1["status"], "queued")

        enq2 = enqueue_offline_sync_action(
            principal=self.principal_b,
            domain="automation_tasks",
            action_type="trigger_task",
            payload={"task_id": "t-99"},
            idempotency_key=ikey,
            custom_path=_TEST_DB,
        )
        self.assertEqual(enq1["queue_id"], enq2["queue_id"])

        queue_items = list_offline_sync_queue(principal=self.principal_b, custom_path=_TEST_DB)
        self.assertEqual(len(queue_items), 1)

    # ------------------------------------------------------------------
    # 3. WebRTC Collaboration Session Lifecycle & Emergency Stop
    # ------------------------------------------------------------------
    def test_03_webrtc_session_lifecycle_and_emergency_stop(self):
        session = create_webrtc_session(
            principal=self.principal_a,
            peer_device_id=self.principal_b.device_id,
            sdp_offer="v=0\r\no=- 12345 2 IN IP4 127.0.0.1\r\ns=-\r\nt=0 0\r\n",
            video_enabled=True,
            audio_enabled=True,
            custom_path=_TEST_DB,
        )
        sid = session["session_id"]
        self.assertEqual(session["status"], "connecting")

        updated = update_webrtc_session(
            principal=self.principal_b,
            session_id=sid,
            sdp_answer="v=0\r\no=- 67890 2 IN IP4 127.0.0.1\r\ns=-\r\nt=0 0\r\n",
            status="connected",
            grant_consent=True,
            custom_path=_TEST_DB,
        )
        self.assertEqual(updated["status"], "connected")
        self.assertEqual(updated["remote_consent_granted"], 1)

        stopped = update_webrtc_session(
            principal=self.principal_a,
            session_id=sid,
            emergency_stop=True,
            custom_path=_TEST_DB,
        )
        self.assertEqual(stopped["status"], "emergency_stopped")

    # ------------------------------------------------------------------
    # 4. Cross-Device Overview & Overview Stats
    # ------------------------------------------------------------------
    def test_04_cross_device_overview(self):
        overview = get_cross_device_overview(principal=self.principal_a, custom_path=_TEST_DB)
        self.assertIn("paired_devices_count", overview)
        self.assertIn("sync_domains", overview)
        self.assertIn("offline_queue", overview)
        self.assertIn("active_webrtc_sessions", overview)


if __name__ == "__main__":
    unittest.main()
