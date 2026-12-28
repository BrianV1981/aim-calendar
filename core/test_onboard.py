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
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request

from core import onboard
from core.ingest_email import ingest_emails, load_accounts_from_env
from core.wizards.base import WIZARD_CONTRACT_NAME, WIZARD_CONTRACT_VERSION
from core.wizards.email_wizard import (
    EmailWizard,
    classify_imap_error,
    infer_host_from_preset,
    normalize_password,
)
from core.wizards.env_store import EnvStore, mask_secret
from core.wizards.oauth_flow import (
    build_xoauth2_bytes,
    discover_google_oauth_client,
    get_valid_access_token,
    parse_google_client_file,
    run_google_oauth_browser_flow,
    save_oauth_token_atomic,
)


class FakeIMAPServer:
    """In-memory mock IMAP4_SSL server for deterministic offline wizard tests."""

    def __init__(
        self,
        *,
        valid_creds=None,
        valid_xoauth2=None,
        folders=None,
        folder_counts=None,
        messages=None,
        fail_exc=None,
    ):
        self.valid_creds = valid_creds or {("ops@example.com", "abcdefghijklmnop")}
        self.valid_xoauth2 = valid_xoauth2 or set()
        self.folders = folders or [
            b'(\\HasNoChildren) "/" "INBOX"',
            b'(\\HasNoChildren \\Sent) "/" "[Gmail]/Sent Mail"',
        ]
        self.folder_counts = folder_counts or {"INBOX": 42, "[Gmail]/Sent Mail": 17}
        self.messages = messages or {}
        self.fail_exc = fail_exc
        self.logged_in = False
        self.last_auth_method = None
        self.selected = None

    def factory(self, host, port):
        if self.fail_exc is not None:
            raise self.fail_exc
        return self

    def login(self, user, password):
        if (user, password) not in self.valid_creds:
            raise Exception("b'[AUTHENTICATIONFAILED] Invalid credentials (Failure)'")
        self.logged_in = True
        self.last_auth_method = "password"
        return ("OK", [b"Logged in"])

    def authenticate(self, mechanism, authobject):
        if mechanism != "XOAUTH2":
            raise Exception(f"Unsupported mechanism: {mechanism}")
        raw_bytes = authobject(b"")
        expected_set = {build_xoauth2_bytes(u, tok) for u, tok in self.valid_xoauth2}
        if raw_bytes not in expected_set:
            raise Exception("b'[AUTHENTICATIONFAILED] Invalid XOAUTH2 token'")
        self.logged_in = True
        self.last_auth_method = "XOAUTH2"
        return ("OK", [b"Logged in via XOAUTH2"])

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
            "2",                 # Method: App Password (manual)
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


