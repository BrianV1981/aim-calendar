#!/usr/bin/env python3
"""
Unit Tests for A.I.M. Calendar Modular Onboarding Wizard & JSON Plugin Contract v1 (Issue #29)
"""

import io
import json
import os
import socket
import stat
import subprocess
import sys
import tempfile
import unittest

from core import onboard
from core.wizards.base import WIZARD_CONTRACT_NAME, WIZARD_CONTRACT_VERSION
from core.wizards.email_wizard import (
    EmailWizard,
    classify_imap_error,
    infer_host_from_preset,
    normalize_password,
)
from core.wizards.env_store import EnvStore, mask_secret


class FakeIMAPServer:
    """In-memory mock IMAP4_SSL server for deterministic offline wizard tests."""

    def __init__(
        self,
        *,
        valid_creds=None,
        folders=None,
        folder_counts=None,
        messages=None,
        fail_exc=None,
    ):
        self.valid_creds = valid_creds or {("ops@example.com", "abcdefghijklmnop")}
        self.folders = folders or [
            b'(\\HasNoChildren) "/" "INBOX"',
            b'(\\HasNoChildren \\Sent) "/" "[Gmail]/Sent Mail"',
        ]
        self.folder_counts = folder_counts or {"INBOX": 42, "[Gmail]/Sent Mail": 17}
        self.messages = messages or {}
        self.fail_exc = fail_exc
        self.logged_in = False
        self.selected = None

    def factory(self, host, port):
        if self.fail_exc is not None:
            raise self.fail_exc
        return self

    def login(self, user, password):
        if (user, password) not in self.valid_creds:
            raise Exception("b'[AUTHENTICATIONFAILED] Invalid credentials (Failure)'")
        self.logged_in = True
        return ("OK", [b"Logged in"])

    def list(self):
        return ("OK", list(self.folders))

    def select(self, mailbox, readonly=True):
        clean = mailbox.strip('"')
        self.selected = clean
        if clean not in self.folder_counts:
            return ("NO", [b"Mailbox does not exist"])
        return ("OK", [str(self.folder_counts[clean]).encode("utf-8")])

    def response(self, code):
        if code == "UIDVALIDITY":
            return (code, [b"1001"])
        return (code, [None])

    def uid(self, command, *args):
        cmd = command.upper()
        folder_msgs = self.messages.get(self.selected, {})
        if cmd == "SEARCH":
            uids = " ".join(str(u) for u in sorted(folder_msgs.keys()))
            return ("OK", [uids.encode("utf-8")])
        if cmd == "FETCH":
            uid_int = int(args[0])
            raw = folder_msgs.get(uid_int)
            if raw is None:
                return ("NO", [])
            return ("OK", [(b"1 (RFC822)", raw)])
        return ("NO", [])

    def close(self):
        return ("OK", [b"Closed"])

    def logout(self):
        self.logged_in = False
        return ("BYE", [b"Bye"])


