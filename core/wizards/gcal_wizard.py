#!/usr/bin/env python3
"""
A.I.M. Calendar — Multi-Account Google Calendar Onboarding Wizard (Module #2, Issues #35/#38)

Guided 1-click Browser-Popup OAuth 2.0 (PKCE) onboarding for one or more Google accounts:
  - Auto-lists all known Google accounts from `.env` (IMAP + GCal slots) and saved
    `conversations/.oauth_tokens/` files so you can pick any connected account or
    authorize a new one without overwriting existing slots.
  - Requests full read/write `https://www.googleapis.com/auth/calendar` scope.
  - Strictly isolated by default (pressing Enter on cluster merge keeps calendars
    in their own separate `conversations/gcal/<cal>/` vaults without auto-merging).
  - Defaults timezone to `America/New_York` when Google returns `UTC`.
"""

import json
import os
from typing import Callable, Dict, List, Optional

import requests

from core.gcal_client import (
    DEFAULT_TIMEZONE,
    list_calendars,
    normalize_timezone_name,
    sync_google_calendars,
)
from core.ingest_email import _parse_csv_list, load_email_clusters_from_env

TIMEZONE_CHOICES: List[tuple] = [
    ("Eastern Time", "America/New_York"),
    ("Central Time", "America/Chicago"),
    ("Mountain Time", "America/Denver"),
    ("Pacific Time", "America/Los_Angeles"),
    ("UTC", "UTC"),
]
from core.wizards.base import WizardModule
from core.wizards.env_store import EnvStore
from core.wizards.oauth_flow import (
    DEFAULT_TOKEN_DIR,
    GOOGLE_CALENDAR_SCOPES,
    discover_google_oauth_client,
    get_valid_access_token,
    run_google_oauth_browser_flow,
)


def discover_known_google_accounts(env_store: EnvStore, token_dir: Optional[str] = None) -> List[str]:
    """
    Discovers unique Google email addresses across existing GCal slots, IMAP slots,
    and saved `conversations/.oauth_tokens/*.json` files (non-secret email field only).
    """
    seen: Dict[str, str] = {}

    def _add(addr: str) -> None:
        clean = (addr or "").strip()
        if clean and "@" in clean and clean.lower() not in seen:
            seen[clean.lower()] = clean

    for s in env_store.list_gcal_slots():
        _add(str(s.get("user") or ""))

    for s in env_store.list_imap_slots():
        host = str(s.get("host") or "").lower()
        auth = str(s.get("auth") or "").lower()
        user = str(s.get("user") or "")
        if auth == "oauth2" or "gmail.com" in host or user.lower().endswith("@gmail.com"):
            _add(user)

    tdir = token_dir or os.path.join(os.path.dirname(env_store.env_path), DEFAULT_TOKEN_DIR)
    if os.path.isdir(tdir):
        for fname in sorted(os.listdir(tdir)):
            if not fname.endswith(".json"):
                continue
            fpath = os.path.join(tdir, fname)
            try:
                with open(fpath, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict) and str(data.get("provider") or "").lower() == "google":
                    _add(str(data.get("email") or ""))
            except Exception:
                continue

    return list(seen.values())


