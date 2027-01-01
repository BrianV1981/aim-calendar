#!/usr/bin/env python3
"""
A.I.M. Calendar — Layer-2 3FA + Optional WebAuthn Passkey Engine (Issue #64)

Sovereign Layer-2 authentication wall for `core/web_ui.py` (`:8766`), stackable
behind Cloudflare Zero Trust Access for defense-in-depth or usable standalone:
  1. Multi-user 3FA: Passphrase + Password (stdlib `hashlib.scrypt`) + RFC 6238 TOTP
  2. 90-second single-use TOTP replay cache + per-IP brute-force lockout (`429`)
  3. Signed `HttpOnly; SameSite=Lax` (and `Secure` on HTTPS) session cookies (`7-30d`)
  4. Optional WebAuthn Passkey quick-unlock (`ES256` P-256 & `RS256` via `cryptography`)
  5. Zero-friction OSS default: opt-in via `AIM_UI_AUTH_ENABLED=1` (or `auto` for tunneled traffic)
  6. CLI setup & management helper:
       python3 core/auth_manager.py setup --username operator
       python3 core/auth_manager.py list
       python3 core/auth_manager.py revoke --username operator
"""

from __future__ import annotations

import argparse
import base64
import getpass
import hashlib
import hmac
import json
import os
import re
import secrets
import struct
import sys
import threading
import time
import urllib.parse
from datetime import datetime, timezone
from http.cookies import SimpleCookie
from typing import Any, Dict, List, Optional, Tuple

_REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

SESSION_COOKIE_NAME = "aim_cal_session"
DEFAULT_SESSION_DAYS = 14
MIN_SESSION_DAYS = 1
MAX_SESSION_DAYS = 30
TOTP_STEP_SECONDS = 30
TOTP_DIGITS = 6
TOTP_REPLAY_WINDOW_SECONDS = 90
DEFAULT_MAX_FAILURES = 5
DEFAULT_LOCKOUT_SECONDS = 900
CHALLENGE_TTL_SECONDS = 180
SCRYPT_N = 16384
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_DKLEN = 32
USERNAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,31}$")

_TRUTHY = {"1", "true", "yes", "on"}
_FALSY = {"0", "false", "no", "off"}

try:
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec, padding as asym_padding, rsa, utils as asym_utils

    CRYPTO_AVAILABLE = True
except Exception:
    CRYPTO_AVAILABLE = False


def b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def b64url_decode(val: str) -> bytes:
    cleaned = (val or "").strip()
    pad = "=" * ((4 - len(cleaned) % 4) % 4)
    return base64.urlsafe_b64decode(cleaned + pad)


def hash_secret(plain: str) -> str:
    """Hashes a password or passphrase with stdlib scrypt and a random 16-byte salt."""
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(
        plain.encode("utf-8"),
        salt=salt,
        n=SCRYPT_N,
        r=SCRYPT_R,
        p=SCRYPT_P,
        dklen=SCRYPT_DKLEN,
    )
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${b64url_encode(salt)}${b64url_encode(dk)}"


def verify_secret(plain: str, encoded: str) -> bool:
    """Constant-time verification of a scrypt-encoded secret."""
    if not plain or not encoded:
        return False
    try:
        parts = encoded.split("$")
        if len(parts) != 6 or parts[0] != "scrypt":
            return False
        n, r, p = int(parts[1]), int(parts[2]), int(parts[3])
        salt = b64url_decode(parts[4])
        expected = b64url_decode(parts[5])
        actual = hashlib.scrypt(
            plain.encode("utf-8"),
            salt=salt,
            n=n,
            r=r,
            p=p,
            dklen=len(expected),
        )
        return hmac.compare_digest(actual, expected)
    except Exception:
        return False


def generate_totp_secret() -> str:
    """Generates a 160-bit RFC 4648 Base32 TOTP secret (unpadded)."""
    return base64.b32encode(secrets.token_bytes(20)).decode("ascii").rstrip("=")