class TestEnvStore(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory(prefix="aim_test_onboard_")
        self.env_path = os.path.join(self.tmpdir.name, ".env")
        self.store = EnvStore(self.env_path)

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_preserves_comments_unrelated_keys_and_enforces_0600(self):
        with open(self.env_path, "w", encoding="utf-8") as f:
            f.write('# Existing receiver config\nAIM_DELTA_TOKEN="super-secret-token"\nAIM_RECEIVER_PORT="8765"\n')

        slot = self.store.upsert_imap_account(
            name="ops_work-gmail",
            host="imap.gmail.com",
            port=993,
            user="ops@example.com",
            password='pw"with\\special#chars',
        )
        self.assertEqual(slot, 1)

        # Verify POSIX 0600 permissions
        if os.name == "posix":
            mode = stat.S_IMODE(os.stat(self.env_path).st_mode)
            self.assertEqual(mode, 0o600)

        with open(self.env_path, "r", encoding="utf-8") as f:
            raw_text = f.read()
        self.assertIn("# Existing receiver config", raw_text)
        self.assertIn('AIM_DELTA_TOKEN="super-secret-token"', raw_text)

        loaded = self.store.load()
        self.assertEqual(loaded["AIM_DELTA_TOKEN"], "super-secret-token")
        self.assertEqual(loaded["AIM_IMAP_1_HOST"], "imap.gmail.com")
        self.assertEqual(loaded["AIM_IMAP_1_PASSWORD"], 'pw"with\\special#chars')

    def test_multi_slot_allocation_masking_and_removal(self):
        s1 = self.store.upsert_imap_account(
            host="imap.gmail.com", user="one@example.com", password="secretpassword1234"
        )
        s2 = self.store.upsert_imap_account(
            host="mail.example.com", user="two@example.com", password="short"
        )
        self.assertEqual((s1, s2), (1, 2))

        slots = self.store.list_imap_slots()
        self.assertEqual(len(slots), 2)
        self.assertEqual(slots[0]["password_masked"], "••••••••1234")
        self.assertEqual(slots[1]["password_masked"], "••••••••")
        # Ensure raw passwords are NOT in listed slots
        self.assertNotIn("password", slots[0])

        self.assertTrue(self.store.remove_imap_account(1))
        self.assertFalse(self.store.remove_imap_account(99))
        self.assertEqual(self.store.next_free_imap_slot(), 1)
        self.assertEqual(len(self.store.list_imap_slots()), 1)

    def test_mask_secret_helper(self):
        self.assertEqual(mask_secret(""), "")
        self.assertEqual(mask_secret("abc"), "••••••••")
        self.assertEqual(mask_secret("abcdefghijklmnop"), "••••••••mnop")


class TestEmailPresetsAndHints(unittest.TestCase):
    def test_infer_host_from_preset(self):
        self.assertEqual(infer_host_from_preset("gmail", "ops@example.com"), "imap.gmail.com")
        self.assertEqual(infer_host_from_preset("bluehost", "ops@work.example.com"), "mail.work.example.com")
        self.assertEqual(
            infer_host_from_preset("bluehost", "ops@work.example.com", explicit_host="box123.bluehost.com"),
            "box123.bluehost.com",
        )
        self.assertEqual(infer_host_from_preset("custom", "ops@example.com"), "")

    def test_normalize_password_strips_spaces_for_gmail(self):
        self.assertEqual(normalize_password("abcd efgh ijkl mnop", preset_id="gmail"), "abcdefghijklmnop")
        self.assertEqual(normalize_password("abcd efgh ijkl mnop", host="imap.gmail.com"), "abcdefghijklmnop")
        self.assertEqual(normalize_password("my pass phrase", preset_id="bluehost"), "my pass phrase")

    def test_classify_imap_error_hints(self):
        hint_auth = classify_imap_error(Exception("AUTHENTICATIONFAILED"), host="imap.gmail.com", preset_id="gmail")
        self.assertIn("App Password", hint_auth)

        hint_dns = classify_imap_error(socket.gaierror("Name or service not known"), host="bad.host")
        self.assertIn("resolve hostname", hint_dns)

        hint_timeout = classify_imap_error(TimeoutError("timed out"), host="imap.example.com")
        self.assertIn("993", hint_timeout)


class TestEmailWizardContractAndInteractive(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory(prefix="aim_test_email_wiz_")
        self.env_path = os.path.join(self.tmpdir.name, ".env")
        self.store = EnvStore(self.env_path)
        self.sample_eml = (
            b"From: Customer <lead@client.test>\r\n"
            b"To: ops@example.com\r\n"
            b"Subject: Roof Wash Quote Request\r\n"
            b"Date: Thu, 04 Dec 2026 10:15:00 -0500\r\n"
            b"Message-ID: <lead-001@client.test>\r\n"
            b"\r\n"
            b"Hi, can I get a free estimate for a roof wash?\r\n"
        )
        self.fake_imap = FakeIMAPServer(
            valid_creds={("ops@example.com", "abcdefghijklmnop")},
            messages={"INBOX": {1: self.sample_eml}, "[Gmail]/Sent Mail": {}},
        )
        self.wizard = EmailWizard(imap_factory=self.fake_imap.factory)

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_schema_and_unconfigured_status(self):
        schema = self.wizard.schema(self.store)
        self.assertEqual(schema["id"], "email")
        self.assertIn("presets", schema)
        pw_field = next(f for f in schema["fields"] if f["name"] == "password")
        self.assertTrue(pw_field["secret"])
        self.assertFalse(schema["status"]["configured"])
        self.assertEqual(schema["status"]["state"], "unconfigured")

    def test_live_test_and_apply_add_update_remove_no_secret_leak(self):
        # 1. Bad credentials must fail verification and NOT write to .env
        bad_apply = self.wizard.apply(
            {
                "action": "add",
                "preset": "gmail",
                "user": "ops@example.com",
                "password": "wrong password",
                "verify": True,
            },
            self.store,
        )
        self.assertFalse(bad_apply["ok"])
        self.assertIn("App Password", bad_apply["hint"])
        self.assertFalse(self.store.exists())

        # 2. Valid Gmail App Password with spaces succeeds, strips spaces, saves slot 1
        good_apply = self.wizard.apply(
            {
                "action": "add",
                "preset": "gmail",
                "name": "primary-business",
                "user": "ops@example.com",
                "password": "abcd efgh ijkl mnop",
                "archive_raw": True,
                "verify": True,
            },
            self.store,
        )
        self.assertTrue(good_apply["ok"])
        self.assertEqual(good_apply["slot"], 1)
        self.assertTrue(good_apply["status"]["configured"])
        self.assertTrue(good_apply["status"]["details"]["archive_raw"])

        # Ensure plaintext password NEVER appears in JSON output
        serialized = json.dumps(good_apply)
        self.assertNotIn("abcdefghijklmnop", serialized)
        self.assertNotIn("abcd efgh", serialized)

        # 3. Test all configured slots via empty payload
        test_all = self.wizard.test({}, self.store)
        self.assertTrue(test_all["ok"])
        self.assertEqual(len(test_all["results"]), 1)
        self.assertEqual(test_all["results"][0]["folders"][0]["messages"], 42)

        # 4. Dry-run preview via apply(action="dry_run")
        dry = self.wizard.apply({"action": "dry_run", "max_messages": 5}, self.store)
        self.assertTrue(dry["ok"])
        self.assertEqual(dry["summary"]["fetched"], 1)
        self.assertEqual(dry["summary"]["ingested"], 1)
        self.assertEqual(dry["summary"]["archived_raw"], 1)

        # 5. Update slot without re-supplying password (keeps existing secret)
        upd = self.wizard.apply(
            {
                "action": "update",
                "slot": 1,
                "name": "renamed-business",
                "verify": True,
            },
            self.store,
        )
        self.assertTrue(upd["ok"])
        self.assertEqual(upd["status"]["details"]["accounts"][0]["name"], "renamed-business")

        # 6. Toggle archive_raw off
        tog = self.wizard.apply({"action": "set_archive_raw", "archive_raw": False}, self.store)
        self.assertTrue(tog["ok"])
        self.assertFalse(tog["status"]["details"]["archive_raw"])

        # 7. Remove slot
        rem = self.wizard.apply({"action": "remove", "slot": 1}, self.store)
        self.assertTrue(rem["ok"])
        self.assertFalse(rem["status"]["configured"])

    def test_interactive_add_with_retry_and_dry_run(self):
        inputs = iter([
            "1",                 # Menu: Add mailbox
            "1",                 # Preset: Gmail
            "ops@example.com",   # Email
            "",                  # Default host (imap.gmail.com)
            "",                  # Default port (993)
            "business-gmail",    # Label
            "",                  # Default folders (auto)
            "y",                 # Retry after first bad password
            "y",                 # Enable AIM_EMAIL_ARCHIVE_RAW=1
            "y",                 # Run dry-run preview
            "0",                 # Exit
        ])
        secrets = iter([
            "bad-password",
            "abcd efgh ijkl mnop",
        ])
        out_lines = []

        rc = self.wizard.run_interactive(
            self.store,
            input_fn=lambda prompt: next(inputs),
            getpass_fn=lambda prompt: next(secrets),
            output_fn=out_lines.append,
        )
        self.assertEqual(rc, 0)
        joined = "\n".join(out_lines)
        self.assertIn("[ERROR] Login/connection failed", joined)
        self.assertIn("[OK] Connection succeeded!", joined)
        self.assertIn("[SUCCESS] Saved mailbox 'business-gmail'", joined)
        self.assertIn("[DRY-RUN OK]", joined)
        self.assertNotIn("abcdefghijklmnop", joined)

        loaded = self.store.load()
        self.assertEqual(loaded["AIM_IMAP_1_USER"], "ops@example.com")
        self.assertEqual(loaded["AIM_IMAP_1_PASSWORD"], "abcdefghijklmnop")
        self.assertEqual(loaded["AIM_EMAIL_ARCHIVE_RAW"], "1")


class TestOnboardCLIDispatch(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory(prefix="aim_test_onboard_cli_")
        self.env_path = os.path.join(self.tmpdir.name, ".env")

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_schema_and_status_json_contract(self):
        out = []
        rc = onboard.main(["--env-file", self.env_path, "--schema", "--json"], output_fn=out.append)
        self.assertEqual(rc, 0)
        parsed = json.loads("\n".join(out))
        self.assertEqual(parsed["contract"], WIZARD_CONTRACT_NAME)
        self.assertEqual(parsed["contract_version"], WIZARD_CONTRACT_VERSION)
        self.assertEqual(parsed["tool"]["id"], "aim-calendar")
        self.assertEqual(parsed["modules"][0]["id"], "email")

        out_status = []
        rc2 = onboard.main(["--env-file", self.env_path, "--status", "--json"], output_fn=out_status.append)
        self.assertEqual(rc2, 0)
        st = json.loads("\n".join(out_status))
        self.assertIn("email", st["modules"])
        self.assertIn("mobile_delta_receiver", st["avenues"])

    def test_apply_via_stdin_and_unknown_module(self):
        # Apply without live network (verify=False) via stdin JSON
        payload = json.dumps(
            {
                "action": "add",
                "preset": "bluehost",
                "user": "sales@work.example.com",
                "password": "domain-password-99",
                "archive_raw": True,
                "verify": False,
            }
        )
        out = []
        rc = onboard.main(
            ["email", "--env-file", self.env_path, "--apply", "--json"],
            stdin_stream=io.StringIO(payload),
            output_fn=out.append,
        )
        self.assertEqual(rc, 0)
        res = json.loads("\n".join(out))
        self.assertTrue(res["ok"])
        self.assertEqual(res["slot"], 1)
        self.assertEqual(res["status"]["details"]["accounts"][0]["host"], "mail.work.example.com")
        self.assertNotIn("domain-password-99", "\n".join(out))

        # Unknown module returns exit code 2
        out_err = []
        rc_err = onboard.main(["nonexistent", "--env-file", self.env_path, "--status", "--json"], output_fn=out_err.append)
        self.assertEqual(rc_err, 2)

    def test_direct_script_execution_sys_path(self):
        repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        proc = subprocess.run(
            [sys.executable, os.path.join(repo_root, "core", "onboard.py"), "--env-file", self.env_path, "--schema", "--json"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(data["tool"]["id"], "aim-calendar")
        self.assertEqual(data["contract_version"], "1.0")


if __name__ == "__main__":
    unittest.main()
