#!/usr/bin/env python3
"""
A.I.M. Calendar — Browser-Popup OAuth 2.0 (PKCE) & IMAP XOAUTH2 Engine (Issue #29)

Zero-dependency (Python stdlib) OAuth 2.0 Desktop flow with:
  - Native browser popup launching (WSL2 -> Windows 11 PowerShell Start-Process,
    plus Linux/macOS/Windows fallback via `webbrowser.open`).
  - Localhost loopback redirect (`http://127.0.0.1:<ephemeral_port>/callback`)
    with cryptographic `state` CSRF guard and PKCE `S256`.
  - Auto-discovery of existing Google Desktop OAuth credentials
    (`.env`, `AIM_GOOGLE_OAUTH_CREDENTIALS_FILE`, `./credentials.json`,
    `~/.config/aim-google/credentials.json`, `~/.config/aim-calendar/credentials.json`).
  - Atomic `0600` per-account token persistence + automatic refresh.
  - RFC 7628 SASL `XOAUTH2` authentication helper for `imaplib.IMAP4_SSL`.
"""

import base64
import hashlib
import html
import json
import os
import re
import secrets
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable, Dict, List, Optional, Tuple

GOOGLE_AUTH_URI = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URI = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_URI = "https://www.googleapis.com/oauth2/v2/userinfo"

# Google IMAP SASL XOAUTH2 requires https://mail.google.com/ plus userinfo.email to auto-detect address
GOOGLE_IMAP_SCOPES = (
    "https://mail.google.com/",
    "https://www.googleapis.com/auth/userinfo.email",
)

# Google Calendar full read/write scope (history pull + scheduling + edits + reminders)
GOOGLE_CALENDAR_SCOPES = (
    "https://www.googleapis.com/auth/calendar",
    "https://www.googleapis.com/auth/userinfo.email",
)

DEFAULT_TOKEN_DIR = "conversations/.oauth_tokens"


def is_wsl() -> bool:
    if os.environ.get("WSL_DISTRO_NAME"):
        return True
    try:
        with open("/proc/version", "r", encoding="utf-8") as f:
            return "microsoft" in f.read().lower()
    except Exception:
        return False


