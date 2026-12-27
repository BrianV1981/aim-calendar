#!/usr/bin/env python3
"""
A.I.M. Calendar — Email IMAP Onboarding Wizard (Module #1, Issue #29)

Guided, secret-safe onboarding for standard RFC-3501 IMAP-over-TLS mailboxes
consumed by `core/ingest_email.py` and `core/sync_daemon.sh`.

Supports:
  - Interactive CLI setup with provider presets, hidden password entry, live
    IMAP TLS connection + folder verification before saving, raw `.eml` archive
    toggle, mailbox management, and dry-run preview.
  - Headless A.I.M. Onboarding Wizard Contract v1 (`--schema`, `--status`,
    `--test`, `--apply`) for zero-monolith plug-in integration with a future
    unified A.I.M. Hub UI.
"""

import getpass
import imaplib
import socket
import ssl
from typing import Callable, Dict, List, Optional, Tuple

from core.ingest_email import (
    _quote_imap_folder,
    discover_default_folders,
    ingest_emails,
)
from core.wizards.base import WizardModule
from core.wizards.env_store import EnvStore

EMAIL_PRESETS: List[Dict[str, object]] = [
    {
        "id": "gmail",
        "label": "Gmail / Google Workspace",
        "host": "imap.gmail.com",
        "port": 993,
        "strip_password_spaces": True,
        "auth_note": (
            "Requires a 16-character Google App Password (with 2-Step Verification enabled). "
            "Create one at https://myaccount.google.com/apppasswords (spaces are stripped automatically)."
        ),
    },
    {
        "id": "bluehost",
        "label": "Bluehost / cPanel Domain Mail",
        "host": "mail.{domain}",
        "port": 993,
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
        "strip_password_spaces": False,
        "auth_note": "Ensure IMAP access is enabled in Outlook/M365 mailbox settings.",
    },
    {
        "id": "icloud",
        "label": "iCloud Mail",
        "host": "imap.mail.me.com",
        "port": 993,
        "strip_password_spaces": True,
        "auth_note": "Generate an app-specific password at https://appleid.apple.com.",
    },
    {
        "id": "fastmail",
        "label": "Fastmail",
        "host": "imap.fastmail.com",
        "port": 993,
        "strip_password_spaces": True,
        "auth_note": "Create an IMAP app password under Settings -> Privacy & Security -> Integrations.",
    },
    {
        "id": "custom",
        "label": "Custom IMAP Server (TLS)",
        "host": "",
        "port": 993,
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


def classify_imap_error(exc: Exception, host: str = "", preset_id: str = "") -> str:
    """Returns an actionable plain-English troubleshooting hint for common IMAP failures."""
    msg = str(exc).lower()
    if any(k in msg for k in ("application-specific", "app password", "web login required")):
        return (
            "Google/provider rejected standard password login. Generate a 16-character App Password "
            "(https://myaccount.google.com/apppasswords) and ensure IMAP is enabled in mailbox settings."
        )
    if any(k in msg for k in ("authenticationfailed", "invalid credentials", "login failed", "auth", "bad username")):
        if preset_id == "gmail" or "gmail.com" in (host or "").lower():
            return (
                "Authentication failed. For Gmail/Google Workspace, use a 16-character Google App Password "
                "(not your normal login password) and confirm 2-Step Verification + IMAP access are enabled."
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
    return "Verify hostname, port 993, full email address, and password/App Password, then retry."


def verify_imap_connection(
    *,
    host: str,
    port: int,
    user: str,
    password: str,
    folders: Optional[List[str]] = None,
    preset_id: str = "",
    timeout: int = 15,
    imap_factory: Optional[Callable[[str, int], object]] = None,
) -> Dict[str, object]:
    """
    Performs a live TLS IMAP login and read-only folder probe.
    Returns a non-secret structured result dict.
    """
    host = (host or "").strip()
    user = (user or "").strip()
    port = int(port or 993)

    if not host or not user or not password:
        return {
            "ok": False,
            "host": host,
            "port": port,
            "user": user,
            "folders": [],
            "error": "Missing required host, user, or password.",
            "hint": "Provide IMAP host, email address, and password/App Password.",
        }

    factory = imap_factory or (lambda h, p: imaplib.IMAP4_SSL(h, p, timeout=timeout))
    conn = None
    try:
        conn = factory(host, port)
        conn.login(user, password)
        auto_folders, sent_set = discover_default_folders(conn)
        target_folders = list(folders) if folders else auto_folders

        probed: List[Dict[str, object]] = []
        for folder in target_folders:
            typ, data = conn.select(_quote_imap_folder(folder), readonly=True)
            if typ == "OK":
                raw_cnt = data[0].decode("utf-8", errors="ignore") if data and isinstance(data[0], bytes) else str(data[0] if data else "0")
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
            "discovered_folders": [],
            "folders": [],
            "error": str(exc),
            "hint": classify_imap_error(exc, host=host, preset_id=preset_id),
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
        "Connect Gmail, Google Workspace, Bluehost/cPanel, Outlook, or custom IMAP mailboxes "
        "to weave correspondence into Daily Notes and archive verbatim .eml backups."
    )
    category = "ingestion"

    def __init__(self, imap_factory: Optional[Callable[[str, int], object]] = None):
        self._imap_factory = imap_factory

    def status(self, env_store: EnvStore) -> Dict[str, object]:
        env = env_store.load()
        slots = env_store.list_imap_slots()
        archive_raw = env.get("AIM_EMAIL_ARCHIVE_RAW", "").strip().lower() in ("1", "true", "yes")
        configured = len(slots) > 0 and all(s["host"] and s["user"] and s["has_password"] for s in slots)
        incomplete = [s["slot"] for s in slots if not (s["host"] and s["user"] and s["has_password"])]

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

        return {
            "module": self.id,
            "configured": configured,
            "state": state,
            "summary": summary,
            "details": {
                "account_count": len(slots),
                "archive_raw": archive_raw,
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
            "actions": ["add", "update", "remove", "set_archive_raw", "dry_run"],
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
                    "required": True,
                },
                {
                    "name": "password",
                    "label": "App Password / IMAP Password",
                    "type": "password",
                    "secret": True,
                    "required": True,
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
          - An explicit credential payload (`user`, `password`, `host`/`preset`, `port`, `folders`),
          - A single existing slot (`{"slot": 1}`), or
          - All configured slots when payload is empty `{}`.
        """
        payload = payload or {}
        if "user" in payload or "password" in payload or "host" in payload:
            preset_id = str(payload.get("preset") or "")
            user = str(payload.get("user") or "").strip()
            host = infer_host_from_preset(preset_id, user, str(payload.get("host") or ""))
            port = int(payload.get("port") or 993)
            password = normalize_password(str(payload.get("password") or ""), preset_id=preset_id, host=host)
            folders = _parse_folders_input(payload.get("folders"))
            return verify_imap_connection(
                host=host,
                port=port,
                user=user,
                password=password,
                folders=folders,
                preset_id=preset_id,
                imap_factory=self._imap_factory,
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
                folders=raw["folders"],
                imap_factory=self._imap_factory,
            )
            res["slot"] = raw["slot"]
            res["name"] = raw["name"]
            return res

        # Default: test all configured slots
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
                folders=raw["folders"],
                imap_factory=self._imap_factory,
            )
            r["slot"] = raw["slot"]
            r["name"] = raw["name"]
            if not r["ok"]:
                all_ok = False
            results.append(r)

        return {"ok": all_ok, "results": results}

    def apply(self, payload: Dict[str, object], env_store: EnvStore) -> Dict[str, object]:
        """Applies a configuration action (`add`, `update`, `remove`, `set_archive_raw`, `dry_run`)."""
        payload = payload or {}
        action = str(payload.get("action") or "add").strip().lower()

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
                if raw and raw["host"] and raw["user"] and raw["password"]:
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
            slot = payload.get("slot") if action == "update" else payload.get("slot")
            existing = env_store.get_imap_slot_raw(slot) if (action == "update" and slot is not None) else None
            if action == "update" and existing is None:
                return {"ok": False, "action": action, "error": f"IMAP slot '{slot}' not found."}

            user = str(payload.get("user") or (existing["user"] if existing else "")).strip()
            raw_host = str(payload.get("host") or (existing["host"] if existing else "")).strip()
            host = infer_host_from_preset(preset_id, user, raw_host)
            port = int(payload.get("port") or (existing["port"] if existing else 993))
            name = str(payload.get("name") or (existing["name"] if existing else "") or user).strip()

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

            if not user or not host or not password:
                return {
                    "ok": False,
                    "action": action,
                    "error": "Fields 'user', 'host' (or preset), and 'password' are required.",
                }

            verify = bool(payload.get("verify", True))
            verification = None
            if verify:
                verification = verify_imap_connection(
                    host=host,
                    port=port,
                    user=user,
                    password=password,
                    folders=folders,
                    preset_id=preset_id,
                    imap_factory=self._imap_factory,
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
                "verification": verification,
                "status": self.status(env_store),
            }

        return {"ok": False, "action": action, "error": f"Unknown action: {action}"}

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
            if accounts:
                say("")
                say("  Configured Mailboxes:")
                for acct in accounts:
                    f_str = ", ".join(acct["folders"]) if acct["folders"] else "auto (INBOX + Sent)"
                    say(
                        f"    [{acct['slot']}] {acct['name']} — {acct['user']} "
                        f"({acct['host']}:{acct['port']}) | folders: {f_str} | pw: {acct['password_masked'] or 'MISSING'}"
                    )
            say("")
            say("  Actions:")
            say("    1) Add an email mailbox (guided preset + live connection test)")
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
            say(f"  {idx}) {preset['label']}")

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
                "verify": False,  # Already verified live above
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
                say(f"  [OK] Slot {item['slot']} ({item['user']}@{item['host']}):")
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
            say(f"  [{s['slot']}] {s['name']} ({s['user']}@{s['host']})")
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
