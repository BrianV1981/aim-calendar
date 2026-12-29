#!/usr/bin/env python3
"""
A.I.M. Calendar — Bi-Directional Google Calendar Engine & Action CLI (Issue #35)

Capabilities:
  1. Full Historical Pull + Incremental `syncToken` Delta Sync across one or more
     Google Calendars (e.g., Alex's primary scheduling calendar and shared business
     calendars) into lossless raw JSON archives (`conversations/gcal_archive/<cal>/`),
     isolated Daily Notes (`conversations/gcal/<cal>/daily_notes/YYYY-MM-DD.md`),
     optional cluster merge (`conversations/clusters/<cluster>/daily_notes/`), and
     namespaced LanceDB indexing (`namespace=gcal:<cal>`).
  2. Live Read / Schedule / Edit / Reminders (Notices) / Delete CLI using Google
     Calendar API v3 and our zero-dependency auto-refreshing OAuth 2.0 token store.
"""

import argparse
import json
import os
import re
import sys
import urllib.parse
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import requests

_REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from core.ingest_email import (
    _parse_csv_list,
    _sanitize_slug,
    load_dotenv_into_dict,
    sort_daily_note_files,
)
from core.ingest_sms import append_to_daily_files

GCAL_API_BASE = "https://www.googleapis.com/calendar/v3"
DEFAULT_GCAL_ARCHIVE_DIR = "conversations/gcal_archive"
DEFAULT_GCAL_VAULT_DIR = "conversations/gcal"
DEFAULT_CLUSTERS_DIR = "conversations/clusters"
DEFAULT_GCAL_MANIFEST = "conversations/gcal_archive/.gcal_sync_manifest.json"
DEFAULT_TIMEZONE = "America/New_York"
DEFAULT_PUBLIC_HOLIDAY_TTL_SECONDS = 24 * 3600


def is_public_holiday_calendar(cal_id: str) -> bool:
    """Returns True for Google read-only public holiday calendars (which reject syncToken with HTTP 410)."""
    return "#holiday@group.v.calendar.google.com" in str(cal_id or "").strip().lower()

TIMEZONE_ABBREV_MAP: Dict[str, str] = {
    "EST": "America/New_York",
    "EDT": "America/New_York",
    "ET": "America/New_York",
    "EASTERN": "America/New_York",
    "CST": "America/Chicago",
    "CDT": "America/Chicago",
    "CT": "America/Chicago",
    "CENTRAL": "America/Chicago",
    "MST": "America/Denver",
    "MDT": "America/Denver",
    "MT": "America/Denver",
    "MOUNTAIN": "America/Denver",
    "PST": "America/Los_Angeles",
    "PDT": "America/Los_Angeles",
    "PT": "America/Los_Angeles",
    "PACIFIC": "America/Los_Angeles",
    "AKST": "America/Anchorage",
    "AKDT": "America/Anchorage",
    "HST": "Pacific/Honolulu",
}


def normalize_timezone_name(tz_str: Optional[str], default: str = DEFAULT_TIMEZONE) -> str:
    """Normalizes common timezone abbreviations (e.g., EST -> America/New_York) to IANA names."""
    cleaned = (tz_str or "").strip()
    if not cleaned:
        return default
    return TIMEZONE_ABBREV_MAP.get(cleaned.upper(), cleaned)

_REMINDER_PART_RE = re.compile(
    r"^\s*(?P<num>\d+)\s*(?P<unit>m|min|mins|minute|minutes|h|hr|hrs|hour|hours|d|day|days|w|wk|week|weeks)?(?:\s*:\s*(?P<method>popup|email))?\s*$",
    re.IGNORECASE,
)


def _auth_headers(token: str) -> Dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }


def load_gcal_accounts_from_env(env: Optional[Dict[str, str]] = None) -> List[Dict[str, Any]]:
    """
    Loads all configured Google Calendar accounts from `.env` + environment:
      - Indexed `AIM_GCAL_1_*` .. `AIM_GCAL_20_*`
      - Legacy single `AIM_GCAL_*`
    """
    if env is None:
        merged = load_dotenv_into_dict(os.path.join(_REPO_ROOT, ".env"))
        merged.update(os.environ)
        env = merged

    accounts: List[Dict[str, Any]] = []

    def _read(slot_id: Any, prefix: str) -> Optional[Dict[str, Any]]:
        token_file = (env.get(f"{prefix}TOKEN_FILE") or "").strip()
        user = (env.get(f"{prefix}USER") or "").strip()
        primary_cal_id = (env.get(f"{prefix}PRIMARY_CALENDAR_ID") or "primary").strip()
        cal_ids = _parse_csv_list(env.get(f"{prefix}CALENDAR_IDS")) or ([primary_cal_id] if token_file else [])
        merge_clusters = _parse_csv_list(env.get(f"{prefix}MERGE_CLUSTERS")) or []
        merge_primary = (env.get(f"{prefix}MERGE_PRIMARY") or "").strip().lower() in ("1", "true", "yes")
        tz_name = normalize_timezone_name(env.get(f"{prefix}TIMEZONE"), default=DEFAULT_TIMEZONE)
        if not (token_file or user):
            return None
        return {
            "slot": slot_id,
            "user": user,
            "token_file": token_file,
            "primary_calendar_id": primary_cal_id or (cal_ids[0] if cal_ids else "primary"),
            "calendar_ids": cal_ids or [primary_cal_id or "primary"],
            "merge_clusters": [_sanitize_slug(c) for c in merge_clusters if c.strip()],
            "merge_primary": merge_primary,
            "timezone": tz_name,
        }

    for idx in range(1, 21):
        acct = _read(idx, f"AIM_GCAL_{idx}_")
        if acct is not None:
            accounts.append(acct)

    legacy = _read("single", "AIM_GCAL_")
    if legacy is not None:
        if not any(a["user"].lower() == legacy["user"].lower() and legacy["user"] for a in accounts):
            accounts.append(legacy)

    return accounts


