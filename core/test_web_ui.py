#!/usr/bin/env python3
"""
Unit & Integration Tests for Standalone Emerald Matrix Local Web UI & Plugin API (Issue #40).
"""

import json
import os
import shutil
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from unittest.mock import MagicMock

from core.web_ui import WebUIContext, create_server


def _mock_gcal_resp(payload, status_code=200):
    r = MagicMock()
    r.status_code = status_code
    r.json.return_value = payload
    r.raise_for_status.return_value = None
    return r


class TestWebUI(unittest.TestCase):
    def setUp(self):
        self.test_dir = tempfile.mkdtemp(prefix="aim_test_webui_")
        # Build realistic isolated sandbox structure
        os.makedirs(os.path.join(self.test_dir, "conversations", "daily_notes"), exist_ok=True)
        os.makedirs(os.path.join(self.test_dir, "conversations", "media"), exist_ok=True)
        os.makedirs(os.path.join(self.test_dir, "conversations", "clusters", "business", "daily_notes"), exist_ok=True)
        os.makedirs(os.path.join(self.test_dir, "conversations", "gcal", "ops_example.com", "daily_notes"), exist_ok=True)
        os.makedirs(os.path.join(self.test_dir, "conversations", "gcal_archive"), exist_ok=True)

        with open(os.path.join(self.test_dir, "VERSION"), "w", encoding="utf-8") as f:
            f.write("1.3.0\n")

        shutil.copy(
            os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "aim-plugin.json")),
            os.path.join(self.test_dir, "aim-plugin.json"),
        )

        with open(os.path.join(self.test_dir, "conversations", "daily_notes", "2026-12-28.md"), "w", encoding="utf-8") as f:
            f.write(
                "---\ndate: 2026-12-28\ntype: daily_exocortex\n---\n# Daily Log: 2026-12-28\n\n"
                "- **[09:00 AM] Received Text** (Kathy): \"Confirming window cleaning at 418 Pelican Way\"\n"
                "  ![MMS Image](../media/sample_roof.jpg)\n"
                "- **[10:15 AM] Outgoing Call** (+15550195127): Duration 2m\n"
                "  > Rescheduling windows to Thursday.\n"
            )
        with open(os.path.join(self.test_dir, "conversations", "media", "sample_roof.jpg"), "wb") as f:
            f.write(b"\xff\xd8\xff\xe0fakejpg")

        with open(os.path.join(self.test_dir, "conversations", "gcal", "ops_example.com", "daily_notes", "2026-12-29.md"), "w", encoding="utf-8") as f:
            f.write(
                "---\ndate: 2026-12-29\ntype: daily_exocortex\nsource: gcal:ops_example.com\n---\n# Daily Log: 2026-12-29\n\n"
                "- **[12:00 AM] Google Calendar** (ops@example.com): \"Roof wash house and driveway $600\" | All-Day | GCalID: ev_600\n"
            )

        self.env_path = os.path.join(self.test_dir, ".env")
        with open(self.env_path, "w", encoding="utf-8") as f:
            f.write(
                'AIM_GCAL_1_USER="ops@example.com"\n'
                'AIM_GCAL_1_TOKEN_FILE="/tmp/fake_tok.json"\n'
                'AIM_GCAL_1_CALENDAR_IDS="ops@example.com"\n'
                'AIM_GCAL_1_PRIMARY_CALENDAR_ID="ops@example.com"\n'
                'AIM_GCAL_1_TIMEZONE="America/New_York"\n'
            )

        self.mock_session = MagicMock()
        self.mock_session.get.return_value = _mock_gcal_resp(
            {"items": [{"id": "ev_1", "summary": "Roof wash $600", "start": {"date": "2026-12-29"}}]}
        )
        self.mock_session.post.return_value = _mock_gcal_resp(
            {"id": "ev_created_9", "summary": "Window Reminder", "status": "confirmed"}
        )
        self.mock_session.patch.return_value = _mock_gcal_resp(
            {"id": "ev_created_9", "summary": "Window Reminder Updated"}
        )
        self.mock_session.delete.return_value = _mock_gcal_resp({}, status_code=204)

        self.ctx = WebUIContext(
            repo_root=self.test_dir,
            env_path=self.env_path,
            http_session_factory=lambda: self.mock_session,
            token_resolver=lambda tf, env: "mock-bearer-token",
        )
        self.server = create_server(host="127.0.0.1", port=0, ctx=self.ctx)
        self.base_url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def _req(self, path, method="GET", body=None):
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"Content-Type": "application/json"} if data is not None else {}
        req = urllib.request.Request(f"{self.base_url}{path}", data=data, headers=headers, method=method)
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, resp.headers.get("Content-Type", ""), resp.read()

    def test_root_html_health_plugin_and_overview(self):
        st, ctype, raw = self._req("/")
        self.assertEqual(st, 200)
        self.assertIn("text/html", ctype)
        self.assertIn(b"A.I.M. CALENDAR", raw)
        self.assertIn(b"aim-ui-theme", raw)
        self.assertIn(b"ld-mask-glass", raw)

        # Official aim-connect SVG assets served cleanly
        st, ctype, svg_raw = self._req("/icon.svg")
        self.assertEqual(st, 200)
        self.assertIn("image/svg+xml", ctype)
        self.assertIn(b"<svg", svg_raw)

        st, ctype, fav_raw = self._req("/favicon.svg")
        self.assertEqual(st, 200)
        self.assertIn("image/svg+xml", ctype)
        self.assertIn(b"<svg", fav_raw)

        st, _, raw = self._req("/api/health")
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(raw)["status"], "ok")

        st, _, raw = self._req("/api/plugin")
        plugin = json.loads(raw)
        self.assertEqual(plugin["contract"], "aim-ecosystem-plugin")
        self.assertEqual(plugin["id"], "aim-calendar")

        st, _, raw = self._req("/api/overview")
        ov = json.loads(raw)
        self.assertEqual(ov["counts"]["daily_notes"], 1)
        self.assertIn("modules", ov["onboarding"])

    def test_sources_timeline_media_and_search(self):
        _, _, raw = self._req("/api/sources")
        srcs = json.loads(raw)["sources"]
        ids = [s["id"] for s in srcs]
        self.assertIn("primary", ids)
        self.assertIn("gcal:ops_example.com", ids)

        _, _, raw = self._req("/api/timeline?source=primary&date=2026-12-28")
        tl = json.loads(raw)
        self.assertEqual(tl["date"], "2026-12-28")
        self.assertEqual(len(tl["entries"]), 2)
        self.assertEqual(tl["entries"][0]["type"], "sms")
        self.assertEqual(tl["entries"][1]["type"], "call")
        self.assertTrue(tl["entries"][0]["media"])

        # Safe media serving + path traversal rejection
        st, ctype, img = self._req("/api/media/primary/sample_roof.jpg")
        self.assertEqual(st, 200)
        self.assertIn("image/jpeg", ctype)
        self.assertTrue(img.startswith(b"\xff\xd8"))
        with self.assertRaises(urllib.error.HTTPError) as cm:
            self._req("/api/media/primary/..%2F..%2F.env")
        self.assertEqual(cm.exception.code, 404)

        # Search across vaults (including gcal vault!)
        _, _, raw = self._req("/api/search?q=pelican")
        s_res = json.loads(raw)
        self.assertGreaterEqual(s_res["count"], 1)
        self.assertIn("418 Pelican Way", s_res["results"][0]["snippet"])

        _, _, raw = self._req("/api/search?q=driveway&source=gcal:ops_example.com")
        g_res = json.loads(raw)
        self.assertEqual(g_res["count"], 1)
        self.assertIn("$600", g_res["results"][0]["snippet"])

    def test_live_gcal_crud_and_onboarding_endpoints(self):
        _, _, raw = self._req("/api/gcal/accounts")
        accts = json.loads(raw)["accounts"]
        self.assertEqual(len(accts), 1)
        self.assertEqual(accts[0]["user"], "ops@example.com")

        _, _, raw = self._req("/api/gcal/events?account=ops@example.com&days=14")
        evs = json.loads(raw)
        self.assertTrue(evs["configured"])
        self.assertEqual(evs["events"][0]["summary"], "Roof wash $600")

        st, _, raw = self._req(
            "/api/gcal/events",
            method="POST",
            body={
                "account": "ops@example.com",
                "title": "Window Reminder",
                "start": "2026-12-28T08:30",
                "reminders": "30m:popup,30m:email",
            },
        )
        self.assertEqual(st, 201)
        self.assertEqual(json.loads(raw)["id"], "ev_created_9")

        st, _, raw = self._req(
            "/api/gcal/events/ev_created_9",
            method="PATCH",
            body={"account": "ops@example.com", "title": "Window Reminder Updated"},
        )
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(raw)["summary"], "Window Reminder Updated")

        st, _, raw = self._req("/api/gcal/events/ev_created_9?account=ops@example.com", method="DELETE")
        self.assertEqual(st, 200)
        self.assertTrue(json.loads(raw)["deleted"])

        st, _, raw = self._req("/api/onboard/schema")
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(raw)["contract"], "aim-onboarding-wizard")

    def test_user_guide_and_interactive_wizard_endpoints(self):
        # 1. HTML includes User's Guide + Interactive Onboarding Wizard
        st, _, html_raw = self._req("/")
        self.assertEqual(st, 200)
        self.assertIn(b"view-guide", html_raw)
        self.assertIn(b"wizEmailForm", html_raw)
        self.assertIn(b"wizGcalOauthBtn", html_raw)
        self.assertIn(b"EXOCORTEX v1.4", html_raw)

        # 2. Plugin manifest v1.4.0 exposes new guide & wizard endpoints
        st, _, plugin_raw = self._req("/api/plugin")
        self.assertEqual(st, 200)
        plugin = json.loads(plugin_raw)
        self.assertEqual(plugin["version"], "1.4.0")
        self.assertEqual(plugin["endpoints"]["user_guide"], "GET /api/docs/user-guide")
        self.assertEqual(plugin["endpoints"]["onboard_apply"], "POST /api/onboard/<module>/apply")

        # 3. Built-in User's Guide API endpoint
        st, _, guide_raw = self._req("/api/docs/user-guide")
        self.assertEqual(st, 200)
        guide = json.loads(guide_raw)
        self.assertTrue(guide["ok"])
        self.assertGreaterEqual(len(guide["sections"]), 6)
        self.assertIn("Headless-First", guide["markdown"])

        # 4. Interactive Email Wizard apply (set_routing) via HTTP API
        st, _, res_raw = self._req(
            "/api/onboard/email/apply",
            method="POST",
            body={
                "action": "set_routing",
                "archive_raw": True,
                "merge_accounts": "work1,work2",
                "clusters": {"ops": ["work1", "work2"]},
            },
        )
        self.assertEqual(st, 200)
        res = json.loads(res_raw)
        self.assertTrue(res["ok"])
        self.assertEqual(res["status"]["details"]["clusters"], {"ops": ["work1", "work2"]})
        self.assertTrue(res["status"]["details"]["archive_raw"])

        # 5. Interactive GCal Wizard apply (configure + remove) via HTTP API
        st, _, g_raw = self._req(
            "/api/onboard/gcal/apply",
            method="POST",
            body={
                "action": "configure",
                "user": "newcal@gmail.com",
                "token_file": "/tmp/new_tok.json",
                "calendar_ids": ["newcal@gmail.com"],
                "primary_calendar_id": "newcal@gmail.com",
                "merge_clusters": [],
                "timezone": "EST",
            },
        )
        self.assertEqual(st, 200)
        g_res = json.loads(g_raw)
        self.assertTrue(g_res["ok"])
        self.assertEqual(g_res["slot"], 2)

        st, _, rm_raw = self._req(
            "/api/onboard/gcal/apply",
            method="POST",
            body={"action": "remove", "slot": 2},
        )
        self.assertEqual(st, 200)
        self.assertTrue(json.loads(rm_raw)["ok"])

        # 6. Unknown wizard module returns 404 cleanly
        with self.assertRaises(urllib.error.HTTPError) as ctx_err:
            self._req("/api/onboard/nonexistent/test", method="POST", body={})
        self.assertEqual(ctx_err.exception.code, 404)

    def test_gcal_default_account_picks_busiest_primary_and_dedups_shared_calendars(self):
        # Configure Slot 1 (empty primary + shared holiday) and Slot 2 (busy work primary + shared holiday)
        with open(self.env_path, "w", encoding="utf-8") as ef:
            ef.write(
                'AIM_GCAL_1_USER="empty@example.com"\n'
                'AIM_GCAL_1_TOKEN_FILE="/tmp/t1.json"\n'
                'AIM_GCAL_1_CALENDAR_IDS="empty@example.com,en.usa#holiday@group.v.calendar.google.com"\n'
                'AIM_GCAL_1_PRIMARY_CALENDAR_ID="empty@example.com"\n'
                'AIM_GCAL_1_TIMEZONE="America/New_York"\n'
                'AIM_GCAL_2_USER="work@example.com"\n'
                'AIM_GCAL_2_TOKEN_FILE="/tmp/t2.json"\n'
                'AIM_GCAL_2_CALENDAR_IDS="work@example.com,en.usa#holiday@group.v.calendar.google.com"\n'
                'AIM_GCAL_2_PRIMARY_CALENDAR_ID="work@example.com"\n'
                'AIM_GCAL_2_TIMEZONE="America/New_York"\n'
            )
        manifest_path = os.path.join(self.test_dir, "conversations", "gcal_archive", ".gcal_sync_manifest.json")
        with open(manifest_path, "w", encoding="utf-8") as mf:
            json.dump(
                {
                    "calendars": {
                        "empty@example.com::empty@example.com": {"calendar_id": "empty@example.com", "active_events": 0},
                        "empty@example.com::en.usa#holiday@group.v.calendar.google.com": {
                            "calendar_id": "en.usa#holiday@group.v.calendar.google.com",
                            "active_events": 317,
                        },
                        "work@example.com::work@example.com": {"calendar_id": "work@example.com", "active_events": 1448},
                        "work@example.com::en.usa#holiday@group.v.calendar.google.com": {
                            "calendar_id": "en.usa#holiday@group.v.calendar.google.com",
                            "active_events": 317,
                        },
                    }
                },
                mf,
            )

        st, _, raw = self._req("/api/gcal/accounts")
        self.assertEqual(st, 200)
        payload = json.loads(raw)
        self.assertEqual(payload["default_account"], "work@example.com")
        by_user = {a["user"]: a for a in payload["accounts"]}
        self.assertEqual(by_user["work@example.com"]["primary_active_events"], 1448)
        self.assertEqual(by_user["empty@example.com"]["primary_active_events"], 0)

        st, _, ov_raw = self._req("/api/overview")
        self.assertEqual(st, 200)
        ov = json.loads(ov_raw)
        # Shared holiday calendar counted once: 0 + 1448 + 317 = 1765 across 3 unique calendars
        self.assertEqual(ov["counts"]["gcal_calendars"], 3)
        self.assertEqual(ov["counts"]["gcal_active_events"], 1765)


if __name__ == "__main__":
    unittest.main()