def open_browser(url: str) -> bool:
    """
    Pops open the user's default browser window (handles WSL2 -> Windows 11 cleanly).
    Uses PowerShell `Start-Process` on WSL2 so `&` query parameters are never mangled by cmd.exe.
    """
    if is_wsl():
        ps_exe = "/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe"
        if os.path.isfile(ps_exe):
            safe_url = url.replace("'", "''")
            try:
                subprocess.Popen(
                    [ps_exe, "-NoProfile", "-Command", f"Start-Process '{safe_url}'"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                return True
            except Exception:
                pass
    try:
        return bool(webbrowser.open(url, new=1))
    except Exception:
        return False


def generate_pkce_pair() -> Tuple[str, str]:
    """Generates RFC 7636 PKCE (code_verifier, S256 code_challenge)."""
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def parse_google_client_file(path: str) -> Optional[Dict[str, str]]:
    """
    Parses either standard Google Cloud Console Desktop JSON (`{"installed": {...}}` / `{"web": {...}}`)
    or flat JSON (`{"client_id": ..., "client_secret": ...}` as used by `aim-google`).
    """
    if not path or not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            raw = json.load(f)
    except Exception:
        return None
    if not isinstance(raw, dict):
        return None

    node = raw.get("installed") or raw.get("web") or raw
    if not isinstance(node, dict):
        return None

    client_id = str(node.get("client_id") or "").strip()
    client_secret = str(node.get("client_secret") or "").strip()
    if not client_id:
        return None
    return {
        "client_id": client_id,
        "client_secret": client_secret,
        "auth_uri": str(node.get("auth_uri") or GOOGLE_AUTH_URI).strip(),
        "token_uri": str(node.get("token_uri") or GOOGLE_TOKEN_URI).strip(),
        "source": os.path.abspath(path),
    }


def discover_google_oauth_client(
    env: Optional[Dict[str, str]] = None,
    repo_root: Optional[str] = None,
    explicit_path: Optional[str] = None,
) -> Optional[Dict[str, str]]:
    """
    Auto-discovers Google OAuth Desktop client credentials in priority order:
      1. Explicit credentials JSON path (if supplied),
      2. `.env` / environment `AIM_GOOGLE_CLIENT_ID` (+ optional `AIM_GOOGLE_CLIENT_SECRET`),
      3. `AIM_GOOGLE_OAUTH_CREDENTIALS_FILE` path,
      4. `<repo_root>/credentials.json`,
      5. `~/.config/aim-calendar/credentials.json`,
      6. `~/.config/aim-google/credentials.json`.
    """
    if explicit_path:
        parsed = parse_google_client_file(os.path.expanduser(explicit_path))
        if parsed:
            return parsed

    env_map = dict(os.environ)
    if env:
        env_map.update(env)

    env_cid = (env_map.get("AIM_GOOGLE_CLIENT_ID") or "").strip()
    if env_cid:
        return {
            "client_id": env_cid,
            "client_secret": (env_map.get("AIM_GOOGLE_CLIENT_SECRET") or "").strip(),
            "auth_uri": GOOGLE_AUTH_URI,
            "token_uri": GOOGLE_TOKEN_URI,
            "source": "env:AIM_GOOGLE_CLIENT_ID",
        }

    candidates: List[str] = []
    env_file = (env_map.get("AIM_GOOGLE_OAUTH_CREDENTIALS_FILE") or "").strip()
    if env_file:
        candidates.append(os.path.expanduser(env_file))
    if repo_root:
        candidates.append(os.path.join(repo_root, "credentials.json"))
    candidates.append(os.path.expanduser("~/.config/aim-calendar/credentials.json"))
    candidates.append(os.path.expanduser("~/.config/aim-google/credentials.json"))

    for cand in candidates:
        parsed = parse_google_client_file(cand)
        if parsed:
            return parsed
    return None


def _default_http_json(
    url: str,
    *,
    data: Optional[Dict[str, str]] = None,
    headers: Optional[Dict[str, str]] = None,
    timeout: int = 20,
) -> Dict[str, object]:
    req_headers = dict(headers or {})
    body = None
    if data is not None:
        body = urllib.parse.urlencode(data).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/x-www-form-urlencoded")
    req = urllib.request.Request(url, data=body, headers=req_headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return json.loads(raw)
    except urllib.error.HTTPError as exc:
        err_body = ""
        try:
            err_body = exc.read().decode("utf-8", errors="replace")
        except Exception:
            pass
        raise RuntimeError(f"OAuth HTTP {exc.code}: {err_body or exc.reason}") from exc


def _sanitize_token_slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", (text or "account").strip().lower()).strip("_") or "account"


def save_oauth_token_atomic(token_path: str, token_data: Dict[str, object]) -> str:
    """Writes OAuth token JSON atomically with owner-only `0600` permissions."""
    abs_path = os.path.abspath(token_path)
    parent = os.path.dirname(abs_path)
    os.makedirs(parent, exist_ok=True)
    if os.name == "posix":
        try:
            os.chmod(parent, 0o700)
        except Exception:
            pass

    fd, tmp_path = tempfile.mkstemp(prefix=".oauth_tok_", suffix=".tmp", dir=parent)
    try:
        if os.name == "posix":
            os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(token_data, f, indent=2, sort_keys=True)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, abs_path)
        if os.name == "posix":
            os.chmod(abs_path, 0o600)
    except Exception:
        if os.path.exists(tmp_path):
            try:
                os.unlink(tmp_path)
            except Exception:
                pass
        raise
    return abs_path


def default_token_file_path(email_addr: str, token_dir: str = DEFAULT_TOKEN_DIR, provider: str = "google") -> str:
    slug = _sanitize_token_slug(email_addr)
    return os.path.join(token_dir, f"{provider}_{slug}.json")


def _success_html(email_addr: str = "") -> bytes:
    who = f" for <strong>{html.escape(email_addr)}</strong>" if email_addr else ""
    page = (
        "<!doctype html><html><head><meta charset='utf-8'>"
        "<title>A.I.M. Calendar — Authorized</title>"
        "<style>body{background:#0b1220;color:#e5f0ff;font-family:system-ui,-apple-system,sans-serif;"
        "display:flex;align-items:center;justify-content:center;min-height:100vh;margin:0;}"
        ".card{background:#111c33;border:1px solid #22c55e;border-radius:14px;padding:32px 36px;"
        "max-width:480px;text-align:center;box-shadow:0 16px 40px rgba(0,0,0,.45);}"
        "h1{color:#4ade80;margin:0 0 12px;font-size:22px;}p{color:#cbd5e1;line-height:1.5;}</style>"
        "</head><body><div class='card'><h1>A.I.M. Calendar Authorized</h1>"
        f"<p>Permission granted{who}. You can close this browser tab and return to your terminal.</p>"
        "</div></body></html>"
    )
    return page.encode("utf-8")


def _error_html(err_msg: str) -> bytes:
    page = (
        "<!doctype html><html><head><meta charset='utf-8'>"
        "<title>A.I.M. Calendar — Authorization Failed</title>"
        "<style>body{background:#0b1220;color:#ffe4e6;font-family:system-ui,-apple-system,sans-serif;"
        "display:flex;align-items:center;justify-content:center;min-height:100vh;margin:0;}"
        ".card{background:#1f1220;border:1px solid #f43f5e;border-radius:14px;padding:32px 36px;"
        "max-width:480px;text-align:center;}h1{color:#fb7185;margin:0 0 12px;font-size:22px;}</style>"
        f"</head><body><div class='card'><h1>Authorization Failed</h1><p>{html.escape(err_msg)}</p>"
        "<p>Return to your terminal for details.</p></div></body></html>"
    )
    return page.encode("utf-8")


def run_google_oauth_browser_flow(
    *,
    client_id: str,
    client_secret: str = "",
    scopes: Tuple[str, ...] = GOOGLE_IMAP_SCOPES,
    login_hint: str = "",
    token_dir: str = DEFAULT_TOKEN_DIR,
    token_provider_prefix: str = "google",
    auth_uri: str = GOOGLE_AUTH_URI,
    token_uri: str = GOOGLE_TOKEN_URI,
    userinfo_uri: str = GOOGLE_USERINFO_URI,
    timeout_sec: int = 180,
    browser_opener: Optional[Callable[[str], bool]] = None,
    http_json_fn: Optional[Callable[..., Dict[str, object]]] = None,
    on_auth_url: Optional[Callable[[str], None]] = None,
) -> Dict[str, object]:
    """
    Runs a live Google OAuth 2.0 + PKCE browser popup authorization flow:
      1. Binds ephemeral `127.0.0.1:<port>/callback` HTTP listener.
      2. Opens the browser to Google's consent screen.
      3. Receives authorization `code`, validates `state`, exchanges for access + refresh tokens.
      4. Queries userinfo for exact authorized email address.
      5. Persists token JSON atomically (`chmod 0600`) in `token_dir`.

    Returns a non-secret dict: `{ok, email, token_file, scopes, has_refresh_token, ...}`.
    """
    if not client_id:
        return {"ok": False, "error": "Missing Google OAuth client_id."}

    http_call = http_json_fn or _default_http_json
    opener = browser_opener or open_browser

    state = secrets.token_urlsafe(24)
    code_verifier, code_challenge = generate_pkce_pair()

    callback_event = threading.Event()
    callback_result: Dict[str, Optional[str]] = {"code": None, "error": None}

    class _CallbackHandler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def do_GET(self):
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path != "/callback":
                self.send_response(404)
                self.end_headers()
                return

            qs = urllib.parse.parse_qs(parsed.query)
            err = (qs.get("error") or [None])[0]
            recv_state = (qs.get("state") or [""])[0]
            code = (qs.get("code") or [None])[0]

            if err:
                callback_result["error"] = f"Google returned error: {err}"
                body = _error_html(callback_result["error"])
                self.send_response(400)
            elif recv_state != state:
                callback_result["error"] = "OAuth state mismatch (possible CSRF or stale tab)."
                body = _error_html(callback_result["error"])
                self.send_response(400)
            elif not code:
                callback_result["error"] = "Missing authorization code in callback."
                body = _error_html(callback_result["error"])
                self.send_response(400)
            else:
                callback_result["code"] = code
                body = _success_html(login_hint)
                self.send_response(200)

            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)
            self.wfile.flush()
            callback_event.set()

    server = ThreadingHTTPServer(("127.0.0.1", 0), _CallbackHandler)
    port = server.server_address[1]
    redirect_uri = f"http://127.0.0.1:{port}/callback"

    params = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": " ".join(scopes),
        "access_type": "offline",
        "prompt": "consent",
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
        "state": state,
    }
    if login_hint and login_hint.strip():
        params["login_hint"] = login_hint.strip()

    auth_url = f"{auth_uri}?{urllib.parse.urlencode(params)}"

    srv_thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.2}, daemon=True)
    srv_thread.start()
    try:
        if on_auth_url:
            on_auth_url(auth_url)
        browser_opened = opener(auth_url)
        got_callback = callback_event.wait(timeout=timeout_sec)
    finally:
        server.shutdown()
        server.server_close()

    if not got_callback:
        return {
            "ok": False,
            "error": f"Timed out after {timeout_sec}s waiting for browser OAuth authorization.",
            "auth_url": auth_url,
            "browser_opened": browser_opened,
        }

    if callback_result["error"] or not callback_result["code"]:
        return {
            "ok": False,
            "error": callback_result["error"] or "Authorization cancelled.",
            "browser_opened": browser_opened,
        }

    # Exchange authorization code + PKCE verifier for tokens
    token_payload = {
        "client_id": client_id,
        "code": callback_result["code"],
        "code_verifier": code_verifier,
        "grant_type": "authorization_code",
        "redirect_uri": redirect_uri,
    }
    if client_secret:
        token_payload["client_secret"] = client_secret

    try:
        tok_resp = http_call(token_uri, data=token_payload)
    except Exception as exc:
        return {"ok": False, "error": f"Token exchange failed: {exc}"}

    access_token = str(tok_resp.get("access_token") or "").strip()
    refresh_token = str(tok_resp.get("refresh_token") or "").strip()
    expires_in = int(tok_resp.get("expires_in") or 3600)
    if not access_token:
        return {"ok": False, "error": "OAuth server did not return an access_token."}

    # Auto-detect authorized email address from Google userinfo
    detected_email = (login_hint or "").strip()
    try:
        info = http_call(
            userinfo_uri,
            headers={"Authorization": f"Bearer {access_token}"},
        )
        if info and info.get("email"):
            detected_email = str(info["email"]).strip()
    except Exception:
        pass

    if not detected_email:
        return {"ok": False, "error": "Authorized successfully, but could not determine email address. Supply login_hint."}

    token_path = default_token_file_path(
        detected_email,
        token_dir=token_dir,
        provider=token_provider_prefix,
    )
    now_ts = int(time.time())
    token_record = {
        "provider": "google",
        "email": detected_email,
        "client_id": client_id,
        "client_secret": client_secret,
        "token_uri": token_uri,
        "scopes": list(scopes),
        "access_token": access_token,
        "refresh_token": refresh_token,
        "expires_at": now_ts + expires_in,
        "updated_at": now_ts,
    }
    saved_path = save_oauth_token_atomic(token_path, token_record)

    return {
        "ok": True,
        "provider": "google",
        "email": detected_email,
        "token_file": saved_path,
        "has_refresh_token": bool(refresh_token),
        "scopes": list(scopes),
        "browser_opened": browser_opened,
    }


