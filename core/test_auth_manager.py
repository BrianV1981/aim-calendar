#!/usr/bin/env python3
"""
TDD Unit & Integration Tests for Layer-2 3FA + Optional WebAuthn Passkeys (Issue #64)
and Pass 5 CAL-014 nested path redaction.
"""

import hashlib
import json
import os
import shutil
import stat
import struct
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

from core.auth_manager import (
    CRYPTO_AVAILABLE,
    SESSION_COOKIE_NAME,
    AuthManager,
    b64url_encode,
    compute_totp,
    main as auth_cli_main,
)
from core.web_ui import WebUIContext, _redact_status_paths, create_server


def _cbor_uint(major: int, val: int) -> bytes:
    prefix = major << 5
    if val < 24:
        return bytes([prefix | val])
    if val < 256:
        return bytes([prefix | 24, val])
    if val < 65536:
        return bytes([prefix | 25]) + struct.pack(">H", val)
    return bytes([prefix | 26]) + struct.pack(">I", val)


def _cbor_encode(obj) -> bytes:
    if isinstance(obj, bool):
        return b"\xf5" if obj else b"\xf4"
    if isinstance(obj, int):
        if obj >= 0:
            return _cbor_uint(0, obj)
        return _cbor_uint(1, -1 - obj)
    if isinstance(obj, bytes):
        return _cbor_uint(2, len(obj)) + obj
    if isinstance(obj, str):
        raw = obj.encode("utf-8")
        return _cbor_uint(3, len(raw)) + raw
    if isinstance(obj, list):
        return _cbor_uint(4, len(obj)) + b"".join(_cbor_encode(x) for x in obj)
    if isinstance(obj, dict):
        return _cbor_uint(5, len(obj)) + b"".join(_cbor_encode(k) + _cbor_encode(v) for k, v in obj.items())
    raise TypeError(f"Unsupported CBOR type: {type(obj)}")


