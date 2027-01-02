#!/usr/bin/env python3
"""
Unit & Integration Tests for Optional Local-First aim-md / Obsidian Calendar Provider (Issue #70)

Covers:
  - Multi-vault .env parsing, containment guards, and host-path redaction
  - Frontmatter event notes + Daily Notes + Obsidian/Dataview scheduled Markdown task parsing
  - Atomic bi-directional create / reschedule / complete / delete (never deleting user Daily Notes)
  - RFC-5545 .ics export with VALARM reminders
  - Option B isolated vault sync into `conversations/local_calendars/<vault>/daily_notes/`
  - Zero-Google Local-First standalone operation across WebUIContext, HTTP API, and MCP server
  - Multi-channel Focus Queue integration (#61 + #70: `local_vault` channel create/snooze/done)
  - Modular Onboarding Wizard JSON Plugin Contract v1 (`local-vault`)
"""

from __future__ import annotations

import http.client
import json
import os
import shutil
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone

from core.analyst_engine import AnalystEngine
from core.local_calendar_provider import (
    build_ics_feed,
    create_local_event,
    delete_local_event,
    export_vault_ics,
    list_local_events,
    load_local_vaults_from_env,
    public_vault_summary,
    sync_local_vaults,
    update_local_event,
)
from core.mcp_server import MCPConfig, MCPScope, ScopedCalendarMCPBackend
from core.web_ui import WebUIContext, create_server
from core.wizards import get_wizard
from core.wizards.env_store import EnvStore


