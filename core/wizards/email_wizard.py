#!/usr/bin/env python3
"""
A.I.M. Calendar — Email IMAP Onboarding Wizard (Module #1, Issue #29)

Guided, secret-safe onboarding for standard RFC-3501 IMAP-over-TLS mailboxes
consumed by `core/ingest_email.py` and `core/sync_daemon.sh`.

Supports:
  - 1-Click Browser Popup OAuth 2.0 (PKCE + Loopback + SASL XOAUTH2) for
    Gmail / Google Workspace (pops open native Windows/macOS/Linux browser).
  - App Password / Standard IMAP Password setup for Gmail, Bluehost/cPanel,
    Outlook, iCloud, Fastmail, and custom RFC-3501 IMAP servers.
  - Headless A.I.M. Onboarding Wizard Contract v1 (`--schema`, `--status`,
    `--test`, `--apply`) for zero-monolith plug-in integration with a future
    unified A.I.M. Hub UI.
"""

import getpass
import imaplib
import json
import os
import socket
import ssl
from typing import Callable, Dict, List, Optional

from core.ingest_email import (
    _quote_imap_folder,
    discover_default_folders,
    ingest_emails,
    load_email_clusters_from_env,
    load_merge_accounts_from_env,
)
from core.wizards.base import WizardModule
from core.wizards.env_store import EnvStore
from core.wizards.oauth_flow import (
    DEFAULT_TOKEN_DIR,
    authenticate_imap_xoauth2,
    discover_google_oauth_client,
    run_google_oauth_browser_flow,
)

EMAIL_PRESETS: List[Dict[str, object]] = [
    {
        "id": "gmail",
        "label": "Gmail / Google Workspace",
        "host": "imap.gmail.com",
        "port": 993,
        "oauth_supported": True,
        "oauth_provider": "google",
        "strip_password_spaces": True,
        "auth_note": (
            "Supports 1-click Browser OAuth (pops open Google Sign-In window) OR a "
            "16-character Google App Password from https://myaccount.google.com/apppasswords."
        ),
    },
    {
        "id": "bluehost",
        "label": "Bluehost / cPanel Domain Mail",
        "host": "mail.{domain}",
        "port": 993,
        "oauth_supported": False,
        "strip_password_spaces": False,
        "auth_note": (
            "Uses your domain mailbox password and mail.<yourdomain> on port 993 "
            "(or your Bluehost box hostname from cPanel -> Email -> Connect Devices)."
        ),
    },
    {
        "id": "outlook",
        "label": "Outlook / Microsoft 365",
        "host": "outlook.office365.com",
        "port": 993,
        "oauth_supported": False,
        "strip_password_spaces": False,
        "auth_note": "Ensure IMAP access is enabled in Outlook/M365 mailbox settings.",
    },
    {
        "id": "icloud",
        "label": "iCloud Mail",
        "host": "imap.mail.me.com",
        "port": 993,
        "oauth_supported": False,
        "strip_password_spaces": True,
        "auth_note": "Generate an app-specific password at https://appleid.apple.com.",
    },
    {
        "id": "fastmail",
        "label": "Fastmail",
        "host": "imap.fastmail.com",
        "port": 993,
        "oauth_supported": False,
        "strip_password_spaces": True,
        "auth_note": "Create an IMAP app password under Settings -> Privacy & Security -> Integrations.",
    },
    {
        "id": "custom",
        "label": "Custom IMAP Server (TLS)",
        "host": "",
        "port": 993,
        "oauth_supported": False,
        "strip_password_spaces": False,
        "auth_note": "Enter any standard RFC-3501 IMAP-over-TLS hostname and port (usually 993).",
    },
]

_PRESET_MAP: Dict[str, Dict[str, object]] = {str(p["id"]): p for p in EMAIL_PRESETS}


def get_preset(preset_id: str) -> Optional[Dict[str, object]]:
    return _PRESET_MAP.get((preset_id or "").strip().lower())


def infer_host_from_preset(preset_id: str, user_email: str, explicit_host: str = "") -> str:
    """Resolves IMAP host from explicit override, preset template, or email domain."""
    if explicit_host and explicit_host.strip():
        return explicit_host.strip()
    preset = get_preset(preset_id)
    if not preset:
        return ""
    template = str(preset.get("host") or "")
    if "{domain}" in template:
        if "@" in (user_email or ""):
            domain = user_email.strip().split("@", 1)[1].strip()
            if domain:
                return template.replace("{domain}", domain)
        return ""
    return template


def normalize_password(password: str, preset_id: str = "", host: str = "") -> str:
    """Strips formatting whitespace for providers whose App Passwords are shown in 4-char blocks."""
    pw = (password or "").strip()
    preset = get_preset(preset_id)
    strip_spaces = bool(preset and preset.get("strip_password_spaces"))
    if not strip_spaces and host:
        low_host = host.lower()
        if any(h in low_host for h in ("gmail.com", "googlemail.com", "mail.me.com", "fastmail.com")):
            strip_spaces = True
    if strip_spaces:
        pw = "".join(pw.split())
    return pw