class TestLayer2AuthAndWebAuthn(unittest.TestCase):
    def setUp(self):
        self.test_dir = tempfile.mkdtemp(prefix="aim_test_auth_")
        os.makedirs(os.path.join(self.test_dir, "conversations", "daily_notes"), exist_ok=True)
        os.makedirs(os.path.join(self.test_dir, "conversations", "analyst"), exist_ok=True)
        with open(os.path.join(self.test_dir, "VERSION"), "w", encoding="utf-8") as f:
            f.write("1.5.0\n")

        self.env_path = os.path.join(self.test_dir, ".env")
        with open(self.env_path, "w", encoding="utf-8") as f:
            f.write('AIM_UI_AUTH_ENABLED="1"\nAIM_UI_SESSION_DAYS="14"\n')

        self.now_ts = [1_767_225_600.0]
        self.auth_path = os.path.join(self.test_dir, "conversations", "analyst", "auth.json")
        self.auth = AuthManager(
            auth_path=self.auth_path,
            env={"AIM_UI_AUTH_ENABLED": "1", "AIM_UI_SESSION_DAYS": "14"},
            max_failures=3,
            lockout_seconds=300,
            replay_window_seconds=90,
            clock=lambda: self.now_ts[0],
        )
        self.ui_ctx = WebUIContext(
            repo_root=self.test_dir,
            env_path=self.env_path,
            auth_manager=self.auth,
        )
        self.server = create_server(host="127.0.0.1", port=0, ctx=self.ui_ctx)
        self.base_url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def _req(self, path, method="GET", body=None, headers=None, cookie=None):
        raw = json.dumps(body).encode("utf-8") if body is not None else None
        hdrs = dict(headers or {})
        if raw is not None:
            hdrs.setdefault("Content-Type", "application/json")
        if cookie:
            hdrs["Cookie"] = cookie
        req = urllib.request.Request(f"{self.base_url}{path}", data=raw, headers=hdrs, method=method)
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, dict(resp.headers.items()), resp.read()
        except urllib.error.HTTPError as err:
            return err.code, dict(err.headers.items()), err.read()

    def _extract_session_cookie(self, headers: dict) -> str:
        for k, v in headers.items():
            if k.lower() == "set-cookie" and SESSION_COOKIE_NAME in v:
                return v.split(";", 1)[0].strip()
        return ""

    def test_fail_closed_when_enabled_without_users_and_exempt_routes(self):
        # Status shows enabled + setup_required
        st, _, raw = self._req("/api/auth/status")
        self.assertEqual(st, 200)
        data = json.loads(raw)
        self.assertTrue(data["enabled"])
        self.assertFalse(data["authenticated"])
        self.assertTrue(data["setup_required"])

        # Protected APIs MUST fail closed (401)
        st, _, raw = self._req("/api/overview")
        self.assertEqual(st, 401)
        self.assertEqual(json.loads(raw)["error"], "auth_required")

        # Exempt PWA / health routes remain reachable
        for pub_path in ("/", "/sw.js", "/manifest.webmanifest", "/api/health"):
            st, _, _ = self._req(pub_path)
            self.assertEqual(st, 200, f"Exempt route {pub_path} should return 200")

        # Signed ntfy lock-screen reminder endpoint remains exempt from cookie wall (uses HMAC token)
        st, _, raw = self._req("/api/reminders/action?token=bad_token")
        self.assertNotEqual(st, 401)

    def test_3fa_login_totp_replay_window_lockout_and_session_revocation(self):
        enrolled = self.auth.upsert_user(
            username="operator",
            passphrase="emerald-matrix-phrase",
            password="StrongPassword!2027",
            display_name="Primary Operator",
            role="admin",
        )
        # Verify 0600 permissions on auth.json
        mode = stat.S_IMODE(os.stat(self.auth_path).st_mode)
        self.assertEqual(mode, 0o600)

        code1 = compute_totp(enrolled["totp_secret"], for_time=self.now_ts[0])

        # 1. Valid 3FA login succeeds and sets HttpOnly; SameSite=Lax (+ Secure over HTTPS proxy)
        st, hdrs, raw = self._req(
            "/api/auth/login",
            method="POST",
            headers={"X-Forwarded-Proto": "https"},
            body={
                "username": "operator",
                "passphrase": "emerald-matrix-phrase",
                "password": "StrongPassword!2027",
                "totp": code1,
            },
        )
        self.assertEqual(st, 200)
        set_cookie_raw = next(v for k, v in hdrs.items() if k.lower() == "set-cookie")
        self.assertIn("HttpOnly", set_cookie_raw)
        self.assertIn("SameSite=Lax", set_cookie_raw)
        self.assertIn("Secure", set_cookie_raw)
        cookie = self._extract_session_cookie(hdrs)
        self.assertTrue(cookie.startswith(f"{SESSION_COOKIE_NAME}="))

        # 2. Protected API now succeeds with session cookie
        st, _, _ = self._req("/api/overview", cookie=cookie)
        self.assertEqual(st, 200)

        # 3. Replaying the EXACT same TOTP code within 90s MUST be rejected (401 totp_replayed)
        st, _, raw = self._req(
            "/api/auth/login",
            method="POST",
            body={
                "username": "operator",
                "passphrase": "emerald-matrix-phrase",
                "password": "StrongPassword!2027",
                "totp": code1,
            },
        )
        self.assertEqual(st, 401)
        self.assertEqual(json.loads(raw)["error"], "totp_replayed")

        # 4. Per-IP brute-force lockout after 3 total failures triggers 429 + Retry-After
        for _ in range(2):
            st_bad, _, _ = self._req(
                "/api/auth/login",
                method="POST",
                body={
                    "username": "operator",
                    "passphrase": "wrong-phrase",
                    "password": "StrongPassword!2027",
                    "totp": code1,
                },
            )
        self.assertEqual(st_bad, 429)

        # Even valid credentials on next step are locked out while IP lockout is active
        self.now_ts[0] += 35.0
        code2 = compute_totp(enrolled["totp_secret"], for_time=self.now_ts[0])
        st_locked, hdrs_locked, _ = self._req(
            "/api/auth/login",
            method="POST",
            body={
                "username": "operator",
                "passphrase": "emerald-matrix-phrase",
                "password": "StrongPassword!2027",
                "totp": code2,
            },
        )
        self.assertEqual(st_locked, 429)
        self.assertIn("Retry-After", {k: v for k, v in hdrs_locked.items()})

        # 5. Logout with revoke_all=True invalidates previously issued cookie immediately
        st, _, _ = self._req("/api/auth/logout", method="POST", body={"revoke_all": True}, cookie=cookie)
        self.assertEqual(st, 200)
        st, _, _ = self._req("/api/overview", cookie=cookie)
        self.assertEqual(st, 401)

    @unittest.skipUnless(CRYPTO_AVAILABLE, "cryptography package required for WebAuthn test")
    def test_webauthn_es256_passkey_registration_login_and_clone_guard(self):
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import ec

        enrolled = self.auth.upsert_user(
            username="staff1",
            passphrase="staff-secret-phrase",
            password="StaffPassword!2027",
            role="member",
        )
        code = compute_totp(enrolled["totp_secret"], for_time=self.now_ts[0])
        st, hdrs, _ = self._req(
            "/api/auth/login",
            method="POST",
            body={
                "username": "staff1",
                "passphrase": "staff-secret-phrase",
                "password": "StaffPassword!2027",
                "totp": code,
            },
        )
        self.assertEqual(st, 200)
        cookie = self._extract_session_cookie(hdrs)

        # 1. Begin registration (authenticated)
        st, _, raw = self._req(
            "/api/auth/webauthn/register/options",
            method="POST",
            headers={"Origin": self.base_url},
            body={},
            cookie=cookie,
        )
        self.assertEqual(st, 200)
        reg_opts = json.loads(raw)["options"]
        rp_id = reg_opts["rp"]["id"]
        challenge = reg_opts["challenge"]

        # Synthesize real ES256 P-256 authenticator keypair + CBOR attestationObject
        priv = ec.generate_private_key(ec.SECP256R1())
        nums = priv.public_key().public_numbers()
        x_bytes = nums.x.to_bytes(32, "big")
        y_bytes = nums.y.to_bytes(32, "big")
        cose_key = _cbor_encode({1: 2, 3: -7, -1: 1, -2: x_bytes, -3: y_bytes})
        cred_id = b"test_passkey_cred_001"
        rp_hash = hashlib.sha256(rp_id.encode("utf-8")).digest()
        aaguid = b"\x00" * 16
        auth_data_reg = rp_hash + bytes([0x45]) + struct.pack(">I", 1) + aaguid + struct.pack(">H", len(cred_id)) + cred_id + cose_key
        att_obj = _cbor_encode({"fmt": "none", "attStmt": {}, "authData": auth_data_reg})
        client_data_reg = json.dumps({"type": "webauthn.create", "challenge": challenge, "origin": self.base_url}).encode("utf-8")

        st, _, raw = self._req(
            "/api/auth/webauthn/register/verify",
            method="POST",
            headers={"Origin": self.base_url},
            body={
                "label": "Test Phone FaceID",
                "response": {
                    "clientDataJSON": b64url_encode(client_data_reg),
                    "attestationObject": b64url_encode(att_obj),
                },
            },
            cookie=cookie,
        )
        self.assertEqual(st, 200)
        cred_id_b64 = json.loads(raw)["passkey"]["id"]

        # 2. Begin passkey quick-unlock login (no session cookie needed!)
        st, _, raw = self._req(
            "/api/auth/webauthn/login/options",
            method="POST",
            headers={"Origin": self.base_url},
            body={"username": "staff1"},
        )
        self.assertEqual(st, 200)
        login_opts = json.loads(raw)["options"]
        login_ch = login_opts["challenge"]

        auth_data_login = rp_hash + bytes([0x05]) + struct.pack(">I", 2)
        client_data_login = json.dumps({"type": "webauthn.get", "challenge": login_ch, "origin": self.base_url}).encode("utf-8")
        sig = priv.sign(auth_data_login + hashlib.sha256(client_data_login).digest(), ec.ECDSA(hashes.SHA256()))

        st, hdrs_pk, raw = self._req(
            "/api/auth/webauthn/login/verify",
            method="POST",
            headers={"Origin": self.base_url},
            body={
                "id": cred_id_b64,
                "response": {
                    "clientDataJSON": b64url_encode(client_data_login),
                    "authenticatorData": b64url_encode(auth_data_login),
                    "signature": b64url_encode(sig),
                },
            },
        )
        self.assertEqual(st, 200)
        pk_cookie = self._extract_session_cookie(hdrs_pk)
        self.assertTrue(pk_cookie.startswith(f"{SESSION_COOKIE_NAME}="))

        # 3. Verify cloned authenticator detection (signCount <= previous 2 fails!)
        st, _, raw = self._req("/api/auth/webauthn/login/options", method="POST", headers={"Origin": self.base_url}, body={})
        ch_clone = json.loads(raw)["options"]["challenge"]
        auth_data_clone = rp_hash + bytes([0x05]) + struct.pack(">I", 2)  # NOT incremented!
        cd_clone = json.dumps({"type": "webauthn.get", "challenge": ch_clone, "origin": self.base_url}).encode("utf-8")
        sig_clone = priv.sign(auth_data_clone + hashlib.sha256(cd_clone).digest(), ec.ECDSA(hashes.SHA256()))
        st, _, raw = self._req(
            "/api/auth/webauthn/login/verify",
            method="POST",
            headers={"Origin": self.base_url},
            body={
                "id": cred_id_b64,
                "response": {
                    "clientDataJSON": b64url_encode(cd_clone),
                    "authenticatorData": b64url_encode(auth_data_clone),
                    "signature": b64url_encode(sig_clone),
                },
            },
        )
        self.assertEqual(st, 401)
        self.assertEqual(json.loads(raw)["error"], "cloned_authenticator_detected")

        # 4. Remove passkey cleanly via DELETE (with JSON Content-Type CSRF guard)
        st, _, raw = self._req(
            f"/api/auth/webauthn/passkeys/{cred_id_b64}",
            method="DELETE",
            headers={"Content-Type": "application/json"},
            cookie=pk_cookie,
        )
        self.assertEqual(st, 200)
        self.assertTrue(json.loads(raw)["ok"])

    def test_auto_tunnel_mode_and_cli_helper_and_cal014_redaction(self):
        # Auto mode: OFF on direct loopback, ON when CF-Connecting-IP is present
        auto_auth = AuthManager(
            auth_path=os.path.join(self.test_dir, "auto_auth.json"),
            env={"AIM_UI_AUTH_ENABLED": "auto"},
        )
        auto_auth.upsert_user(username="op", passphrase="my-secret-phrase", password="StrongPassword!1")
        self.assertFalse(auto_auth.is_enabled(request_headers={}))
        self.assertTrue(auto_auth.is_enabled(request_headers={"CF-Connecting-IP": "198.51.100.42"}))

        # CLI helper roundtrip
        cli_file = os.path.join(self.test_dir, "cli_auth.json")
        rc = auth_cli_main(
            [
                "--auth-file",
                cli_file,
                "setup",
                "--username",
                "cliuser",
                "--passphrase",
                "cli-phrase-123",
                "--password",
                "CliPassword!2027",
            ]
        )
        self.assertEqual(rc, 0)
        self.assertEqual(auth_cli_main(["--auth-file", cli_file, "list"]), 0)
        self.assertEqual(auth_cli_main(["--auth-file", cli_file, "revoke", "--username", "cliuser"]), 0)
        self.assertEqual(auth_cli_main(["--auth-file", cli_file, "remove", "--username", "cliuser"]), 0)

        # Pass 5 CAL-014 nested token_file / credentials.json path redaction
        sample = {
            "env_file": "/var/private/repo/.env",
            "modules": {
                "gcal": {
                    "details": {
                        "token_file": "/var/private/repo/conversations/.oauth_tokens/google_gcal_ops.json",
                        "credentials_file": "/var/private/.config/aim-google/credentials.json",
                        "accounts": [
                            {"user": "ops@example.com", "token_file": "/var/private/conversations/.oauth_tokens/tok1.json"}
                        ],
                    }
                }
            },
        }
        redacted = _redact_status_paths(sample)
        self.assertEqual(redacted["env_file"], ".env")
        gdet = redacted["modules"]["gcal"]["details"]
        self.assertEqual(gdet["token_file"], "google_gcal_ops.json")
        self.assertEqual(gdet["credentials_file"], "credentials.json")
        self.assertEqual(gdet["accounts"][0]["token_file"], "tok1.json")


if __name__ == "__main__":
    unittest.main()