def load_gcal_config_from_env(
    env: Optional[Dict[str, str]] = None,
    account: Optional[str] = None,
) -> Dict[str, Any]:
    """Loads a single Google Calendar account config (matching `--account` or first configured account)."""
    accounts = load_gcal_accounts_from_env(env)
    if account:
        needle = account.strip().lower()
        for acct in accounts:
            u = str(acct.get("user") or "").lower()
            if (
                str(acct.get("slot")).lower() == needle
                or u == needle
                or (u and u.split("@", 1)[0] == needle)
            ):
                return acct
        raise RuntimeError(f"No configured Google Calendar account matched '{account}'.")

    if accounts:
        return accounts[0]

    return {
        "slot": None,
        "token_file": "",
        "user": "",
        "primary_calendar_id": "primary",
        "calendar_ids": [],
        "merge_clusters": [],
        "merge_primary": False,
        "timezone": DEFAULT_TIMEZONE,
    }


def resolve_gcal_access_token(
    token_file: Optional[str] = None,
    env: Optional[Dict[str, str]] = None,
) -> str:
    """Resolves a valid Bearer access token (auto-refreshing if expired)."""
    if env is None:
        merged = load_dotenv_into_dict(os.path.join(_REPO_ROOT, ".env"))
        merged.update(os.environ)
        env = merged

    direct = (env.get("AIM_GOOGLE_ACCESS_TOKEN") or "").strip()
    if direct:
        return direct

    tf = (token_file or env.get("AIM_GCAL_TOKEN_FILE") or "").strip()
    if not tf:
        raise RuntimeError(
            "Google Calendar is not configured yet. Run `python3 core/onboard.py gcal` to authorize via browser OAuth."
        )
    if not os.path.isabs(tf) and not os.path.isfile(tf):
        cand = os.path.join(_REPO_ROOT, tf)
        if os.path.isfile(cand):
            tf = cand
    from core.wizards.oauth_flow import get_valid_access_token

    return get_valid_access_token(tf)


def parse_reminders_spec(spec: Optional[str]) -> Optional[Dict[str, Any]]:
    """
    Parses a human-friendly reminder/notice string into Google Calendar API v3 `reminders` JSON.
    Examples:
      - "30m,1d" -> popup 30 min, popup 1440 min
      - "15m:popup,2h:email" -> popup 15 min, email 120 min
      - "default" -> {"useDefault": True}
      - "none" -> {"useDefault": False, "overrides": []}
    """
    if spec is None:
        return None
    cleaned = spec.strip()
    if not cleaned:
        return None
    low = cleaned.lower()
    if low == "default":
        return {"useDefault": True}
    if low in ("none", "off", "0"):
        return {"useDefault": False, "overrides": []}

    overrides: List[Dict[str, Any]] = []
    for raw_part in cleaned.split(","):
        part = raw_part.strip()
        if not part:
            continue
        m = _REMINDER_PART_RE.match(part)
        if not m:
            raise ValueError(
                f"Invalid reminder spec '{part}'. Use e.g. '30m', '2h:email', '1d:popup', 'none', or 'default'."
            )
        num = int(m.group("num"))
        unit = (m.group("unit") or "m").lower()
        method = (m.group("method") or "popup").lower()
        if unit.startswith("w"):
            minutes = num * 7 * 24 * 60
        elif unit.startswith("d"):
            minutes = num * 24 * 60
        elif unit.startswith("h"):
            minutes = num * 60
        else:
            minutes = num
        if minutes < 0 or minutes > 40320:  # Google Calendar max = 4 weeks (40320 min)
            raise ValueError(f"Reminder '{part}' ({minutes} min) exceeds Google Calendar limit (0..40320 min).")
        overrides.append({"method": method, "minutes": minutes})

    if not overrides:
        return {"useDefault": False, "overrides": []}
    return {"useDefault": False, "overrides": overrides}


def _normalize_dt_input(value: str, timezone_str: str = DEFAULT_TIMEZONE, all_day: bool = False) -> Dict[str, str]:
    """Converts an ISO date or datetime string into Google Calendar API `start`/`end` object."""
    raw = value.strip()
    if all_day or re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
        return {"date": raw[:10]}

    # Allow space separator like "2026-12-29 09:00"
    iso_str = raw.replace(" ", "T")
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}", iso_str):
        iso_str += ":00"

    # If timezone offset or Z is already attached, keep as-is; otherwise attach timezone field
    has_tz = bool(re.search(r"(Z|[+-]\d{2}:\d{2})$", iso_str))
    payload = {"dateTime": iso_str}
    if not has_tz and timezone_str:
        payload["timeZone"] = normalize_timezone_name(timezone_str)
    return payload


def _parse_event_datetime(dt_obj: Dict[str, Any]) -> Tuple[Optional[datetime], bool]:
    """Parses a Google Calendar event start/end object into (local_or_aware_dt, is_all_day)."""
    if not isinstance(dt_obj, dict):
        return None, False
    if dt_obj.get("dateTime"):
        raw = str(dt_obj["dateTime"]).strip()
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        try:
            return datetime.fromisoformat(raw), False
        except ValueError:
            return None, False
    if dt_obj.get("date"):
        try:
            return datetime.strptime(str(dt_obj["date"])[:10], "%Y-%m-%d"), True
        except ValueError:
            return None, True
    return None, False