class GCalWizard(WizardModule):
    """Modular multi-account onboarding wizard for bi-directional Google Calendar integration."""

    id = "gcal"
    title = "Google Calendar (History Sync & Bi-Directional Scheduling)"
    description = (
        "Connect one or more Google accounts via 1-click Browser OAuth to pull full calendar "
        "history into isolated vaults and enable live scheduling, edits, and reminders."
    )
    category = "calendar"

    def __init__(
        self,
        *,
        browser_opener: Optional[Callable[[str], bool]] = None,
        http_json_fn: Optional[Callable[..., Dict[str, object]]] = None,
        http_session_factory: Optional[Callable[[], requests.Session]] = None,
        token_dir: Optional[str] = None,
        oauth_credentials_path: Optional[str] = None,
    ):
        self._browser_opener = browser_opener
        self._http_json_fn = http_json_fn
        self._http_session_factory = http_session_factory
        self._token_dir = token_dir
        self._oauth_credentials_path = oauth_credentials_path

    def _resolve_token_dir(self, env_store: EnvStore) -> str:
        if self._token_dir:
            return self._token_dir
        return os.path.join(os.path.dirname(env_store.env_path), DEFAULT_TOKEN_DIR)

    def _get_session(self) -> Optional[requests.Session]:
        if self._http_session_factory:
            return self._http_session_factory()
        return None

    def status(self, env_store: EnvStore) -> Dict[str, object]:
        env = env_store.load()
        slots = env_store.list_gcal_slots()
        oauth_client = discover_google_oauth_client(
            env=env,
            repo_root=os.path.dirname(env_store.env_path),
            explicit_path=self._oauth_credentials_path,
        )
        known_accounts = discover_known_google_accounts(env_store, token_dir=self._resolve_token_dir(env_store))

        if not slots:
            state = "unconfigured"
            configured = False
            summary = "Google Calendar OAuth not configured"
        else:
            missing = [s for s in slots if not s.get("has_token_file")]
            total_cals = sum(len(s.get("calendar_ids") or []) for s in slots)
            if missing:
                state = "warning"
                configured = False
                summary = f"{len(slots)} Google Calendar account(s), {len(missing)} missing token file"
            else:
                state = "ready"
                configured = True
                summary = f"{len(slots)} Google Calendar account(s) connected ({total_cals} calendar(s), read/write)"

        primary_slot = slots[0] if slots else {}
        return {
            "module": self.id,
            "configured": configured,
            "state": state,
            "summary": summary,
            "details": {
                "account_count": len(slots),
                "accounts": slots,
                "known_google_accounts": known_accounts,
                "user": primary_slot.get("user", ""),
                "has_token_file": bool(primary_slot.get("has_token_file")),
                "token_file": primary_slot.get("token_file"),
                "primary_calendar_id": primary_slot.get("primary_calendar_id", "primary"),
                "calendar_ids": primary_slot.get("calendar_ids", []),
                "merge_clusters": primary_slot.get("merge_clusters", []),
                "google_oauth_client_ready": bool(oauth_client),
                "google_oauth_client_source": oauth_client["source"] if oauth_client else None,
            },
        }

    def schema(self, env_store: EnvStore) -> Dict[str, object]:
        return {
            "id": self.id,
            "title": self.title,
            "description": self.description,
            "category": self.category,
            "actions": ["authorize", "select_calendars", "sync_history", "remove", "disconnect"],
            "fields": [
                {
                    "name": "user",
                    "label": "Google Account Email",
                    "type": "email",
                    "required": False,
                    "placeholder": "Select from known Google accounts or enter email",
                },
                {
                    "name": "slot",
                    "label": "Account Slot (1..20; blank = auto)",
                    "type": "integer",
                    "required": False,
                },
                {
                    "name": "token_file",
                    "label": "OAuth Token File Path",
                    "type": "text",
                    "required": False,
                },
                {
                    "name": "calendar_ids",
                    "label": "Calendar IDs to Sync (CSV)",
                    "type": "text",
                    "required": False,
                    "default": "primary",
                },
                {
                    "name": "primary_calendar_id",
                    "label": "Default Scheduling Calendar ID",
                    "type": "text",
                    "required": False,
                    "default": "primary",
                },
                {
                    "name": "merge_clusters",
                    "label": "Merge Calendar History into Clusters (CSV; blank = isolated-only)",
                    "type": "text",
                    "required": False,
                    "default": "",
                },
            ],
            "status": self.status(env_store),
        }

    def test(self, payload: Dict[str, object], env_store: EnvStore) -> Dict[str, object]:
        payload = payload or {}
        if payload.get("token_file"):
            try:
                access_token = get_valid_access_token(str(payload["token_file"]), http_json_fn=self._http_json_fn)
                cals = list_calendars(access_token, http_session=self._get_session())
                return {"ok": True, "calendar_count": len(cals), "calendars": cals}
            except Exception as exc:
                return {"ok": False, "error": str(exc)}

        slots = env_store.list_gcal_slots()
        if not slots:
            return {"ok": False, "error": "No Google Calendar accounts configured. Run `python3 core/onboard.py gcal`."}

        if payload.get("slot") is not None:
            slots = [s for s in slots if str(s["slot"]) == str(payload["slot"])]
            if not slots:
                return {"ok": False, "error": f"Google Calendar slot {payload['slot']} not found."}

        results = []
        all_ok = True
        total_cals = 0
        for s in slots:
            tf = str(s.get("token_file") or "")
            try:
                tok = get_valid_access_token(tf, http_json_fn=self._http_json_fn)
                cals = list_calendars(tok, http_session=self._get_session())
                total_cals += len(cals)
                results.append({"slot": s["slot"], "user": s["user"], "ok": True, "calendar_count": len(cals), "calendars": cals})
            except Exception as exc:
                all_ok = False
                results.append({"slot": s["slot"], "user": s["user"], "ok": False, "error": str(exc)})

        return {
            "ok": all_ok,
            "account_count": len(results),
            "calendar_count": total_cals,
            "results": results,
        }

    def apply(self, payload: Dict[str, object], env_store: EnvStore) -> Dict[str, object]:
        payload = payload or {}
        action = str(payload.get("action") or "configure").strip().lower()

        if action == "disconnect":
            for s in env_store.list_gcal_slots():
                env_store.remove_gcal_account(s["slot"])
            return {"ok": True, "action": "disconnect", "status": self.status(env_store)}

        if action == "remove":
            slot = payload.get("slot")
            if slot is None:
                return {"ok": False, "error": "slot is required for action='remove'."}
            removed = env_store.remove_gcal_account(slot)
            return {"ok": removed, "action": "remove", "slot": slot, "status": self.status(env_store)}

        if action == "oauth_browser":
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
                    "hint": "Place credentials.json at ./credentials.json or ~/.config/aim-google/credentials.json.",
                }

            login_hint = str(payload.get("user") or payload.get("login_hint") or "").strip()
            timeout_sec = int(payload.get("timeout_sec") or 180)
            oauth_res = run_google_oauth_browser_flow(
                client_id=client["client_id"],
                client_secret=client.get("client_secret", ""),
                login_hint=login_hint,
                token_dir=self._resolve_token_dir(env_store),
                timeout_sec=timeout_sec,
                scopes=GOOGLE_CALENDAR_SCOPES,
                token_prefix="google_gcal",
                browser_opener=self._browser_opener,
                http_json_fn=self._http_json_fn,
            )
            if not oauth_res.get("ok"):
                return {
                    "ok": False,
                    "action": "oauth_browser",
                    "error": oauth_res.get("error", "OAuth authorization failed."),
                }
            email_addr = str(oauth_res["email"])
            token_file = str(oauth_res["token_file"])
            try:
                access_token = get_valid_access_token(token_file, http_json_fn=self._http_json_fn)
                calendars = list_calendars(access_token, http_session=self._get_session())
            except Exception as exc:
                return {
                    "ok": False,
                    "action": "oauth_browser",
                    "email": email_addr,
                    "token_file": token_file,
                    "error": f"Authorized {email_addr}, but listing calendars failed: {exc}",
                }
            calendars.sort(key=lambda c: (not bool(c.get("primary")), (c.get("summary") or "").lower()))
            return {
                "ok": True,
                "action": "oauth_browser",
                "email": email_addr,
                "token_file": token_file,
                "calendars": calendars,
                "status": self.status(env_store),
            }

        if action == "sync_history":
            repo_root = os.path.dirname(env_store.env_path)
            try:
                summary = sync_google_calendars(
                    repo_root=repo_root,
                    env_store=env_store,
                    http_session=self._get_session(),
                )
                return {
                    "ok": True,
                    "action": "sync_history",
                    "summary": summary,
                    "status": self.status(env_store),
                }
            except Exception as exc:
                return {"ok": False, "action": "sync_history", "error": str(exc)}

        token_file = str(payload.get("token_file") or "").strip()
        user = str(payload.get("user") or "").strip()
        if not token_file:
            return {"ok": False, "error": "token_file is required."}

        cal_ids = payload.get("calendar_ids")
        if isinstance(cal_ids, list):
            cal_list = [str(x).strip() for x in cal_ids if str(x).strip()]
        elif isinstance(cal_ids, str):
            cal_list = _parse_csv_list(cal_ids) or []
        else:
            cal_list = ["primary"]

        primary_cal = str(
            payload.get("primary_calendar_id")
            or (cal_list[0] if cal_list else "primary")
        ).strip()

        merge_clusters = payload.get("merge_clusters")
        if isinstance(merge_clusters, list):
            clusters_list = [str(x).strip() for x in merge_clusters if str(x).strip()]
        elif isinstance(merge_clusters, str):
            clusters_list = _parse_csv_list(merge_clusters) or []
        else:
            clusters_list = []

        tz_name = normalize_timezone_name(str(payload.get("timezone") or DEFAULT_TIMEZONE), default=DEFAULT_TIMEZONE)
        merge_primary = bool(payload["merge_primary"]) if "merge_primary" in payload else None

        assigned_slot = env_store.upsert_gcal_account(
            user=user,
            token_file=token_file,
            calendar_ids=cal_list,
            primary_calendar_id=primary_cal,
            merge_clusters=clusters_list,
            merge_primary=merge_primary,
            timezone_str=tz_name,
            slot=payload.get("slot"),
        )
        return {"ok": True, "action": "configure", "slot": assigned_slot, "status": self.status(env_store)}

    def _add_or_reauth_account(
        self,
        env_store: EnvStore,
        oauth_client: Dict[str, str],
        ask: Callable[[str], str],
        say: Callable[[str], None],
    ) -> int:
        known = discover_known_google_accounts(env_store, token_dir=self._resolve_token_dir(env_store))
        hint = ""
        if known:
            say("\nKnown Google Accounts:")
            for idx, email_addr in enumerate(known, 1):
                say(f"  {idx}. {email_addr}")
            say(f"  {len(known) + 1}. Enter another Google email")
            choice = ask(f"Select Google account to authorize [1-{len(known) + 1}]: ").strip()
            if choice.isdigit():
                c_idx = int(choice) - 1
                if 0 <= c_idx < len(known):
                    hint = known[c_idx]
                else:
                    hint = ask("Google email address: ").strip()
            elif "@" in choice:
                hint = choice
            elif choice == "":
                hint = known[0]
            else:
                hint = ask("Google email address: ").strip()
        else:
            hint = ask("Google account email to authorize (e.g. team@work.example.com): ").strip()

        say(f"\nLaunching Google Calendar OAuth 2.0 (full read/write) for {hint or 'Google account'}...")
        auth_res = run_google_oauth_browser_flow(
            client_id=oauth_client["client_id"],
            client_secret=oauth_client.get("client_secret", ""),
            scopes=GOOGLE_CALENDAR_SCOPES,
            login_hint=hint,
            token_dir=self._resolve_token_dir(env_store),
            token_provider_prefix="google_gcal",
            browser_opener=self._browser_opener,
            http_json_fn=self._http_json_fn,
            on_auth_url=lambda u: say(f"  Auth URL (if browser does not pop up): {u}"),
        )
        if not auth_res.get("ok"):
            say(f"[ERROR] Authorization failed: {auth_res.get('error')}")
            return 1

        email_addr = str(auth_res["email"])
        token_file = str(auth_res["token_file"])
        say(f"[OK] Authorized {email_addr} (token saved to {token_file}).")

        access_token = get_valid_access_token(token_file, http_json_fn=self._http_json_fn)
        cals = list_calendars(access_token, http_session=self._get_session())
        if not cals:
            say("[WARN] No calendars returned by Google Calendar API.")
            cals = [{"id": "primary", "summary": email_addr, "primary": True, "accessRole": "owner", "timeZone": DEFAULT_TIMEZONE}]

        # Put primary calendar first for clean UX defaults
        cals.sort(key=lambda c: (0 if c.get("primary") else 1, str(c.get("summary") or "").lower()))

        say("\nAvailable Calendars:")
        for idx, c in enumerate(cals, 1):
            tag = " [PRIMARY]" if c.get("primary") else ""
            say(f"  {idx}. {c['summary']}{tag} ({c.get('accessRole', '')}) — {c['id']}")

        sel_raw = ask("\nSelect calendar number(s) to sync for history (comma-separated, or 'all') [1]: ").strip() or "1"
        if sel_raw.lower() == "all":
            selected_cals = list(cals)
        else:
            selected_cals = []
            for part in sel_raw.split(","):
                part = part.strip()
                if part.isdigit():
                    i = int(part) - 1
                    if 0 <= i < len(cals) and cals[i] not in selected_cals:
                        selected_cals.append(cals[i])
            if not selected_cals:
                selected_cals = [cals[0]]

        if len(selected_cals) > 1:
            say("\nWhich calendar is the primary scheduling calendar (for creating/editing events)?")
            for idx, c in enumerate(selected_cals, 1):
                say(f"  {idx}. {c['summary']} ({c['id']})")
            p_raw = ask("Default scheduling calendar [1]: ").strip() or "1"
            p_idx = int(p_raw) - 1 if p_raw.isdigit() and 0 <= int(p_raw) - 1 < len(selected_cals) else 0
            primary_cal = selected_cals[p_idx]
        else:
            primary_cal = selected_cals[0]

        # Multi-choice Isolation / Cluster Routing Picker (default 1 = strictly isolated-only)
        existing_clusters = sorted(load_email_clusters_from_env(env_store.load()).keys())
        say("\nCalendar Isolation / Cluster Routing:")
        say("  1. Keep strictly isolated (Recommended)")
        for idx, cname in enumerate(existing_clusters, 2):
            say(f"  {idx}. Merge into cluster '{cname}'")
        custom_cluster_opt = len(existing_clusters) + 2
        say(f"  {custom_cluster_opt}. Enter custom cluster name(s)")

        cluster_choice = ask(f"Select routing option [1]: ").strip() or "1"
        merge_clusters_list: List[str] = []
        if cluster_choice == "1":
            merge_clusters_list = []
        elif cluster_choice.isdigit():
            c_num = int(cluster_choice)
            if 2 <= c_num < custom_cluster_opt:
                merge_clusters_list = [existing_clusters[c_num - 2]]
            elif c_num == custom_cluster_opt:
                custom_raw = ask("Cluster name(s) (comma-separated, blank for isolated-only): ").strip()
                merge_clusters_list = _parse_csv_list(custom_raw) or []
        else:
            merge_clusters_list = _parse_csv_list(cluster_choice) or []

        # Multi-choice IANA Timezone Picker (eliminates EST/EDT abbreviation errors)
        detected_tz = str(primary_cal.get("timeZone") or "").strip()
        default_tz = DEFAULT_TIMEZONE if (not detected_tz or detected_tz.upper() == "UTC") else normalize_timezone_name(detected_tz)
        default_tz_idx = next(
            (i for i, (_, iana) in enumerate(TIMEZONE_CHOICES, 1) if iana == default_tz),
            1,
        )
        say("\nSelect Calendar Timezone:")
        for idx, (label, iana) in enumerate(TIMEZONE_CHOICES, 1):
            rec = " [Recommended]" if idx == default_tz_idx else ""
            say(f"  {idx}. {label} ({iana}){rec}")
        custom_tz_opt = len(TIMEZONE_CHOICES) + 1
        say(f"  {custom_tz_opt}. Custom IANA timezone")

        tz_choice = ask(f"Select timezone [{default_tz_idx}]: ").strip() or str(default_tz_idx)
        if tz_choice.isdigit():
            t_num = int(tz_choice)
            if 1 <= t_num <= len(TIMEZONE_CHOICES):
                tz_name = TIMEZONE_CHOICES[t_num - 1][1]
            elif t_num == custom_tz_opt:
                raw_tz = ask(f"Enter IANA timezone [{default_tz}]: ").strip() or default_tz
                tz_name = normalize_timezone_name(raw_tz, default=default_tz)
            else:
                tz_name = default_tz
        else:
            tz_name = normalize_timezone_name(tz_choice, default=default_tz)

        apply_res = self.apply(
            {
                "action": "configure",
                "user": email_addr,
                "token_file": token_file,
                "calendar_ids": [c["id"] for c in selected_cals],
                "primary_calendar_id": primary_cal["id"],
                "merge_clusters": merge_clusters_list,
                "timezone": tz_name,
            },
            env_store,
        )
        mode_lbl = f"merged into {', '.join(merge_clusters_list)}" if merge_clusters_list else "isolated-only"
        say(
            f"\n[SAVED] Slot #{apply_res['slot']} ({email_addr}): {len(selected_cals)} calendar(s), "
            f"scheduling='{primary_cal['summary']}', mode={mode_lbl}, tz={tz_name}."
        )

        pull_now = ask("\nPull full Google Calendar history for this account right now? [Y/n]: ").strip().lower()
        if pull_now in ("", "y", "yes"):
            say("Pulling full Google Calendar history...")
            res = sync_google_calendars(
                access_token,
                [c["id"] for c in selected_cals],
                merge_clusters=merge_clusters_list,
                http_session=self._get_session(),
            )
            say(
                f"[OK] Synced {res['calendars_synced']} calendar(s): "
                f"{res['events_active_total']} active events across {res['notes_written']} daily notes."
            )
        return 0

    def run_interactive(
        self,
        env_store: EnvStore,
        *,
        input_fn: Optional[Callable[[str], str]] = None,
        getpass_fn: Optional[Callable[[str], str]] = None,
        output_fn: Optional[Callable[[str], None]] = None,
        print_fn: Optional[Callable[[str], None]] = None,
    ) -> int:
        _ = getpass_fn
        ask = input_fn or input
        say = output_fn or print_fn or print

        say("\n============================================================")
        say("  A.I.M. Calendar — Google Calendar Onboarding Wizard")
        say("============================================================")

        env = env_store.load()
        oauth_client = discover_google_oauth_client(
            env=env,
            repo_root=os.path.dirname(env_store.env_path),
            explicit_path=self._oauth_credentials_path,
        )
        if not oauth_client:
            say("[ERROR] No Google Desktop OAuth credentials.json found.")
            say("Place credentials.json at ~/.config/aim-google/credentials.json or ./credentials.json.")
            return 1

        say(f"Using Google OAuth client from: {oauth_client['source']}")

        while True:
            st = self.status(env_store)
            slots = env_store.list_gcal_slots()
            say(f"\nStatus: {st['summary']}")
            if slots:
                for s in slots:
                    m_lbl = f"clusters={','.join(s['merge_clusters'])}" if s.get("merge_clusters") else "isolated-only"
                    say(
                        f"  [Slot {s['slot']}] {s['user']} — "
                        f"{len(s.get('calendar_ids') or [])} calendar(s) ({m_lbl}, tz={s.get('timezone')})"
                    )

            say("\nActions:")
            say("  1. Add / connect a Google Calendar account")
            say("  2. Pull / sync history for all connected accounts")
            say("  3. Test all connected Google Calendar accounts")
            say("  4. Remove a Google Calendar account")
            say("  5. Done / Exit")

            action = ask("Choose action [1-5]: ").strip()
            if action == "1":
                rc = self._add_or_reauth_account(env_store, oauth_client, ask, say)
                if rc != 0:
                    return rc
            elif action == "2":
                if not slots:
                    say("No Google Calendar accounts configured yet.")
                    continue
                for s in slots:
                    try:
                        tok = get_valid_access_token(str(s["token_file"]), http_json_fn=self._http_json_fn)
                        res = sync_google_calendars(
                            tok,
                            list(s.get("calendar_ids") or ["primary"]),
                            merge_clusters=list(s.get("merge_clusters") or []),
                            http_session=self._get_session(),
                        )
                        say(
                            f"  [OK] {s['user']}: {res['calendars_synced']} calendar(s), "
                            f"{res['events_active_total']} active events."
                        )
                    except Exception as exc:
                        say(f"  [ERROR] {s['user']}: {exc}")
            elif action == "3":
                t_res = self.test({}, env_store)
                for r in t_res.get("results") or []:
                    if r.get("ok"):
                        say(f"  [OK] Slot {r['slot']} ({r['user']}): {r['calendar_count']} calendar(s) accessible.")
                    else:
                        say(f"  [ERROR] Slot {r['slot']} ({r['user']}): {r.get('error')}")
            elif action == "4":
                if not slots:
                    say("No Google Calendar accounts configured.")
                    continue
                slot_str = ask("Enter slot number (or 'single') to remove: ").strip()
                if slot_str:
                    removed = env_store.remove_gcal_account(slot_str)
                    say(f"Removed slot {slot_str}." if removed else f"Slot {slot_str} not found.")
            elif action in ("5", "q", "quit", "exit", ""):
                return 0
            else:
                say("Please choose 1-5.")
