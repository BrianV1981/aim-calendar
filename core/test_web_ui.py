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
from unittest.mock import MagicMock, patch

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
                "- **[09:00 AM] Received Text** (Morgan): \"Confirming window cleaning at 418 Pelican Way\"\n"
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

    def _req(self, path, method="GET", body=None, headers=None, raw_body=None):
        if raw_body is not None:
            data = raw_body
        else:
            data = json.dumps(body).encode("utf-8") if body is not None else None
        hdrs = dict(headers or {})
        if method.upper() in ("POST", "PATCH", "DELETE") and "Content-Type" not in hdrs and raw_body is None:
            hdrs["Content-Type"] = "application/json"
        req = urllib.request.Request(f"{self.base_url}{path}", data=data, headers=hdrs, method=method)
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
        _, _, raw = self._req("/api/search?q=Pelican")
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
        self.assertIn(b"EXOCORTEX v1.5", html_raw)

        # 2. Plugin manifest exposes guide & wizard endpoints
        st, _, plugin_raw = self._req("/api/plugin")
        self.assertEqual(st, 200)
        plugin = json.loads(plugin_raw)
        self.assertIn(plugin["version"], ("1.4.0", "1.5.0"))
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
                "user": "newcal@example.com",
                "token_file": "/tmp/new_tok.json",
                "calendar_ids": ["newcal@example.com"],
                "primary_calendar_id": "newcal@example.com",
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

    def test_call_audio_matching_range_streaming_amr_transcode_and_transcript_api(self):
        # Set up TalkerACR/All recordings (.m4a + .amr + .props) and diarized transcript
        audio_dir = os.path.join(self.test_dir, "TalkerACR", "All")
        props_dir = os.path.join(audio_dir, ".props")
        diarized_dir = os.path.join(self.test_dir, "conversations_diarized")
        os.makedirs(props_dir, exist_ok=True)
        os.makedirs(diarized_dir, exist_ok=True)

        m4a_bytes = b"0123456789ABCDEF" * 4
        with open(os.path.join(audio_dir, "phone_20261228-101500_5550195127.m4a"), "wb") as f:
            f.write(m4a_bytes)
        with open(os.path.join(audio_dir, "phone_20261228-101500_5550195127.amr"), "wb") as f:
            f.write(b"#!AMR\nfakeamr")
        with open(os.path.join(audio_dir, "phone_20261228-140512_5550101234.wav"), "wb") as f:
            f.write(b"RIFF\x24\x00\x00\x00WAVEfmt " + b"\x00" * 32)

        with open(os.path.join(diarized_dir, "phone_20261228-140512_5550101234.md"), "w", encoding="utf-8") as f:
            f.write(
                "---\nplatform: phone\ndate: 20261228-140512\ncontact: \"5550101234\"\nduration: 45.20s\nmodel: large-v3 + pyannote\n---\n\n"
                "# Transcript\n\n"
                "[SPEAKER_00] [1.20s -> 4.50s] Hello, checking on the roof wash estimate.\n"
                "[SPEAKER_01] [4.90s -> 8.10s] We have you booked for Friday morning.\n"
            )

        with open(os.path.join(self.test_dir, "conversations", "daily_notes", "2026-12-28.md"), "a", encoding="utf-8") as f:
            f.write(
                "- **[02:05 PM] Audio Call Transcript** (5550101234) (Duration: 45.20s) — [Full Transcript](../../conversations_diarized/phone_20261228-140512_5550101234.md)\n"
                "  > [SPEAKER_00] [1.20s -> 4.50s] Hello, checking on the roof wash estimate.\n"
            )

        # 1. Timeline enriches both bare call (prefers .m4a over .amr) and Audio Call Transcript entry
        st, _, raw = self._req("/api/timeline?source=primary&date=2026-12-28")
        self.assertEqual(st, 200)
        tl = json.loads(raw)
        by_kind = {e["kind"]: e for e in tl["entries"]}

        bare_call = by_kind["Outgoing Call"]
        self.assertEqual(bare_call["audio_file"], "phone_20261228-101500_5550195127.m4a")
        self.assertEqual(bare_call["audio_url"], "/api/audio/phone_20261228-101500_5550195127.m4a")
        self.assertEqual(bare_call["audio_download_url"], "/api/audio/phone_20261228-101500_5550195127.m4a?download=1")

        tx_call = by_kind["Audio Call Transcript"]
        self.assertNotIn("[Full Transcript]", tx_call["summary"])
        self.assertEqual(tx_call["transcript_file"], "phone_20261228-140512_5550101234.md")
        self.assertEqual(tx_call["transcript_url"], "/api/transcript/phone_20261228-140512_5550101234.md")
        self.assertEqual(tx_call["audio_file"], "phone_20261228-140512_5550101234.wav")

        # 2. Full GET + HTTP 206 byte-range streaming + download Content-Disposition + 416 + traversal block
        st, ctype, full_audio = self._req("/api/audio/phone_20261228-101500_5550195127.m4a")
        self.assertEqual(st, 200)
        self.assertEqual(ctype, "audio/mp4")
        self.assertEqual(full_audio, m4a_bytes)

        req_range = urllib.request.Request(
            f"{self.base_url}/api/audio/phone_20261228-101500_5550195127.m4a",
            headers={"Range": "bytes=4-11"},
        )
        with urllib.request.urlopen(req_range, timeout=5) as resp:
            self.assertEqual(resp.status, 206)
            self.assertEqual(resp.headers.get("Content-Range"), f"bytes 4-11/{len(m4a_bytes)}")
            self.assertEqual(resp.read(), m4a_bytes[4:12])

        req_dl = urllib.request.Request(
            f"{self.base_url}/api/audio/phone_20261228-101500_5550195127.amr?download=1"
        )
        with urllib.request.urlopen(req_dl, timeout=5) as resp:
            self.assertEqual(resp.status, 200)
            self.assertIn("attachment;", resp.headers.get("Content-Disposition", ""))
            self.assertEqual(resp.read(), b"#!AMR\nfakeamr")

        with self.assertRaises(urllib.error.HTTPError) as cm_416:
            urllib.request.urlopen(
                urllib.request.Request(
                    f"{self.base_url}/api/audio/phone_20261228-101500_5550195127.m4a",
                    headers={"Range": "bytes=9999-10000"},
                ),
                timeout=5,
            )
        self.assertEqual(cm_416.exception.code, 416)

        with self.assertRaises(urllib.error.HTTPError) as cm_trav:
            self._req("/api/audio/..%2F..%2F.env")
        self.assertEqual(cm_trav.exception.code, 404)

        # 3. Transcript endpoint returns frontmatter, body, and linked audio URL; rejects traversal
        st, _, tx_raw = self._req("/api/transcript/phone_20261228-140512_5550101234.md")
        self.assertEqual(st, 200)
        tx_data = json.loads(tx_raw)
        self.assertEqual(tx_data["source"], "diarized")
        self.assertEqual(tx_data["frontmatter"]["duration"], "45.20s")
        self.assertIn("[SPEAKER_00] [1.20s -> 4.50s]", tx_data["body"])
        self.assertEqual(tx_data["audio_url"], "/api/audio/phone_20261228-140512_5550101234.wav")

        with self.assertRaises(urllib.error.HTTPError) as cm_tx_trav:
            self._req("/api/transcript/..%2F.env")
        self.assertEqual(cm_tx_trav.exception.code, 404)

        # 4. HTML exposes audio bar, transcript modal, and updated speaker renderer
        st, _, html_raw = self._req("/")
        self.assertEqual(st, 200)
        for token in (b"call-media-bar", b"call-audio-player", b"transcriptModal", b"openTranscriptModal", b"formatSpeakerLineHtml"):
            self.assertIn(token, html_raw)

    def test_concierge_focus_queue_bridge_unconfigured_and_configured(self):
        # 1. Unconfigured returns connected=False gracefully
        st, _, raw = self._req("/api/concierge/reminders")
        self.assertEqual(st, 200)
        data = json.loads(raw)
        self.assertFalse(data["configured"])
        self.assertEqual(data["reminders"], [])

        # 2. Configured proxies GET /api/reminders and POST /api/reminders/<id>/done cleanly
        with open(self.env_path, "a", encoding="utf-8") as ef:
            ef.write('AIM_CONCIERGE_URL="http://127.0.0.1:8770"\nAIM_CONCIERGE_TOKEN="aida_test_tok"\n')
        self.mock_session.get.return_value = _mock_gcal_resp(
            {"reminders": [{"id": 7, "title": "Call Jordan back", "status": "PENDING"}]}
        )
        self.mock_session.post.return_value = _mock_gcal_resp({"ok": True, "id": 7, "status": "DONE"})

        st, _, raw = self._req("/api/concierge/reminders?assignee=alex")
        self.assertEqual(st, 200)
        data = json.loads(raw)
        self.assertTrue(data["connected"])
        self.assertEqual(len(data["reminders"]), 1)
        self.assertEqual(data["reminders"][0]["title"], "Call Jordan back")

        st, _, raw = self._req("/api/concierge/reminders/7/done", method="POST", body={"note": "Called"})
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(raw)["status"], "DONE")

    def test_host_rebinding_csrf_and_path_redaction(self):
        # 1. DNS rebinding: untrusted Host header returns 403 on GET & POST
        with self.assertRaises(urllib.error.HTTPError) as cm_host_get:
            self._req("/api/overview", headers={"Host": "evil.attacker.example:8766"})
        self.assertEqual(cm_host_get.exception.code, 403)

        with self.assertRaises(urllib.error.HTTPError) as cm_host_post:
            self._req(
                "/api/gcal/events",
                method="POST",
                body={"title": "Injected", "start": "2026-12-29T09:00"},
                headers={"Host": "evil.attacker.example:8766"},
            )
        self.assertEqual(cm_host_post.exception.code, 403)

        # 2. Simple-POST CSRF: text/plain & form-urlencoded rejected with 415
        with self.assertRaises(urllib.error.HTTPError) as cm_text:
            self._req(
                "/api/gcal/events",
                method="POST",
                raw_body=b'{"title":"CSRF","start":"2026-12-29T09:00"}',
                headers={"Content-Type": "text/plain"},
            )
        self.assertEqual(cm_text.exception.code, 415)

        with self.assertRaises(urllib.error.HTTPError) as cm_form:
            self._req(
                "/api/onboard/email/apply",
                method="POST",
                raw_body=b"action=set_routing",
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
        self.assertEqual(cm_form.exception.code, 415)

        # 3. Cross-origin Origin / Sec-Fetch-Site rejected with 403
        with self.assertRaises(urllib.error.HTTPError) as cm_origin:
            self._req(
                "/api/gcal/events",
                method="POST",
                body={"title": "CSRF", "start": "2026-12-29T09:00"},
                headers={"Origin": "https://evil.example", "Content-Type": "application/json"},
            )
        self.assertEqual(cm_origin.exception.code, 403)

        with self.assertRaises(urllib.error.HTTPError) as cm_sfs:
            self._req(
                "/api/gcal/events",
                method="POST",
                body={"title": "CSRF", "start": "2026-12-29T09:00"},
                headers={"Sec-Fetch-Site": "cross-site", "Content-Type": "application/json"},
            )
        self.assertEqual(cm_sfs.exception.code, 403)

        # 4. Configured AIM_PUBLIC_BASE_URL allows matching Host & Origin
        with open(self.env_path, "a", encoding="utf-8") as ef:
            ef.write('AIM_PUBLIC_BASE_URL="https://office.example.com"\n')
        clean_env = {k: v for k, v in os.environ.items() if k != "AIM_PUBLIC_BASE_URL"}
        with patch.dict(os.environ, clean_env, clear=True):
            st, _, _ = self._req(
                "/api/gcal/events",
                method="POST",
                body={"account": "ops@example.com", "title": "Legit", "start": "2026-12-29T09:00"},
                headers={
                    "Host": "office.example.com",
                    "Origin": "https://office.example.com",
                    "Sec-Fetch-Site": "same-origin",
                    "Content-Type": "application/json",
                },
            )
            self.assertEqual(st, 201)

        # 5. HTTP responses redact absolute host paths in env_file & user-guide path
        st, _, ov_raw = self._req("/api/overview")
        self.assertEqual(st, 200)
        ov = json.loads(ov_raw)
        self.assertEqual(ov["onboarding"]["env_file"], ".env")
        self.assertNotIn(self.test_dir, ov_raw.decode("utf-8"))

        st, _, st_raw = self._req("/api/onboard/status")
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(st_raw)["env_file"], ".env")

        st, _, g_raw = self._req("/api/docs/user-guide")
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(g_raw)["path"], "docs/USER_GUIDE.md")

    def test_pwa_manifest_service_worker_and_office_manager_ui_tokens(self):
        st, ctype, raw = self._req("/manifest.webmanifest")
        self.assertEqual(st, 200)
        self.assertIn("manifest+json", ctype)
        mf = json.loads(raw)
        self.assertEqual(mf["display"], "standalone")

        st, ctype, sw_raw = self._req("/sw.js")
        self.assertEqual(st, 200)
        self.assertIn("javascript", ctype)
        self.assertIn(b"/api/", sw_raw)

        st, _, html_raw = self._req("/")
        self.assertEqual(st, 200)
        for token in (b"view-analyst", b"analystForm", b"analystMicBtn", b"analystAutoSpeak", b"analystFocusQueue", b"mobileBottomNav"):
            self.assertIn(token, html_raw)


if __name__ == "__main__":
    unittest.main()
