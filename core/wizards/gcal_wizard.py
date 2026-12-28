#!/usr/bin/env python3
"""
A.I.M. Calendar — Google Calendar Onboarding Wizard (Module #2, Issue #35)

Guided 1-click Browser-Popup OAuth 2.0 (PKCE) onboarding for Google Calendar:
  - Requests full read/write `https://www.googleapis.com/auth/calendar` scope so
    A.I.M. Calendar can both pull full historical schedule archives AND create,
    edit, reschedule, and attach custom reminder notices to live events.
  - Persists its own `0600` OAuth token file (`google_gcal_<email>.json`) without
    touching IMAP tokens.
  - Discovers all calendars in the authorized Google account and lets the Operator
    choose which calendar(s) to archive/sync and which is the primary scheduling target.
"""

import os
from typing import Callable, Dict, List, Optional

import requests

from core.gcal_client import (
    DEFAULT_TIMEZONE,
    list_calendars,
    sync_google_calendars,
)
from core.ingest_email import _parse_csv_list
from core.wizards.base import WizardModule
from core.wizards.env_store import EnvStore
from core.wizards.oauth_flow import (
    DEFAULT_TOKEN_DIR,
    GOOGLE_CALENDAR_SCOPES,
    discover_google_oauth_client,
    get_valid_access_token,
    run_google_oauth_browser_flow,
)


