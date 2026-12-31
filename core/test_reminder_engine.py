#!/usr/bin/env python3
"""
Unit & Integration Tests for Native Persistent Focus Queue & Escalation Watchdog (Issue #60).
"""

import os
import shutil
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

from core.reminder_engine import ReminderStore, build_ntfy_delivery_sink


class TestReminderEngine(unittest.TestCase):
    def setUp(self):
        self.test_dir = tempfile.mkdtemp(prefix="aim_test_reminders_")
        self.store = ReminderStore(os.path.join(self.test_dir, "reminders.db"))

    def tearDown(self):
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def test_state_machine_escalation_snooze_and_done(self):
        t0 = datetime(2026, 12, 31, 14, 0, tzinfo=timezone.utc)
        rem = self.store.create_reminder(
            title="Call Jordan about gate code",
            contact_name="Jordan Miller",
            phone="+1-555-0142",
            due_at="2026-12-31T14:00:00Z",
            priority="high",
            assignee="Alex",
            nag_interval_minutes=15,
        )
        self.assertEqual(rem["status"], "PENDING")

        # Tick 1 at due time -> NOTIFIED
        alerts = []
        fired1 = self.store.tick_due_reminders(
            now=t0,
            public_base_url="https://office.example.com",
            delivery_fn=alerts.append,
        )
        self.assertEqual(len(fired1), 1)
        self.assertEqual(fired1[0]["status"], "NOTIFIED")
        self.assertEqual(fired1[0]["escalation_count"], 1)
        self.assertIn("https://office.example.com/api/reminders/action?token=", fired1[0]["action_urls"]["done"])

        # Tick before nag interval -> 0 fired
        self.assertEqual(self.store.tick_due_reminders(now=t0 + timedelta(minutes=5)), [])

        # Tick 2 at +15m -> ESCALATED
        fired2 = self.store.tick_due_reminders(now=t0 + timedelta(minutes=16))
        self.assertEqual(len(fired2), 1)
        self.assertEqual(fired2[0]["status"], "ESCALATED")
        self.assertEqual(fired2[0]["escalation_count"], 2)

        # Snooze resets escalation_count and moves status to SNOOZED
        snz = self.store.snooze(rem["id"], minutes=30, now=t0 + timedelta(minutes=17))
        self.assertEqual(snz["status"], "SNOOZED")
        self.assertEqual(snz["escalation_count"], 0)

        # Signed lock-screen action executes DONE and rejects tampered signature
        tok = self.store.mint_action_token(rem["id"], "done")
        bad_st, _ = self.store.execute_signed_action(tok[:-4] + "0000")
        self.assertEqual(bad_st, 403)

        ok_st, ok_payload = self.store.execute_signed_action(tok)
        self.assertEqual(ok_st, 200)
        self.assertEqual(ok_payload["reminder"]["status"], "DONE")
        self.assertEqual(len(self.store.list_reminders()), 0)

    def test_signal_seeder_is_idempotent_and_ntfy_sink_formats_actions(self):
        signals = [
            {
                "signal": "HIGH-VALUE LEAD",
                "source": "primary",
                "date": "2026-12-31",
                "time": "09:15 AM",
                "actor": "Jordan Miller",
                "summary": "Roof wash estimate for 418 Pelican Way",
                "details": "Barrel-tile roof",
            }
        ]
        r1 = self.store.seed_from_signals(signals, default_assignee="Alex")
        self.assertEqual(r1["created_count"], 1)
        self.assertEqual(r1["skipped_count"], 0)

        # Re-seeding same signal does not duplicate
        r2 = self.store.seed_from_signals(signals, default_assignee="Alex")
        self.assertEqual(r2["created_count"], 0)
        self.assertEqual(r2["skipped_count"], 1)

        # ntfy delivery sink sets Priority 5 on ESCALATED + inline lock-screen Actions header
        mock_sess = MagicMock()
        mock_resp = MagicMock()
        mock_resp.raise_for_status.return_value = None
        mock_sess.post.return_value = mock_resp

        sink = build_ntfy_delivery_sink(
            "https://ntfy.example.com/aim-alerts",
            bearer_token="ntfy_tok",
            http_session_factory=lambda: mock_sess,
        )
        ok = sink(
            {
                "title": "Call Jordan",
                "status": "ESCALATED",
                "priority": "high",
                "assignee": "Alex",
                "phone": "+1-555-0142",
                "action_urls": {"done": "https://office.example.com/api/reminders/action?token=abc"},
            }
        )
        self.assertTrue(ok)
        hdrs = mock_sess.post.call_args.kwargs["headers"]
        self.assertEqual(hdrs["Priority"], "5")
        self.assertIn("Done", hdrs["Actions"])
        self.assertEqual(hdrs["Authorization"], "Bearer ntfy_tok")


if __name__ == "__main__":
    unittest.main()