def classify_imap_error(exc: Exception, host: str = "", preset_id: str = "", auth: str = "password") -> str:
    """Returns an actionable plain-English troubleshooting hint for common IMAP failures."""
    msg = str(exc).lower()
    if auth == "oauth2":
        if any(k in msg for k in ("invalid_grant", "expired", "revoked", "token")):
            return "OAuth token expired or was revoked. Re-run the Browser OAuth flow to grant fresh permission."
        if any(k in msg for k in ("authenticationfailed", "xoauth2", "sasl", "invalid credentials")):
            return (
                "Google IMAP XOAUTH2 rejected login. Ensure IMAP is enabled in Gmail Settings "
                "and the authorized Google account matches the mailbox address."
            )
    if any(k in msg for k in ("application-specific", "app password", "web login required")):
        return (
            "Google/provider rejected standard password login. Use Browser OAuth or generate a 16-character "
            "App Password (https://myaccount.google.com/apppasswords) with IMAP enabled."
        )
    if any(k in msg for k in ("authenticationfailed", "invalid credentials", "login failed", "auth", "bad username")):
        if preset_id == "gmail" or "gmail.com" in (host or "").lower():
            return (
                "Authentication failed. For Gmail/Google Workspace, use Browser OAuth or a 16-character "
                "Google App Password (not your normal login password) with IMAP enabled."
            )
        return "Authentication failed. Double-check the full email address and password/App Password."
    if isinstance(exc, socket.gaierror) or "name or service not known" in msg or "nodename nor servname" in msg:
        return f"Could not resolve hostname '{host}'. Check for typos or verify the IMAP host in your provider's settings."
    if isinstance(exc, (socket.timeout, TimeoutError)) or "timed out" in msg:
        return f"Connection to {host} timed out. Verify port 993 (IMAP over TLS) is reachable and not blocked by firewall."
    if isinstance(exc, ConnectionRefusedError) or "connection refused" in msg:
        return f"Connection refused by {host}. Confirm the IMAP hostname and TLS port (usually 993)."
    if isinstance(exc, ssl.SSLError) or "ssl" in msg or "tls" in msg:
        return f"TLS/SSL handshake failed on {host}. Verify the server supports implicit TLS on port 993."
    return "Verify hostname, port 993, full email address, and credentials, then retry."


def verify_imap_connection(
    *,
    host: str,
    port: int,
    user: str,
    password: str = "",
    auth: str = "password",
    token_file: Optional[str] = None,
    folders: Optional[List[str]] = None,
    preset_id: str = "",
    timeout: int = 15,
    imap_factory: Optional[Callable[[str, int], object]] = None,
    http_json_fn: Optional[Callable[..., Dict[str, object]]] = None,
) -> Dict[str, object]:
    """
    Performs a live TLS IMAP login (password or SASL XOAUTH2) and read-only folder probe.
    Returns a non-secret structured result dict.
    """
    host = (host or "").strip()
    user = (user or "").strip()
    port = int(port or 993)
    auth_mode = (auth or ("oauth2" if token_file else "password")).strip().lower()

    if not host or not user or (auth_mode == "oauth2" and not token_file) or (auth_mode != "oauth2" and not password):
        return {
            "ok": False,
            "host": host,
            "port": port,
            "user": user,
            "auth": auth_mode,
            "folders": [],
            "error": "Missing required host, user, or credentials.",
            "hint": "Provide IMAP host, email address, and OAuth token or password.",
        }

    factory = imap_factory or (lambda h, p: imaplib.IMAP4_SSL(h, p, timeout=timeout))
    conn = None
    try:
        conn = factory(host, port)
        if auth_mode == "oauth2":
            authenticate_imap_xoauth2(conn, user, str(token_file), http_json_fn=http_json_fn)
        else:
            conn.login(user, password)

        auto_folders, sent_set = discover_default_folders(conn)
        target_folders = list(folders) if folders else auto_folders

        probed: List[Dict[str, object]] = []
        for folder in target_folders:
            typ, data = conn.select(_quote_imap_folder(folder), readonly=True)
            if typ == "OK":
                raw_cnt = (
                    data[0].decode("utf-8", errors="ignore")
                    if data and isinstance(data[0], bytes)
                    else str(data[0] if data else "0")
                )
                try:
                    msg_count = int(raw_cnt.strip())
                except ValueError:
                    msg_count = 0
                probed.append(
                    {
                        "name": folder,
                        "role": "sent" if (folder in sent_set or "sent" in folder.lower()) else "inbox_or_custom",
                        "accessible": True,
                        "messages": msg_count,
                    }
                )
            else:
                probed.append(
                    {
                        "name": folder,
                        "role": "unknown",
                        "accessible": False,
                        "messages": 0,
                    }
                )

        return {
            "ok": True,
            "host": host,
            "port": port,
            "user": user,
            "auth": auth_mode,
            "discovered_folders": auto_folders,
            "folders": probed,
            "error": None,
            "hint": None,
        }
    except Exception as exc:
        return {
            "ok": False,
            "host": host,
            "port": port,
            "user": user,
            "auth": auth_mode,
            "discovered_folders": [],
            "folders": [],
            "error": str(exc),
            "hint": classify_imap_error(exc, host=host, preset_id=preset_id, auth=auth_mode),
        }
    finally:
        if conn is not None:
            try:
                conn.logout()
            except Exception:
                pass


def _parse_folders_input(raw) -> Optional[List[str]]:
    if raw is None:
        return None
    if isinstance(raw, list):
        cleaned = [str(x).strip() for x in raw if str(x).strip()]
        return cleaned or None
    if isinstance(raw, str):
        cleaned = [x.strip() for x in raw.split(",") if x.strip()]
        return cleaned or None
    return None