def list_calendars(
    token: str,
    http_session: Optional[requests.Session] = None,
) -> List[Dict[str, Any]]:
    """Lists all calendars in the authorized Google account."""
    session = http_session or requests.Session()
    headers = _auth_headers(token)
    calendars: List[Dict[str, Any]] = []
    page_token: Optional[str] = None

    while True:
        params: Dict[str, Any] = {"maxResults": 250}
        if page_token:
            params["pageToken"] = page_token
        resp = session.get(f"{GCAL_API_BASE}/users/me/calendarList", headers=headers, params=params, timeout=30)
        resp.raise_for_status()
        data = resp.json()
        for item in data.get("items") or []:
            calendars.append(
                {
                    "id": str(item.get("id") or ""),
                    "summary": str(item.get("summaryOverride") or item.get("summary") or item.get("id") or ""),
                    "description": str(item.get("description") or ""),
                    "primary": bool(item.get("primary")),
                    "accessRole": str(item.get("accessRole") or ""),
                    "timeZone": str(item.get("timeZone") or ""),
                    "selected": bool(item.get("selected")),
                }
            )
        page_token = data.get("nextPageToken")
        if not page_token:
            break

    return calendars


def list_events(
    token: str,
    calendar_id: str = "primary",
    *,
    time_min: Optional[str] = None,
    time_max: Optional[str] = None,
    query: Optional[str] = None,
    max_results: int = 100,
    single_events: bool = True,
    http_session: Optional[requests.Session] = None,
) -> List[Dict[str, Any]]:
    """Lists or searches events from a Google Calendar."""
    session = http_session or requests.Session()
    headers = _auth_headers(token)
    cal_enc = urllib.parse.quote(calendar_id, safe="")
    params: Dict[str, Any] = {
        "maxResults": max(1, min(int(max_results), 2500)),
        "singleEvents": "true" if single_events else "false",
    }
    if single_events:
        params["orderBy"] = "startTime"
    if time_min:
        params["timeMin"] = time_min
    if time_max:
        params["timeMax"] = time_max
    if query:
        params["q"] = query

    events: List[Dict[str, Any]] = []
    page_token: Optional[str] = None
    while True:
        if page_token:
            params["pageToken"] = page_token
        resp = session.get(f"{GCAL_API_BASE}/calendars/{cal_enc}/events", headers=headers, params=params, timeout=30)
        resp.raise_for_status()
        data = resp.json()
        events.extend(data.get("items") or [])
        page_token = data.get("nextPageToken")
        if not page_token or len(events) >= max_results:
            break

    return events[:max_results]


def create_event(
    token: str,
    calendar_id: str,
    *,
    title: str,
    start: str,
    end: Optional[str] = None,
    duration_minutes: int = 60,
    all_day: bool = False,
    location: str = "",
    description: str = "",
    attendees: Optional[Sequence[str]] = None,
    reminders: Optional[str] = None,
    timezone_str: str = DEFAULT_TIMEZONE,
    send_updates: str = "none",
    dry_run: bool = False,
    http_session: Optional[requests.Session] = None,
) -> Dict[str, Any]:
    """Creates a Google Calendar event with optional reminders/notices, attendees, and location."""
    start_obj = _normalize_dt_input(start, timezone_str=timezone_str, all_day=all_day)
    if end:
        end_obj = _normalize_dt_input(end, timezone_str=timezone_str, all_day=all_day)
    elif "date" in start_obj:
        d0 = datetime.strptime(start_obj["date"], "%Y-%m-%d")
        end_obj = {"date": (d0 + timedelta(days=1)).strftime("%Y-%m-%d")}
    else:
        dt_start, _ = _parse_event_datetime(start_obj)
        if dt_start is None:
            raise ValueError(f"Could not parse start datetime: {start}")
        dt_end = dt_start + timedelta(minutes=max(1, int(duration_minutes)))
        end_obj = {"dateTime": dt_end.isoformat()}
        if "timeZone" in start_obj:
            end_obj["timeZone"] = start_obj["timeZone"]

    body: Dict[str, Any] = {
        "summary": title.strip(),
        "start": start_obj,
        "end": end_obj,
    }
    if location:
        body["location"] = location.strip()
    if description:
        body["description"] = description.strip()
    if attendees:
        body["attendees"] = [{"email": a.strip()} for a in attendees if a and a.strip()]
    rem_obj = parse_reminders_spec(reminders)
    if rem_obj is not None:
        body["reminders"] = rem_obj

    if dry_run:
        return {"dry_run": True, "calendar_id": calendar_id, "body": body}

    session = http_session or requests.Session()
    cal_enc = urllib.parse.quote(calendar_id, safe="")
    resp = session.post(
        f"{GCAL_API_BASE}/calendars/{cal_enc}/events",
        headers=_auth_headers(token),
        params={"sendUpdates": send_updates},
        json=body,
        timeout=30,
    )
    resp.raise_for_status()
    return resp.json()


def update_event(
    token: str,
    calendar_id: str,
    event_id: str,
    *,
    title: Optional[str] = None,
    start: Optional[str] = None,
    end: Optional[str] = None,
    all_day: bool = False,
    location: Optional[str] = None,
    description: Optional[str] = None,
    attendees: Optional[Sequence[str]] = None,
    reminders: Optional[str] = None,
    timezone_str: str = DEFAULT_TIMEZONE,
    send_updates: str = "none",
    dry_run: bool = False,
    http_session: Optional[requests.Session] = None,
) -> Dict[str, Any]:
    """PATCHes an existing Google Calendar event (reschedule, edit details, set reminders/notices)."""
    body: Dict[str, Any] = {}
    if title is not None:
        body["summary"] = title.strip()
    if start is not None:
        body["start"] = _normalize_dt_input(start, timezone_str=timezone_str, all_day=all_day)
    if end is not None:
        body["end"] = _normalize_dt_input(end, timezone_str=timezone_str, all_day=all_day)
    if location is not None:
        body["location"] = location.strip()
    if description is not None:
        body["description"] = description.strip()
    if attendees is not None:
        body["attendees"] = [{"email": a.strip()} for a in attendees if a and a.strip()]
    rem_obj = parse_reminders_spec(reminders)
    if rem_obj is not None:
        body["reminders"] = rem_obj

    if not body:
        raise ValueError("No fields supplied to update_event().")

    if dry_run:
        return {"dry_run": True, "calendar_id": calendar_id, "event_id": event_id, "body": body}

    session = http_session or requests.Session()
    cal_enc = urllib.parse.quote(calendar_id, safe="")
    ev_enc = urllib.parse.quote(event_id, safe="")
    resp = session.patch(
        f"{GCAL_API_BASE}/calendars/{cal_enc}/events/{ev_enc}",
        headers=_auth_headers(token),
        params={"sendUpdates": send_updates},
        json=body,
        timeout=30,
    )
    resp.raise_for_status()
    return resp.json()