def get_valid_access_token(
    token_file: str,
    *,
    http_json_fn: Optional[Callable[..., Dict[str, object]]] = None,
    min_ttl_sec: int = 60,
) -> str:
    """
    Loads a saved OAuth token file and transparently refreshes the access_token via
    its refresh_token if expired (or within `min_ttl_sec` of expiring).
    """
    if not token_file or not os.path.isfile(token_file):
        raise FileNotFoundError(f"OAuth token file not found: {token_file}")

    with open(token_file, "r", encoding="utf-8") as f:
        data = json.load(f)

    now_ts = int(time.time())
    access_token = str(data.get("access_token") or "").strip()
    expires_at = int(data.get("expires_at") or 0)
    if access_token and expires_at > (now_ts + min_ttl_sec):
        return access_token

    refresh_token = str(data.get("refresh_token") or "").strip()
    client_id = str(data.get("client_id") or "").strip()
    client_secret = str(data.get("client_secret") or "").strip()
    token_uri = str(data.get("token_uri") or GOOGLE_TOKEN_URI).strip()

    if not refresh_token or not client_id:
        raise RuntimeError(
            "OAuth access token expired and no refresh_token/client_id is available. "
            "Re-run `python3 core/onboard.py email` to re-authorize."
        )

    payload = {
        "client_id": client_id,
        "refresh_token": refresh_token,
        "grant_type": "refresh_token",
    }
    if client_secret:
        payload["client_secret"] = client_secret

    http_call = http_json_fn or _default_http_json
    refreshed = http_call(token_uri, data=payload)
    new_access = str(refreshed.get("access_token") or "").strip()
    if not new_access:
        raise RuntimeError("OAuth token refresh did not return a new access_token.")

    expires_in = int(refreshed.get("expires_in") or 3600)
    data["access_token"] = new_access
    if refreshed.get("refresh_token"):
        data["refresh_token"] = str(refreshed["refresh_token"]).strip()
    data["expires_at"] = now_ts + expires_in
    data["updated_at"] = now_ts
    save_oauth_token_atomic(token_file, data)
    return new_access


def build_xoauth2_bytes(user: str, access_token: str) -> bytes:
    """Constructs the RFC 7628 / Google SASL XOAUTH2 initial client response bytes."""
    return f"user={user}\x01auth=Bearer {access_token}\x01\x01".encode("utf-8")


def authenticate_imap_xoauth2(
    conn,
    user: str,
    token_file: str,
    *,
    http_json_fn: Optional[Callable[..., Dict[str, object]]] = None,
) -> None:
    """Authenticates an open `imaplib.IMAP4_SSL` connection via SASL XOAUTH2."""
    access_token = get_valid_access_token(token_file, http_json_fn=http_json_fn)
    auth_bytes = build_xoauth2_bytes(user, access_token)
    conn.authenticate("XOAUTH2", lambda _: auth_bytes)