class EmailWizard(WizardModule):
    """Modular onboarding wizard for harness-agnostic IMAP email ingestion & archival."""

    id = "email"
    title = "Email (IMAP & Raw .eml Vault)"
    description = (
        "Connect Gmail/Google Workspace (1-click Browser OAuth or App Password), "
        "Bluehost/cPanel, Outlook, or custom IMAP mailboxes to weave correspondence "
        "into Daily Notes and archive verbatim .eml backups."
    )
    category = "ingestion"

    def __init__(
        self,
        *,
        imap_factory: Optional[Callable[[str, int], object]] = None,
        browser_opener: Optional[Callable[[str], bool]] = None,
        http_json_fn: Optional[Callable[..., Dict[str, object]]] = None,
        token_dir: Optional[str] = None,
        oauth_credentials_path: Optional[str] = None,
    ):
        self._imap_factory = imap_factory
        self._browser_opener = browser_opener
        self._http_json_fn = http_json_fn
        self._token_dir = token_dir
        self._oauth_credentials_path = oauth_credentials_path

    def _resolve_token_dir(self, env_store: EnvStore) -> str:
        if self._token_dir:
            return self._token_dir
        return os.path.join(os.path.dirname(env_store.env_path), DEFAULT_TOKEN_DIR)

    def status(self, env_store: EnvStore) -> Dict[str, object]:
        env = env_store.load()
        slots = env_store.list_imap_slots()
        archive_raw = env.get("AIM_EMAIL_ARCHIVE_RAW", "").strip().lower() in ("1", "true", "yes")
        configured = len(slots) > 0 and all(s["host"] and s["user"] and s["has_credentials"] for s in slots)
        incomplete = [s["slot"] for s in slots if not (s["host"] and s["user"] and s["has_credentials"])]
        oauth_client = discover_google_oauth_client(
            env=env,
            repo_root=os.path.dirname(env_store.env_path),
            explicit_path=self._oauth_credentials_path,
        )

        if not slots:
            state = "unconfigured"
            summary = "No IMAP mailboxes configured"
        elif incomplete:
            state = "warning"
            summary = f"{len(slots)} mailbox(es) found, {len(incomplete)} incomplete"
        else:
            archive_lbl = "raw .eml archive ON" if archive_raw else "raw .eml archive OFF"
            summary = f"{len(slots)} mailbox(es) configured ({archive_lbl})"
            state = "ready"

        merge_accounts = sorted(load_merge_accounts_from_env(env))
        clusters = load_email_clusters_from_env(env)

        return {
            "module": self.id,
            "configured": configured,
            "state": state,
            "summary": summary,
            "details": {
                "account_count": len(slots),
                "archive_raw": archive_raw,
                "isolation_mode": "per_mailbox",
                "merge_accounts": merge_accounts,
                "clusters": clusters,
                "google_oauth_client_ready": bool(oauth_client),
                "google_oauth_client_source": oauth_client["source"] if oauth_client else None,
                "accounts": slots,
            },
        }

    def schema(self, env_store: EnvStore) -> Dict[str, object]:
        return {
            "id": self.id,
            "title": self.title,
            "description": self.description,
            "category": self.category,
            "presets": EMAIL_PRESETS,
            "actions": ["oauth_browser", "add", "update", "remove", "set_archive_raw", "set_routing", "dry_run"],
            "fields": [
                {
                    "name": "preset",
                    "label": "Email Provider",
                    "type": "select",
                    "required": False,
                    "default": "gmail",
                    "options": [p["id"] for p in EMAIL_PRESETS],
                },
                {
                    "name": "auth",
                    "label": "Authentication Method",
                    "type": "select",
                    "required": False,
                    "default": "oauth2",
                    "options": ["oauth2", "password"],
                },
                {
                    "name": "name",
                    "label": "Account Label",
                    "type": "text",
                    "required": False,
                    "placeholder": "e.g., ops_work-gmail",
                },
                {
                    "name": "user",
                    "label": "Email Address / IMAP Username",
                    "type": "email",
                    "required": False,
                },
                {
                    "name": "password",
                    "label": "App Password / IMAP Password (when auth=password)",
                    "type": "password",
                    "secret": True,
                    "required": False,
                },
                {
                    "name": "host",
                    "label": "IMAP Host",
                    "type": "text",
                    "required": False,
                    "placeholder": "Auto-filled from preset (e.g., imap.gmail.com)",
                },
                {
                    "name": "port",
                    "label": "IMAP TLS Port",
                    "type": "integer",
                    "required": False,
                    "default": 993,
                },
                {
                    "name": "folders",
                    "label": "Folders (optional CSV; blank = auto-discover INBOX + Sent)",
                    "type": "text",
                    "required": False,
                    "default": "",
                },
                {
                    "name": "archive_raw",
                    "label": "Archive verbatim .eml backups (zero-loss vault)",
                    "type": "boolean",
                    "required": False,
                    "default": True,
                },
            ],
            "status": self.status(env_store),
        }

    def test(self, payload: Dict[str, object], env_store: EnvStore) -> Dict[str, object]:
        """
        Tests either:
          - An explicit credential payload (`user`, `password` or `token_file`, `host`/`preset`),
          - A single existing slot (`{"slot": 1}`), or
          - All configured slots when payload is empty `{}`.
        """
        payload = payload or {}
        if any(k in payload for k in ("user", "password", "host", "token_file")):
            preset_id = str(payload.get("preset") or "")
            user = str(payload.get("user") or "").strip()
            host = infer_host_from_preset(preset_id, user, str(payload.get("host") or ""))
            port = int(payload.get("port") or 993)
            token_file = str(payload.get("token_file") or "").strip() or None
            auth = str(payload.get("auth") or ("oauth2" if token_file else "password")).strip().lower()
            password = normalize_password(str(payload.get("password") or ""), preset_id=preset_id, host=host)
            folders = _parse_folders_input(payload.get("folders"))
            return verify_imap_connection(
                host=host,
                port=port,
                user=user,
                password=password,
                auth=auth,
                token_file=token_file,
                folders=folders,
                preset_id=preset_id,
                imap_factory=self._imap_factory,
                http_json_fn=self._http_json_fn,
            )

        if "slot" in payload and payload["slot"] is not None:
            raw = env_store.get_imap_slot_raw(payload["slot"])
            if not raw:
                return {"ok": False, "error": f"IMAP slot '{payload['slot']}' not found."}
            res = verify_imap_connection(
                host=str(raw["host"]),
                port=int(raw["port"]),
                user=str(raw["user"]),
                password=str(raw["password"]),
                auth=str(raw["auth"]),
                token_file=raw["token_file"],
                folders=raw["folders"],
                imap_factory=self._imap_factory,
                http_json_fn=self._http_json_fn,
            )
            res["slot"] = raw["slot"]
            res["name"] = raw["name"]
            return res

        slots = env_store.list_imap_slots()
        if not slots:
            return {"ok": False, "results": [], "error": "No IMAP accounts configured in .env."}

        results = []
        all_ok = True
        for s in slots:
            raw = env_store.get_imap_slot_raw(s["slot"])
            if not raw:
                continue
            r = verify_imap_connection(
                host=str(raw["host"]),
                port=int(raw["port"]),
                user=str(raw["user"]),
                password=str(raw["password"]),
                auth=str(raw["auth"]),
                token_file=raw["token_file"],
                folders=raw["folders"],
                imap_factory=self._imap_factory,
                http_json_fn=self._http_json_fn,
            )
            r["slot"] = raw["slot"]
            r["name"] = raw["name"]
            if not r["ok"]:
                all_ok = False
            results.append(r)

        return {"ok": all_ok, "results": results}

    def apply(self, payload: Dict[str, object], env_store: EnvStore) -> Dict[str, object]:
        """Applies an action (`oauth_browser`, `add`, `update`, `remove`, `set_archive_raw`, `dry_run`)."""
        payload = payload or {}
        action = str(payload.get("action") or "add").strip().lower()

        if action == "oauth_browser":
            return self._apply_oauth_browser(payload, env_store)

        if action == "set_archive_raw":
            enabled = bool(payload.get("archive_raw", True))
            env_store.set_values(
                {"AIM_EMAIL_ARCHIVE_RAW": "1" if enabled else "0"},
                section_header="A.I.M. Calendar Email Settings",
            )
            return {
                "ok": True,
                "action": action,
                "archive_raw": enabled,
                "status": self.status(env_store),
            }

        if action == "set_routing":
            updates: Dict[str, str] = {}
            if "merge_accounts" in payload:
                raw_merge = payload.get("merge_accounts")
                if isinstance(raw_merge, list):
                    merge_csv = ",".join(str(x).strip() for x in raw_merge if str(x).strip())
                else:
                    merge_csv = str(raw_merge or "").strip()
                updates["AIM_EMAIL_MERGE_ACCOUNTS"] = merge_csv
            if "clusters" in payload:
                raw_clusters = payload.get("clusters")
                if isinstance(raw_clusters, str):
                    raw_clusters = raw_clusters.strip()
                    parsed_clusters = json.loads(raw_clusters) if raw_clusters else {}
                elif isinstance(raw_clusters, dict):
                    parsed_clusters = raw_clusters
                else:
                    return {"ok": False, "action": action, "error": "Field 'clusters' must be a JSON object or JSON string."}
                if not isinstance(parsed_clusters, dict):
                    return {"ok": False, "action": action, "error": "Field 'clusters' must map cluster names to account lists."}
                clean_clusters: Dict[str, List[str]] = {}
                for cname, members in parsed_clusters.items():
                    c_key = str(cname).strip()
                    if not c_key:
                        continue
                    if isinstance(members, str):
                        m_list = [x.strip() for x in members.split(",") if x.strip()]
                    elif isinstance(members, list):
                        m_list = [str(x).strip() for x in members if str(x).strip()]
                    else:
                        continue
                    if m_list:
                        clean_clusters[c_key] = m_list
                updates["AIM_EMAIL_CLUSTERS_JSON"] = json.dumps(clean_clusters, separators=(",", ":"))
            if "archive_raw" in payload and payload["archive_raw"] is not None:
                updates["AIM_EMAIL_ARCHIVE_RAW"] = "1" if bool(payload["archive_raw"]) else "0"
            if updates:
                env_store.set_values(updates, section_header="A.I.M. Calendar Email Settings")
            return {
                "ok": True,
                "action": action,
                "updated_keys": sorted(updates.keys()),
                "status": self.status(env_store),
            }

        if action == "remove":
            slot = payload.get("slot")
            if slot is None:
                return {"ok": False, "action": action, "error": "Missing required field 'slot'."}
            removed = env_store.remove_imap_account(slot)
            if not removed:
                return {"ok": False, "action": action, "error": f"IMAP slot '{slot}' not found."}
            return {
                "ok": True,
                "action": action,
                "slot": slot,
                "status": self.status(env_store),
            }

        if action == "dry_run":
            max_messages = int(payload.get("max_messages") or 10)
            accounts = []
            for s in env_store.list_imap_slots():
                raw = env_store.get_imap_slot_raw(s["slot"])
                if raw and raw["host"] and raw["user"] and (raw["password"] or raw["token_file"]):
                    accounts.append(raw)
            if not accounts:
                return {"ok": False, "action": action, "error": "No IMAP accounts configured."}
            archive_raw = env_store.get("AIM_EMAIL_ARCHIVE_RAW", "").strip().lower() in ("1", "true", "yes")
            summary = ingest_emails(
                accounts=accounts,
                archive_raw=archive_raw,
                max_messages=max_messages,
                dry_run=True,
                imap_factory=self._imap_factory,
            )
            return {
                "ok": summary.get("errors", 0) == 0,
                "action": action,
                "dry_run": True,
                "summary": summary,
            }

        if action in ("add", "update"):
            preset_id = str(payload.get("preset") or "")
            slot = payload.get("slot")
            existing = env_store.get_imap_slot_raw(slot) if (action == "update" and slot is not None) else None
            if action == "update" and existing is None:
                return {"ok": False, "action": action, "error": f"IMAP slot '{slot}' not found."}

            user = str(payload.get("user") or (existing["user"] if existing else "")).strip()
            raw_host = str(payload.get("host") or (existing["host"] if existing else "")).strip()
            host = infer_host_from_preset(preset_id, user, raw_host)
            port = int(payload.get("port") or (existing["port"] if existing else 993))
            name = str(payload.get("name") or (existing["name"] if existing else "") or user).strip()

            token_file = str(payload.get("token_file") or (existing["token_file"] if existing else "") or "").strip() or None
            auth = str(payload.get("auth") or (existing["auth"] if existing else "") or ("oauth2" if token_file else "password")).strip().lower()

            raw_pw = payload.get("password")
            if raw_pw is not None and str(raw_pw) != "":
                password = normalize_password(str(raw_pw), preset_id=preset_id, host=host)
            elif existing:
                password = str(existing["password"])
            else:
                password = ""

            if "folders" in payload:
                folders = _parse_folders_input(payload.get("folders"))
            elif existing:
                folders = existing["folders"]
            else:
                folders = None

            if not user or not host or (auth == "oauth2" and not token_file) or (auth != "oauth2" and not password):
                return {
                    "ok": False,
                    "action": action,
                    "error": "Fields 'user', 'host' (or preset), and 'password' (or 'token_file' for oauth2) are required.",
                }

            verify = bool(payload.get("verify", True))
            verification = None
            if verify:
                verification = verify_imap_connection(
                    host=host,
                    port=port,
                    user=user,
                    password=password,
                    auth=auth,
                    token_file=token_file,
                    folders=folders,
                    preset_id=preset_id,
                    imap_factory=self._imap_factory,
                    http_json_fn=self._http_json_fn,
                )
                if not verification["ok"]:
                    return {
                        "ok": False,
                        "action": action,
                        "error": verification["error"],
                        "hint": verification["hint"],
                        "verification": verification,
                    }

            saved_slot = env_store.upsert_imap_account(
                slot=slot,
                name=name,
                host=host,
                port=port,
                user=user,
                password=password,
                auth=auth,
                token_file=token_file,
                folders=folders,
            )

            if "archive_raw" in payload and payload["archive_raw"] is not None:
                env_store.set_values(
                    {"AIM_EMAIL_ARCHIVE_RAW": "1" if bool(payload["archive_raw"]) else "0"},
                    section_header="A.I.M. Calendar Email Settings",
                )

            return {
                "ok": True,
                "action": action,
                "slot": saved_slot,
                "auth": auth,
                "verification": verification,
                "status": self.status(env_store),
            }

        return {"ok": False, "action": action, "error": f"Unknown action: {action}"}

    def _apply_oauth_browser(
        self,
        payload: Dict[str, object],
        env_store: EnvStore,
        *,
        on_auth_url: Optional[Callable[[str], None]] = None,
    ) -> Dict[str, object]:
        env = env_store.load()
        creds_path = str(payload.get("credentials_file") or self._oauth_credentials_path or "").strip() or None
        client = discover_google_oauth_client(
            env=env,
            repo_root=os.path.dirname(env_store.env_path),
            explicit_path=creds_path,
        )
        if not client and payload.get("client_id"):
            client = {
                "client_id": str(payload["client_id"]).strip(),
                "client_secret": str(payload.get("client_secret") or "").strip(),
                "source": "payload",
            }
        if not client:
            return {
                "ok": False,
                "action": "oauth_browser",
                "error": "No Google OAuth Desktop credentials found.",
                "hint": (
                    "Place a Google Cloud Desktop OAuth `credentials.json` at ./credentials.json "
                    "or ~/.config/aim-google/credentials.json, or pass `credentials_file` / `client_id`."
                ),
            }

        login_hint = str(payload.get("user") or payload.get("login_hint") or "").strip()
        timeout_sec = int(payload.get("timeout_sec") or 180)
        token_dir = self._resolve_token_dir(env_store)

        oauth_res = run_google_oauth_browser_flow(
            client_id=client["client_id"],
            client_secret=client.get("client_secret", ""),
            login_hint=login_hint,
            token_dir=token_dir,
            timeout_sec=timeout_sec,
            browser_opener=self._browser_opener,
            http_json_fn=self._http_json_fn,
            on_auth_url=on_auth_url,
        )
        if not oauth_res.get("ok"):
            return {
                "ok": False,
                "action": "oauth_browser",
                "error": oauth_res.get("error", "OAuth authorization failed."),
            }

        email_addr = str(oauth_res["email"])
        token_file = str(oauth_res["token_file"])
        host = str(payload.get("host") or "imap.gmail.com").strip()
        port = int(payload.get("port") or 993)
        name = str(payload.get("name") or email_addr.split("@", 1)[0]).strip()
        folders = _parse_folders_input(payload.get("folders"))
        verify = bool(payload.get("verify", True))

        verification = None
        if verify:
            verification = verify_imap_connection(
                host=host,
                port=port,
                user=email_addr,
                auth="oauth2",
                token_file=token_file,
                folders=folders,
                preset_id="gmail",
                imap_factory=self._imap_factory,
                http_json_fn=self._http_json_fn,
            )
            if not verification["ok"]:
                return {
                    "ok": False,
                    "action": "oauth_browser",
                    "email": email_addr,
                    "token_file": token_file,
                    "error": verification["error"],
                    "hint": verification["hint"],
                    "verification": verification,
                }

        saved_slot = env_store.upsert_imap_account(
            slot=payload.get("slot"),
            name=name,
            host=host,
            port=port,
            user=email_addr,
            auth="oauth2",
            token_file=token_file,
            folders=folders,
        )

        if "archive_raw" in payload and payload["archive_raw"] is not None:
            env_store.set_values(
                {"AIM_EMAIL_ARCHIVE_RAW": "1" if bool(payload["archive_raw"]) else "0"},
                section_header="A.I.M. Calendar Email Settings",
            )

        return {
            "ok": True,
            "action": "oauth_browser",
            "slot": saved_slot,
            "email": email_addr,
            "auth": "oauth2",
            "token_file": token_file,
            "has_refresh_token": bool(oauth_res.get("has_refresh_token")),
            "verification": verification,
            "status": self.status(env_store),
        }

    # ------------------------------------------------------------------
    # Interactive Terminal Wizard Flow
    # ------------------------------------------------------------------

    def run_interactive(
        self,
        env_store: EnvStore,
        *,
        input_fn: Optional[Callable[[str], str]] = None,
        getpass_fn: Optional[Callable[[str], str]] = None,
        output_fn: Optional[Callable[[str], None]] = None,
    ) -> int:
        ask = input_fn or input
        ask_secret = getpass_fn or getpass.getpass
        say = output_fn or print

        while True:
            st = self.status(env_store)
            details = st["details"]
            accounts = details["accounts"]
            archive_raw = details["archive_raw"]

            say("")
            say("=" * 64)
            say(f"  A.I.M. Calendar Onboarding — {self.title}")
            say("=" * 64)
            say(f"  Status: {st['summary']}")
            say(f"  Config: {env_store.env_path} (permissions 0600)")
            if details.get("google_oauth_client_ready"):
                say(f"  Google OAuth Client: READY ({details['google_oauth_client_source']})")
            if accounts:
                say("")
                say("  Configured Mailboxes:")
                for acct in accounts:
                    f_str = ", ".join(acct["folders"]) if acct["folders"] else "auto (INBOX + Sent)"
                    cred_str = (
                        f"OAuth2 ({os.path.basename(acct['token_file'])})"
                        if acct.get("auth") == "oauth2" and acct.get("token_file")
                        else f"pw: {acct['password_masked'] or 'MISSING'}"
                    )
                    say(
                        f"    [{acct['slot']}] {acct['name']} — {acct['user']} "
                        f"({acct['host']}:{acct['port']}) | {cred_str} | folders: {f_str}"
                    )
            say("")
            say("  Actions:")
            say("    1) Add an email mailbox (Browser OAuth popup or App Password)")
            say("    2) Test all configured mailboxes now")
            say(f"    3) Toggle verbatim .eml archive (currently {'ON' if archive_raw else 'OFF'})")
            say("    4) Run safe dry-run preview (reads up to 10 msgs/folder, writes nothing)")
            say("    5) Remove a configured mailbox")
            say("    0) Done / Back")
            say("")

            try:
                choice = ask("Select an option [0-5]: ").strip()
            except (EOFError, KeyboardInterrupt):
                say("")
                return 0

            if choice in ("0", "q", "quit", "exit", ""):
                return 0
            elif choice == "1":
                self._interactive_add(env_store, ask, ask_secret, say)
            elif choice == "2":
                self._interactive_test_all(env_store, say)
            elif choice == "3":
                res = self.apply({"action": "set_archive_raw", "archive_raw": not archive_raw}, env_store)
                state_lbl = "ON" if res["archive_raw"] else "OFF"
                say(f"\n[OK] AIM_EMAIL_ARCHIVE_RAW set to {state_lbl}.")
            elif choice == "4":
                self._interactive_dry_run(env_store, say)
            elif choice == "5":
                self._interactive_remove(env_store, ask, say)
            else:
                say(f"\n[WARN] Unknown choice: '{choice}'. Enter 0-5.")

    def _interactive_add(self, env_store: EnvStore, ask, ask_secret, say) -> None:
        say("\n--- Step 1: Choose Email Provider ---")
        for idx, preset in enumerate(EMAIL_PRESETS, 1):
            tag = " [Browser OAuth supported]" if preset.get("oauth_supported") else ""
            say(f"  {idx}) {preset['label']}{tag}")

        raw_pick = ask(f"Provider [1-{len(EMAIL_PRESETS)}] (default 1): ").strip() or "1"
        try:
            p_idx = int(raw_pick)
            if not (1 <= p_idx <= len(EMAIL_PRESETS)):
                raise ValueError
            preset = EMAIL_PRESETS[p_idx - 1]
        except ValueError:
            say("[WARN] Invalid provider selection. Aborting add.")
            return

        preset_id = str(preset["id"])
        say(f"\n[*] Selected: {preset['label']}")
        say(f"    Note: {preset['auth_note']}")

        if preset.get("oauth_supported"):
            say("\n--- Step 2: Choose Sign-In Method ---")
            say("  1) Sign in with Google via Browser Popup (OAuth 2.0 — Recommended)")
            say("  2) 16-character Google App Password (manual)")
            auth_pick = ask("Method [1-2] (default 1): ").strip() or "1"
            if auth_pick == "1":
                self._interactive_add_google_oauth(env_store, ask, say)
                return

        self._interactive_add_password(env_store, preset, ask, ask_secret, say)

    def _interactive_add_google_oauth(self, env_store: EnvStore, ask, say) -> None:
        env = env_store.load()
        client = discover_google_oauth_client(
            env=env,
            repo_root=os.path.dirname(env_store.env_path),
            explicit_path=self._oauth_credentials_path,
        )
        creds_path = None
        if client:
            say(f"\n[*] Using Google OAuth Desktop client from: {client['source']}")
        else:
            say("\n[!] No Google OAuth Desktop credentials.json detected yet.")
            say("    Download an OAuth 2.0 'Desktop app' JSON from Google Cloud Console -> APIs & Services -> Credentials.")
            creds_in = ask("Path to credentials.json (blank to cancel): ").strip()
            if not creds_in:
                say("[INFO] Cancelled.")
                return
            creds_path = os.path.expanduser(creds_in)
            client = discover_google_oauth_client(explicit_path=creds_path)
            if not client:
                say(f"[ERROR] Could not parse client_id from '{creds_path}'.")
                return
            env_store.set_values(
                {"AIM_GOOGLE_OAUTH_CREDENTIALS_FILE": os.path.abspath(creds_path)},
                section_header="A.I.M. Calendar Google OAuth",
            )

        login_hint = ask("Google email to pre-select (optional, blank to choose in browser): ").strip()
        label_default = login_hint.split("@", 1)[0] if "@" in login_hint else ""
        label_prompt = f"Friendly label [{label_default}]: " if label_default else "Friendly label (blank = auto from email): "
        label = ask(label_prompt).strip() or label_default
        folders_in = ask("Folders CSV (leave blank to auto-discover INBOX + Sent): ").strip()
        folders = _parse_folders_input(folders_in)

        current_archive = env_store.get("AIM_EMAIL_ARCHIVE_RAW", "").strip()
        archive_choice: Optional[bool] = None
        if not current_archive:
            arch_in = ask("Enable verbatim .eml backup archive (AIM_EMAIL_ARCHIVE_RAW=1)? [Y/n]: ").strip().lower()
            archive_choice = arch_in not in ("n", "no")

        say("\n[*] Launching browser window for Google OAuth permission...")
        say("    Waiting for you to click 'Allow' in the browser popup (timeout: 180s)...")

        def _print_url(url: str) -> None:
            say(f"    If the browser does not pop up automatically, open:\n    {url}\n")

        res = self._apply_oauth_browser(
            {
                "credentials_file": creds_path,
                "user": login_hint,
                "name": label,
                "folders": folders,
                "archive_raw": archive_choice,
                "verify": True,
            },
            env_store,
            on_auth_url=_print_url,
        )
        if not res["ok"]:
            say(f"\n[ERROR] Google OAuth setup failed: {res.get('error')}")
            if res.get("hint"):
                say(f"        Hint: {res['hint']}")
            return

        say(f"\n[OK] Google OAuth authorized & IMAP XOAUTH2 verified for {res['email']}!")
        ver = res.get("verification") or {}
        for f_info in ver.get("folders") or []:
            tag = "OK" if f_info["accessible"] else "WARN"
            say(f"     [{tag}] {f_info['name']}: {f_info['messages']} messages")
        say(f"[SUCCESS] Saved OAuth mailbox to slot AIM_IMAP_{res['slot']}_* in {env_store.env_path} (chmod 0600).")
        say(f"          Token stored safely at {res['token_file']} (chmod 0600, gitignored).")

        preview_in = ask("Run a safe dry-run preview now (up to 10 msgs/folder, writes nothing)? [Y/n]: ").strip().lower()
        if preview_in not in ("n", "no"):
            self._interactive_dry_run(env_store, say)

    def _interactive_add_password(self, env_store: EnvStore, preset: Dict[str, object], ask, ask_secret, say) -> None:
        preset_id = str(preset["id"])
        say("\n--- Step 2: Mailbox Credentials ---")
        user = ask("Email address / IMAP username: ").strip()
        if not user:
            say("[WARN] Email address cannot be empty. Cancelled.")
            return

        default_host = infer_host_from_preset(preset_id, user)
        if default_host:
            host_in = ask(f"IMAP host [{default_host}]: ").strip()
            host = host_in or default_host
        else:
            host = ask("IMAP host (e.g., mail.yourdomain.com): ").strip()
        if not host:
            say("[WARN] IMAP host cannot be empty. Cancelled.")
            return

        default_port = int(preset.get("port") or 993)
        port_in = ask(f"IMAP TLS port [{default_port}]: ").strip()
        try:
            port = int(port_in) if port_in else default_port
        except ValueError:
            say("[WARN] Invalid port number. Cancelled.")
            return

        default_label = user.split("@", 1)[0]
        label = ask(f"Friendly label [{default_label}]: ").strip() or default_label

        folders_in = ask("Folders CSV (leave blank to auto-discover INBOX + Sent): ").strip()
        folders = _parse_folders_input(folders_in)

        while True:
            raw_pw = ask_secret("App Password / IMAP password (input hidden): ")
            password = normalize_password(raw_pw, preset_id=preset_id, host=host)
            if not password:
                say("[WARN] Password cannot be empty. Cancelled.")
                return

            say(f"\n[*] Testing live TLS IMAP login to {host}:{port} as {user}...")
            check = verify_imap_connection(
                host=host,
                port=port,
                user=user,
                password=password,
                folders=folders,
                preset_id=preset_id,
                imap_factory=self._imap_factory,
            )
            if check["ok"]:
                say("[OK] Connection succeeded!")
                for f_info in check["folders"]:
                    status_tag = "OK" if f_info["accessible"] else "WARN"
                    say(f"     [{status_tag}] {f_info['name']}: {f_info['messages']} messages")
                break

            say(f"[ERROR] Login/connection failed: {check['error']}")
            if check.get("hint"):
                say(f"        Hint: {check['hint']}")
            retry = ask("Retry password? [Y/n]: ").strip().lower()
            if retry in ("n", "no"):
                say("[INFO] Cancelled without modifying .env.")
                return

        current_archive = env_store.get("AIM_EMAIL_ARCHIVE_RAW", "").strip()
        archive_choice: Optional[bool] = None
        if not current_archive:
            arch_in = ask("Enable verbatim .eml backup archive (AIM_EMAIL_ARCHIVE_RAW=1)? [Y/n]: ").strip().lower()
            archive_choice = arch_in not in ("n", "no")

        saved = self.apply(
            {
                "action": "add",
                "preset": preset_id,
                "name": label,
                "user": user,
                "password": password,
                "host": host,
                "port": port,
                "folders": folders,
                "archive_raw": archive_choice,
                "verify": False,
            },
            env_store,
        )
        if not saved["ok"]:
            say(f"[ERROR] Failed to save configuration: {saved.get('error')}")
            return

        say(f"\n[SUCCESS] Saved mailbox '{label}' to slot AIM_IMAP_{saved['slot']}_* in {env_store.env_path} (chmod 0600).")
        say("          The 15-minute sync daemon (core/sync_daemon.sh) will automatically pick it up.")

        preview_in = ask("Run a safe dry-run preview now (up to 10 msgs/folder, writes nothing)? [Y/n]: ").strip().lower()
        if preview_in not in ("n", "no"):
            self._interactive_dry_run(env_store, say)

    def _interactive_test_all(self, env_store: EnvStore, say) -> None:
        say("\n[*] Testing all configured IMAP mailboxes...")
        res = self.test({}, env_store)
        if not res.get("results"):
            say(f"[INFO] {res.get('error', 'No accounts configured.')}")
            return
        for item in res["results"]:
            if item["ok"]:
                say(f"  [OK] Slot {item['slot']} ({item['user']}@{item['host']}, auth={item.get('auth', 'password')}):")
                for f_info in item["folders"]:
                    say(f"       - {f_info['name']}: {f_info['messages']} messages")
            else:
                say(f"  [FAIL] Slot {item['slot']} ({item['user']}@{item['host']}): {item['error']}")
                if item.get("hint"):
                    say(f"         Hint: {item['hint']}")

    def _interactive_dry_run(self, env_store: EnvStore, say) -> None:
        say("\n[*] Running safe dry-run preview (max 10 messages/folder, zero files modified)...")
        res = self.apply({"action": "dry_run", "max_messages": 10}, env_store)
        if not res["ok"]:
            say(f"[ERROR] Dry-run failed: {res.get('error', 'IMAP error')}")
            return
        s = res["summary"]
        say(
            f"[DRY-RUN OK] accounts={s['accounts']} fetched={s['fetched']} "
            f"would_archive_raw={s['archived_raw']} would_ingest={s['ingested']} "
            f"filtered_bulk={s['filtered_bulk']} duplicates={s['skipped_duplicate']}"
        )

    def _interactive_remove(self, env_store: EnvStore, ask, say) -> None:
        slots = env_store.list_imap_slots()
        if not slots:
            say("\n[INFO] No configured mailboxes to remove.")
            return
        say("\nConfigured slots:")
        for s in slots:
            say(f"  [{s['slot']}] {s['name']} ({s['user']}@{s['host']}, auth={s.get('auth', 'password')})")
        raw_slot = ask("Enter slot ID to remove (blank to cancel): ").strip()
        if not raw_slot:
            return
        slot_val: object = "single" if raw_slot == "single" else raw_slot
        if raw_slot.isdigit():
            slot_val = int(raw_slot)
        confirm = ask(f"Remove slot '{slot_val}' from .env? [y/N]: ").strip().lower()
        if confirm not in ("y", "yes"):
            say("[INFO] Cancelled.")
            return
        res = self.apply({"action": "remove", "slot": slot_val}, env_store)
        if res["ok"]:
            say(f"[OK] Removed IMAP slot '{slot_val}' from {env_store.env_path}.")
        else:
            say(f"[ERROR] {res.get('error')}")
