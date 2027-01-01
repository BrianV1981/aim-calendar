#!/usr/bin/env python3
"""
Unit & Integration Tests for Scoped Streamable HTTP MCP Server (Issue #52).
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

from core.mcp_server import MCPConfig, MCPScope, create_mcp_server
from core.web_ui import WebUIContext


def _mock_gcal_resp(payload, status_code=200):
    r = MagicMock()
    r.status_code = status_code
    r.json.return_value = payload
    r.raise_for_status.return_value = None
    return r


class TestAimCalendarMCPServer(unittest.TestCase):
    def setUp(self):
        self.test_dir = tempfile.mkdtemp(prefix="aim_test_mcp_")
        os.makedirs(os.path.join(self.test_dir, "conversations", "daily_notes"), exist_ok=True)
        os.makedirs(os.path.join(self.test_dir, "conversations", "clusters", "business", "daily_notes"), exist_ok=True)
        os.makedirs(os.path.join(self.test_dir, "conversations", "mailboxes", "ops", "daily_notes"), exist_ok=True)
        os.makedirs(os.path.join(self.test_dir, "conversations", "mailboxes", "personal", "daily_notes"), exist_ok=True)
        os.makedirs(os.path.join(self.test_dir, "conversations", "gcal", "work_example.com", "daily_notes"), exist_ok=True)
        os.makedirs(os.path.join(self.test_dir, "conversations", "gcal", "personal_example.com", "daily_notes"), exist_ok=True)
        os.makedirs(os.path.join(self.test_dir, "conversations", "gcal_archive"), exist_ok=True)

        with open(os.path.join(self.test_dir, "VERSION"), "w", encoding="utf-8") as f:
            f.write("1.4.0\n")

        with open(os.path.join(self.test_dir, "conversations", "clusters", "business", "daily_notes", "2026-12-28.md"), "w", encoding="utf-8") as f:
            f.write(
                "---\ndate: 2026-12-28\n---\n# Daily Log: 2026-12-28\n\n"
                "- **[09:30 AM] Received Email** (Jordan Miller): Estimate #2048 roof soft wash quote $685\n"
            )
        with open(os.path.join(self.test_dir, "conversations", "mailboxes", "personal", "daily_notes", "2026-12-28.md"), "w", encoding="utf-8") as f:
            f.write(
                "---\ndate: 2026-12-28\n---\n# Daily Log: 2026-12-28\n\n"
                "- **[10:00 AM] Received Email** (Bank): TOP_SECRET_PERSONAL_TOKEN roof soft wash\n"
            )

        self.env_path = os.path.join(self.test_dir, ".env")
        with open(self.env_path, "w", encoding="utf-8") as f:
            f.write(
                'AIM_GCAL_1_USER="personal@example.com"\n'
                'AIM_GCAL_1_TOKEN_FILE="/tmp/tok_p.json"\n'
                'AIM_GCAL_1_CALENDAR_IDS="personal@example.com"\n'
                'AIM_GCAL_1_PRIMARY_CALENDAR_ID="personal@example.com"\n'
                'AIM_GCAL_1_TIMEZONE="America/New_York"\n'
                'AIM_GCAL_2_USER="work@example.com"\n'
                'AIM_GCAL_2_TOKEN_FILE="/tmp/tok_w.json"\n'
                'AIM_GCAL_2_CALENDAR_IDS="work@example.com"\n'
                'AIM_GCAL_2_PRIMARY_CALENDAR_ID="work@example.com"\n'
                'AIM_GCAL_2_TIMEZONE="America/New_York"\n'
            )

        with open(os.path.join(self.test_dir, "conversations", "gcal_archive", ".gcal_sync_manifest.json"), "w", encoding="utf-8") as mf:
            json.dump(
                {
                    "calendars": {
                        "personal@example.com::personal@example.com": {"calendar_id": "personal@example.com", "active_events": 40},
                        "work@example.com::work@example.com": {"calendar_id": "work@example.com", "active_events": 1450},
                    }
                },
                mf,
            )

        self.mock_session = MagicMock()
        self.mock_session.get.return_value = _mock_gcal_resp(
            {"items": [{"id": "job_1", "summary": "Barrel-Tile Soft Wash ($685)", "start": {"dateTime": "2026-12-29T09:30:00-05:00"}}]}
        )
        self.mock_session.post.return_value = _mock_gcal_resp(
            {"id": "rem_99", "summary": "[Reminder] Call Jordan", "status": "confirmed"}
        )
        self.mock_session.patch.return_value = _mock_gcal_resp(
            {"id": "job_1", "summary": "Barrel-Tile Soft Wash ($685) — Moved to Friday", "status": "confirmed"}
        )

        self.ui_ctx = WebUIContext(
            repo_root=self.test_dir,
            env_path=self.env_path,
            http_session_factory=lambda: self.mock_session,
            token_resolver=lambda tf, env: "mock-gcal-bearer",
        )
        self.token = "mcp-secret-token-98765"
        self.drafts_dir = os.path.join(self.test_dir, "conversations", "mcp_drafts")
        self.mcp_cfg = MCPConfig(
            host="127.0.0.1",
            port=0,
            token=self.token,
            drafts_dir=self.drafts_dir,
            auth_fail_limit=3,
            auth_fail_window_seconds=60,
            scope=MCPScope(
                allowed_sources={"cluster:business", "mailbox:ops", "gcal:work_example.com"},
                forbidden_sources={"mailbox:personal"},
                allowed_calendars={"work@example.com"},
                forbidden_calendars={"personal@example.com"},
            ),
        )
        self.server = create_mcp_server(ui_ctx=self.ui_ctx, config=self.mcp_cfg)
        self.base_url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def _http(self, method: str, path: str, body=None, headers=None):
        raw = json.dumps(body).encode("utf-8") if body is not None else None
        hdrs = dict(headers or {})
        if raw is not None:
            hdrs.setdefault("Content-Type", "application/json")
        req = urllib.request.Request(f"{self.base_url}{path}", data=raw, headers=hdrs, method=method)
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                data = resp.read()
                parsed = json.loads(data.decode("utf-8")) if data else None
                return resp.status, dict(resp.headers.items()), parsed
        except urllib.error.HTTPError as err:
            data = err.read()
            try:
                parsed = json.loads(data.decode("utf-8")) if data else None
            except Exception:
                parsed = data.decode("utf-8", errors="ignore")
            return err.code, dict(err.headers.items()), parsed

    def _rpc(self, method: str, params=None, *, req_id=1, session_id=None, token=None):
        hdrs = {"Authorization": f"Bearer {token if token is not None else self.token}"}
        if session_id:
            hdrs["Mcp-Session-Id"] = session_id
        payload = {"jsonrpc": "2.0", "method": method}
        if req_id is not None:
            payload["id"] = req_id
        if params is not None:
            payload["params"] = params
        return self._http("POST", "/mcp", body=payload, headers=hdrs)

    def test_health_auth_and_non_loopback_no_auth_guard(self):
        # Health GET & HEAD unauthenticated
        st, _, data = self._http("GET", "/health")
        self.assertEqual(st, 200)
        self.assertEqual(data["service"], "aim-calendar-mcp")
        self.assertEqual(data["tools"], 9)

        st, _, _ = self._http("HEAD", "/health")
        self.assertEqual(st, 200)

        # Missing / invalid Bearer -> 401
        st, _, _ = self._http("POST", "/mcp", body={"jsonrpc": "2.0", "id": 1, "method": "ping"})
        self.assertEqual(st, 401)
        st, _, _ = self._rpc("ping", token="wrong-token")
        self.assertEqual(st, 401)

        # Empty server token -> 503 fail-closed
        orig = self.server.config.token
        try:
            self.server.config.token = ""
            st, _, data = self._rpc("ping")
            self.assertEqual(st, 503)
            self.assertEqual(data["error"], "server_unconfigured")
        finally:
            self.server.config.token = orig

        # Refuses non-loopback binding with no_auth_local=True
        with self.assertRaises(ValueError):
            MCPConfig(host="0.0.0.0", port=8767, token="", no_auth_local=True)

        # MCPConfig.from_env handles empty/unset CSV env vars cleanly
        empty_cfg = MCPConfig.from_env({})
        self.assertEqual(empty_cfg.allowed_approvers, set())
        self.assertEqual(empty_cfg.scope.allowed_sources, set())

    def test_streamable_http_lifecycle_sessions_and_tool_catalog(self):
        # 1. initialize -> returns Mcp-Session-Id + capabilities
        st, hdrs, data = self._rpc("initialize", {"clientInfo": {"name": "muse", "version": "1.0"}}, req_id=1)
        self.assertEqual(st, 200)
        hl = {k.lower(): v for k, v in hdrs.items()}
        sid = hl.get("mcp-session-id")
        self.assertTrue(sid)
        self.assertEqual(data["result"]["protocolVersion"], "2025-03-26")

        # 2. notifications/initialized -> 202 Accepted
        st, _, _ = self._rpc("notifications/initialized", req_id=None, session_id=sid)
        self.assertEqual(st, 202)

        # 3. tools/list -> 9 scoped tools (7 Tier-1 + get_recent_business_signals + Tier-2 approval-gated update_calendar_event)
        st, _, data = self._rpc("tools/list", req_id=2, session_id=sid)
        self.assertEqual(st, 200)
        names = [t["name"] for t in data["result"]["tools"]]
        self.assertEqual(
            names,
            [
                "get_exocortex_overview",
                "list_vaults",
                "get_daily_timeline",
                "search_exocortex",
                "list_calendar_events",
                "create_internal_reminder",
                "draft_message",
                "get_recent_business_signals",
                "update_calendar_event",
            ],
        )

        # 4. DELETE /mcp terminates session -> subsequent use returns 404
        st, _, _ = self._http(
            "DELETE",
            "/mcp",
            headers={"Authorization": f"Bearer {self.token}", "Mcp-Session-Id": sid},
        )
        self.assertEqual(st, 200)
        st, _, _ = self._rpc("ping", req_id=3, session_id=sid)
        self.assertEqual(st, 404)

    def test_scope_isolation_blocks_forbidden_vaults_and_calendars(self):
        # Overview & list_vaults exclude mailbox:personal and personal@example.com
        st, _, ov = self._rpc("tools/call", {"name": "get_exocortex_overview", "arguments": {}})
        self.assertEqual(st, 200)
        ov_data = ov["result"]["structuredContent"]
        self.assertEqual(ov_data["scoped_calendar_accounts"], ["work@example.com"])
        self.assertNotIn("mailbox:personal", ov_data["scoped_vault_ids"])
        self.assertNotIn("gcal:personal_example.com", ov_data["scoped_vault_ids"])
        self.assertIn("cluster:business", ov_data["scoped_vault_ids"])

        # Direct timeline read on forbidden vault -> isError=True
        st, _, res = self._rpc("tools/call", {"name": "get_daily_timeline", "arguments": {"source": "mailbox:personal"}})
        self.assertEqual(st, 200)
        self.assertTrue(res["result"]["isError"])
        self.assertIn("Forbidden", res["result"]["content"][0]["text"])

        # Global scoped search matches business quote and NEVER leaks TOP_SECRET_PERSONAL_TOKEN
        st, _, sres = self._rpc("tools/call", {"name": "search_exocortex", "arguments": {"query": "roof soft wash"}})
        self.assertEqual(st, 200)
        sdata = sres["result"]["structuredContent"]
        self.assertEqual(sdata["count"], 1)
        self.assertEqual(sdata["results"][0]["source"], "cluster:business")
        self.assertNotIn("TOP_SECRET_PERSONAL_TOKEN", json.dumps(sdata))

        # Forbidden calendar account blocked
        st, _, cres = self._rpc("tools/call", {"name": "list_calendar_events", "arguments": {"account": "personal@example.com"}})
        self.assertEqual(st, 200)
        self.assertTrue(cres["result"]["isError"])

        # Allowed calendar works cleanly
        st, _, cres = self._rpc("tools/call", {"name": "list_calendar_events", "arguments": {"days": 7}})
        self.assertEqual(st, 200)
        self.assertFalse(cres["result"]["isError"])
        self.assertEqual(cres["result"]["structuredContent"]["account"], "work@example.com")
        self.assertEqual(len(cres["result"]["structuredContent"]["events"]), 1)

    def test_tier1_internal_reminder_and_local_draft_message(self):
        # 1. create_internal_reminder auto-prefixes [Reminder] and hard-locks attendees=None & sendUpdates=none
        st, _, res = self._rpc(
            "tools/call",
            {
                "name": "create_internal_reminder",
                "arguments": {
                    "title": "Call Jordan",
                    "start": "2026-12-29T09:00",
                    "duration_minutes": 15,
                    "description": "Confirm gate code #4821",
                },
            },
        )
        self.assertEqual(st, 200)
        self.assertFalse(res["result"]["isError"])
        post_kwargs = self.mock_session.post.call_args.kwargs
        self.assertEqual(post_kwargs["json"]["summary"], "[Reminder] Call Jordan")
        self.assertNotIn("attendees", post_kwargs["json"])
        self.assertEqual(post_kwargs["params"]["sendUpdates"], "none")

        # 2. draft_message writes local markdown draft and NEVER sends externally
        st, _, dres = self._rpc(
            "tools/call",
            {
                "name": "draft_message",
                "arguments": {
                    "channel": "email",
                    "recipient": "jordan@example.com",
                    "subject": "Estimate #2048 Follow-Up",
                    "body": "Hi Jordan, confirming Tuesday at 9:30 AM!",
                },
            },
        )
        self.assertEqual(st, 200)
        self.assertFalse(dres["result"]["isError"])
        ddata = dres["result"]["structuredContent"]
        self.assertTrue(ddata["drafted"])
        self.assertFalse(ddata["sent"])
        self.assertTrue(os.path.isfile(ddata["path"]))
        with open(ddata["path"], "r", encoding="utf-8") as df:
            txt = df.read()
        self.assertIn("NOT SENT", txt)
        self.assertIn("Estimate #2048 Follow-Up", txt)

    def test_recent_business_signals_and_tier2_update_calendar_event(self):
        # 1. get_recent_business_signals classifies business lead & blocks forbidden vault
        st, _, sig_res = self._rpc(
            "tools/call",
            {"name": "get_recent_business_signals", "arguments": {"date": "2026-12-28"}},
        )
        self.assertEqual(st, 200)
        self.assertFalse(sig_res["result"]["isError"])
        sdata = sig_res["result"]["structuredContent"]
        self.assertEqual(sdata["signal_count"], 1)
        self.assertEqual(sdata["signals"][0]["signal"], "HIGH-VALUE LEAD")
        self.assertEqual(sdata["signals"][0]["source"], "cluster:business")
        self.assertEqual(sdata["scanned_dates"].get("cluster:business"), "2026-12-28")

        st, _, blocked = self._rpc(
            "tools/call",
            {"name": "get_recent_business_signals", "arguments": {"sources": ["mailbox:personal"]}},
        )
        self.assertEqual(st, 200)
        self.assertTrue(blocked["result"]["isError"])

        # 2. update_calendar_event rejects unapproved or non-allowlisted approver (never mutates GCal)
        self.mock_session.patch.reset_mock()
        st, _, unapproved = self._rpc(
            "tools/call",
            {
                "name": "update_calendar_event",
                "arguments": {
                    "event_id": "job_1",
                    "title": "Moved to Friday",
                    "operator_approved": False,
                    "approved_by": "work@example.com",
                },
            },
        )
        self.assertEqual(st, 200)
        self.assertFalse(unapproved["result"]["isError"])
        udata = unapproved["result"]["structuredContent"]
        self.assertFalse(udata["ok"])
        self.assertTrue(udata["requires_approval"])
        self.assertEqual(udata["tier"], "tier2_approval")
        self.mock_session.patch.assert_not_called()

        st, _, bad_approver = self._rpc(
            "tools/call",
            {
                "name": "update_calendar_event",
                "arguments": {
                    "event_id": "job_1",
                    "title": "Moved to Friday",
                    "operator_approved": True,
                    "approved_by": "attacker@evil.example",
                },
            },
        )
        self.assertEqual(st, 200)
        self.assertFalse(bad_approver["result"]["structuredContent"]["ok"])
        self.mock_session.patch.assert_not_called()

        # 3. update_calendar_event succeeds when operator_approved=True & allowlisted approver, locking sendUpdates=none
        st, _, approved = self._rpc(
            "tools/call",
            {
                "name": "update_calendar_event",
                "arguments": {
                    "event_id": "job_1",
                    "account": "work@example.com",
                    "title": "Barrel-Tile Soft Wash ($685) — Moved to Friday",
                    "operator_approved": True,
                    "approved_by": "work@example.com",
                },
            },
        )
        self.assertEqual(st, 200)
        self.assertFalse(approved["result"]["isError"])
        adata = approved["result"]["structuredContent"]
        self.assertTrue(adata["ok"])
        self.assertEqual(adata["tier"], "tier2_approval")
        self.assertEqual(adata["approved_by"], "work@example.com")
        patch_kwargs = self.mock_session.patch.call_args.kwargs
        self.assertEqual(patch_kwargs["params"]["sendUpdates"], "none")

        # 4. Forbidden calendar is always blocked even with operator_approved=True
        st, _, forb_cal = self._rpc(
            "tools/call",
            {
                "name": "update_calendar_event",
                "arguments": {
                    "event_id": "job_1",
                    "account": "personal@example.com",
                    "title": "Should Block",
                    "operator_approved": True,
                    "approved_by": "work@example.com",
                },
            },
        )
        self.assertEqual(st, 200)
        self.assertTrue(forb_cal["result"]["isError"])

    def test_cors_options_preflight_and_failed_auth_rate_limiting(self):
        # 1. Allowed browser MCP client origin gets 204 + bounded CORS headers
        st, hdrs, _ = self._http(
            "OPTIONS",
            "/mcp",
            headers={
                "Origin": "https://agent.meta.ai",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "Authorization, Content-Type",
            },
        )
        self.assertEqual(st, 204)
        hl = {k.lower(): v for k, v in hdrs.items()}
        self.assertEqual(hl.get("access-control-allow-origin"), "https://agent.meta.ai")
        self.assertIn("POST", hl.get("access-control-allow-methods", ""))
        self.assertIn("Authorization", hl.get("access-control-allow-headers", ""))
        self.assertIn("Mcp-Session-Id", hl.get("access-control-expose-headers", ""))

        # 2. Untrusted origin gets 204 without Access-Control-Allow-Origin
        st, hdrs_bad, _ = self._http("OPTIONS", "/mcp", headers={"Origin": "https://evil.example"})
        self.assertEqual(st, 204)
        hl_bad = {k.lower(): v for k, v in hdrs_bad.items()}
        self.assertNotIn("access-control-allow-origin", hl_bad)

        # 3. Repeated failed Bearer auth bursts from one IP trigger 429 + Retry-After
        attacker_hdrs = {"Authorization": "Bearer wrong-token", "X-Forwarded-For": "203.0.113.42"}
        for _ in range(3):
            st, _, _ = self._http("POST", "/mcp", body={"jsonrpc": "2.0", "id": 1, "method": "ping"}, headers=attacker_hdrs)
            self.assertEqual(st, 401)
        st, rl_hdrs, rl_data = self._http(
            "POST",
            "/mcp",
            body={"jsonrpc": "2.0", "id": 1, "method": "ping"},
            headers={"Authorization": f"Bearer {self.token}", "X-Forwarded-For": "203.0.113.42"},
        )
        self.assertEqual(st, 429)
        self.assertEqual(rl_data["error"], "too_many_requests")
        self.assertIn("retry-after", {k.lower(): v for k, v in rl_hdrs.items()})

        # 4. Separate client IP remains unaffected
        st, _, ok_data = self._http(
            "POST",
            "/mcp",
            body={"jsonrpc": "2.0", "id": 9, "method": "ping"},
            headers={"Authorization": f"Bearer {self.token}", "X-Forwarded-For": "203.0.113.99"},
        )
        self.assertEqual(st, 200)
        self.assertEqual(ok_data["id"], 9)


if __name__ == "__main__":
    unittest.main()