class TestOAuthBrowserFlowAndXOAUTH2(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory(prefix="aim_test_oauth_")
        self.env_path = os.path.join(self.tmpdir.name, ".env")
        self.token_dir = os.path.join(self.tmpdir.name, ".oauth_tokens")
        self.creds_path = os.path.join(self.tmpdir.name, "credentials.json")
        with open(self.creds_path, "w", encoding="utf-8") as f:
            json.dump({"client_id": "test-client.apps.googleusercontent.com", "client_secret": "test-secret"}, f)
        self.store = EnvStore(self.env_path)
        self.sample_eml = (
            b"From: Client <client@example.test>\r\n"
            b"To: owner@gmail.com\r\n"
            b"Subject: Soft Wash Estimate Request\r\n"
            b"Date: Sun, 27 Dec 2026 11:00:00 -0500\r\n"
            b"Message-ID: <oauth-lead-001@example.test>\r\n"
            b"\r\n"
            b"Please send a free estimate.\r\n"
        )

    def tearDown(self):
        self.tmpdir.cleanup()

    def _make_fake_browser(self, *, code="mock-auth-code-123", bad_state=False):
        captured = {}

        def _opener(auth_url: str) -> bool:
            captured["auth_url"] = auth_url
            parsed = urllib.parse.urlparse(auth_url)
            qs = urllib.parse.parse_qs(parsed.query)
            captured["qs"] = qs
            redirect_uri = qs["redirect_uri"][0]
            state = "wrong-state" if bad_state else qs["state"][0]
            cb_url = f"{redirect_uri}?{urllib.parse.urlencode({'code': code, 'state': state})}"

            def _hit_callback():
                try:
                    with urllib.request.urlopen(cb_url, timeout=5) as resp:
                        captured["status"] = resp.status
                        captured["body"] = resp.read().decode("utf-8", errors="replace")
                except urllib.error.HTTPError as exc:
                    captured["status"] = exc.code
                    captured["body"] = exc.read().decode("utf-8", errors="replace")

            threading.Thread(target=_hit_callback, daemon=True).start()
            return True

        return _opener, captured

    def _make_fake_http(self, *, email_addr="owner@gmail.com", access_tok="ya29.mock-access-token", refresh_tok="1//mock-refresh"):
        calls = []

        def _http(url: str, *, data=None, headers=None, timeout=20):
            calls.append({"url": url, "data": data, "headers": headers})
            if "oauth2.googleapis.com/token" in url:
                if data and data.get("grant_type") == "refresh_token":
                    return {"access_token": "ya29.refreshed-token", "expires_in": 3600}
                return {
                    "access_token": access_tok,
                    "refresh_token": refresh_tok,
                    "expires_in": 3600,
                }
            if "userinfo" in url:
                return {"email": email_addr}
            raise RuntimeError(f"Unexpected URL: {url}")

        return _http, calls

    def test_parse_flat_and_installed_google_client_files(self):
        flat = parse_google_client_file(self.creds_path)
        self.assertIsNotNone(flat)
        self.assertEqual(flat["client_id"], "test-client.apps.googleusercontent.com")

        installed_path = os.path.join(self.tmpdir.name, "installed.json")
        with open(installed_path, "w", encoding="utf-8") as f:
            json.dump({"installed": {"client_id": "desktop-id", "client_secret": "desktop-sec"}}, f)
        inst = parse_google_client_file(installed_path)
        self.assertEqual(inst["client_id"], "desktop-id")
        self.assertEqual(inst["client_secret"], "desktop-sec")

        disc = discover_google_oauth_client(repo_root=self.tmpdir.name)
        self.assertEqual(disc["client_id"], "test-client.apps.googleusercontent.com")

    def test_loopback_pkce_browser_flow_and_csrf_state_guard(self):
        opener, cap = self._make_fake_browser()
        http_fn, calls = self._make_fake_http()

        res = run_google_oauth_browser_flow(
            client_id="test-client.apps.googleusercontent.com",
            client_secret="test-secret",
            token_dir=self.token_dir,
            timeout_sec=10,
            browser_opener=opener,
            http_json_fn=http_fn,
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["email"], "owner@gmail.com")
        self.assertTrue(res["has_refresh_token"])
        self.assertEqual(cap["qs"]["code_challenge_method"], ["S256"])
        self.assertEqual(cap["qs"]["access_type"], ["offline"])
        self.assertIn("https://mail.google.com/", cap["qs"]["scope"][0])
        self.assertEqual(cap["status"], 200)
        self.assertIn("A.I.M. Calendar Authorized", cap["body"])

        # Token file saved with 0600 permissions
        self.assertTrue(os.path.isfile(res["token_file"]))
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(os.stat(res["token_file"]).st_mode), 0o600)

        # Verify CSRF state mismatch is rejected
        bad_opener, bad_cap = self._make_fake_browser(bad_state=True)
        bad_res = run_google_oauth_browser_flow(
            client_id="test-client.apps.googleusercontent.com",
            token_dir=self.token_dir,
            timeout_sec=10,
            browser_opener=bad_opener,
            http_json_fn=http_fn,
        )
        self.assertFalse(bad_res["ok"])
        self.assertIn("state mismatch", bad_res["error"].lower())
        self.assertEqual(bad_cap["status"], 400)

    def test_automatic_token_refresh(self):
        tok_path = os.path.join(self.token_dir, "google_expired.json")
        save_oauth_token_atomic(
            tok_path,
            {
                "provider": "google",
                "email": "owner@gmail.com",
                "client_id": "test-client",
                "client_secret": "test-sec",
                "access_token": "ya29.old-expired",
                "refresh_token": "1//valid-refresh",
                "expires_at": int(time.time()) - 100,
            },
        )
        http_fn, _ = self._make_fake_http()
        fresh = get_valid_access_token(tok_path, http_json_fn=http_fn)
        self.assertEqual(fresh, "ya29.refreshed-token")
        with open(tok_path, "r", encoding="utf-8") as f:
            updated = json.load(f)
        self.assertEqual(updated["access_token"], "ya29.refreshed-token")
        self.assertGreater(updated["expires_at"], int(time.time()) + 1000)

    def test_email_wizard_oauth_browser_end_to_end_and_ingest_xoauth2(self):
        opener, _ = self._make_fake_browser()
        http_fn, _ = self._make_fake_http(email_addr="owner@gmail.com", access_tok="ya29.live-imap-tok")
        fake_imap = FakeIMAPServer(
            valid_xoauth2={("owner@gmail.com", "ya29.live-imap-tok")},
            messages={"INBOX": {1: self.sample_eml}, "[Gmail]/Sent Mail": {}},
        )
        wiz = EmailWizard(
            imap_factory=fake_imap.factory,
            browser_opener=opener,
            http_json_fn=http_fn,
            token_dir=self.token_dir,
            oauth_credentials_path=self.creds_path,
        )

        # Apply browser OAuth flow -> verifies IMAP XOAUTH2 -> saves .env without password
        res = wiz.apply(
            {
                "action": "oauth_browser",
                "archive_raw": True,
                "verify": True,
            },
            self.store,
        )
        self.assertTrue(res["ok"], msg=res)
        self.assertEqual(res["auth"], "oauth2")
        self.assertEqual(res["email"], "owner@gmail.com")
        self.assertEqual(fake_imap.last_auth_method, "XOAUTH2")

        # Never leak raw OAuth tokens in stdout JSON
        serialized = json.dumps(res)
        self.assertNotIn("ya29.live-imap-tok", serialized)
        self.assertNotIn("1//mock-refresh", serialized)

        # Verify .env has AUTH=oauth2 + TOKEN_FILE and NO PASSWORD
        env_data = self.store.load()
        self.assertEqual(env_data["AIM_IMAP_1_AUTH"], "oauth2")
        self.assertEqual(env_data["AIM_IMAP_1_USER"], "owner@gmail.com")
        self.assertNotIn("AIM_IMAP_1_PASSWORD", env_data)
        self.assertTrue(os.path.isfile(env_data["AIM_IMAP_1_TOKEN_FILE"]))

        # Verify core/ingest_email.py loads and ingests via XOAUTH2 cleanly
        loaded_accts = load_accounts_from_env(env_data)
        self.assertEqual(len(loaded_accts), 1)
        self.assertEqual(loaded_accts[0]["auth"], "oauth2")

        summary = ingest_emails(
            accounts=loaded_accts,
            dry_run=True,
            archive_raw=True,
            imap_factory=fake_imap.factory,
        )
        self.assertEqual(summary["errors"], 0)
        self.assertEqual(summary["fetched"], 1)
        self.assertEqual(summary["ingested"], 1)

    def test_interactive_gmail_browser_oauth_flow(self):
        opener, _ = self._make_fake_browser()
        http_fn, _ = self._make_fake_http(email_addr="owner@gmail.com", access_tok="ya29.ui-tok")
        fake_imap = FakeIMAPServer(
            valid_xoauth2={("owner@gmail.com", "ya29.ui-tok")},
            messages={"INBOX": {1: self.sample_eml}, "[Gmail]/Sent Mail": {}},
        )
        wiz = EmailWizard(
            imap_factory=fake_imap.factory,
            browser_opener=opener,
            http_json_fn=http_fn,
            token_dir=self.token_dir,
            oauth_credentials_path=self.creds_path,
        )
        inputs = iter([
            "1",   # Add mailbox
            "1",   # Provider: Gmail
            "1",   # Method: Browser OAuth popup
            "",    # login_hint blank (pick in browser)
            "",    # label auto
            "",    # folders auto
            "y",   # enable raw .eml archive
            "y",   # run dry-run preview
            "0",   # exit
        ])
        out_lines = []
        rc = wiz.run_interactive(
            self.store,
            input_fn=lambda p: next(inputs),
            output_fn=out_lines.append,
        )
        self.assertEqual(rc, 0)
        joined = "\n".join(out_lines)
        self.assertIn("Google OAuth authorized & IMAP XOAUTH2 verified for owner@gmail.com", joined)
        self.assertIn("[DRY-RUN OK]", joined)
        self.assertNotIn("ya29.ui-tok", joined)

    def test_user_guide_cli_and_email_routing_action(self):
        # 1. Structured loader & --guide --json
        guide = onboard.load_user_guide()
        self.assertTrue(guide["ok"])
        self.assertGreaterEqual(len(guide["sections"]), 6)

        json_out = []
        rc = onboard.main(["--guide", "--json"], output_fn=json_out.append)
        self.assertEqual(rc, 0)
        parsed = json.loads("\n".join(json_out))
        self.assertTrue(parsed["ok"])
        self.assertIn("Headless-First", parsed["markdown"])

        # 2. Specific section lookup
        sec_out = []
        rc = onboard.main(["--guide-section", "1"], output_fn=sec_out.append)
        self.assertEqual(rc, 0)
        self.assertIn("Headless-First Exocortex", "\n".join(sec_out))

        # 3. Interactive CLI dashboard 'g' -> section 2 -> back -> exit
        hub_inputs = iter(["g", "2", "0", "0"])
        hub_out = []
        rc = onboard.main(
            ["--env-file", self.env_path],
            input_fn=lambda p: next(hub_inputs),
            output_fn=hub_out.append,
        )
        self.assertEqual(rc, 0)
        joined = "\n".join(hub_out)
        self.assertIn("Operator & User's Guide", joined)
        self.assertIn("Quick Installation & Environment Setup", joined)

        # 4. EmailWizard set_routing action (clusters + merge + archive_raw)
        wiz = EmailWizard()
        res = wiz.apply(
            {
                "action": "set_routing",
                "archive_raw": True,
                "merge_accounts": ["team_work", "ops_work"],
                "clusters": {"business": ["team_work", "ops_work"]},
            },
            self.store,
        )
        self.assertTrue(res["ok"])
        env = self.store.load()
        self.assertEqual(env["AIM_EMAIL_ARCHIVE_RAW"], "1")
        self.assertEqual(env["AIM_EMAIL_MERGE_ACCOUNTS"], "team_work,ops_work")
        self.assertEqual(json.loads(env["AIM_EMAIL_CLUSTERS_JSON"]), {"business": ["team_work", "ops_work"]})


if __name__ == "__main__":
    unittest.main()