class TestLocalCalendarProvider(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp(prefix="aim_test_local_cal_")
        self.repo_root = os.path.join(self.tmp, "repo")
        self.vault_dir = os.path.join(self.tmp, "my-aim-md-vault")
        os.makedirs(os.path.join(self.repo_root, "conversations", "daily_notes"), exist_ok=True)
        os.makedirs(os.path.join(self.vault_dir, "daily"), exist_ok=True)
        os.makedirs(os.path.join(self.vault_dir, "calendar", "events"), exist_ok=True)
        self.today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        self.tomorrow = (datetime.now(timezone.utc) + timedelta(days=1)).strftime("%Y-%m-%d")
        self.day_after = (datetime.now(timezone.utc) + timedelta(days=2)).strftime("%Y-%m-%d")

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _vault_env(self) -> dict:
        return {
            "AIM_LOCAL_VAULT_PATHS": f"notes={self.vault_dir}",
            "AIM_LOCAL_VAULT_TIMEZONE": "America/New_York",
        }

    def test_env_loading_containment_and_redaction(self) -> None:
        env = {
            "AIM_LOCAL_VAULT_PATHS": f"notes={self.vault_dir},/etc/passwd,/proc/self",
        }
        vaults = load_local_vaults_from_env(env, repo_root=self.repo_root)
        self.assertEqual(len(vaults), 1)
        self.assertEqual(vaults[0]["name"], "notes")
        self.assertEqual(vaults[0]["account"], "local:notes")
        self.assertEqual(vaults[0]["source_id"], "vault:notes")

        pub = public_vault_summary(vaults[0], event_count=3)
        self.assertNotIn("path", pub)
        self.assertNotIn("ics_path", pub)
        self.assertNotIn(self.vault_dir, json.dumps(pub))
        self.assertEqual(pub["ics_url"], "/api/calendar/ics?vault=notes")
        self.assertEqual(pub["active_events"], 3)

    def test_parse_frontmatter_daily_notes_and_scheduled_tasks(self) -> None:
        # 1. Frontmatter event note
        fm_path = os.path.join(self.vault_dir, "calendar", "events", "sample_meeting.md")
        with open(fm_path, "w", encoding="utf-8") as fh:
            fh.write(
                f"---\n"
                f"type: event\n"
                f"title: Quarterly Architecture Sync\n"
                f"start: {self.tomorrow}T10:00:00-05:00\n"
                f"end: {self.tomorrow}T11:00:00-05:00\n"
                f"location: Studio Room B\n"
                f"reminders: 30m:popup,10m:email\n"
                f"status: confirmed\n"
                f"---\n\n"
                f"# Quarterly Architecture Sync\n\nReview local-first roadmap.\n"
            )

        # 2. Daily Note with inline time task + emoji task + dataview task + completed task
        dn_path = os.path.join(self.vault_dir, "daily", f"{self.tomorrow}.md")
        with open(dn_path, "w", encoding="utf-8") as fh:
            fh.write(
                f"# {self.tomorrow}\n\n"
                f"- [ ] 14:30 Prepare client walkthrough\n"
                f"- [ ] Submit quarterly invoice 📅 {self.day_after} 09:15\n"
                f"- [ ] Inspect equipment checklist [due:: {self.day_after}]\n"
                f"- [x] Completed errand 📅 {self.tomorrow}\n"
            )

        vault = load_local_vaults_from_env(self._vault_env(), repo_root=self.repo_root)[0]
        evs = list_local_events(vault, days=7)
        titles = [e["summary"] for e in evs]
        self.assertIn("Quarterly Architecture Sync", titles)
        self.assertIn("Prepare client walkthrough", titles)
        self.assertIn("Submit quarterly invoice", titles)
        self.assertIn("Inspect equipment checklist", titles)
        self.assertNotIn("Completed errand", titles)

        # Verify task completion updates exact line in place without deleting Daily Note
        task_ev = next(e for e in evs if e["summary"] == "Submit quarterly invoice")
        res = delete_local_event(vault, task_ev["id"])
        self.assertTrue(res.get("task_completed"))
        self.assertTrue(os.path.isfile(dn_path))
        with open(dn_path, "r", encoding="utf-8") as fh:
            updated_dn = fh.read()
        self.assertIn(f"- [x] Submit quarterly invoice 📅 {self.day_after} 09:15", updated_dn)
        self.assertIn("- [ ] 14:30 Prepare client walkthrough", updated_dn)

    def test_create_update_delete_and_ics_export(self) -> None:
        vault = load_local_vaults_from_env(self._vault_env(), repo_root=self.repo_root)[0]
        created = create_local_event(
            vault,
            title="Estimate Visit — Oak St",
            start=f"{self.tomorrow}T13:00",
            duration_minutes=45,
            location="123 Oak St",
            description="Measure roof pitch and verify gate code.",
            reminders="30m:popup,5m:popup",
        )
        self.assertTrue(created["id"].startswith("local:notes:"))
        self.assertEqual(created["provider"], "local_vault")
        full_md = os.path.join(vault["path"], created["rel_path"])
        self.assertTrue(os.path.isfile(full_md))

        # Verify .ics export generated cleanly with VALARM
        ics_path = export_vault_ics(vault)
        with open(ics_path, "r", encoding="utf-8") as fh:
            ics_text = fh.read()
        self.assertIn("BEGIN:VCALENDAR", ics_text)
        self.assertIn("SUMMARY:Estimate Visit — Oak St", ics_text)
        self.assertIn("LOCATION:123 Oak St", ics_text)
        self.assertIn("BEGIN:VALARM", ics_text)
        self.assertIn("TRIGGER:-PT30M", ics_text)

        # Reschedule & update title
        updated = update_local_event(
            vault,
            created["id"],
            title="Estimate Visit — Oak St (Confirmed)",
            start=f"{self.day_after}T15:00",
            location="123 Oak St, Unit 2",
        )
        self.assertEqual(updated["summary"], "Estimate Visit — Oak St (Confirmed)")
        self.assertEqual(updated["location"], "123 Oak St, Unit 2")

        # Delete vault-owned event note
        deleted = delete_local_event(vault, created["id"])
        self.assertTrue(deleted["deleted"])
        self.assertFalse(os.path.exists(full_md))

    def test_option_b_isolated_sync_and_zero_google_web_ui_and_mcp(self) -> None:
        env_path = os.path.join(self.repo_root, ".env")
        EnvStore(env_path).set_values(self._vault_env())

        vault = load_local_vaults_from_env(self._vault_env(), repo_root=self.repo_root)[0]
        create_local_event(
            vault,
            title="Zero-Google Planning Review",
            start=f"{self.tomorrow}T11:00",
            duration_minutes=30,
            description="No Google tokens required.",
        )

        # Option B isolated sync
        sync_res = sync_local_vaults(env=self._vault_env(), repo_root=self.repo_root, index_lancedb=False)
        self.assertTrue(sync_res["ok"])
        self.assertEqual(sync_res["vaults_synced"], 1)
        self.assertEqual(sync_res["events_synced"], 1)
        iso_note = os.path.join(self.repo_root, "conversations", "local_calendars", "notes", "daily_notes", f"{self.tomorrow}.md")
        self.assertTrue(os.path.isfile(iso_note))
        # Verify primary daily_notes stayed clean/untouched
        self.assertEqual(os.listdir(os.path.join(self.repo_root, "conversations", "daily_notes")), [])

        # WebUIContext + HTTP Server in Zero-Google mode
        ctx = WebUIContext(repo_root=self.repo_root, env_path=env_path)
        sources = ctx.discover_sources()
        self.assertTrue(any(s["id"] == "vault:notes" for s in sources))

        # Verify Timeline and Search parse Option B synced local vault Daily Notes (#72)
        tl = ctx.get_timeline(source_id="vault:notes", date_str=self.tomorrow)
        self.assertEqual(len(tl["entries"]), 1)
        self.assertIn("Zero-Google Planning Review", tl["entries"][0]["summary"])
        sr = ctx.search_memories("Zero-Google Planning", source_id="vault:notes")
        self.assertGreaterEqual(sr["count"], 1)

        server = create_server(host="127.0.0.1", port=0, ctx=ctx)
        port = server.server_address[1]
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        try:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            conn.request("GET", "/api/calendar/accounts", headers={"Host": f"127.0.0.1:{port}"})
            resp = conn.getresponse()
            body = resp.read().decode("utf-8")
            self.assertEqual(resp.status, 200)
            self.assertNotIn(self.vault_dir, body)  # No host paths leaked!
            data = json.loads(body)
            self.assertEqual(data["calendar_mode"], "zero_google_local")
            self.assertEqual(data["default_account"], "local:notes")

            # List events without specifying account -> auto-fallback to local vault
            conn.request("GET", "/api/calendar/events?days=7", headers={"Host": f"127.0.0.1:{port}"})
            resp2 = conn.getresponse()
            ev_data = json.loads(resp2.read().decode("utf-8"))
            self.assertEqual(resp2.status, 200)
            self.assertEqual(ev_data["provider"], "local_vault")
            self.assertEqual(len(ev_data["events"]), 1)
            self.assertEqual(ev_data["events"][0]["summary"], "Zero-Google Planning Review")

            # Download live .ics feed
            conn.request("GET", "/api/calendar/ics?vault=notes", headers={"Host": f"127.0.0.1:{port}"})
            resp3 = conn.getresponse()
            ics_body = resp3.read().decode("utf-8")
            self.assertEqual(resp3.status, 200)
            self.assertIn("text/calendar", resp3.getheader("Content-Type", ""))
            self.assertIn("SUMMARY:Zero-Google Planning Review", ics_body)
            conn.close()
        finally:
            server.shutdown()
            server.server_close()

        # MCP Server in Zero-Google mode
        mcp = ScopedCalendarMCPBackend(ctx, MCPConfig(no_auth_local=True, scope=MCPScope()))
        ov = mcp.tool_get_exocortex_overview({})
        self.assertEqual(ov["calendar_mode"], "zero_google_local")
        self.assertEqual(ov["default_calendar_account"], "local:notes")
        self.assertIn("notes", ov["scoped_local_vaults"])

        mcp_evs = mcp.tool_list_calendar_events({"days": 7})
        self.assertEqual(mcp_evs["provider"], "local_vault")
        self.assertEqual(len(mcp_evs["events"]), 1)

        mcp_rem = mcp.tool_create_internal_reminder(
            {"title": "Follow up with vendor", "start": f"{self.day_after}T10:00"}
        )
        self.assertEqual(mcp_rem["status"], "created")
        self.assertEqual(mcp_rem["account"], "local:notes")
        self.assertTrue(mcp_rem["event"]["id"].startswith("local:notes:"))

    def test_focus_queue_local_vault_channel_lifecycle(self) -> None:
        env = self._vault_env()
        eng = AnalystEngine(repo_root=self.repo_root, env=env)
        res = eng.create_focus_reminder_dual(
            {
                "title": "Confirm permit paperwork",
                "due_at": f"{self.tomorrow}T14:00:00Z",
                "channels": ["local_vault", "ntfy"],
                "notes": "Bring site drawing.",
            }
        )
        rem = res["reminder"]
        lv_sync = res["local_vault_sync"]
        self.assertTrue(lv_sync["ok"])
        self.assertEqual(rem["local_vault_name"], "notes")
        self.assertTrue(rem["local_event_id"].startswith("local:notes:"))
        self.assertIn("local_vault", rem["channels"])

        # Snooze -> updates Markdown event start
        snoozed = eng.reminders.snooze(rem["id"], minutes=60)
        sync_s = eng.sync_reminder_lifecycle_to_gcal(snoozed, "snooze")
        self.assertTrue(sync_s["local_vault"]["synced"])
        self.assertEqual(sync_s["local_vault"]["operation"], "rescheduled")

        # Mark done -> marks Markdown event completed
        done = eng.reminders.mark_done(rem["id"], note="Filed")
        sync_d = eng.sync_reminder_lifecycle_to_gcal(done, "done")
        self.assertTrue(sync_d["local_vault"]["synced"])
        self.assertEqual(sync_d["local_vault"]["operation"], "completed")

    def test_local_vault_onboarding_wizard_contract(self) -> None:
        wiz = get_wizard("local-vault")
        self.assertIsNotNone(wiz)
        env_store = EnvStore(os.path.join(self.repo_root, ".env"))

        st0 = wiz.status(env_store)
        self.assertFalse(st0["configured"])

        t_res = wiz.test({"path": self.vault_dir, "name": "notes"}, env_store)
        self.assertTrue(t_res["ok"])
        self.assertEqual(t_res["vault"], "notes")

        a_res = wiz.apply({"action": "add", "path": self.vault_dir, "name": "notes"}, env_store)
        self.assertTrue(a_res["ok"])
        self.assertTrue(wiz.status(env_store)["configured"])

        s_res = wiz.apply({"action": "sync"}, env_store)
        self.assertTrue(s_res["ok"])

        r_res = wiz.apply({"action": "remove", "name": "notes"}, env_store)
        self.assertTrue(r_res["ok"])
        self.assertFalse(wiz.status(env_store)["configured"])

    def test_aim_md_parity_fences_rollups_bare_due_and_frontmatter_offset(self) -> None:
        dn_dir = os.path.join(self.vault_dir, "Daily Notes")
        os.makedirs(dn_dir, exist_ok=True)
        dn_path = os.path.join(dn_dir, f"{self.tomorrow}.md")
        with open(dn_path, "w", encoding="utf-8") as fh:
            fh.write(
                f"---\n"
                f"date: {self.tomorrow}\n"
                f"weekday: Saturday\n"
                f"tags:\n"
                f"  - daily\n"
                f"---\n"
                f"# {self.tomorrow} — Saturday\n\n"
                f"## Focus & Schedule\n"
                f"- [ ] Unscheduled daily priority (should not appear as timed calendar event)\n"
                f"- [/] In-progress bare due task due:: {self.day_after}\n"
                f"- [-] Cancelled task 📅 {self.tomorrow}\n"
                f"```markdown\n"
                f"- [ ] Fenced example task 📅 {self.tomorrow}\n"
                f"```\n\n"
                f"<!-- aim-rollup:start -->\n"
                f"- [ ] Duplicate rolled-up task 📅 {self.tomorrow}\n"
                f"<!-- aim-rollup:end -->\n"
            )

        vault = load_local_vaults_from_env(self._vault_env(), repo_root=self.repo_root)[0]
        evs = list_local_events(vault, days=7)
        titles = [e["summary"] for e in evs]
        self.assertEqual(titles, ["In-progress bare due task"])
        self.assertEqual(evs[0]["status"], "in_progress")

        # Completing task in a note WITH YAML frontmatter must hit exact line!
        delete_local_event(vault, evs[0]["id"])
        with open(dn_path, "r", encoding="utf-8") as fh:
            updated = fh.read()
        self.assertIn(f"- [x] In-progress bare due task due:: {self.day_after}", updated)
        self.assertIn("- [ ] Unscheduled daily priority", updated)

    def test_aim_md_registry_import_and_google_first_hybrid_defaults(self) -> None:
        from core.local_calendar_provider import discover_aim_md_registry_vaults

        aim_md_yaml = os.path.join(self.tmp, "aim-md.yaml")
        dev_repo = os.path.join(self.tmp, "dev-repo")
        os.makedirs(os.path.join(dev_repo, ".git"), exist_ok=True)
        dev_wiki = os.path.join(dev_repo, "memory-wiki")
        os.makedirs(dev_wiki, exist_ok=True)

        with open(aim_md_yaml, "w", encoding="utf-8") as fh:
            fh.write(
                f"version: 1\n"
                f"active_vault_id: sovereign-notes\n"
                f"vaults:\n"
                f"- id: memory-wiki\n"
                f"  name: memory-wiki\n"
                f"  path: {dev_wiki}\n"
                f"- id: sovereign-notes\n"
                f"  name: Sovereign Notes\n"
                f"  path: {self.vault_dir}\n"
                f"  daily_folder: Daily Notes\n"
            )

        non_dev = discover_aim_md_registry_vaults(config_paths=[aim_md_yaml], include_dev_memory_wiki=False)
        self.assertEqual([v["id"] for v in non_dev], ["sovereign-notes"])

        # Import via LocalVaultWizard alongside an existing Google Calendar slot -> verify Google-First!
        env_path = os.path.join(self.repo_root, ".env")
        tok_file = os.path.join(self.repo_root, "gcal_tok.json")
        with open(tok_file, "w", encoding="utf-8") as tf:
            tf.write('{"access_token":"fake"}')
        env_store = EnvStore(env_path)
        env_store.set_values(
            {
                "AIM_GCAL_1_USER": "primary@work.example.com",
                "AIM_GCAL_1_TOKEN_FILE": tok_file,
                "AIM_GCAL_1_CALENDAR_IDS": "primary",
                "AIM_GCAL_1_PRIMARY_CALENDAR_ID": "primary",
            }
        )
        wiz = get_wizard("local-vault")
        imp = wiz.apply({"action": "import_aim_md", "config_path": aim_md_yaml}, env_store)
        self.assertTrue(imp["ok"])
        self.assertEqual(imp["imported"], ["sovereign-notes"])

        ctx = WebUIContext(repo_root=self.repo_root, env_path=env_path, token_resolver=lambda *_: "tok")
        cal_accts = ctx.list_calendar_accounts()
        self.assertEqual(cal_accts["calendar_mode"], "hybrid")
        # STRICT GOOGLE-FIRST INVARIANT: primary Google account stays default!
        self.assertEqual(cal_accts["default_account"], "primary@work.example.com")

        mcp = ScopedCalendarMCPBackend(ctx, MCPConfig(no_auth_local=True, scope=MCPScope()))
        ov = mcp.tool_get_exocortex_overview({})
        self.assertEqual(ov["calendar_mode"], "hybrid")
        self.assertEqual(ov["default_calendar_account"], "primary@work.example.com")
        self.assertIn("sovereign-notes", ov["scoped_local_vaults"])


if __name__ == "__main__":
    unittest.main()