def delete_event(
    token: str,
    calendar_id: str,
    event_id: str,
    *,
    send_updates: str = "none",
    http_session: Optional[requests.Session] = None,
) -> bool:
    """Cancels / deletes a Google Calendar event."""
    session = http_session or requests.Session()
    cal_enc = urllib.parse.quote(calendar_id, safe="")
    ev_enc = urllib.parse.quote(event_id, safe="")
    resp = session.delete(
        f"{GCAL_API_BASE}/calendars/{cal_enc}/events/{ev_enc}",
        headers=_auth_headers(token),
        params={"sendUpdates": send_updates},
        timeout=30,
    )
    resp.raise_for_status()
    return True


def _to_target_timezone(dt_obj: Optional[datetime], timezone_str: Optional[str] = None) -> Optional[datetime]:
    """Converts a timezone-aware datetime to the requested IANA timezone or local system time."""
    if dt_obj is None or dt_obj.tzinfo is None:
        return dt_obj
    if timezone_str:
        try:
            return dt_obj.astimezone(ZoneInfo(normalize_timezone_name(timezone_str)))
        except ZoneInfoNotFoundError:
            pass
    return dt_obj.astimezone()


def make_manifest_key(cal_id: str, account_key: Optional[str] = None) -> str:
    """Builds an account-scoped syncToken manifest key so shared calendars (e.g. Holidays) never collide."""
    cid = str(cal_id or "").strip()
    acct = str(account_key or "").strip().lower()
    return f"{acct}::{cid}" if acct else cid


def format_gcal_event_for_daily_note(
    event: Dict[str, Any],
    calendar_label: str = "Google Calendar",
    timezone_str: Optional[str] = None,
) -> Optional[Tuple[str, int, str]]:
    """
    Formats a Google Calendar event into `(day_key, timestamp_ms, markdown_entry)`.
    Returns None for cancelled events or events lacking a parseable start date.
    """
    if str(event.get("status") or "").lower() == "cancelled":
        return None

    start_dt, is_all_day = _parse_event_datetime(event.get("start") or {})
    if start_dt is None:
        return None
    end_dt, _ = _parse_event_datetime(event.get("end") or {})

    if not is_all_day:
        start_dt = _to_target_timezone(start_dt, timezone_str=timezone_str) or start_dt
        if end_dt is not None:
            end_dt = _to_target_timezone(end_dt, timezone_str=timezone_str) or end_dt

    day_key = start_dt.strftime("%Y-%m-%d")
    if start_dt.tzinfo is not None:
        ts_ms = int(start_dt.timestamp() * 1000)
        time_label = start_dt.strftime("%I:%M %p")
    else:
        ts_ms = int(start_dt.replace(tzinfo=timezone.utc).timestamp() * 1000)
        time_label = "12:00 AM" if is_all_day else start_dt.strftime("%I:%M %p")

    summary = " ".join(str(event.get("summary") or "(No Title)").split())
    meta_parts: List[str] = []
    if is_all_day:
        meta_parts.append("All-Day")
    elif end_dt is not None:
        meta_parts.append(f"{start_dt.strftime('%I:%M %p')}–{end_dt.strftime('%I:%M %p')}")

    location = " ".join(str(event.get("location") or "").split())
    if location:
        meta_parts.append(f"Location: {location}")

    attendees = [
        str(a.get("displayName") or a.get("email") or "").strip()
        for a in (event.get("attendees") or [])
        if isinstance(a, dict) and (a.get("displayName") or a.get("email"))
    ]
    if attendees:
        meta_parts.append(f"Attendees: {', '.join(attendees[:6])}")

    rem = event.get("reminders") or {}
    if isinstance(rem, dict) and rem.get("overrides"):
        rem_strs = [f"{r.get('minutes')}m {r.get('method', 'popup')}" for r in rem["overrides"] if isinstance(r, dict)]
        if rem_strs:
            meta_parts.append(f"Reminders: {', '.join(rem_strs)}")

    ev_id = str(event.get("id") or "")
    if ev_id:
        meta_parts.append(f"GCalID: {ev_id}")

    suffix = f" | {' | '.join(meta_parts)}" if meta_parts else ""
    lines = [f'- **[{time_label}] Google Calendar** ({calendar_label}): "{summary}"{suffix}']

    desc = " ".join(str(event.get("description") or "").split())
    if desc:
        if len(desc) > 600:
            desc = desc[:597] + "..."
        lines.append(f"  > {desc}")

    return day_key, ts_ms, "\n".join(lines)


def _load_json_file(path: str, default: Any) -> Any:
    if path and os.path.isfile(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return default


def _save_json_atomic(path: str, payload: Any) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, sort_keys=True)
    os.replace(tmp, path)


