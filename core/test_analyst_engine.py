#!/usr/bin/env python3
"""
Unit & Integration Tests for AI Office Manager / Analyst Engine (Issue #57).
"""

import json
import os
import shutil
import tempfile
import threading
import time
import unittest
import urllib.request
from unittest.mock import MagicMock, patch

from core.analyst_engine import AnalystEngine, ScopedMCPBridge, extract_spoken_summary
from core.mcp_server import MCPConfig, MCPScope, ScopedCalendarMCPBackend
from core.web_ui import WebUIContext, create_server


def _mock_gcal_resp(payload, status_code=200):
    r = MagicMock()
    r.status_code = status_code
    r.json.return_value = payload
    r.raise_for_status.return_value = None
    return r


class TestAnalystEngine(unittest.TestCase):
    def setUp(self):
        self.test_dir = tempfile.mkdtemp(prefix="aim_test_analyst_")
        os.makedirs(os.path.join(self.test_dir, "conversations", "daily_notes"), exist_ok=True)
        os.makedirs(os.path.join(self.test_dir, "conversations", "clusters", "business", "daily_notes"), exist_ok=True)
        os.makedirs(os.path.join(self.test_dir, "conversations", "gcal_archive"), exist_ok=True)

        with open(os.path.join(self.test_dir, "VERSION"), "w", encoding="utf-8") as f:
            f.write("1.4.0\n")

        with open(
            os.path.join(self.test_dir, "conversations", "clusters", "business", "daily_notes", "2026-12-30.md"),
            "w",
            encoding="utf-8",
        ) as f:
            f.write(
                "---\ndate: 2026-12-30\n---\n# Daily Log: 2026-12-30\n\n"
                "- **[09:15 AM] Received Email** (Jordan Miller): Requesting a roof soft wash estimate for 418 Pelican Way\n"
                "- **[10:00 AM] Missed Call** (+15550101234): Please call back urgent about Friday reschedule\n"
            )

        self.env_path = os.path.join(self.test_dir, ".env")
        with open(self.env_path, "w", encoding="utf-8") as f:
            f.write(
                'AIM_GCAL_1_USER="work@example.com"\n'
                'AIM_GCAL_1_TOKEN_FILE="/tmp/tok.json"\n'
                'AIM_GCAL_1_CALENDAR_IDS="work@example.com"\n'
                'AIM_GCAL_1_PRIMARY_CALENDAR_ID="work@example.com"\n'
                'AIM_GCAL_1_TIMEZONE="America/New_York"\n'
            )

        self.mock_session = MagicMock()
        self.mock_session.get.return_value = _mock_gcal_resp(
            {"items": [{"id": "job_42", "summary": "Barrel-Tile Soft Wash ($685)", "start": {"dateTime": "2026-12-31T09:30:00-05:00"}}]}
        )
        self.mock_session.patch.return_value = _mock_gcal_resp(
            {"id": "job_42", "summary": "Barrel-Tile Soft Wash ($685) — Friday", "status": "confirmed"}
        )

        self.ui_ctx = WebUIContext(
            repo_root=self.test_dir,
            env_path=self.env_path,
            http_session_factory=lambda: self.mock_session,
            token_resolver=lambda tf, env: "mock-gcal-token",
        )
        self.mcp_backend = ScopedCalendarMCPBackend(
            self.ui_ctx,
            MCPConfig(
                token="tok",
                scope=MCPScope(
                    allowed_sources={"primary", "cluster:business"},
                    allowed_calendars={"work@example.com"},
                ),
                allowed_approvers={"work@example.com"},
            ),
        )
        self.bridge = ScopedMCPBridge(in_process_backend=self.mcp_backend)
        self.llm_responses = []

        def fake_llm(cfg, messages, tools):
            if self.llm_responses:
                return self.llm_responses.pop(0)
            return {
                "choices": [
                    {
                        "message": {
                            "content": "Here is your summary.\n\n🔊 Summary is ready for review."
                        }
                    }
                ]
            }

        self.analyst = AnalystEngine(
            repo_root=self.test_dir,
            mcp_bridge=self.bridge,
            llm_caller=fake_llm,
            soft_tokens=80,
            hard_tokens=160,
            sse_keepalive_s=1.0,
        )
        self.ui_ctx._analyst_engine = self.analyst

        self.server = create_server(host="127.0.0.1", port=0, ctx=self.ui_ctx)
        self.base_url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def _req(self, path, method="GET", body=None, headers=None):
        raw = json.dumps(body).encode("utf-8") if body is not None else None
        hdrs = dict(headers or {})
        if raw is not None:
            hdrs.setdefault("Content-Type", "application/json")
        req = urllib.request.Request(f"{self.base_url}{path}", data=raw, headers=hdrs, method=method)
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, resp.headers.get("Content-Type", ""), resp.read()

    def test_bootstrap_slash_briefing_sse_and_mobile_turn_reconnect(self):
        st, _, raw = self._req("/api/analyst/bootstrap")
        self.assertEqual(st, 200)
        boot = json.loads(raw)
        self.assertEqual(boot["active_thread"]["gen_number"], 1)
        self.assertTrue(boot["provider"]["mcp_connected"])
        self.assertEqual(boot["provider"]["mcp_tool_count"], 9)
        self.assertGreaterEqual(len(boot["macros"]), 4)

        # Deterministic /briefing over SSE stream
        st, ctype, sse_raw = self._req(
            "/api/analyst/chat",
            method="POST",
            body={"prompt": "/briefing", "turn_id": "turn_brief_001", "stream": True},
        )
        self.assertEqual(st, 200)
        self.assertIn("text/event-stream", ctype)
        sse_text = sse_raw.decode("utf-8")
        self.assertIn("event: done", sse_text)
        self.assertIn("Morning Briefing", sse_text)

        # Mobile reconnect via persistent turn_id poll endpoint
        st, _, turn_raw = self._req("/api/analyst/turns/turn_brief_001")
        self.assertEqual(st, 200)
        turn = json.loads(turn_raw)
        self.assertEqual(turn["status"], "done")
        self.assertIn("Morning Briefing", turn["content"])
        self.assertTrue(turn["spoken_summary"])
        self.assertTrue(any(l["kind"] == "timeline" for l in turn["action_links"]))

        # FTS5 history search finds the completed briefing
        st, _, h_raw = self._req("/api/analyst/history/search?q=Morning")
        self.assertEqual(st, 200)
        h_data = json.loads(h_raw)
        self.assertGreaterEqual(h_data["count"], 1)

    def test_tool_calling_loop_and_tier2_approval_gate(self):
        # Round 1: LLM calls Tier-1 signals + attempts Tier-2 update_calendar_event
        self.llm_responses = [
            {
                "choices": [
                    {
                        "message": {
                            "content": "",
                            "tool_calls": [
                                {
                                    "id": "call_1",
                                    "type": "function",
                                    "function": {
                                        "name": "get_recent_business_signals",
                                        "arguments": json.dumps({"date": "2026-12-30"}),
                                    },
                                },
                                {
                                    "id": "call_2",
                                    "type": "function",
                                    "function": {
                                        "name": "update_calendar_event",
                                        "arguments": json.dumps(
                                            {"event_id": "job_42", "title": "Barrel-Tile Soft Wash ($685) — Friday"}
                                        ),
                                    },
                                },
                            ],
                        }
                    }
                ]
            },
            {
                "choices": [
                    {
                        "message": {
                            "content": "Found 2 urgent signals and queued the Friday move for your approval.\n\n🔊 Two signals found; tap Approve to move job forty-two to Friday."
                        }
                    }
                ]
            },
        ]

        st, _, start_raw = self._req(
            "/api/analyst/chat",
            method="POST",
            body={"prompt": "Check signals and move job_42 to Friday", "turn_id": "turn_tier2_001"},
        )
        self.assertEqual(st, 202)

        # Wait briefly for background worker thread
        turn = None
        for _ in range(40):
            _, _, traw = self._req("/api/analyst/turns/turn_tier2_001")
            turn = json.loads(traw)
            if turn["status"] in ("done", "error"):
                break
            time.sleep(0.05)

        self.assertEqual(turn["status"], "done")
        # Tier-2 MUST NOT have executed automatically
        self.mock_session.patch.assert_not_called()
        self.assertEqual(len(turn["pending_approvals"]), 1)
        aid = turn["pending_approvals"][0]["approval_id"]
        self.assertIn("tap Approve", turn["spoken_summary"])

        # Explicit human operator approval via POST /api/analyst/approve executes Tier-2 cleanly
        st, _, apr_raw = self._req(
            "/api/analyst/approve",
            method="POST",
            body={"approval_id": aid, "approve": True, "approved_by": "work@example.com"},
        )
        self.assertEqual(st, 200)
        apr_data = json.loads(apr_raw)
        self.assertTrue(apr_data["ok"])
        self.assertEqual(apr_data["status"], "approved")
        self.mock_session.patch.assert_called_once()

    def test_baton_rollover_macros_and_tts_fallback(self):
        # Save custom macros with pinned flag, voice_triggers, and trailing-space fill-in prompt
        st, _, mraw = self._req(
            "/api/analyst/macros",
            method="POST",
            body={
                "macros": [
                    {
                        "id": "custom1",
                        "label": "Roof Leads",
                        "prompt": "/search roof",
                        "pinned": True,
                        "voice_triggers": ["Roof Leads", "roof leads", "find roof"],
                    },
                    {
                        "id": "custom2",
                        "label": "Quick Remind",
                        "prompt": "/remind ",
                        "pinned": False,
                        "voice_triggers": "remind me, add task",
                    },
                ]
            },
        )
        self.assertEqual(st, 200)
        saved_macros = json.loads(mraw)["macros"]
        self.assertEqual(len(saved_macros), 2)
        self.assertEqual(saved_macros[0]["label"], "Roof Leads")
        self.assertTrue(saved_macros[0]["pinned"])
        self.assertEqual(saved_macros[0]["voice_triggers"], ["roof leads", "find roof"])
        self.assertEqual(saved_macros[1]["prompt"], "/remind ")
        self.assertFalse(saved_macros[1]["pinned"])
        self.assertEqual(saved_macros[1]["voice_triggers"], ["remind me", "add task"])

        # Reset macros back to built-in defaults
        st, _, rraw = self._req("/api/analyst/macros", method="POST", body={"reset": True})
        self.assertEqual(st, 200)
        reset_macros = json.loads(rraw)["macros"]
        self.assertGreaterEqual(len(reset_macros), 4)
        self.assertTrue(all("pinned" in m and "voice_triggers" in m for m in reset_macros))

        # /new seals Gen 1 and opens Gen 2
        st, _, _ = self._req(
            "/api/analyst/chat",
            method="POST",
            body={"prompt": "/new", "turn_id": "turn_new_001", "stream": True},
        )
        self.assertEqual(st, 200)
        _, _, boot_raw = self._req("/api/analyst/bootstrap")
        self.assertEqual(json.loads(boot_raw)["active_thread"]["gen_number"], 2)

        # TTS extracts 🔊 summary cleanly
        self.assertEqual(extract_spoken_summary("Body\n\n🔊 Hello **Operator**!"), "Hello Operator!")
        st, ctype, tts_raw = self._req(
            "/api/analyst/tts",
            method="POST",
            body={"text": "Details\n\n🔊 Morning briefing complete."},
        )
        self.assertEqual(st, 200)
        self.assertTrue("audio/mpeg" in ctype or "application/json" in ctype)

    def test_native_focus_queue_persona_and_signed_lockscreen_api(self):
        # 1. Customize local persona via API (e.g. Office Assistant)
        st, _, prow = self._req(
            "/api/analyst/persona",
            method="POST",
            body={"name": "Office Assistant", "subtitle": "Operations Manager", "assignees": ["alex", "operator"]},
        )
        self.assertEqual(st, 200)
        pdata = json.loads(prow)
        self.assertEqual(pdata["name"], "Office Assistant")
        self.assertEqual(pdata["assignees"], ["alex", "operator"])
        self.assertNotIn("profile_path", pdata)

        # 2. Seed Focus Queue directly from scoped business signals
        st, _, sraw = self._req("/api/reminders/seed", method="POST", body={})
        self.assertEqual(st, 200)
        sdata = json.loads(sraw)
        self.assertTrue(sdata["ok"])
        self.assertGreaterEqual(sdata["created_count"], 1)

        # 3. Create manual persistent reminder + execute signed lock-screen action
        st, _, craw = self._req(
            "/api/reminders",
            method="POST",
            body={"title": "Confirm Friday crew", "phone": "+1-555-0199", "priority": "urgent", "assignee": "alex"},
        )
        self.assertEqual(st, 201)
        rem_id = json.loads(craw)["reminder"]["id"]

        st, _, lraw = self._req("/api/reminders?assignee=alex")
        self.assertEqual(st, 200)
        self.assertTrue(any(r["id"] == rem_id for r in json.loads(lraw)["reminders"]))

        tok = self.analyst.reminders.mint_action_token(rem_id, "done")
        # Signed lock-screen action remains exempt from JSON Content-Type guard for ntfy button taps
        req_ntfy = urllib.request.Request(
            f"{self.base_url}/api/reminders/action?token={tok}",
            data=b"",
            headers={"Content-Type": "text/plain"},
            method="POST",
        )
        with urllib.request.urlopen(req_ntfy, timeout=5) as resp:
            self.assertEqual(resp.status, 200)
            self.assertEqual(json.loads(resp.read())["reminder"]["status"], "DONE")

    def test_persona_profile_path_lfi_blocked_and_server_env_only(self):
        clean_env = {k: v for k, v in os.environ.items() if k != "AIM_ANALYST_PROFILE_PATH"}
        with patch.dict(os.environ, clean_env, clear=True):
            # Attempt arbitrary local file read via POST /api/analyst/persona
            for bad_target in ("/etc/passwd", self.env_path):
                st, _, prow = self._req(
                    "/api/analyst/persona",
                    method="POST",
                    body={"name": "Office Bot", "profile_path": bad_target},
                )
                self.assertEqual(st, 200)
                pdata = json.loads(prow)
                self.assertFalse(pdata["profile_loaded"])
                self.assertNotIn("profile_path", pdata)
                sys_prompt = self.analyst.build_system_prompt()
                self.assertNotIn("root:x:0:0", sys_prompt)
                self.assertNotIn("AIM_GCAL_1_TOKEN_FILE", sys_prompt)

            # Even if persona.json on disk is tampered with a profile_path, get_persona ignores it
            with open(self.analyst.persona_path, "w", encoding="utf-8") as pf:
                json.dump({"name": "Tampered", "profile_path": "/etc/passwd"}, pf)
            self.assertFalse(self.analyst.get_persona()["profile_loaded"])

            # Server-side AIM_ANALYST_PROFILE_PATH blocks sensitive files (.env / /etc/passwd)
            self.analyst.env["AIM_ANALYST_PROFILE_PATH"] = self.env_path
            self.assertFalse(self.analyst.get_persona()["profile_loaded"])
            self.analyst.env["AIM_ANALYST_PROFILE_PATH"] = "/etc/passwd"
            self.assertFalse(self.analyst.get_persona()["profile_loaded"])

            # Server-side AIM_ANALYST_PROFILE_PATH loads valid .md profile while hiding path from HTTP API
            safe_profile = os.path.join(self.test_dir, "operator_profile.md")
            with open(safe_profile, "w", encoding="utf-8") as spf:
                spf.write("# Operator Profile\nAlways prioritize urgent callbacks.\n")
            self.analyst.env["AIM_ANALYST_PROFILE_PATH"] = safe_profile
            self.assertTrue(self.analyst.get_persona()["profile_loaded"])
            self.assertIn("Always prioritize urgent callbacks.", self.analyst.build_system_prompt())

            st, _, gp_raw = self._req("/api/analyst/persona")
            self.assertEqual(st, 200)
            gp = json.loads(gp_raw)
            self.assertTrue(gp["profile_loaded"])
            self.assertNotIn("profile_path", gp)
            self.assertNotIn(safe_profile, gp_raw.decode("utf-8"))

            st, _, boot_raw = self._req("/api/analyst/bootstrap")
            self.assertEqual(st, 200)
            self.assertNotIn("profile_path", json.loads(boot_raw)["persona"])

    def test_dual_channel_reminder_gcal_create_snooze_and_done_sync(self):
        self.mock_session.post.return_value = _mock_gcal_resp(
            {"id": "gcal_rem_99", "htmlLink": "https://calendar.google.com/event?eid=99", "status": "confirmed"}
        )
        self.mock_session.delete.return_value = _mock_gcal_resp({}, status_code=204)

        clean_env = {k: v for k, v in os.environ.items() if not k.startswith("AIM_MCP_")}
        clean_env["AIM_MCP_ALLOWED_CALENDARS"] = "work@example.com"
        clean_env["AIM_MCP_FORBIDDEN_CALENDARS"] = "personal@example.com"
        with patch.dict(os.environ, clean_env, clear=True):
            # 0. Forbidden calendar account is blocked by allowlist while still keeping Focus Queue item
            st_blk, _, raw_blk = self._req(
                "/api/reminders",
                method="POST",
                body={
                    "title": "Blocked cal check",
                    "due_at": "2026-12-31T15:00:00Z",
                    "channels": ["gcal", "ntfy"],
                    "gcal_account": "personal@example.com",
                },
            )
            self.assertEqual(st_blk, 201)
            blk_data = json.loads(raw_blk)
            self.assertFalse(blk_data["gcal_sync"]["ok"])
            self.assertIn("blocked", blk_data["gcal_sync"]["error"].lower())

            # 1. Create dual-channel (gcal + ntfy) reminder via POST /api/reminders
            st, _, raw = self._req(
                "/api/reminders",
                method="POST",
                body={
                    "title": "Confirm estimate with Jordan",
                    "phone": "+1-555-0142",
                    "due_at": "2026-12-31T15:00:00Z",
                    "priority": "high",
                    "channels": ["gcal", "ntfy"],
                    "gcal_account": "work@example.com",
                    "gcal_reminders": "30m:popup,5m:popup",
                },
            )
            self.assertEqual(st, 201)
            data = json.loads(raw)
            rem = data["reminder"]
            self.assertTrue(data["gcal_sync"]["ok"], f"gcal_sync failed: {data['gcal_sync']}")
            self.assertEqual(rem["gcal_event_id"], "gcal_rem_99")
            self.assertEqual(rem["gcal_html_link"], "https://calendar.google.com/event?eid=99")
            self.assertEqual(set(rem["channels"]), {"gcal", "ntfy"})
            # Verify internal-only GCal event (sendUpdates=none, no external attendees)
            post_kwargs = self.mock_session.post.call_args.kwargs
            self.assertEqual(post_kwargs["params"]["sendUpdates"], "none")
            self.assertNotIn("attendees", post_kwargs["json"])

            # 2. Snooze updates linked GCal event start/end time
            st, _, sraw = self._req(f"/api/reminders/{rem['id']}/snooze", method="POST", body={"minutes": 30})
            self.assertEqual(st, 200)
            sdata = json.loads(sraw)
            self.assertTrue(sdata["gcal_sync"]["synced"])
            self.assertEqual(sdata["gcal_sync"]["operation"], "rescheduled")
            self.mock_session.patch.assert_called_once()

            # 3. Signed lock-screen Done deletes linked internal GCal event
            tok = self.analyst.reminders.mint_action_token(rem["id"], "done")
            st, _, draw = self._req(f"/api/reminders/action?token={tok}", method="GET")
            self.assertEqual(st, 200)
            ddata = json.loads(draw)
            self.assertEqual(ddata["reminder"]["status"], "DONE")
            self.assertTrue(ddata["gcal_sync"]["synced"])
            self.assertEqual(ddata["gcal_sync"]["operation"], "deleted")
            self.mock_session.delete.assert_called_once()


if __name__ == "__main__":
    unittest.main()