class GCalWizard(WizardModule):
    """Modular onboarding wizard for bi-directional Google Calendar integration."""

    id = "gcal"
    title = "Google Calendar (History Sync & Bi-Directional Scheduling)"
    description = (
        "Connect a Google account via 1-click Browser OAuth to pull full calendar "
        "history into LanceDB/Daily Notes and enable live scheduling, edits, and reminders."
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
        token_file = env.get("AIM_GCAL_TOKEN_FILE", "").strip()
        user = env.get("AIM_GCAL_USER", "").strip()
        primary_cal = env.get("AIM_GCAL_PRIMARY_CALENDAR_ID", "").strip()
        cal_ids = _parse_csv_list(env.get("AIM_GCAL_CALENDAR_IDS")) or []
        merge_clusters = _parse_csv_list(env.get("AIM_GCAL_MERGE_CLUSTERS")) or []
        has_token_file = bool(token_file and os.path.isfile(token_file))

        oauth_client = discover_google_oauth_client(
            env=env,
            repo_root=os.path.dirname(env_store.env_path),
            explicit_path=self._oauth_credentials_path,
        )

        if not token_file:
            state = "unconfigured"
            configured = False
            summary = "Google Calendar OAuth not configured"
        elif not has_token_file:
            state = "warning"
            configured = False
            summary = f"Token file missing for {user or 'Google Calendar'}"
        else:
            state = "ready"
            configured = True
            summary = f"{user or 'Google account'} connected ({len(cal_ids) or 1} calendar(s), read/write)"

        return {
            "module": self.id,
            "configured": configured,
            "state": state,
            "summary": summary,
            "details": {
                "user": user,
                "has_token_file": has_token_file,
                "token_file": token_file or None,
                "primary_calendar_id": primary_cal or "primary",
                "calendar_ids": cal_ids,
                "merge_clusters": merge_clusters,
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
            "actions": ["authorize", "select_calendars", "sync_history", "disconnect"],
            "fields": [
                {
                    "name": "user",
                    "label": "Google Account Email",
                    "type": "email",
                    "required": False,
                    "placeholder": "e.g., team@work.example.com",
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
                    "label": "Merge Calendar History into Clusters (CSV)",
                    "type": "text",
                    "required": False,
                    "default": "business",
                },
            ],
            "status": self.status(env_store),
        }

    def test(self, payload: Dict[str, object], env_store: EnvStore) -> Dict[str, object]:
        payload = payload or {}
        env = env_store.load()
        token_file = str(payload.get("token_file") or env.get("AIM_GCAL_TOKEN_FILE") or "").strip()
        if not token_file:
            return {"ok": False, "error": "No AIM_GCAL_TOKEN_FILE configured. Run `python3 core/onboard.py gcal`."}
        try:
            access_token = get_valid_access_token(token_file, http_json_fn=self._http_json_fn)
            cals = list_calendars(access_token, http_session=self._get_session())
            return {
                "ok": True,
                "calendar_count": len(cals),
                "calendars": cals,
            }
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def apply(self, payload: Dict[str, object], env_store: EnvStore) -> Dict[str, object]:
        payload = payload or {}
        action = str(payload.get("action") or "configure").strip().lower()

        if action == "disconnect":
            env_store.set_values(
                {
                    "AIM_GCAL_USER": None,
                    "AIM_GCAL_TOKEN_FILE": None,
                    "AIM_GCAL_CALENDAR_IDS": None,
                    "AIM_GCAL_PRIMARY_CALENDAR_ID": None,
                    "AIM_GCAL_MERGE_CLUSTERS": None,
                    "AIM_GCAL_MERGE_PRIMARY": None,
                    "AIM_GCAL_TIMEZONE": None,
                }
            )
            return {"ok": True, "action": "disconnect", "status": self.status(env_store)}

        token_file = str(payload.get("token_file") or env_store.get("AIM_GCAL_TOKEN_FILE")).strip()
        user = str(payload.get("user") or env_store.get("AIM_GCAL_USER")).strip()
        if not token_file:
            return {"ok": False, "error": "token_file is required."}

        cal_ids = payload.get("calendar_ids")
        if isinstance(cal_ids, list):
            cal_ids_csv = ",".join(str(x).strip() for x in cal_ids if str(x).strip())
        elif isinstance(cal_ids, str):
            cal_ids_csv = cal_ids.strip()
        else:
            cal_ids_csv = env_store.get("AIM_GCAL_CALENDAR_IDS", "primary") or "primary"

        primary_cal = str(
            payload.get("primary_calendar_id")
            or (cal_ids_csv.split(",")[0].strip() if cal_ids_csv else "primary")
        ).strip()

        merge_clusters = payload.get("merge_clusters")
        if isinstance(merge_clusters, list):
            merge_clusters_csv = ",".join(str(x).strip() for x in merge_clusters if str(x).strip())
        elif isinstance(merge_clusters, str):
            merge_clusters_csv = merge_clusters.strip()
        else:
            merge_clusters_csv = env_store.get("AIM_GCAL_MERGE_CLUSTERS", "business")

        tz_name = str(payload.get("timezone") or env_store.get("AIM_GCAL_TIMEZONE", DEFAULT_TIMEZONE) or DEFAULT_TIMEZONE).strip()

        updates: Dict[str, Optional[str]] = {
            "AIM_GCAL_USER": user,
            "AIM_GCAL_TOKEN_FILE": token_file,
            "AIM_GCAL_CALENDAR_IDS": cal_ids_csv or "primary",
            "AIM_GCAL_PRIMARY_CALENDAR_ID": primary_cal or "primary",
            "AIM_GCAL_MERGE_CLUSTERS": merge_clusters_csv,
            "AIM_GCAL_TIMEZONE": tz_name,
        }
        if "merge_primary" in payload:
            updates["AIM_GCAL_MERGE_PRIMARY"] = "1" if payload["merge_primary"] else "0"

        env_store.set_values(updates, section_header="Google Calendar Integration (A.I.M. Onboarding Wizard)")
        return {"ok": True, "action": "configure", "status": self.status(env_store)}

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
        input_fn = input_fn or input
        print_fn = output_fn or print_fn or print
        print_fn("\n============================================================")
        print_fn("  A.I.M. Calendar — Google Calendar Onboarding Wizard")
        print_fn("============================================================")

        st = self.status(env_store)
        print_fn(f"Current status: {st['summary']}")

        env = env_store.load()
        oauth_client = discover_google_oauth_client(
            env=env,
            repo_root=os.path.dirname(env_store.env_path),
            explicit_path=self._oauth_credentials_path,
        )
        if not oauth_client:
            print_fn("[ERROR] No Google Desktop OAuth credentials.json found.")
            print_fn("Place credentials.json at ~/.config/aim-google/credentials.json or ./credentials.json.")
            return 1

        print_fn(f"Using Google OAuth client from: {oauth_client['source']}")

        default_hint = env.get("AIM_GCAL_USER") or env.get("AIM_IMAP_1_USER") or "team@work.example.com"
        hint = input_fn(f"Google account to authorize [{default_hint}]: ").strip() or default_hint

        print_fn("\nLaunching Google Calendar OAuth 2.0 (full read/write) in your browser...")
        auth_res = run_google_oauth_browser_flow(
            client_id=oauth_client["client_id"],
            client_secret=oauth_client.get("client_secret", ""),
            scopes=GOOGLE_CALENDAR_SCOPES,
            login_hint=hint,
            token_dir=self._resolve_token_dir(env_store),
            token_provider_prefix="google_gcal",
            browser_opener=self._browser_opener,
            http_json_fn=self._http_json_fn,
            on_auth_url=lambda u: print_fn(f"  Auth URL (if browser does not pop up): {u}"),
        )
        if not auth_res.get("ok"):
            print_fn(f"[ERROR] Authorization failed: {auth_res.get('error')}")
            return 1

        email_addr = str(auth_res["email"])
        token_file = str(auth_res["token_file"])
        print_fn(f"[OK] Authorized {email_addr} (token saved to {token_file}).")

        # Discover calendars live
        access_token = get_valid_access_token(token_file, http_json_fn=self._http_json_fn)
        cals = list_calendars(access_token, http_session=self._get_session())
        if not cals:
            print_fn("[WARN] No calendars returned by Google Calendar API.")
            cals = [{"id": "primary", "summary": email_addr, "primary": True, "accessRole": "owner", "timeZone": DEFAULT_TIMEZONE}]

        print_fn("\nAvailable Calendars:")
        for idx, c in enumerate(cals, 1):
            tag = " [PRIMARY]" if c.get("primary") else ""
            print_fn(f"  {idx}. {c['summary']}{tag} ({c.get('accessRole', '')}) — {c['id']}")

        sel_raw = input_fn("\nSelect calendar number(s) to sync for history (comma-separated, or 'all') [1]: ").strip() or "1"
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
            print_fn("\nWhich calendar is the primary scheduling calendar (for creating/editing events)?")
            for idx, c in enumerate(selected_cals, 1):
                print_fn(f"  {idx}. {c['summary']} ({c['id']})")
            p_raw = input_fn("Default scheduling calendar [1]: ").strip() or "1"
            p_idx = int(p_raw) - 1 if p_raw.isdigit() and 0 <= int(p_raw) - 1 < len(selected_cals) else 0
            primary_cal = selected_cals[p_idx]
        else:
            primary_cal = selected_cals[0]

        default_clusters = env.get("AIM_GCAL_MERGE_CLUSTERS", "business")
        merge_clusters = input_fn(f"Also merge calendar history into cluster(s) (blank for isolated-only) [{default_clusters}]: ").strip()
        if merge_clusters == "":
            merge_clusters = default_clusters

        tz_name = primary_cal.get("timeZone") or DEFAULT_TIMEZONE

        self.apply(
            {
                "action": "configure",
                "user": email_addr,
                "token_file": token_file,
                "calendar_ids": [c["id"] for c in selected_cals],
                "primary_calendar_id": primary_cal["id"],
                "merge_clusters": merge_clusters,
                "timezone": tz_name,
            },
            env_store,
        )
        print_fn(f"\n[SAVED] Connected {len(selected_cals)} calendar(s); primary scheduling target = '{primary_cal['summary']}'.")

        pull_now = input_fn("\nPull full Google Calendar history right now? [Y/n]: ").strip().lower()
        if pull_now in ("", "y", "yes"):
            print_fn("Pulling full Google Calendar history...")
            res = sync_google_calendars(
                access_token,
                [c["id"] for c in selected_cals],
                merge_clusters=_parse_csv_list(merge_clusters) or [],
                http_session=self._get_session(),
            )
            print_fn(
                f"[OK] Synced {res['calendars_synced']} calendar(s): "
                f"{res['events_active_total']} active events across {res['notes_written']} daily notes."
            )

        return 0