def _is_within_ttl(iso_ts: Optional[str], ttl_seconds: int) -> bool:
    if not iso_ts or ttl_seconds <= 0:
        return False
    try:
        raw = str(iso_ts).strip()
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        dt = datetime.fromisoformat(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        age = (datetime.now(timezone.utc) - dt).total_seconds()
        return 0 <= age < ttl_seconds
    except Exception:
        return False


def sync_google_calendars(
    token: str,
    calendar_ids: Sequence[str],
    *,
    account_key: Optional[str] = None,
    timezone_str: Optional[str] = None,
    archive_dir: str = DEFAULT_GCAL_ARCHIVE_DIR,
    vault_dir: str = DEFAULT_GCAL_VAULT_DIR,
    manifest_path: str = DEFAULT_GCAL_MANIFEST,
    merge_clusters: Optional[Sequence[str]] = None,
    clusters_dir: str = DEFAULT_CLUSTERS_DIR,
    merge_primary_notes_dir: Optional[str] = None,
    full_resync: bool = False,
    dry_run: bool = False,
    public_holiday_ttl_seconds: int = DEFAULT_PUBLIC_HOLIDAY_TTL_SECONDS,
    http_session: Optional[requests.Session] = None,
) -> Dict[str, Any]:
    """
    Pulls full historical events (initial run) or incremental deltas (via Google `syncToken`)
    for each target calendar, archives lossless raw event JSON, and writes chronological Daily Notes
    into isolated `conversations/gcal/<cal_slug>/daily_notes/` (plus optional cluster/primary merge).
    """
    session = http_session or requests.Session()
    headers = _auth_headers(token)
    manifest = _load_json_file(manifest_path, {"calendars": {}})
    cal_states: Dict[str, Dict[str, Any]] = manifest.setdefault("calendars", {})

    # Resolve calendar metadata (friendly display names)
    cal_meta_map: Dict[str, Dict[str, Any]] = {}
    try:
        for c in list_calendars(token, http_session=session):
            cal_meta_map[c["id"]] = c
            if c.get("primary"):
                cal_meta_map["primary"] = c
    except Exception:
        pass

    summary: Dict[str, Any] = {
        "calendars_synced": 0,
        "events_fetched": 0,
        "events_active_total": 0,
        "events_cancelled": 0,
        "notes_written": 0,
        "synced_vaults": [],
        "errors": 0,
    }

    for cal_id in calendar_ids:
        cal_id = str(cal_id).strip()
        if not cal_id:
            continue

        cmeta = cal_meta_map.get(cal_id, {})
        cal_label = str(cmeta.get("summary") or cal_id)
        cal_slug = _sanitize_slug(cal_label if cal_id != "primary" else (cmeta.get("summary") or "primary"))
        eff_tz = str(cmeta.get("timeZone") or timezone_str or "").strip() or None
        manifest_key = make_manifest_key(cal_id, account_key)
        # Seamlessly migrate single-owner legacy cal_id cursor without ever reusing a shared calendar's token
        if (
            manifest_key != cal_id
            and manifest_key not in cal_states
            and cal_id in cal_states
            and account_key
            and cal_id.lower() == account_key.strip().lower()
        ):
            cal_states[manifest_key] = cal_states.pop(cal_id)
        cstate = cal_states.setdefault(manifest_key, {})
        sync_token = None if full_resync else cstate.get("sync_token")

        archive_file = os.path.join(archive_dir, cal_slug, "events.json")
        archived_events: Dict[str, Dict[str, Any]] = _load_json_file(archive_file, {})

        # Public holiday calendars always reject syncToken with HTTP 410 fullSyncRequired.
        # Honor a 24h TTL cooldown (shared across accounts) unless --full-resync is explicitly requested.
        if (
            not full_resync
            and public_holiday_ttl_seconds > 0
            and is_public_holiday_calendar(cal_id)
            and os.path.isfile(archive_file)
            and archived_events
        ):
            fresh_ts = cstate.get("last_synced_at")
            if not _is_within_ttl(fresh_ts, public_holiday_ttl_seconds):
                for other_k, other_v in cal_states.items():
                    if not isinstance(other_v, dict):
                        continue
                    other_cid = str(other_v.get("calendar_id") or (other_k.split("::", 1)[1] if "::" in other_k else other_k))
                    if other_cid == cal_id and _is_within_ttl(other_v.get("last_synced_at"), public_holiday_ttl_seconds):
                        fresh_ts = other_v.get("last_synced_at")
                        break
            if _is_within_ttl(fresh_ts, public_holiday_ttl_seconds):
                summary["calendars_synced"] += 1
                summary["events_active_total"] += len(archived_events)
                cal_notes_dir = os.path.join(vault_dir, cal_slug, "daily_notes")
                summary["synced_vaults"].append(
                    {"calendar_id": cal_id, "slug": cal_slug, "label": cal_label, "notes_dir": cal_notes_dir}
                )
                continue

        if full_resync:
            archived_events = {}

        cal_enc = urllib.parse.quote(cal_id, safe="")
        fetched_items: List[Dict[str, Any]] = []
        next_sync_token: Optional[str] = None

        try:
            for attempt in range(2):
                params: Dict[str, Any] = {"maxResults": 2500, "showDeleted": "true"}
                if sync_token:
                    params["syncToken"] = sync_token
                page_token: Optional[str] = None
                fetched_items = []
                need_full_reset = False

                while True:
                    if page_token:
                        params["pageToken"] = page_token
                    resp = session.get(
                        f"{GCAL_API_BASE}/calendars/{cal_enc}/events",
                        headers=headers,
                        params=params,
                        timeout=30,
                    )
                    if resp.status_code == 410 and sync_token and attempt == 0:
                        # Google Calendar expired syncToken -> reset and pull full history cleanly
                        sync_token = None
                        archived_events = {}
                        need_full_reset = True
                        break
                    resp.raise_for_status()
                    data = resp.json()
                    fetched_items.extend(data.get("items") or [])
                    page_token = data.get("nextPageToken")
                    if not page_token:
                        next_sync_token = data.get("nextSyncToken")
                        break

                if not need_full_reset:
                    break
        except Exception as exc:
            print(f"[ERROR] Google Calendar sync failed for '{cal_id}': {exc}")
            summary["errors"] += 1
            continue

        touched_day_keys: Set[str] = set()
        for ev in fetched_items:
            ev_id = str(ev.get("id") or "")
            if not ev_id:
                continue
            summary["events_fetched"] += 1
            prev_ev = archived_events.get(ev_id)
            if prev_ev:
                prev_dt, prev_all_day = _parse_event_datetime(prev_ev.get("start") or {})
                if prev_dt:
                    if not prev_all_day:
                        prev_dt = _to_target_timezone(prev_dt, timezone_str=eff_tz) or prev_dt
                    touched_day_keys.add(prev_dt.strftime("%Y-%m-%d"))

            if str(ev.get("status") or "").lower() == "cancelled":
                archived_events.pop(ev_id, None)
                summary["events_cancelled"] += 1
            else:
                archived_events[ev_id] = ev
                new_dt, new_all_day = _parse_event_datetime(ev.get("start") or {})
                if new_dt:
                    if not new_all_day:
                        new_dt = _to_target_timezone(new_dt, timezone_str=eff_tz) or new_dt
                    touched_day_keys.add(new_dt.strftime("%Y-%m-%d"))

        summary["calendars_synced"] += 1
        summary["events_active_total"] += len(archived_events)

        cal_notes_dir = os.path.join(vault_dir, cal_slug, "daily_notes")
        summary["synced_vaults"].append({"calendar_id": cal_id, "slug": cal_slug, "label": cal_label, "notes_dir": cal_notes_dir})

        if dry_run:
            continue

        # 1. Save lossless raw JSON archive
        _save_json_atomic(archive_file, archived_events)

        # 2. Rebuild affected days (or all days on initial pull) cleanly in isolated calendar vault
        rebuild_all = (not cstate.get("sync_token")) or full_resync
        by_day: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        for ev in archived_events.values():
            formatted = format_gcal_event_for_daily_note(ev, calendar_label=cal_label, timezone_str=eff_tz)
            if not formatted:
                continue
            day_key, ts_ms, content = formatted
            if rebuild_all or day_key in touched_day_keys:
                by_day[day_key].append({"timestamp_ms": ts_ms, "content": content})

        os.makedirs(cal_notes_dir, exist_ok=True)
        # For isolated calendar vault, rewrite affected day files cleanly so edits/cancellations stay exact
        days_to_write = set(by_day.keys()) | (touched_day_keys if not rebuild_all else set())
        for day_key in sorted(days_to_write):
            day_path = os.path.join(cal_notes_dir, f"{day_key}.md")
            entries = sorted(by_day.get(day_key, []), key=lambda x: x["timestamp_ms"])
            if not entries:
                if os.path.isfile(day_path):
                    os.remove(day_path)
                continue
            with open(day_path, "w", encoding="utf-8") as nf:
                nf.write(f"---\ndate: {day_key}\ntype: daily_exocortex\nsource: gcal:{cal_slug}\n---\n")
                nf.write(f"# Daily Log: {day_key}\n\n")
                for item in entries:
                    nf.write(item["content"].rstrip() + "\n")
            summary["notes_written"] += 1

        # 3. Optional cluster & primary merge (deduped via sort_daily_note_files exact-block dedup)
        if by_day:
            for cname in (merge_clusters or []):
                cslug = _sanitize_slug(cname)
                cnotes = os.path.join(clusters_dir, cslug, "daily_notes")
                os.makedirs(cnotes, exist_ok=True)
                append_to_daily_files(by_day, cnotes)
                sort_daily_note_files({os.path.join(cnotes, f"{d}.md") for d in by_day})
            if merge_primary_notes_dir:
                os.makedirs(merge_primary_notes_dir, exist_ok=True)
                append_to_daily_files(by_day, merge_primary_notes_dir)
                sort_daily_note_files({os.path.join(merge_primary_notes_dir, f"{d}.md") for d in by_day})

        # 4. Persist syncToken cursor
        cstate.update(
            {
                "account": account_key or "",
                "calendar_id": cal_id,
                "slug": cal_slug,
                "label": cal_label,
                "sync_token": next_sync_token or sync_token,
                "active_events": len(archived_events),
                "last_synced_at": datetime.now(timezone.utc).isoformat(),
            }
        )
        _save_json_atomic(manifest_path, manifest)

    return summary


def main() -> int:
    parser = argparse.ArgumentParser(
        description="A.I.M. Calendar — Bi-Directional Google Calendar Sync & Action CLI."
    )
    parser.add_argument("--token-file", default=None, help="Path to Google Calendar OAuth token JSON.")
    parser.add_argument("--account", default=None, help="Select a specific Google Calendar account by email, username prefix, or slot number.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_cals = sub.add_parser("calendars", help="List all calendars in the authorized Google account.")
    p_cals.add_argument("--json", action="store_true", dest="as_json")

    p_sync = sub.add_parser("sync", help="Pull full history or incremental syncToken deltas into archive, Daily Notes, and LanceDB.")
    p_sync.add_argument("--calendar-id", action="append", default=None, help="Calendar ID to sync (repeatable; defaults to AIM_GCAL_CALENDAR_IDS).")
    p_sync.add_argument("--all-calendars", action="store_true", help="Sync every calendar in the Google account.")
    p_sync.add_argument("--full-resync", action="store_true", help="Ignore cached syncToken and pull full calendar history.")
    p_sync.add_argument("--merge-clusters", default=None, help="Comma-separated cluster names to merge calendar history into.")
    p_sync.add_argument("--merge-primary", action="store_true", help="Also interleave calendar events into conversations/daily_notes/.")
    p_sync.add_argument("--index-lancedb", action="store_true", help="Index synced calendar vault(s) into LanceDB under namespace gcal:<slug>.")
    p_sync.add_argument("--dry-run", action="store_true")
    p_sync.add_argument("--json", action="store_true", dest="as_json")

    p_list = sub.add_parser("list", help="List upcoming or historical events from a calendar.")
    p_list.add_argument("--calendar-id", default=None, help="Calendar ID (defaults to AIM_GCAL_PRIMARY_CALENDAR_ID).")
    p_list.add_argument("--days", type=int, default=7, help="Lookahead days from now (ignored if --from is set).")
    p_list.add_argument("--from", dest="from_date", default=None, help="Start date YYYY-MM-DD.")
    p_list.add_argument("--to", dest="to_date", default=None, help="End date YYYY-MM-DD.")
    p_list.add_argument("--query", default=None, help="Free-text search query.")
    p_list.add_argument("--max", type=int, default=50, dest="max_results")
    p_list.add_argument("--json", action="store_true", dest="as_json")

    p_create = sub.add_parser("create", help="Schedule a new event with optional reminders/notices.")
    p_create.add_argument("--calendar-id", default=None)
    p_create.add_argument("--title", required=True)
    p_create.add_argument("--start", required=True, help="Start time (YYYY-MM-DDTHH:MM or YYYY-MM-DD for all-day).")
    p_create.add_argument("--end", default=None, help="End time (optional; defaults to start + --duration).")
    p_create.add_argument("--duration", type=int, default=60, help="Duration in minutes if --end is omitted.")
    p_create.add_argument("--all-day", action="store_true")
    p_create.add_argument("--location", default="")
    p_create.add_argument("--description", default="")
    p_create.add_argument("--attendees", default="", help="Comma-separated attendee email addresses.")
    p_create.add_argument("--reminders", default=None, help="Comma-separated notices, e.g. '30m,1d' or '15m:popup,2h:email'.")
    p_create.add_argument("--send-updates", choices=("all", "externalOnly", "none"), default="none")
    p_create.add_argument("--dry-run", action="store_true")
    p_create.add_argument("--json", action="store_true", dest="as_json")

    p_upd = sub.add_parser("update", help="Edit/reschedule an existing event or change its reminders/notices.")
    p_upd.add_argument("event_id")
    p_upd.add_argument("--calendar-id", default=None)
    p_upd.add_argument("--title", default=None)
    p_upd.add_argument("--start", default=None)
    p_upd.add_argument("--end", default=None)
    p_upd.add_argument("--all-day", action="store_true")
    p_upd.add_argument("--location", default=None)
    p_upd.add_argument("--description", default=None)
    p_upd.add_argument("--attendees", default=None, help="Comma-separated attendee emails (replaces attendee list).")
    p_upd.add_argument("--reminders", default=None, help="Comma-separated notices, e.g. '30m,1d', 'default', or 'none'.")
    p_upd.add_argument("--send-updates", choices=("all", "externalOnly", "none"), default="none")
    p_upd.add_argument("--dry-run", action="store_true")
    p_upd.add_argument("--json", action="store_true", dest="as_json")

    p_del = sub.add_parser("delete", help="Cancel/delete an event from Google Calendar.")
    p_del.add_argument("event_id")
    p_del.add_argument("--calendar-id", default=None)
    p_del.add_argument("--confirm", action="store_true", help="Required safety confirmation flag.")
    p_del.add_argument("--send-updates", choices=("all", "externalOnly", "none"), default="none")
    p_del.add_argument("--json", action="store_true", dest="as_json")

    args = parser.parse_args()

    if args.command == "sync" and not args.token_file and not args.account:
        all_accounts = load_gcal_accounts_from_env()
        if not all_accounts:
            # Fallback to direct env token if provided
            all_accounts = [load_gcal_config_from_env()]
        agg: Dict[str, Any] = {
            "accounts_synced": 0,
            "calendars_synced": 0,
            "events_fetched": 0,
            "events_active_total": 0,
            "events_cancelled": 0,
            "notes_written": 0,
            "synced_vaults": [],
            "errors": 0,
        }
        for acct_cfg in all_accounts:
            tok = resolve_gcal_access_token(token_file=acct_cfg.get("token_file") or None)
            if args.all_calendars:
                t_ids = [c["id"] for c in list_calendars(tok)]
            elif args.calendar_id:
                t_ids = args.calendar_id
            else:
                t_ids = acct_cfg["calendar_ids"] or ["primary"]
            m_clusters = (
                _parse_csv_list(args.merge_clusters)
                if args.merge_clusters is not None
                else acct_cfg["merge_clusters"]
            )
            m_primary_dir = (
                "conversations/daily_notes"
                if (args.merge_primary or acct_cfg["merge_primary"])
                else None
            )
            acct_key = str(acct_cfg.get("user") or "").strip() or (
                f"slot{acct_cfg['slot']}" if acct_cfg.get("slot") is not None else None
            )
            r = sync_google_calendars(
                tok,
                t_ids,
                account_key=acct_key,
                timezone_str=acct_cfg.get("timezone"),
                merge_clusters=m_clusters,
                merge_primary_notes_dir=m_primary_dir,
                full_resync=args.full_resync,
                dry_run=args.dry_run,
            )
            agg["accounts_synced"] += 1
            agg["calendars_synced"] += r["calendars_synced"]
            agg["events_fetched"] += r["events_fetched"]
            agg["events_active_total"] += r["events_active_total"]
            agg["events_cancelled"] += r["events_cancelled"]
            agg["notes_written"] += r["notes_written"]
            agg["synced_vaults"].extend(r.get("synced_vaults") or [])
            agg["errors"] += r["errors"]

        if args.index_lancedb and not args.dry_run:
            from core.ingest_to_lancedb import ingest_daily_notes

            indexed_chunks = 0
            for v in agg["synced_vaults"]:
                if os.path.isdir(v["notes_dir"]):
                    indexed_chunks += ingest_daily_notes(
                        input_dir=v["notes_dir"],
                        namespace=f"gcal:{v['slug']}",
                    )
            agg["lancedb_chunks_indexed"] = indexed_chunks

        if args.as_json:
            print(json.dumps(agg))
        else:
            print(
                f"Google Calendar sync complete: accounts={agg['accounts_synced']} "
                f"calendars={agg['calendars_synced']} fetched={agg['events_fetched']} "
                f"active_total={agg['events_active_total']} cancelled={agg['events_cancelled']} "
                f"notes_written={agg['notes_written']} errors={agg['errors']}"
            )
        return 0 if agg["errors"] == 0 else 1

    cfg = load_gcal_config_from_env(account=args.account)
    token = resolve_gcal_access_token(token_file=args.token_file or cfg.get("token_file") or None)

    if args.command == "calendars":
        cals = list_calendars(token)
        if args.as_json:
            print(json.dumps(cals, indent=2))
        else:
            for idx, c in enumerate(cals, 1):
                tag = " [PRIMARY]" if c["primary"] else ""
                print(f"{idx}. {c['summary']}{tag} ({c['accessRole']}) — id: {c['id']}")
        return 0

    if args.command == "sync":
        if args.all_calendars:
            target_ids = [c["id"] for c in list_calendars(token)]
        elif args.calendar_id:
            target_ids = args.calendar_id
        else:
            target_ids = cfg["calendar_ids"] or ["primary"]

        merge_clusters = (
            _parse_csv_list(args.merge_clusters) if args.merge_clusters is not None else cfg["merge_clusters"]
        )
        merge_primary_dir = (
            "conversations/daily_notes" if (args.merge_primary or cfg["merge_primary"]) else None
        )

        acct_key = str(cfg.get("user") or args.account or "").strip() or (
            f"slot{cfg['slot']}" if cfg.get("slot") is not None else None
        )
        res = sync_google_calendars(
            token,
            target_ids,
            account_key=acct_key,
            timezone_str=cfg.get("timezone"),
            merge_clusters=merge_clusters,
            merge_primary_notes_dir=merge_primary_dir,
            full_resync=args.full_resync,
            dry_run=args.dry_run,
        )

        if args.index_lancedb and not args.dry_run:
            from core.ingest_to_lancedb import ingest_daily_notes

            indexed_chunks = 0
            for v in res.get("synced_vaults") or []:
                if os.path.isdir(v["notes_dir"]):
                    indexed_chunks += ingest_daily_notes(
                        input_dir=v["notes_dir"],
                        namespace=f"gcal:{v['slug']}",
                    )
            res["lancedb_chunks_indexed"] = indexed_chunks

        if args.as_json:
            print(json.dumps(res))
        else:
            print(
                f"Google Calendar sync complete: calendars={res['calendars_synced']} "
                f"fetched={res['events_fetched']} active_total={res['events_active_total']} "
                f"cancelled={res['events_cancelled']} notes_written={res['notes_written']} "
                f"errors={res['errors']}"
            )
        return 0 if res["errors"] == 0 else 1

    if args.command == "list":
        cal_id = args.calendar_id or cfg["primary_calendar_id"] or "primary"
        if args.from_date:
            time_min = f"{args.from_date}T00:00:00Z"
            time_max = f"{args.to_date}T23:59:59Z" if args.to_date else None
        else:
            now_utc = datetime.now(timezone.utc)
            time_min = now_utc.isoformat()
            time_max = (now_utc + timedelta(days=max(1, args.days))).isoformat()

        evs = list_events(
            token,
            cal_id,
            time_min=time_min,
            time_max=time_max,
            query=args.query,
            max_results=args.max_results,
        )
        if args.as_json:
            print(json.dumps(evs, indent=2))
        else:
            if not evs:
                print(f"No events found in '{cal_id}'.")
            for ev in evs:
                s = (ev.get("start") or {}).get("dateTime") or (ev.get("start") or {}).get("date") or "?"
                loc = f" @ {ev['location']}" if ev.get("location") else ""
                print(f"- [{s}] {ev.get('summary', '(No Title)')}{loc} (id: {ev.get('id')})")
        return 0

    if args.command == "create":
        cal_id = args.calendar_id or cfg["primary_calendar_id"] or "primary"
        att_list = _parse_csv_list(args.attendees) if args.attendees else None
        ev = create_event(
            token,
            cal_id,
            title=args.title,
            start=args.start,
            end=args.end,
            duration_minutes=args.duration,
            all_day=args.all_day,
            location=args.location,
            description=args.description,
            attendees=att_list,
            reminders=args.reminders,
            timezone_str=cfg["timezone"],
            send_updates=args.send_updates,
            dry_run=args.dry_run,
        )
        if args.as_json:
            print(json.dumps(ev, indent=2))
        else:
            print(f"Created event: {ev.get('summary', args.title)} (id: {ev.get('id', 'dry-run')})")
        return 0

    if args.command == "update":
        cal_id = args.calendar_id or cfg["primary_calendar_id"] or "primary"
        att_list = _parse_csv_list(args.attendees) if args.attendees is not None else None
        ev = update_event(
            token,
            cal_id,
            args.event_id,
            title=args.title,
            start=args.start,
            end=args.end,
            all_day=args.all_day,
            location=args.location,
            description=args.description,
            attendees=att_list,
            reminders=args.reminders,
            timezone_str=cfg["timezone"],
            send_updates=args.send_updates,
            dry_run=args.dry_run,
        )
        if args.as_json:
            print(json.dumps(ev, indent=2))
        else:
            print(f"Updated event: {ev.get('summary', args.event_id)} (id: {ev.get('id', args.event_id)})")
        return 0

    if args.command == "delete":
        if not args.confirm:
            print("[ERROR] Refusing to delete event without --confirm.")
            return 2
        cal_id = args.calendar_id or cfg["primary_calendar_id"] or "primary"
        delete_event(token, cal_id, args.event_id, send_updates=args.send_updates)
        if args.as_json:
            print(json.dumps({"deleted": True, "calendar_id": cal_id, "event_id": args.event_id}))
        else:
            print(f"Deleted event {args.event_id} from {cal_id}.")
        return 0

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