def compute_totp(secret_b32: str, *, for_time: Optional[float] = None, step: int = TOTP_STEP_SECONDS, digits: int = TOTP_DIGITS) -> str:
    """Computes an RFC 6238 HMAC-SHA1 TOTP code."""
    clean = re.sub(r"[\s-]+", "", (secret_b32 or "").strip().upper())
    pad = "=" * ((8 - len(clean) % 8) % 8)
    key = base64.b32decode(clean + pad, casefold=True)
    ts = int(time.time() if for_time is None else for_time)
    counter = ts // step
    msg = struct.pack(">Q", counter)
    digest = hmac.new(key, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code_int = (struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF) % (10**digits)
    return str(code_int).zfill(digits)


def verify_totp(secret_b32: str, code: str, *, now: Optional[float] = None, valid_window: int = 1) -> bool:
    """Verifies a 6-digit TOTP code across `[-valid_window, +valid_window]` 30s steps."""
    cleaned_code = re.sub(r"\s+", "", str(code or ""))
    if not re.fullmatch(r"\d{6}", cleaned_code):
        return False
    ts = time.time() if now is None else float(now)
    for delta in range(-valid_window, valid_window + 1):
        try:
            cand = compute_totp(secret_b32, for_time=ts + (delta * TOTP_STEP_SECONDS))
        except Exception:
            return False
        if hmac.compare_digest(cand, cleaned_code):
            return True
    return False


def build_otpauth_uri(username: str, secret_b32: str, issuer: str = "AIM Calendar") -> str:
    label = urllib.parse.quote(f"{issuer}:{username}", safe=":")
    iss = urllib.parse.quote(issuer, safe="")
    sec = urllib.parse.quote(secret_b32.strip().upper(), safe="")
    return f"otpauth://totp/{label}?secret={sec}&issuer={iss}&algorithm=SHA1&digits={TOTP_DIGITS}&period={TOTP_STEP_SECONDS}"


# --- Minimal Pure-Python CBOR Decoder for WebAuthn Attestation & COSE Public Keys ---

def _cbor_read_uint(buf: bytes, pos: int, addl: int) -> Tuple[int, int]:
    if addl < 24:
        return addl, pos
    if addl == 24:
        return buf[pos], pos + 1
    if addl == 25:
        return struct.unpack(">H", buf[pos : pos + 2])[0], pos + 2
    if addl == 26:
        return struct.unpack(">I", buf[pos : pos + 4])[0], pos + 4
    if addl == 27:
        return struct.unpack(">Q", buf[pos : pos + 8])[0], pos + 8
    raise ValueError(f"Unsupported CBOR additional info: {addl}")


def _cbor_decode_item(buf: bytes, pos: int) -> Tuple[Any, int]:
    if pos >= len(buf):
        raise ValueError("Truncated CBOR input")
    initial = buf[pos]
    pos += 1
    major = initial >> 5
    addl = initial & 0x1F
    if major == 0:  # unsigned int
        return _cbor_read_uint(buf, pos, addl)
    if major == 1:  # negative int
        val, pos = _cbor_read_uint(buf, pos, addl)
        return -1 - val, pos
    if major == 2:  # byte string
        ln, pos = _cbor_read_uint(buf, pos, addl)
        if pos + ln > len(buf):
            raise ValueError("Truncated CBOR bytes")
        return buf[pos : pos + ln], pos + ln
    if major == 3:  # text string
        ln, pos = _cbor_read_uint(buf, pos, addl)
        if pos + ln > len(buf):
            raise ValueError("Truncated CBOR text")
        return buf[pos : pos + ln].decode("utf-8"), pos + ln
    if major == 4:  # array
        ln, pos = _cbor_read_uint(buf, pos, addl)
        items = []
        for _ in range(ln):
            it, pos = _cbor_decode_item(buf, pos)
            items.append(it)
        return items, pos
    if major == 5:  # map
        ln, pos = _cbor_read_uint(buf, pos, addl)
        out: Dict[Any, Any] = {}
        for _ in range(ln):
            k, pos = _cbor_decode_item(buf, pos)
            v, pos = _cbor_decode_item(buf, pos)
            out[k] = v
        return out, pos
    if major == 6:  # tag
        _, pos = _cbor_read_uint(buf, pos, addl)
        return _cbor_decode_item(buf, pos)
    if major == 7:
        if addl == 20:
            return False, pos
        if addl == 21:
            return True, pos
        if addl in (22, 23):
            return None, pos
        raise ValueError(f"Unsupported CBOR simple value: {addl}")
    raise ValueError(f"Unsupported CBOR major type: {major}")


def cbor_decode(buf: bytes) -> Any:
    val, _ = _cbor_decode_item(buf, 0)
    return val


def cose_key_to_spki_der(cose: Dict[Any, Any]) -> Tuple[bytes, int]:
    """Converts a WebAuthn COSE public key map (ES256 P-256 or RS256) into SPKI DER bytes + alg."""
    if not CRYPTO_AVAILABLE:
        raise RuntimeError("WebAuthn requires the 'cryptography' Python package.")
    kty = cose.get(1)
    alg = int(cose.get(3) or 0)
    if kty == 2 and alg == -7:  # EC2 / ES256 (P-256)
        crv = cose.get(-1)
        x_bytes = cose.get(-2)
        y_bytes = cose.get(-3)
        if crv != 1 or not isinstance(x_bytes, bytes) or not isinstance(y_bytes, bytes):
            raise ValueError("Invalid ES256 COSE key parameters.")
        x = int.from_bytes(x_bytes, "big")
        y = int.from_bytes(y_bytes, "big")
        pub = ec.EllipticCurvePublicNumbers(x, y, ec.SECP256R1()).public_key()
        der = pub.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
        return der, -7
    if kty == 3 and alg == -257:  # RSA / RS256
        n_bytes = cose.get(-1)
        e_bytes = cose.get(-2)
        if not isinstance(n_bytes, bytes) or not isinstance(e_bytes, bytes):
            raise ValueError("Invalid RS256 COSE key parameters.")
        n = int.from_bytes(n_bytes, "big")
        e = int.from_bytes(e_bytes, "big")
        pub = rsa.RSAPublicNumbers(e, n).public_key()
        der = pub.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
        return der, -257
    raise ValueError(f"Unsupported WebAuthn COSE key type/alg (kty={kty}, alg={alg}).")


def parse_auth_data(auth_data: bytes) -> Dict[str, Any]:
    """Parses WebAuthn authenticatorData (with optional attestedCredentialData)."""
    if len(auth_data) < 37:
        raise ValueError("Invalid authenticatorData: too short.")
    rp_id_hash = auth_data[:32]
    flags = auth_data[32]
    sign_count = struct.unpack(">I", auth_data[33:37])[0]
    res: Dict[str, Any] = {
        "rp_id_hash": rp_id_hash,
        "flags": flags,
        "up": bool(flags & 0x01),
        "uv": bool(flags & 0x04),
        "at": bool(flags & 0x40),
        "sign_count": sign_count,
    }
    if res["at"]:
        if len(auth_data) < 55:
            raise ValueError("Truncated attestedCredentialData.")
        cred_id_len = struct.unpack(">H", auth_data[53:55])[0]
        cred_start = 55
        cred_end = cred_start + cred_id_len
        if cred_end > len(auth_data):
            raise ValueError("Truncated credentialId in authenticatorData.")
        cred_id = auth_data[cred_start:cred_end]
        cose_map, _ = _cbor_decode_item(auth_data, cred_end)
        if not isinstance(cose_map, dict):
            raise ValueError("Invalid COSE public key map.")
        res["credential_id"] = cred_id
        res["cose_key"] = cose_map
    return res


def verify_webauthn_signature(spki_der: bytes, alg: int, auth_data: bytes, client_data_raw: bytes, signature: bytes) -> bool:
    """Verifies a WebAuthn assertion signature over `auth_data || SHA256(clientDataJSON)`."""
    if not CRYPTO_AVAILABLE:
        raise RuntimeError("WebAuthn requires the 'cryptography' Python package.")
    pub = serialization.load_der_public_key(spki_der)
    signed_data = auth_data + hashlib.sha256(client_data_raw).digest()
    try:
        if alg == -7:
            pub.verify(signature, signed_data, ec.ECDSA(hashes.SHA256()))
            return True
        if alg == -257:
            pub.verify(signature, signed_data, asym_padding.PKCS1v15(), hashes.SHA256())
            return True
    except InvalidSignature:
        return False
    except Exception:
        return False
    return False


class AuthManager:
    """
    Sovereign Layer-2 3FA + WebAuthn Passkey Manager.
    Persists user hashes, TOTP secrets, and enrolled passkeys in `0600` JSON atomically.
    """

    def __init__(
        self,
        *,
        auth_path: str,
        env: Optional[Dict[str, str]] = None,
        max_failures: int = DEFAULT_MAX_FAILURES,
        lockout_seconds: int = DEFAULT_LOCKOUT_SECONDS,
        replay_window_seconds: int = TOTP_REPLAY_WINDOW_SECONDS,
        clock: Optional[Any] = None,
    ):
        self.auth_path = os.path.abspath(auth_path)
        self.env = dict(env or {})
        self.max_failures = max(1, int(max_failures))
        self.lockout_seconds = max(30, int(lockout_seconds))
        self.replay_window_seconds = max(30, int(replay_window_seconds))
        self._clock = clock or time.time
        self._lock = threading.RLock()
        self._totp_replay: Dict[Tuple[str, str], float] = {}
        self._ip_failures: Dict[str, List[float]] = {}
        self._ip_lockouts: Dict[str, float] = {}
        self._challenges: Dict[str, Dict[str, Any]] = {}
        # Precomputed dummy scrypt hash for constant-time unknown-user resistance
        self._dummy_hash = hash_secret("dummy-constant-time-pad")

    def _now(self) -> float:
        return float(self._clock())

    def _effective_env(self) -> Dict[str, str]:
        out = dict(self.env)
        for k, v in os.environ.items():
            if k.startswith(("AIM_UI_AUTH_", "AIM_UI_SESSION_", "AIM_PUBLIC_")):
                out[k] = v
        return out

    def _load_store(self) -> Dict[str, Any]:
        with self._lock:
            if os.path.isfile(self.auth_path):
                try:
                    with open(self.auth_path, "r", encoding="utf-8") as fh:
                        data = json.load(fh)
                    if isinstance(data, dict):
                        data.setdefault("users", {})
                        data.setdefault("secret_key", secrets.token_hex(32))
                        data.setdefault("session_days", DEFAULT_SESSION_DAYS)
                        return data
                except Exception:
                    pass
            return {
                "version": 1,
                "secret_key": secrets.token_hex(32),
                "session_days": DEFAULT_SESSION_DAYS,
                "users": {},
            }

    def _save_store(self, data: Dict[str, Any]) -> None:
        with self._lock:
            parent = os.path.dirname(self.auth_path)
            if parent:
                os.makedirs(parent, exist_ok=True)
            tmp_path = f"{self.auth_path}.tmp.{secrets.token_hex(6)}"
            fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    json.dump(data, fh, indent=2)
                    fh.flush()
                    os.fsync(fh.fileno())
                os.chmod(tmp_path, 0o600)
                os.replace(tmp_path, self.auth_path)
                try:
                    os.chmod(self.auth_path, 0o600)
                except OSError:
                    pass
            except Exception:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
                raise

    def _signing_key(self, store: Dict[str, Any]) -> bytes:
        em = self._effective_env()
        override = (em.get("AIM_UI_AUTH_SECRET") or "").strip()
        raw = override or str(store.get("secret_key") or "")
        if not raw:
            raw = secrets.token_hex(32)
            store["secret_key"] = raw
            self._save_store(store)
        return raw.encode("utf-8")

    def session_days(self, store: Optional[Dict[str, Any]] = None) -> int:
        em = self._effective_env()
        raw = em.get("AIM_UI_SESSION_DAYS")
        if raw is None and store is not None:
            raw = store.get("session_days")
        try:
            days = int(raw if raw is not None else DEFAULT_SESSION_DAYS)
        except (TypeError, ValueError):
            days = DEFAULT_SESSION_DAYS
        return max(MIN_SESSION_DAYS, min(MAX_SESSION_DAYS, days))

    def is_enabled(self, *, request_headers: Optional[Dict[str, str]] = None) -> bool:
        """
        Determines whether Layer-2 auth is active for this request.
          - `AIM_UI_AUTH_ENABLED=1` -> always ON (fail-closed even on loopback)
          - `AIM_UI_AUTH_ENABLED=0` -> always OFF
          - `AIM_UI_AUTH_ENABLED=auto` (or `AIM_UI_AUTH_TUNNEL_AUTO=1` with enrolled users)
            -> ON for tunneled/remote traffic (`CF-Connecting-IP` or non-loopback `X-Forwarded-For`),
               OFF for direct local loopback.
          - Default (unset) -> OFF (preserves zero-friction local OSS UX).
        """
        em = self._effective_env()
        mode = (em.get("AIM_UI_AUTH_ENABLED") or "").strip().lower()
        if mode in _TRUTHY:
            return True
        if mode in _FALSY:
            return False
        tunnel_auto = (mode == "auto") or ((em.get("AIM_UI_AUTH_TUNNEL_AUTO") or "").strip().lower() in _TRUTHY)
        if tunnel_auto and self.has_users():
            hdrs = {k.lower(): v for k, v in (request_headers or {}).items()}
            if hdrs.get("cf-connecting-ip"):
                return True
            xff = (hdrs.get("x-forwarded-for") or "").split(",")[0].strip()
            if xff and xff not in ("127.0.0.1", "::1", "localhost"):
                return True
        return False

    def has_users(self) -> bool:
        store = self._load_store()
        users = store.get("users") or {}
        return any(isinstance(u, dict) and not u.get("disabled") for u in users.values())

    def list_users(self) -> List[Dict[str, Any]]:
        store = self._load_store()
        out = []
        for uname, u in sorted((store.get("users") or {}).items()):
            if not isinstance(u, dict):
                continue
            out.append(
                {
                    "username": uname,
                    "display_name": u.get("display_name") or uname,
                    "role": u.get("role") or "admin",
                    "disabled": bool(u.get("disabled")),
                    "passkey_count": len(u.get("passkeys") or []),
                    "created_at": u.get("created_at") or "",
                }
            )
        return out

    def upsert_user(
        self,
        *,
        username: str,
        passphrase: str,
        password: str,
        display_name: str = "",
        role: str = "admin",
        totp_secret: Optional[str] = None,
    ) -> Dict[str, Any]:
        uname = (username or "").strip().lower()
        if not USERNAME_RE.fullmatch(uname):
            raise ValueError("Username must be 1-32 lowercase alphanumeric chars (._- allowed).")
        if len(passphrase or "") < 6:
            raise ValueError("Passphrase must be at least 6 characters.")
        if len(password or "") < 8:
            raise ValueError("Password must be at least 8 characters.")
        role_clean = role.strip().lower() if role else "admin"
        if role_clean not in ("admin", "member"):
            role_clean = "member"

        with self._lock:
            store = self._load_store()
            existing = (store.get("users") or {}).get(uname) or {}
            secret_b32 = (totp_secret or "").strip().upper() or generate_totp_secret()
            new_ver = int(existing.get("token_version") or 0) + 1
            store.setdefault("users", {})[uname] = {
                "username": uname,
                "display_name": (display_name or existing.get("display_name") or uname).strip()[:48],
                "role": role_clean,
                "passphrase_hash": hash_secret(passphrase),
                "password_hash": hash_secret(password),
                "totp_secret": secret_b32,
                "passkeys": list(existing.get("passkeys") or []),
                "disabled": False,
                "token_version": new_ver,
                "created_at": existing.get("created_at") or datetime.now(timezone.utc).isoformat(),
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }
            self._save_store(store)
            return {
                "username": uname,
                "display_name": store["users"][uname]["display_name"],
                "role": role_clean,
                "totp_secret": secret_b32,
                "otpauth_uri": build_otpauth_uri(uname, secret_b32),
            }

    def revoke_user_sessions(self, username: str) -> bool:
        uname = (username or "").strip().lower()
        with self._lock:
            store = self._load_store()
            u = (store.get("users") or {}).get(uname)
            if not isinstance(u, dict):
                return False
            u["token_version"] = int(u.get("token_version") or 1) + 1
            self._save_store(store)
            return True

    def remove_user(self, username: str) -> bool:
        uname = (username or "").strip().lower()
        with self._lock:
            store = self._load_store()
            users = store.get("users") or {}
            if uname not in users:
                return False
            del users[uname]
            self._save_store(store)
            return True

    # --- Per-IP Brute-Force Lockout & TOTP Replay Window ---

    def _check_ip_lockout(self, client_ip: str) -> int:
        now = self._now()
        with self._lock:
            until = self._ip_lockouts.get(client_ip, 0.0)
            if until > now:
                return max(1, int(until - now))
            if until:
                self._ip_lockouts.pop(client_ip, None)
            return 0

    def _record_ip_failure(self, client_ip: str) -> int:
        now = self._now()
        window_start = now - self.lockout_seconds
        with self._lock:
            hist = [ts for ts in self._ip_failures.get(client_ip, []) if ts >= window_start]
            hist.append(now)
            self._ip_failures[client_ip] = hist
            if len(hist) >= self.max_failures:
                self._ip_lockouts[client_ip] = now + self.lockout_seconds
                return self.lockout_seconds
            return 0

    def _clear_ip_failures(self, client_ip: str) -> None:
        with self._lock:
            self._ip_failures.pop(client_ip, None)
            self._ip_lockouts.pop(client_ip, None)

    def _check_and_mark_totp_replay(self, username: str, code: str) -> bool:
        """Returns True if code is fresh (and marks it used for 90s); False if replayed."""
        now = self._now()
        key = (username, code)
        with self._lock:
            expired = [k for k, exp in self._totp_replay.items() if exp <= now]
            for k in expired:
                self._totp_replay.pop(k, None)
            if key in self._totp_replay:
                return False
            self._totp_replay[key] = now + self.replay_window_seconds
            return True

    # --- Signed Session Cookies ---

    def issue_session_token(self, username: str, *, method: str = "3fa") -> Tuple[str, int]:
        store = self._load_store()
        u = (store.get("users") or {}).get(username)
        if not isinstance(u, dict) or u.get("disabled"):
            raise ValueError("Cannot issue session for unknown or disabled user.")
        days = self.session_days(store)
        max_age = days * 86400
        now = int(self._now())
        payload = {
            "u": username,
            "v": int(u.get("token_version") or 1),
            "r": u.get("role") or "admin",
            "m": method,
            "iat": now,
            "exp": now + max_age,
        }
        payload_b64 = b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
        sig = hmac.new(self._signing_key(store), payload_b64.encode("ascii"), hashlib.sha256).digest()
        return f"{payload_b64}.{b64url_encode(sig)}", max_age

    def verify_session_token(self, token: str) -> Optional[Dict[str, Any]]:
        if not token or "." not in token:
            return None
        parts = token.split(".", 1)
        if len(parts) != 2:
            return None
        payload_b64, sig_b64 = parts
        store = self._load_store()
        expected_sig = hmac.new(self._signing_key(store), payload_b64.encode("ascii"), hashlib.sha256).digest()
        try:
            got_sig = b64url_decode(sig_b64)
        except Exception:
            return None
        if not hmac.compare_digest(expected_sig, got_sig):
            return None
        try:
            payload = json.loads(b64url_decode(payload_b64).decode("utf-8"))
        except Exception:
            return None
        if not isinstance(payload, dict):
            return None
        if int(payload.get("exp") or 0) <= int(self._now()):
            return None
        uname = str(payload.get("u") or "").strip().lower()
        u = (store.get("users") or {}).get(uname)
        if not isinstance(u, dict) or u.get("disabled"):
            return None
        if int(payload.get("v") or 0) != int(u.get("token_version") or 1):
            return None
        return {
            "username": uname,
            "display_name": u.get("display_name") or uname,
            "role": u.get("role") or "admin",
            "method": payload.get("m") or "3fa",
            "exp": int(payload["exp"]),
        }

    def authenticate_cookie_header(self, cookie_header: str) -> Optional[Dict[str, Any]]:
        if not cookie_header:
            return None
        jar = SimpleCookie()
        try:
            jar.load(cookie_header)
        except Exception:
            return None
        morsel = jar.get(SESSION_COOKIE_NAME)
        if not morsel:
            return None
        return self.verify_session_token(morsel.value)

    def build_set_cookie_header(self, token: str, max_age: int, *, secure: bool) -> str:
        parts = [
            f"{SESSION_COOKIE_NAME}={token}",
            "Path=/",
            f"Max-Age={int(max_age)}",
            "HttpOnly",
            "SameSite=Lax",
        ]
        if secure:
            parts.append("Secure")
        return "; ".join(parts)

    def build_clear_cookie_header(self, *, secure: bool) -> str:
        parts = [
            f"{SESSION_COOKIE_NAME}=",
            "Path=/",
            "Max-Age=0",
            "HttpOnly",
            "SameSite=Lax",
        ]
        if secure:
            parts.append("Secure")
        return "; ".join(parts)

    # --- 3FA Login ---

    def login_3fa(
        self,
        *,
        username: str,
        passphrase: str,
        password: str,
        totp: str,
        client_ip: str = "127.0.0.1",
    ) -> Tuple[int, Dict[str, Any], Optional[Tuple[str, int]]]:
        retry_after = self._check_ip_lockout(client_ip)
        if retry_after > 0:
            return (
                429,
                {
                    "ok": False,
                    "error": "too_many_attempts",
                    "message": f"Too many failed attempts. Try again in {retry_after}s.",
                    "retry_after": retry_after,
                },
                None,
            )

        store = self._load_store()
        if not self.has_users():
            return (
                503,
                {
                    "ok": False,
                    "error": "setup_required",
                    "message": "Layer-2 auth is enabled but no 3FA user is enrolled. Run: python3 core/auth_manager.py setup --username operator",
                },
                None,
            )

        uname = (username or "").strip().lower()
        u = (store.get("users") or {}).get(uname)
        valid_user = isinstance(u, dict) and not u.get("disabled")

        # Always evaluate both scrypt hashes to minimize user-enumeration timing leaks
        ok_phrase = verify_secret(passphrase or "", u["passphrase_hash"] if valid_user else self._dummy_hash)
        ok_pass = verify_secret(password or "", u["password_hash"] if valid_user else self._dummy_hash)
        clean_totp = re.sub(r"\s+", "", str(totp or ""))
        ok_totp = verify_totp(u["totp_secret"], clean_totp, now=self._now()) if valid_user else False

        if not (valid_user and ok_phrase and ok_pass and ok_totp):
            lock_s = self._record_ip_failure(client_ip)
            if lock_s > 0:
                return (
                    429,
                    {
                        "ok": False,
                        "error": "too_many_attempts",
                        "message": f"Account locked after {self.max_failures} failed attempts. Retry in {lock_s}s.",
                        "retry_after": lock_s,
                    },
                    None,
                )
            return (
                401,
                {"ok": False, "error": "invalid_credentials", "message": "Invalid username, passphrase, password, or TOTP code."},
                None,
            )

        if not self._check_and_mark_totp_replay(uname, clean_totp):
            self._record_ip_failure(client_ip)
            return (
                401,
                {"ok": False, "error": "totp_replayed", "message": "This TOTP code was already used. Wait for the next 30-second code."},
                None,
            )

        self._clear_ip_failures(client_ip)
        token, max_age = self.issue_session_token(uname, method="3fa")
        return (
            200,
            {
                "ok": True,
                "user": {
                    "username": uname,
                    "display_name": u.get("display_name") or uname,
                    "role": u.get("role") or "admin",
                },
                "session_days": self.session_days(store),
            },
            (token, max_age),
        )

    # --- Optional WebAuthn Passkey Quick-Unlock ---

    def _prune_challenges(self) -> None:
        now = self._now()
        expired = [k for k, v in self._challenges.items() if v.get("exp", 0) <= now]
        for k in expired:
            self._challenges.pop(k, None)

    def has_any_passkeys(self) -> bool:
        store = self._load_store()
        for u in (store.get("users") or {}).values():
            if isinstance(u, dict) and not u.get("disabled") and (u.get("passkeys") or []):
                return True
        return False

    def list_user_passkeys(self, username: str) -> List[Dict[str, Any]]:
        store = self._load_store()
        u = (store.get("users") or {}).get((username or "").strip().lower())
        if not isinstance(u, dict):
            return []
        return [
            {
                "id": pk["id"],
                "label": pk.get("label") or "Passkey",
                "alg": pk.get("alg"),
                "created_at": pk.get("created_at") or "",
                "last_used_at": pk.get("last_used_at") or "",
            }
            for pk in (u.get("passkeys") or [])
            if isinstance(pk, dict) and pk.get("id")
        ]

    def begin_passkey_registration(self, *, username: str, rp_id: str, rp_name: str = "A.I.M. Calendar", origin: str = "") -> Tuple[int, Dict[str, Any]]:
        if not CRYPTO_AVAILABLE:
            return 501, {"ok": False, "error": "webauthn_unavailable", "message": "Install 'cryptography' to enable WebAuthn passkeys."}
        uname = (username or "").strip().lower()
        store = self._load_store()
        u = (store.get("users") or {}).get(uname)
        if not isinstance(u, dict) or u.get("disabled"):
            return 404, {"ok": False, "error": "unknown_user"}

        challenge = b64url_encode(secrets.token_bytes(32))
        with self._lock:
            self._prune_challenges()
            self._challenges[challenge] = {
                "kind": "register",
                "username": uname,
                "rp_id": rp_id.lower(),
                "origin": origin,
                "exp": self._now() + CHALLENGE_TTL_SECONDS,
            }
        exclude = [{"type": "public-key", "id": pk["id"]} for pk in (u.get("passkeys") or []) if pk.get("id")]
        options = {
            "challenge": challenge,
            "rp": {"name": rp_name, "id": rp_id.lower()},
            "user": {
                "id": b64url_encode(f"aim-cal:{uname}".encode("utf-8")),
                "name": uname,
                "displayName": u.get("display_name") or uname,
            },
            "pubKeyCredParams": [
                {"type": "public-key", "alg": -7},
                {"type": "public-key", "alg": -257},
            ],
            "timeout": 60000,
            "attestation": "none",
            "excludeCredentials": exclude,
            "authenticatorSelection": {
                "residentKey": "preferred",
                "userVerification": "preferred",
            },
        }
        return 200, {"ok": True, "options": options}

    def complete_passkey_registration(
        self,
        *,
        username: str,
        payload: Dict[str, Any],
        expected_origins: Optional[List[str]] = None,
    ) -> Tuple[int, Dict[str, Any]]:
        if not CRYPTO_AVAILABLE:
            return 501, {"ok": False, "error": "webauthn_unavailable"}
        uname = (username or "").strip().lower()
        try:
            resp = payload.get("response") or payload
            client_data_raw = b64url_decode(str(resp.get("clientDataJSON") or ""))
            client_data = json.loads(client_data_raw.decode("utf-8"))
            att_raw = b64url_decode(str(resp.get("attestationObject") or ""))
            att_obj = cbor_decode(att_raw)
        except Exception as exc:
            return 400, {"ok": False, "error": "invalid_webauthn_payload", "message": str(exc)}

        if client_data.get("type") != "webauthn.create":
            return 400, {"ok": False, "error": "invalid_client_data_type"}
        challenge = str(client_data.get("challenge") or "")
        with self._lock:
            self._prune_challenges()
            ch_rec = self._challenges.pop(challenge, None)
        if not ch_rec or ch_rec.get("kind") != "register" or ch_rec.get("username") != uname:
            return 400, {"ok": False, "error": "invalid_or_expired_challenge"}

        got_origin = str(client_data.get("origin") or "").rstrip("/")
        allowed = {o.rstrip("/") for o in (expected_origins or []) if o}
        if ch_rec.get("origin"):
            allowed.add(str(ch_rec["origin"]).rstrip("/"))
        if allowed and got_origin not in allowed:
            return 400, {"ok": False, "error": "origin_mismatch"}

        try:
            auth_data = att_obj.get("authData")
            if not isinstance(auth_data, bytes):
                raise ValueError("Missing authData bytes in attestationObject.")
            parsed = parse_auth_data(auth_data)
            expected_rp_hash = hashlib.sha256(ch_rec["rp_id"].encode("utf-8")).digest()
            if not hmac.compare_digest(parsed["rp_id_hash"], expected_rp_hash):
                return 400, {"ok": False, "error": "rp_id_mismatch"}
            if not parsed["up"] or not parsed["at"]:
                return 400, {"ok": False, "error": "missing_user_presence_or_credential"}
            cred_id_b64 = b64url_encode(parsed["credential_id"])
            spki_der, alg = cose_key_to_spki_der(parsed["cose_key"])
        except Exception as exc:
            return 400, {"ok": False, "error": "attestation_parse_failed", "message": str(exc)}

        label = str(payload.get("label") or "Device Passkey").strip()[:48] or "Device Passkey"
        with self._lock:
            store = self._load_store()
            u = (store.get("users") or {}).get(uname)
            if not isinstance(u, dict):
                return 404, {"ok": False, "error": "unknown_user"}
            pks = [pk for pk in (u.get("passkeys") or []) if pk.get("id") != cred_id_b64]
            new_pk = {
                "id": cred_id_b64,
                "public_key_spki_b64": b64url_encode(spki_der),
                "alg": alg,
                "sign_count": int(parsed["sign_count"]),
                "label": label,
                "created_at": datetime.now(timezone.utc).isoformat(),
                "last_used_at": "",
            }
            pks.append(new_pk)
            u["passkeys"] = pks[:12]
            self._save_store(store)
        return 200, {"ok": True, "passkey": {"id": cred_id_b64, "label": label, "alg": alg}}

    def begin_passkey_login(self, *, username: str = "", rp_id: str, origin: str = "") -> Tuple[int, Dict[str, Any]]:
        if not CRYPTO_AVAILABLE:
            return 501, {"ok": False, "error": "webauthn_unavailable"}
        store = self._load_store()
        uname = (username or "").strip().lower()
        allow: List[Dict[str, Any]] = []
        for u_name, u in (store.get("users") or {}).items():
            if not isinstance(u, dict) or u.get("disabled"):
                continue
            if uname and u_name != uname:
                continue
            for pk in (u.get("passkeys") or []):
                if pk.get("id"):
                    allow.append({"type": "public-key", "id": pk["id"]})
        if not allow:
            return 404, {"ok": False, "error": "no_passkeys_enrolled", "message": "No passkeys enrolled yet. Sign in with 3FA first to enroll a passkey."}

        challenge = b64url_encode(secrets.token_bytes(32))
        with self._lock:
            self._prune_challenges()
            self._challenges[challenge] = {
                "kind": "login",
                "username": uname,
                "rp_id": rp_id.lower(),
                "origin": origin,
                "exp": self._now() + CHALLENGE_TTL_SECONDS,
            }
        options = {
            "challenge": challenge,
            "rpId": rp_id.lower(),
            "timeout": 60000,
            "userVerification": "preferred",
            "allowCredentials": allow,
        }
        return 200, {"ok": True, "options": options}

    def complete_passkey_login(
        self,
        *,
        payload: Dict[str, Any],
        client_ip: str = "127.0.0.1",
        expected_origins: Optional[List[str]] = None,
    ) -> Tuple[int, Dict[str, Any], Optional[Tuple[str, int]]]:
        retry_after = self._check_ip_lockout(client_ip)
        if retry_after > 0:
            return (
                429,
                {"ok": False, "error": "too_many_attempts", "retry_after": retry_after},
                None,
            )
        if not CRYPTO_AVAILABLE:
            return 501, {"ok": False, "error": "webauthn_unavailable"}, None

        try:
            cred_id = str(payload.get("id") or payload.get("rawId") or "").strip()
            resp = payload.get("response") or payload
            client_data_raw = b64url_decode(str(resp.get("clientDataJSON") or ""))
            client_data = json.loads(client_data_raw.decode("utf-8"))
            auth_data = b64url_decode(str(resp.get("authenticatorData") or ""))
            signature = b64url_decode(str(resp.get("signature") or ""))
        except Exception as exc:
            self._record_ip_failure(client_ip)
            return 400, {"ok": False, "error": "invalid_webauthn_payload", "message": str(exc)}, None

        if client_data.get("type") != "webauthn.get":
            self._record_ip_failure(client_ip)
            return 400, {"ok": False, "error": "invalid_client_data_type"}, None

        challenge = str(client_data.get("challenge") or "")
        with self._lock:
            self._prune_challenges()
            ch_rec = self._challenges.pop(challenge, None)
        if not ch_rec or ch_rec.get("kind") != "login":
            self._record_ip_failure(client_ip)
            return 400, {"ok": False, "error": "invalid_or_expired_challenge"}, None

        got_origin = str(client_data.get("origin") or "").rstrip("/")
        allowed = {o.rstrip("/") for o in (expected_origins or []) if o}
        if ch_rec.get("origin"):
            allowed.add(str(ch_rec["origin"]).rstrip("/"))
        if allowed and got_origin not in allowed:
            self._record_ip_failure(client_ip)
            return 400, {"ok": False, "error": "origin_mismatch"}, None

        try:
            parsed = parse_auth_data(auth_data)
        except Exception as exc:
            self._record_ip_failure(client_ip)
            return 400, {"ok": False, "error": "invalid_auth_data", "message": str(exc)}, None

        expected_rp_hash = hashlib.sha256(ch_rec["rp_id"].encode("utf-8")).digest()
        if not hmac.compare_digest(parsed["rp_id_hash"], expected_rp_hash) or not parsed["up"]:
            self._record_ip_failure(client_ip)
            return 401, {"ok": False, "error": "rp_id_or_up_failed"}, None

        with self._lock:
            store = self._load_store()
            found_user = None
            found_pk = None
            for u_name, u in (store.get("users") or {}).items():
                if not isinstance(u, dict) or u.get("disabled"):
                    continue
                if ch_rec.get("username") and u_name != ch_rec["username"]:
                    continue
                for pk in (u.get("passkeys") or []):
                    if pk.get("id") == cred_id:
                        found_user = u
                        found_pk = pk
                        break
                if found_pk:
                    break

            if not found_user or not found_pk:
                self._record_ip_failure(client_ip)
                return 401, {"ok": False, "error": "unknown_passkey"}, None

            prev_count = int(found_pk.get("sign_count") or 0)
            new_count = int(parsed["sign_count"])
            if prev_count > 0 and new_count > 0 and new_count <= prev_count:
                self._record_ip_failure(client_ip)
                return 401, {"ok": False, "error": "cloned_authenticator_detected"}, None

            spki_der = b64url_decode(found_pk["public_key_spki_b64"])
            ok_sig = verify_webauthn_signature(spki_der, int(found_pk["alg"]), auth_data, client_data_raw, signature)
            if not ok_sig:
                self._record_ip_failure(client_ip)
                return 401, {"ok": False, "error": "invalid_signature"}, None

            found_pk["sign_count"] = max(prev_count, new_count)
            found_pk["last_used_at"] = datetime.now(timezone.utc).isoformat()
            self._save_store(store)
            uname = found_user["username"]

        self._clear_ip_failures(client_ip)
        token, max_age = self.issue_session_token(uname, method="passkey")
        return (
            200,
            {
                "ok": True,
                "user": {
                    "username": uname,
                    "display_name": found_user.get("display_name") or uname,
                    "role": found_user.get("role") or "admin",
                },
                "session_days": self.session_days(store),
            },
            (token, max_age),
        )

    def remove_passkey(self, *, username: str, cred_id: str) -> bool:
        uname = (username or "").strip().lower()
        with self._lock:
            store = self._load_store()
            u = (store.get("users") or {}).get(uname)
            if not isinstance(u, dict):
                return False
            before = len(u.get("passkeys") or [])
            u["passkeys"] = [pk for pk in (u.get("passkeys") or []) if pk.get("id") != cred_id]
            if len(u["passkeys"]) == before:
                return False
            self._save_store(store)
            return True


def _default_auth_path(repo_root: str = _REPO_ROOT) -> str:
    return os.path.join(os.path.abspath(repo_root), "conversations", "analyst", "auth.json")


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="A.I.M. Calendar Layer-2 3FA & Passkey CLI Manager (Issue #64).")
    parser.add_argument("--auth-file", default=_default_auth_path(), help="Path to 0600 auth.json store")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_setup = sub.add_parser("setup", help="Create or update a 3FA user (Passphrase + Password + TOTP)")
    p_setup.add_argument("--username", required=True, help="Lowercase username (e.g., operator)")
    p_setup.add_argument("--display-name", default="", help="Friendly display name")
    p_setup.add_argument("--role", default="admin", choices=("admin", "member"))
    p_setup.add_argument("--passphrase", default="", help="Secret passphrase (prompted if omitted)")
    p_setup.add_argument("--password", default="", help="Strong password (prompted if omitted)")
    p_setup.add_argument("--totp-secret", default="", help="Optional existing Base32 TOTP secret")
    p_setup.add_argument("--enable-env", action="store_true", help="Write AIM_UI_AUTH_ENABLED=1 into local .env")

    sub.add_parser("list", help="List enrolled 3FA users and passkey counts")

    p_verify = sub.add_parser("verify", help="Verify a user's 3FA factors locally")
    p_verify.add_argument("--username", required=True)
    p_verify.add_argument("--passphrase", required=True)
    p_verify.add_argument("--password", required=True)
    p_verify.add_argument("--totp", required=True)

    p_revoke = sub.add_parser("revoke", help="Revoke all active sessions for a user")
    p_revoke.add_argument("--username", required=True)

    p_rm = sub.add_parser("remove", help="Remove a 3FA user")
    p_rm.add_argument("--username", required=True)

    args = parser.parse_args(argv)
    mgr = AuthManager(auth_path=args.auth_file)

    if args.cmd == "setup":
        phrase = args.passphrase or getpass.getpass("Passphrase (min 6 chars): ")
        pw = args.password or getpass.getpass("Password (min 8 chars): ")
        res = mgr.upsert_user(
            username=args.username,
            passphrase=phrase,
            password=pw,
            display_name=args.display_name,
            role=args.role,
            totp_secret=args.totp_secret or None,
        )
        if args.enable_env:
            from core.wizards.env_store import EnvStore

            EnvStore(os.path.join(_REPO_ROOT, ".env")).set_many({"AIM_UI_AUTH_ENABLED": "1"})
        print(f"[OK] Enrolled Layer-2 3FA user '{res['username']}' ({res['role']}).")
        print(f"     TOTP Secret (Base32): {res['totp_secret']}")
        print(f"     Authenticator URI:    {res['otpauth_uri']}")
        if not args.enable_env:
            print("     To activate Layer-2 auth, set AIM_UI_AUTH_ENABLED=1 in .env and restart aim-calendar-ui.service.")
        return 0

    if args.cmd == "list":
        users = mgr.list_users()
        if not users:
            print("No 3FA users enrolled.")
            return 0
        for u in users:
            print(f"- {u['username']} ({u['role']}) · passkeys={u['passkey_count']} · disabled={u['disabled']}")
        return 0

    if args.cmd == "verify":
        st, body, _ = mgr.login_3fa(
            username=args.username,
            passphrase=args.passphrase,
            password=args.password,
            totp=args.totp,
        )
        print(json.dumps({"status": st, **body}, indent=2))
        return 0 if st == 200 else 1

    if args.cmd == "revoke":
        ok = mgr.revoke_user_sessions(args.username)
        print(f"[{'OK' if ok else 'NOT FOUND'}] Revoked sessions for '{args.username}'.")
        return 0 if ok else 1

    if args.cmd == "remove":
        ok = mgr.remove_user(args.username)
        print(f"[{'OK' if ok else 'NOT FOUND'}] Removed '{args.username}'.")
        return 0 if ok else 1

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
