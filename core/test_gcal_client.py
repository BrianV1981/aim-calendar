#!/usr/bin/env python3
"""
Unit tests for Bi-Directional Google Calendar Engine & Onboarding Wizard (Issue #35):
  - core/gcal_client.py (reminders parsing, CRUD, paginated history + syncToken delta sync, 410 reset)
  - core/wizards/gcal_wizard.py (Contract v1 status/schema/test/apply/disconnect + registration in core/onboard.py)
  - core/calendar_sync.py (_get_gcal_access_token integration with AIM_GCAL_TOKEN_FILE)
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import MagicMock, patch

from core.calendar_sync import _get_gcal_access_token
from core.gcal_client import (
    create_event,
    delete_event,
    format_gcal_event_for_daily_note,
    list_calendars,
    parse_reminders_spec,
    sync_google_calendars,
    update_event,
)
from core.wizards import get_wizard
from core.wizards.env_store import EnvStore
from core.wizards.gcal_wizard import GCalWizard


def _mock_response(payload=None, status_code=200):
    resp = MagicMock()
    resp.status_code = status_code
    resp.json.return_value = payload if payload is not None else {}

    def _raise():
        if status_code >= 400:
            raise RuntimeError(f"HTTP {status_code}")

    resp.raise_for_status.side_effect = _raise
    return resp


class TestGCalClientAndWizard(unittest.TestCase):
    def setUp(self):
        self.test_dir = tempfile.mkdtemp(prefix="aim_test_gcal_")
        self.archive_dir = os.path.join(self.test_dir, "gcal_archive")
        self.vault_dir = os.path.join(self.test_dir, "gcal")
        self.clusters_dir = os.path.join(self.test_dir, "clusters")
        self.manifest_path = os.path.join(self.archive_dir, ".gcal_sync_manifest.json")
        self.token_path = os.path.join(self.test_dir, "google_gcal_jess.json")
        with open(self.token_path, "w", encoding="utf-8") as f:
            json.dump(
                {
                    "provider": "google",
                    "email": "team@work.example.com",
                    "client_id": "test-client",
                    "client_secret": "test-secret",
                    "access_token": "valid-access-token-123",
                    "refresh_token": "refresh-token-xyz",
                    "expires_at": int(time.time()) + 3600,
                    "scopes": ["https://www.googleapis.com/auth/calendar"],
                },
                f,
            )

    def tearDown(self):
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def test_parse_reminders_spec(self):
        self.assertEqual(
            parse_reminders_spec("30m, 1d"),
            {
                "useDefault": False,
                "overrides": [
                    {"method": "popup", "minutes": 30},
                    {"method": "popup", "minutes": 1440},
                ],
            },
        )
        self.assertEqual(
            parse_reminders_spec("15m:popup, 2h:email"),
            {
                "useDefault": False,
                "overrides": [
                    {"method": "popup", "minutes": 15},
                    {"method": "email", "minutes": 120},
                ],
            },
        )
        self.assertEqual(parse_reminders_spec("default"), {"useDefault": True})
        self.assertEqual(parse_reminders_spec("none"), {"useDefault": False, "overrides": []})
        with self.assertRaises(ValueError):
            parse_reminders_spec("bogus_unit")

    def test_create_update_delete_events_with_reminders(self):
        sess = MagicMock()
        sess.post.return_value = _mock_response({"id": "ev_new_1", "summary": "Roof Wash — Oak St"})
        sess.patch.return_value = _mock_response({"id": "ev_new_1", "summary": "Roof Wash — Oak St (Rescheduled)"})
        sess.delete.return_value = _mock_response({}, status_code=204)

        created = create_event(
            "tok",
            "team@work.example.com",
            title="Roof Wash — Oak St",
            start="2026-12-29T09:00",
            duration_minutes=90,
            location="123 Oak St, Clearwater FL",
            description="Gate code #4321",
            attendees=["client@example.org"],
            reminders="30m:popup,1d:email",
            http_session=sess,
        )
        self.assertEqual(created["id"], "ev_new_1")
        post_body = sess.post.call_args.kwargs["json"]
        self.assertEqual(post_body["start"]["dateTime"], "2026-12-29T09:00:00")
        self.assertEqual(post_body["end"]["dateTime"], "2026-12-29T10:30:00")
        self.assertEqual(post_body["reminders"]["overrides"], [
            {"method": "popup", "minutes": 30},
            {"method": "email", "minutes": 1440},
        ])
        self.assertEqual(post_body["attendees"], [{"email": "client@example.org"}])

        updated = update_event(
            "tok",
            "team@work.example.com",
            "ev_new_1",
            title="Roof Wash — Oak St (Rescheduled)",
            start="2026-12-30T10:00",
            end="2026-12-30T11:30",
            reminders="15m",
            http_session=sess,
        )
        self.assertEqual(updated["summary"], "Roof Wash — Oak St (Rescheduled)")
        patch_body = sess.patch.call_args.kwargs["json"]
        self.assertEqual(patch_body["reminders"]["overrides"], [{"method": "popup", "minutes": 15}])

        self.assertTrue(delete_event("tok", "team@work.example.com", "ev_new_1", http_session=sess))
        self.assertTrue(sess.delete.called)

    def test_full_history_sync_incremental_delta_and_410_recovery(self):
        ev1 = {
            "id": "job_101",
            "status": "confirmed",
            "summary": "Soft Wash — 456 Pine Ave",
            "location": "456 Pine Ave",
            "description": "Tile roof + driveway",
            "start": {"dateTime": "2026-12-20T09:00:00-05:00"},
            "end": {"dateTime": "2026-12-20T11:00:00-05:00"},
            "reminders": {"useDefault": False, "overrides": [{"method": "popup", "minutes": 30}]},
        }
        ev2 = {
            "id": "job_102",
            "status": "confirmed",
            "summary": "Estimate — Bayshore Blvd",
            "start": {"date": "2026-12-21"},
            "end": {"date": "2026-12-22"},
        }
        ev1_edited = dict(ev1, summary="Soft Wash — 456 Pine Ave (Confirmed $850)")
        ev2_cancelled = {"id": "job_102", "status": "cancelled"}

        call_state = {"mode": "initial"}

        def fake_get(url, headers=None, params=None, timeout=30):
            if "calendarList" in url:
                return _mock_response(
                    {
                        "items": [
                            {
                                "id": "team@work.example.com",
                                "summary": "Ops Schedule",
                                "primary": True,
                                "accessRole": "owner",
                                "timeZone": "America/New_York",
                            }
                        ]
                    }
                )
            params = params or {}
            if call_state["mode"] == "initial":
                if not params.get("pageToken"):
                    return _mock_response({"items": [ev1], "nextPageToken": "page2"})
                return _mock_response({"items": [ev2], "nextSyncToken": "sync_tok_v1"})
            if call_state["mode"] == "delta":
                self.assertEqual(params.get("syncToken"), "sync_tok_v1")
                return _mock_response({"items": [ev1_edited, ev2_cancelled], "nextSyncToken": "sync_tok_v2"})
            if call_state["mode"] == "expired":
                if params.get("syncToken") == "sync_tok_v2":
                    return _mock_response({}, status_code=410)
                return _mock_response({"items": [ev1_edited], "nextSyncToken": "sync_tok_v3"})
            raise AssertionError(f"Unexpected mode: {call_state['mode']}")

        sess = MagicMock()
        sess.get.side_effect = fake_get

        # 1. Initial paginated full history pull
        r1 = sync_google_calendars(
            "tok",
            ["team@work.example.com"],
            archive_dir=self.archive_dir,
            vault_dir=self.vault_dir,
            manifest_path=self.manifest_path,
            merge_clusters=["business"],
            clusters_dir=self.clusters_dir,
            http_session=sess,
        )
        self.assertEqual(r1["calendars_synced"], 1)
        self.assertEqual(r1["events_active_total"], 2)
        self.assertEqual(r1["notes_written"], 2)

        iso_note_20 = os.path.join(self.vault_dir, "Ops_Schedule", "daily_notes", "2026-12-20.md")
        iso_note_21 = os.path.join(self.vault_dir, "Ops_Schedule", "daily_notes", "2026-12-21.md")
        biz_note_20 = os.path.join(self.clusters_dir, "business", "daily_notes", "2026-12-20.md")
        self.assertTrue(os.path.isfile(iso_note_20))
        self.assertTrue(os.path.isfile(iso_note_21))
        self.assertTrue(os.path.isfile(biz_note_20))
        with open(iso_note_20, "r", encoding="utf-8") as f:
            self.assertIn("Soft Wash — 456 Pine Ave", f.read())

        # 2. Incremental delta sync: edit ev1, cancel ev2
        call_state["mode"] = "delta"
        r2 = sync_google_calendars(
            "tok",
            ["team@work.example.com"],
            archive_dir=self.archive_dir,
            vault_dir=self.vault_dir,
            manifest_path=self.manifest_path,
            merge_clusters=["business"],
            clusters_dir=self.clusters_dir,
            http_session=sess,
        )
        self.assertEqual(r2["events_active_total"], 1)
        self.assertEqual(r2["events_cancelled"], 1)
        with open(iso_note_20, "r", encoding="utf-8") as f:
            self.assertIn("Confirmed $850", f.read())
        self.assertFalse(os.path.exists(iso_note_21), "Cancelled sole event on 2026-12-21 should remove empty isolated note.")

        # 3. HTTP 410 expired syncToken recovery
        call_state["mode"] = "expired"
        r3 = sync_google_calendars(
            "tok",
            ["team@work.example.com"],
            archive_dir=self.archive_dir,
            vault_dir=self.vault_dir,
            manifest_path=self.manifest_path,
            http_session=sess,
        )
        self.assertEqual(r3["errors"], 0)
        self.assertEqual(r3["events_active_total"], 1)
        with open(self.manifest_path, "r", encoding="utf-8") as f:
            saved = json.load(f)
        self.assertEqual(saved["calendars"]["team@work.example.com"]["sync_token"], "sync_tok_v3")

    def test_gcal_wizard_registration_apply_test_and_calendar_sync_token(self):
        self.assertIsNotNone(get_wizard("gcal"), "gcal wizard must be registered in core/wizards")

        env_path = os.path.join(self.test_dir, ".env")
        store = EnvStore(env_path)

        sess = MagicMock()
        sess.get.return_value = _mock_response(
            {
                "items": [
                    {"id": "team@work.example.com", "summary": "Ops Schedule", "primary": True, "accessRole": "owner", "timeZone": "America/New_York"}
                ]
            }
        )
        wiz = GCalWizard(http_session_factory=lambda: sess)

        self.assertEqual(wiz.status(store)["state"], "unconfigured")

        res = wiz.apply(
            {
                "user": "team@work.example.com",
                "token_file": self.token_path,
                "calendar_ids": ["team@work.example.com"],
                "primary_calendar_id": "team@work.example.com",
                "merge_clusters": ["business"],
            },
            store,
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["status"]["state"], "ready")

        t_res = wiz.test({}, store)
        self.assertTrue(t_res["ok"])
        self.assertEqual(t_res["calendar_count"], 1)

        # Verify core/calendar_sync.py seamlessly uses AIM_GCAL_TOKEN_FILE!
        with patch.dict(os.environ, {"AIM_GCAL_TOKEN_FILE": self.token_path}, clear=False):
            os.environ.pop("AIM_GOOGLE_ACCESS_TOKEN", None)
            tok = _get_gcal_access_token()
        self.assertEqual(tok, "valid-access-token-123")

        disc = wiz.apply({"action": "disconnect"}, store)
        self.assertTrue(disc["ok"])
        self.assertEqual(disc["status"]["state"], "unconfigured")

    def test_direct_cli_execution_without_pythonpath(self):
        repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        script_path = os.path.join(repo_root, "core", "gcal_client.py")
        clean_env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
        proc = subprocess.run(
            [sys.executable, script_path, "--help"],
            capture_output=True,
            text=True,
            env=clean_env,
            cwd=tempfile.gettempdir(),
            check=False,
        )
        self.assertEqual(proc.returncode, 0, f"stderr: {proc.stderr}")
        self.assertIn("calendars", proc.stdout)
        self.assertIn("create", proc.stdout)
        self.assertIn("sync", proc.stdout)

    def test_onboard_main_interactive_signature_calls_gcal_wizard(self):
        """onboard.py passes input_fn=None, getpass_fn=None, output_fn=None from CLI; GCalWizard must default to builtin input/print."""
        import core.onboard as onboard_mod

        env_path = os.path.join(self.test_dir, ".env")
        output_lines = []
        fake_client = {"client_id": "cid", "client_secret": "csec", "source": "mock_creds.json"}
        inputs = iter(["1", "team@work.example.com"])
        with patch("core.wizards.gcal_wizard.discover_google_oauth_client", return_value=fake_client), \
             patch("builtins.input", side_effect=lambda prompt="": next(inputs)) as mock_inp, \
             patch("core.wizards.gcal_wizard.run_google_oauth_browser_flow", return_value={"ok": False, "error": "cancelled_in_test"}):
            rc = onboard_mod.main(
                ["gcal", "--env-file", env_path],
                input_fn=None,
                getpass_fn=None,
                output_fn=output_lines.append,
            )
        self.assertEqual(rc, 1)
        self.assertTrue(mock_inp.called, "input_fn=None must fall back to builtin input().")
        joined = "\n".join(output_lines)
        self.assertIn("Google Calendar Onboarding Wizard", joined)
        self.assertIn("cancelled_in_test", joined)

    def test_multi_account_slots_discovery_and_blank_isolated_default(self):
        """Multi-account GCal slots coexist cleanly; blank cluster prompt stays isolated-only; UTC defaults to America/New_York."""
        from core.gcal_client import load_gcal_accounts_from_env, load_gcal_config_from_env
        from core.wizards.gcal_wizard import discover_known_google_accounts

        env_path = os.path.join(self.test_dir, ".env")
        token_dir = os.path.join(self.test_dir, "tokens")
        os.makedirs(token_dir, exist_ok=True)
        store = EnvStore(env_path)

        # Pre-seed 2 IMAP Google accounts + 1 parked OAuth token (owner_personal)
        store.upsert_imap_account(host="imap.gmail.com", user="team@work.example.com", auth="oauth2", token_file=self.token_path, name="team_work")
        store.upsert_imap_account(host="imap.gmail.com", user="ops@example.com", auth="oauth2", token_file=self.token_path, name="ops_work")
        with open(os.path.join(token_dir, "google_owner_personal_gmail.com.json"), "w", encoding="utf-8") as f:
            json.dump({"provider": "google", "email": "owner@example.com"}, f)

        known = discover_known_google_accounts(store, token_dir=token_dir)
        self.assertEqual(known, ["team@work.example.com", "ops@example.com", "owner@example.com"])

        # Add Slot 1 (team_work) and Slot 2 (ops_work) via interactive flow with BLANK cluster prompt and UTC tz
        tok2 = os.path.join(token_dir, "google_gcal_ops_example.com.json")
        shutil.copy(self.token_path, tok2)

        sess = MagicMock()
        sess.get.return_value = _mock_response(
            {
                "items": [
                    {"id": "en.usa#holiday@group.v.calendar.google.com", "summary": "Holidays in United States", "primary": False, "accessRole": "reader", "timeZone": "UTC"},
                    {"id": "ops@example.com", "summary": "Acme Services Schedule", "primary": True, "accessRole": "owner", "timeZone": "UTC"},
                ]
            }
        )
        wiz = GCalWizard(http_session_factory=lambda: sess, token_dir=token_dir)
        # First add Slot 1 directly via apply, then add Slot 2 interactively choosing known account #2!
        r1 = wiz.apply({"user": "team@work.example.com", "token_file": self.token_path, "calendar_ids": ["team@work.example.com"]}, store)
        self.assertEqual(r1["slot"], 1)

        # Interactive answers: action=1 (add), pick known #2 (ops_work), cal #1 (primary sorted first!), blank clusters (isolated!), blank tz (America/New_York!), pull=n, action=5 (exit)
        answers = iter(["1", "2", "1", "", "", "n", "5"])
        lines = []
        fake_client = {"client_id": "cid", "client_secret": "csec", "source": "mock_creds.json"}
        with patch("core.wizards.gcal_wizard.discover_google_oauth_client", return_value=fake_client), \
             patch("core.wizards.gcal_wizard.run_google_oauth_browser_flow", return_value={"ok": True, "email": "ops@example.com", "token_file": tok2}):
            rc = wiz.run_interactive(store, input_fn=lambda p="": next(answers), output_fn=lines.append)

        self.assertEqual(rc, 0)
        env_loaded = store.load()
        accts = load_gcal_accounts_from_env(env_loaded)
        self.assertEqual(len(accts), 2)
        self.assertEqual(accts[0]["user"], "team@work.example.com")
        self.assertEqual(accts[1]["user"], "ops@example.com")
        # Primary calendar sorted first, blank cluster prompt = strictly isolated ([]), UTC -> America/New_York!
        self.assertEqual(accts[1]["calendar_ids"], ["ops@example.com"])
        self.assertEqual(accts[1]["merge_clusters"], [])
        self.assertEqual(accts[1]["timezone"], "America/New_York")

        picked = load_gcal_config_from_env(env_loaded, account="ops")
        self.assertEqual(picked["user"], "ops@example.com")

    def test_timezone_abbreviation_normalization_and_multichoice_prompts(self):
        """Common abbreviations (EST/CST/PST) normalize to IANA names, and multi-choice picks existing cluster & timezone."""
        from core.gcal_client import load_gcal_config_from_env, normalize_timezone_name

        self.assertEqual(normalize_timezone_name("EST"), "America/New_York")
        self.assertEqual(normalize_timezone_name("cst"), "America/Chicago")
        self.assertEqual(normalize_timezone_name("PST"), "America/Los_Angeles")
        self.assertEqual(normalize_timezone_name("America/New_York"), "America/New_York")

        env_path = os.path.join(self.test_dir, ".env")
        token_dir = os.path.join(self.test_dir, "tokens_mc")
        os.makedirs(token_dir, exist_ok=True)
        store = EnvStore(env_path)
        store.set_values({"AIM_EMAIL_CLUSTERS_JSON": '{"business":["team_work","ops_work"]}'})

        tok = os.path.join(token_dir, "google_gcal_work.json")
        shutil.copy(self.token_path, tok)
        sess = MagicMock()
        sess.get.return_value = _mock_response(
            {"items": [{"id": "work@example.com", "summary": "Work", "primary": True, "accessRole": "owner", "timeZone": "UTC"}]}
        )
        wiz = GCalWizard(http_session_factory=lambda: sess, token_dir=token_dir)
        # action=1, email='work@example.com', cal=1, cluster choice=2 ('business'), tz choice=2 (Central/America/Chicago), pull=n, exit=5
        answers = iter(["1", "work@example.com", "1", "2", "2", "n", "5"])
        lines = []
        fake_client = {"client_id": "cid", "client_secret": "csec", "source": "mock.json"}
        with patch("core.wizards.gcal_wizard.discover_google_oauth_client", return_value=fake_client), \
             patch("core.wizards.gcal_wizard.run_google_oauth_browser_flow", return_value={"ok": True, "email": "work@example.com", "token_file": tok}):
            rc = wiz.run_interactive(store, input_fn=lambda p="": next(answers), output_fn=lines.append)

        self.assertEqual(rc, 0)
        cfg = load_gcal_config_from_env(store.load(), account="work@example.com")
        self.assertEqual(cfg["merge_clusters"], ["business"])
        self.assertEqual(cfg["timezone"], "America/Chicago")
        joined = "\n".join(lines)
        self.assertIn("Keep strictly isolated (Recommended)", joined)
        self.assertIn("Eastern Time (America/New_York)", joined)

    def test_account_scoped_sync_token_prevents_shared_holiday_collision(self):
        """Two accounts syncing the same shared team calendar keep independent syncToken cursors."""
        shared_cal = "team-shared@group.calendar.google.com"
        hol_ev = {
            "id": "team_ev_1",
            "status": "confirmed",
            "summary": "Quarterly Crew Sync",
            "start": {"date": "2027-01-01"},
            "end": {"date": "2027-01-02"},
        }
        sess1 = MagicMock()
        sess1.get.side_effect = [
            _mock_response({"items": [{"id": shared_cal, "summary": "Team Shared", "timeZone": "America/New_York"}]}),
            _mock_response({"items": [hol_ev], "nextSyncToken": "tok_acct1_v1"}),
            _mock_response({"items": [{"id": shared_cal, "summary": "Team Shared", "timeZone": "America/New_York"}]}),
            _mock_response({"items": [], "nextSyncToken": "tok_acct1_v2"}),
        ]
        sess2 = MagicMock()
        sess2.get.side_effect = [
            _mock_response({"items": [{"id": shared_cal, "summary": "Team Shared", "timeZone": "America/New_York"}]}),
            _mock_response({"items": [hol_ev], "nextSyncToken": "tok_acct2_v1"}),
            _mock_response({"items": [{"id": shared_cal, "summary": "Team Shared", "timeZone": "America/New_York"}]}),
            _mock_response({"items": [], "nextSyncToken": "tok_acct2_v2"}),
        ]

        # Initial pull for both accounts
        r1 = sync_google_calendars(
            "t1", [shared_cal], account_key="acct1@example.com",
            archive_dir=self.archive_dir, vault_dir=self.vault_dir, manifest_path=self.manifest_path, http_session=sess1,
        )
        r2 = sync_google_calendars(
            "t2", [shared_cal], account_key="acct2@example.com",
            archive_dir=self.archive_dir, vault_dir=self.vault_dir, manifest_path=self.manifest_path, http_session=sess2,
        )
        self.assertEqual(r1["events_fetched"], 1)
        self.assertEqual(r2["events_fetched"], 1)

        with open(self.manifest_path, "r", encoding="utf-8") as mf:
            manifest = json.load(mf)["calendars"]
        self.assertEqual(manifest[f"acct1@example.com::{shared_cal}"]["sync_token"], "tok_acct1_v1")
        self.assertEqual(manifest[f"acct2@example.com::{shared_cal}"]["sync_token"], "tok_acct2_v1")

        # Second incremental sync passes each account's OWN syncToken (zero collision!)
        r1_delta = sync_google_calendars(
            "t1", [shared_cal], account_key="acct1@example.com",
            archive_dir=self.archive_dir, vault_dir=self.vault_dir, manifest_path=self.manifest_path, http_session=sess1,
        )
        r2_delta = sync_google_calendars(
            "t2", [shared_cal], account_key="acct2@example.com",
            archive_dir=self.archive_dir, vault_dir=self.vault_dir, manifest_path=self.manifest_path, http_session=sess2,
        )
        self.assertEqual(r1_delta["events_fetched"], 0)
        self.assertEqual(r2_delta["events_fetched"], 0)
        self.assertEqual(sess1.get.call_args_list[3].kwargs["params"]["syncToken"], "tok_acct1_v1")
        self.assertEqual(sess2.get.call_args_list[3].kwargs["params"]["syncToken"], "tok_acct2_v1")

    def test_utc_z_datetime_converts_to_local_tz_and_no_double_bullet_in_cluster(self):
        """UTC 'Z' timestamps convert to target local timezone (including cross-midnight day key) and cluster merges never double-bullet."""
        utc_ev = {
            "id": "ev_utc_1",
            "status": "confirmed",
            "summary": "Late Evening Roof Estimate",
            "start": {"dateTime": "2026-12-29T02:30:00Z"},
            "end": {"dateTime": "2026-12-29T03:30:00Z"},
        }
        formatted = format_gcal_event_for_daily_note(
            utc_ev, calendar_label="Work Schedule", timezone_str="America/New_York"
        )
        self.assertIsNotNone(formatted)
        day_key, _, line = formatted
        self.assertEqual(day_key, "2026-12-28")
        self.assertIn("**[09:30 PM] Google Calendar**", line)
        self.assertIn("09:30 PM–10:30 PM", line)

        sess = MagicMock()
        sess.get.side_effect = [
            _mock_response({"items": [{"id": "work@example.com", "summary": "Work Schedule", "timeZone": "America/New_York"}]}),
            _mock_response({"items": [utc_ev], "nextSyncToken": "tok_utc_1"}),
        ]
        sync_google_calendars(
            "t1",
            ["work@example.com"],
            account_key="work@example.com",
            timezone_str="America/New_York",
            archive_dir=self.archive_dir,
            vault_dir=self.vault_dir,
            manifest_path=self.manifest_path,
            merge_clusters=["business"],
            clusters_dir=self.clusters_dir,
            http_session=sess,
        )
        cluster_note = os.path.join(self.clusters_dir, "business", "daily_notes", "2026-12-28.md")
        self.assertTrue(os.path.isfile(cluster_note))
        with open(cluster_note, "r", encoding="utf-8") as cf:
            txt = cf.read()
        self.assertNotIn("- - **[", txt)
        self.assertIn("- **[09:30 PM] Google Calendar**", txt)

    def test_public_holiday_calendar_24h_ttl_skips_redundant_410_refetch(self):
        """Public #holiday calendars honor 24h TTL across accounts (0 re-fetches/rewrites), bypassed by full_resync=True."""
        hol_cal = "en.usa#holiday@group.v.calendar.google.com"
        hol_ev = {
            "id": "hol_july4",
            "status": "confirmed",
            "summary": "Independence Day",
            "start": {"date": "2027-07-04"},
            "end": {"date": "2027-07-05"},
        }
        sess1 = MagicMock()
        sess1.get.side_effect = [
            _mock_response({"items": [{"id": hol_cal, "summary": "Holidays in United States", "timeZone": "America/New_York"}]}),
            _mock_response({"items": [hol_ev], "nextSyncToken": "tok_hol_1"}),
            # Second sync (within 24h TTL) should ONLY call calendarList, NEVER /events
            _mock_response({"items": [{"id": hol_cal, "summary": "Holidays in United States", "timeZone": "America/New_York"}]}),
            # full_resync=True bypasses TTL and fetches /events
            _mock_response({"items": [{"id": hol_cal, "summary": "Holidays in United States", "timeZone": "America/New_York"}]}),
            _mock_response({"items": [hol_ev], "nextSyncToken": "tok_hol_2"}),
        ]

        # 1. Initial pull populates archive + manifest
        r1 = sync_google_calendars(
            "t1", [hol_cal], account_key="acct1@example.com",
            archive_dir=self.archive_dir, vault_dir=self.vault_dir, manifest_path=self.manifest_path, http_session=sess1,
        )
        self.assertEqual(r1["events_fetched"], 1)
        self.assertEqual(r1["notes_written"], 1)

        # 2. Second account within 24h TTL skips /events completely (0 fetched, 0 rewritten!)
        sess2 = MagicMock()
        sess2.get.return_value = _mock_response({"items": [{"id": hol_cal, "summary": "Holidays in United States", "timeZone": "America/New_York"}]})
        r2 = sync_google_calendars(
            "t2", [hol_cal], account_key="acct2@example.com",
            archive_dir=self.archive_dir, vault_dir=self.vault_dir, manifest_path=self.manifest_path, http_session=sess2,
        )
        self.assertEqual(r2["events_fetched"], 0)
        self.assertEqual(r2["notes_written"], 0)
        self.assertEqual(r2["events_active_total"], 1)
        self.assertEqual(sess2.get.call_count, 1)  # Only calendarList, zero /events calls

        # 3. Same account within 24h TTL also skips /events
        r1_again = sync_google_calendars(
            "t1", [hol_cal], account_key="acct1@example.com",
            archive_dir=self.archive_dir, vault_dir=self.vault_dir, manifest_path=self.manifest_path, http_session=sess1,
        )
        self.assertEqual(r1_again["events_fetched"], 0)
        self.assertEqual(r1_again["notes_written"], 0)

        # 4. Explicit full_resync=True bypasses TTL cleanly
        r1_full = sync_google_calendars(
            "t1", [hol_cal], account_key="acct1@example.com", full_resync=True,
            archive_dir=self.archive_dir, vault_dir=self.vault_dir, manifest_path=self.manifest_path, http_session=sess1,
        )
        self.assertEqual(r1_full["events_fetched"], 1)


if __name__ == "__main__":
    unittest.main()
