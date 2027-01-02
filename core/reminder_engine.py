#!/usr/bin/env python3
"""
A.I.M. Calendar — Native Persistent Focus Queue, Escalation Watchdog & Mobile Push Engine (Issue #60)

Zero-LLM SQLite state machine for persistent operational accountability:
  - Lifecycle: PENDING -> NOTIFIED -> SNOOZED -> ESCALATED -> DONE (or DISMISSED_WITH_NOTE)
  - 60-second background watchdog thread checks due/overdue reminders with 0 LLM tokens
  - HMAC-SHA256 signed one-tap lock-screen action tokens (done, snooze_15m, snooze_60m, dismiss)
    so mobile push buttons (`ntfy` or future native app) execute cleanly without exposing session cookies
  - Optional `ntfy` mobile push sink (`AIM_NTFY_TOPIC_URL` + optional `AIM_NTFY_TOKEN`)
    supporting Android/iOS Bypass-DND urgent alarms and inline lock-screen action buttons
  - Idempotent business-signal seeder pulling flagged signals into the Focus Queue without duplicates
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import threading
import time
import urllib.parse
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

import requests

VALID_PRIORITIES = frozenset({"normal", "high", "urgent"})
VALID_CHANNELS = frozenset({"gcal", "ntfy", "local_vault"})
DEFAULT_GCAL_REMINDERS = "30m:popup,30m:email,5m:popup"
VALID_SIGNED_ACTIONS = frozenset({"done", "snooze_15m", "snooze_60m", "dismiss"})
CLOSED_STATUSES = frozenset({"DONE", "DISMISSED_WITH_NOTE"})
DEFAULT_WATCHDOG_INTERVAL_S = 60


def normalize_reminder_channels(
    *,
    channels: Any = None,
    notify_gcal: Optional[bool] = None,
    notify_ntfy: Optional[bool] = None,
    notify_local_vault: Optional[bool] = None,
) -> Tuple[List[str], bool, bool]:
    """Normalizes dual/multi-channel selection (`channels` array or explicit booleans)."""
    parsed: List[str] = []
    if channels is not None:
        raw_items = channels.split(",") if isinstance(channels, str) else (channels if isinstance(channels, (list, tuple, set)) else [])
        for item in raw_items:
            tok = str(item or "").strip().lower()
            if tok in VALID_CHANNELS and tok not in parsed:
                parsed.append(tok)
        gcal_on = ("gcal" in parsed) if notify_gcal is None else bool(notify_gcal)
        ntfy_on = ("ntfy" in parsed) if notify_ntfy is None else bool(notify_ntfy)
        local_on = ("local_vault" in parsed) if notify_local_vault is None else bool(notify_local_vault)
    else:
        gcal_on = bool(notify_gcal) if notify_gcal is not None else False
        ntfy_on = True if notify_ntfy is None else bool(notify_ntfy)
        local_on = bool(notify_local_vault) if notify_local_vault is not None else False
        if gcal_on:
            parsed.append("gcal")
        if local_on:
            parsed.append("local_vault")
        if ntfy_on:
            parsed.append("ntfy")

    if gcal_on and "gcal" not in parsed:
        parsed.append("gcal")
    if not gcal_on and "gcal" in parsed:
        parsed = [c for c in parsed if c != "gcal"]
    if local_on and "local_vault" not in parsed:
        parsed.append("local_vault")
    if not local_on and "local_vault" in parsed:
        parsed = [c for c in parsed if c != "local_vault"]
    if ntfy_on and "ntfy" not in parsed:
        parsed.append("ntfy")
    if not ntfy_on and "ntfy" in parsed:
        parsed = [c for c in parsed if c != "ntfy"]

    return parsed, gcal_on, ntfy_on


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _iso_utc(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.astimezone().astimezone(timezone.utc)
    else:
        dt = dt.astimezone(timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_due_at(raw: Optional[str]) -> str:
    """Normalizes local or ISO due timestamps to UTC ISO-8601 (`YYYY-MM-DDTHH:MM:SSZ`)."""
    cleaned = (raw or "").strip()
    if not cleaned:
        return _iso_utc(_now_utc())
    try:
        dt = datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.astimezone()
        return _iso_utc(dt)
    except ValueError:
        for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M", "%Y-%m-%d"):
            try:
                dt = datetime.strptime(cleaned, fmt).astimezone()
                return _iso_utc(dt)
            except ValueError:
                continue
    return _iso_utc(_now_utc())


def load_or_create_hmac_secret(secret_path: str) -> bytes:
    """Loads or generates a 0600 32-byte HMAC secret for signed lock-screen reminder actions."""
    abs_path = os.path.abspath(secret_path)
    os.makedirs(os.path.dirname(abs_path), exist_ok=True)
    if os.path.isfile(abs_path):
        try:
            raw = open(abs_path, "r", encoding="utf-8").read().strip()
            if len(raw) >= 32:
                return raw.encode("utf-8")
        except OSError:
            pass
    secret_hex = secrets.token_hex(32)
    fd = os.open(abs_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(secret_hex + "\n")
    try:
        os.chmod(abs_path, 0o600)
    except OSError:
        pass
    return secret_hex.encode("utf-8")


class ReminderStore:
    """Thread-safe SQLite Focus Queue with HMAC-signed one-tap lock-screen action verification."""

    def __init__(self, db_path: str, *, hmac_secret_path: Optional[str] = None, alerts_log_path: Optional[str] = None):
        self.db_path = os.path.abspath(db_path)
        os.makedirs(os.path.dirname(self.db_path), exist_ok=True)
        sec_path = hmac_secret_path or os.path.join(os.path.dirname(self.db_path), ".reminder_hmac.secret")
        self.hmac_secret = load_or_create_hmac_secret(sec_path)
        self.alerts_log_path = alerts_log_path or os.path.join(os.path.dirname(self.db_path), "alerts.jsonl")
        self._lock = threading.RLock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=15.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        return conn

    def _init_db(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS reminders (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    contact_name TEXT NOT NULL DEFAULT '',
                    phone TEXT NOT NULL DEFAULT '',
                    due_at TEXT NOT NULL,
                    next_nag_at TEXT NOT NULL,
                    priority TEXT NOT NULL DEFAULT 'high',
                    assignee TEXT NOT NULL DEFAULT 'operator',
                    nag_interval_minutes INTEGER NOT NULL DEFAULT 15,
                    notes TEXT NOT NULL DEFAULT '',
                    source_key TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'PENDING',
                    escalation_count INTEGER NOT NULL DEFAULT 0,
                    last_notified_at TEXT,
                    closed_note TEXT NOT NULL DEFAULT '',
                    channels_json TEXT NOT NULL DEFAULT '["ntfy"]',
                    notify_gcal INTEGER NOT NULL DEFAULT 0,
                    notify_ntfy INTEGER NOT NULL DEFAULT 1,
                    gcal_account TEXT NOT NULL DEFAULT '',
                    gcal_calendar_id TEXT NOT NULL DEFAULT '',
                    gcal_event_id TEXT NOT NULL DEFAULT '',
                    gcal_html_link TEXT NOT NULL DEFAULT '',
                    gcal_reminders TEXT NOT NULL DEFAULT '30m:popup,30m:email,5m:popup',
                    notify_local_vault INTEGER NOT NULL DEFAULT 0,
                    local_vault_name TEXT NOT NULL DEFAULT '',
                    local_event_id TEXT NOT NULL DEFAULT '',
                    local_rel_path TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_reminders_status_nag ON reminders(status, next_nag_at);
                CREATE INDEX IF NOT EXISTS idx_reminders_source_key ON reminders(source_key);
                """
            )
            # Additive schema migration for existing Issue #60/#61 reminders.db files (Issue #61, #70)
            existing_cols = {row["name"] for row in conn.execute("PRAGMA table_info(reminders)").fetchall()}
            migrations = [
                ("channels_json", "TEXT NOT NULL DEFAULT '[\"ntfy\"]'"),
                ("notify_gcal", "INTEGER NOT NULL DEFAULT 0"),
                ("notify_ntfy", "INTEGER NOT NULL DEFAULT 1"),
                ("gcal_account", "TEXT NOT NULL DEFAULT ''"),
                ("gcal_calendar_id", "TEXT NOT NULL DEFAULT ''"),
                ("gcal_event_id", "TEXT NOT NULL DEFAULT ''"),
                ("gcal_html_link", "TEXT NOT NULL DEFAULT ''"),
                ("gcal_reminders", "TEXT NOT NULL DEFAULT '30m:popup,30m:email,5m:popup'"),
                ("notify_local_vault", "INTEGER NOT NULL DEFAULT 0"),
                ("local_vault_name", "TEXT NOT NULL DEFAULT ''"),
                ("local_event_id", "TEXT NOT NULL DEFAULT ''"),
                ("local_rel_path", "TEXT NOT NULL DEFAULT ''"),
            ]
            for col_name, col_def in migrations:
                if col_name not in existing_cols:
                    conn.execute(f"ALTER TABLE reminders ADD COLUMN {col_name} {col_def}")
            conn.commit()
            try:
                os.chmod(self.db_path, 0o600)
            except OSError:
                pass

    @staticmethod
    def _row_to_dict(row: Any) -> Dict[str, Any]:
        d = dict(row)
        d["notify_gcal"] = bool(d.get("notify_gcal", 0))
        d["notify_ntfy"] = bool(d.get("notify_ntfy", 1))
        d["notify_local_vault"] = bool(d.get("notify_local_vault", 0))
        raw_ch = d.get("channels_json") or ""
        try:
            parsed_ch = json.loads(raw_ch) if raw_ch else []
            if not isinstance(parsed_ch, list):
                parsed_ch = []
        except Exception:
            parsed_ch = []
        if not parsed_ch:
            if d["notify_gcal"]:
                parsed_ch.append("gcal")
            if d["notify_local_vault"]:
                parsed_ch.append("local_vault")
            if d["notify_ntfy"]:
                parsed_ch.append("ntfy")
        d["channels"] = parsed_ch
        return d

    def create_reminder(
        self,
        *,
        title: str,
        contact_name: str = "",
        phone: str = "",
        due_at: Optional[str] = None,
        priority: str = "high",
        assignee: str = "operator",
        nag_interval_minutes: int = 15,
        notes: str = "",
        source_key: str = "",
        channels: Any = None,
        notify_gcal: Optional[bool] = None,
        notify_ntfy: Optional[bool] = None,
        notify_local_vault: Optional[bool] = None,
        gcal_account: str = "",
        gcal_calendar_id: str = "",
        gcal_reminders: str = DEFAULT_GCAL_REMINDERS,
        local_vault_name: str = "",
    ) -> Dict[str, Any]:
        clean_title = (title or "").strip()
        if not clean_title:
            raise ValueError("Reminder 'title' is required.")
        prio = (priority or "high").strip().lower()
        if prio not in VALID_PRIORITIES:
            prio = "high"
        interval = max(5, min(int(nag_interval_minutes or 15), 240))
        due_iso = _parse_due_at(due_at)
        now_iso = _iso_utc(_now_utc())
        ch_list, gcal_on, ntfy_on = normalize_reminder_channels(
            channels=channels,
            notify_gcal=notify_gcal,
            notify_ntfy=notify_ntfy,
            notify_local_vault=notify_local_vault,
        )
        local_on = "local_vault" in ch_list
        gcal_rems = (gcal_reminders or DEFAULT_GCAL_REMINDERS).strip() or DEFAULT_GCAL_REMINDERS

        with self._lock, self._connect() as conn:
            if source_key:
                existing = conn.execute(
                    "SELECT * FROM reminders WHERE source_key = ? LIMIT 1",
                    (source_key,),
                ).fetchone()
                if existing:
                    return self._row_to_dict(existing)
            cur = conn.execute(
                """
                INSERT INTO reminders(
                    title, contact_name, phone, due_at, next_nag_at, priority, assignee,
                    nag_interval_minutes, notes, source_key, status, escalation_count,
                    channels_json, notify_gcal, notify_ntfy, gcal_account, gcal_calendar_id, gcal_reminders,
                    notify_local_vault, local_vault_name,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'PENDING', 0, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    clean_title,
                    (contact_name or "").strip(),
                    (phone or "").strip(),
                    due_iso,
                    due_iso,
                    prio,
                    (assignee or "operator").strip().lower() or "operator",
                    interval,
                    (notes or "").strip(),
                    (source_key or "").strip(),
                    json.dumps(ch_list),
                    1 if gcal_on else 0,
                    1 if ntfy_on else 0,
                    (gcal_account or "").strip(),
                    (gcal_calendar_id or "").strip(),
                    gcal_rems,
                    1 if local_on else 0,
                    (local_vault_name or "").strip(),
                    now_iso,
                    now_iso,
                ),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM reminders WHERE id = ?", (cur.lastrowid,)).fetchone()
            return self._row_to_dict(row)

    def link_local_vault_event(
        self,
        reminder_id: int,
        *,
        local_vault_name: str = "",
        local_event_id: str = "",
        local_rel_path: str = "",
    ) -> Optional[Dict[str, Any]]:
        now_iso = _iso_utc(_now_utc())
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                """
                UPDATE reminders
                SET local_vault_name = ?, local_event_id = ?, local_rel_path = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    (local_vault_name or "").strip(),
                    (local_event_id or "").strip(),
                    (local_rel_path or "").strip(),
                    now_iso,
                    int(reminder_id),
                ),
            )
            conn.commit()
            if cur.rowcount == 0:
                return None
            return self._row_to_dict(conn.execute("SELECT * FROM reminders WHERE id = ?", (int(reminder_id),)).fetchone())

    def link_gcal_event(
        self,
        reminder_id: int,
        *,
        gcal_account: str = "",
        gcal_calendar_id: str = "",
        gcal_event_id: str = "",
        gcal_html_link: str = "",
    ) -> Optional[Dict[str, Any]]:
        now_iso = _iso_utc(_now_utc())
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                """
                UPDATE reminders
                SET gcal_account = ?, gcal_calendar_id = ?, gcal_event_id = ?, gcal_html_link = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    (gcal_account or "").strip(),
                    (gcal_calendar_id or "").strip(),
                    (gcal_event_id or "").strip(),
                    (gcal_html_link or "").strip(),
                    now_iso,
                    int(reminder_id),
                ),
            )
            conn.commit()
            if cur.rowcount == 0:
                return None
            return self._row_to_dict(conn.execute("SELECT * FROM reminders WHERE id = ?", (int(reminder_id),)).fetchone())

    def get_reminder(self, reminder_id: int) -> Optional[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM reminders WHERE id = ?", (int(reminder_id),)).fetchone()
            return self._row_to_dict(row) if row else None

    def list_reminders(
        self,
        *,
        assignee: Optional[str] = None,
        include_closed: bool = False,
        limit: int = 100,
    ) -> List[Dict[str, Any]]:
        clauses = []
        params: List[Any] = []
        if not include_closed:
            clauses.append("status NOT IN ('DONE', 'DISMISSED_WITH_NOTE')")
        if assignee and assignee.strip():
            a_low = assignee.strip().lower()
            clauses.append("(lower(assignee) = ? OR lower(assignee) = 'both' OR lower(assignee) = 'all')")
            params.append(a_low)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT * FROM reminders {where} ORDER BY CASE priority WHEN 'urgent' THEN 0 WHEN 'high' THEN 1 ELSE 2 END, next_nag_at ASC LIMIT ?"
        params.append(max(1, min(int(limit), 500)))
        with self._lock, self._connect() as conn:
            return [self._row_to_dict(r) for r in conn.execute(sql, params).fetchall()]

    def mark_done(self, reminder_id: int, *, note: str = "") -> Optional[Dict[str, Any]]:
        now_iso = _iso_utc(_now_utc())
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "UPDATE reminders SET status = 'DONE', closed_note = ?, updated_at = ? WHERE id = ?",
                ((note or "").strip(), now_iso, int(reminder_id)),
            )
            conn.commit()
            if cur.rowcount == 0:
                return None
            return self._row_to_dict(conn.execute("SELECT * FROM reminders WHERE id = ?", (int(reminder_id),)).fetchone())

    def dismiss(self, reminder_id: int, *, note: str = "") -> Optional[Dict[str, Any]]:
        now_iso = _iso_utc(_now_utc())
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "UPDATE reminders SET status = 'DISMISSED_WITH_NOTE', closed_note = ?, updated_at = ? WHERE id = ?",
                ((note or "Dismissed").strip(), now_iso, int(reminder_id)),
            )
            conn.commit()
            if cur.rowcount == 0:
                return None
            return self._row_to_dict(conn.execute("SELECT * FROM reminders WHERE id = ?", (int(reminder_id),)).fetchone())

    def snooze(self, reminder_id: int, *, minutes: int = 15, now: Optional[datetime] = None) -> Optional[Dict[str, Any]]:
        mins = max(1, min(int(minutes or 15), 1440))
        ref_now = now or _now_utc()
        next_iso = _iso_utc(ref_now + timedelta(minutes=mins))
        now_iso = _iso_utc(ref_now)
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                """
                UPDATE reminders
                SET status = 'SNOOZED', next_nag_at = ?, escalation_count = 0, updated_at = ?
                WHERE id = ? AND status NOT IN ('DONE', 'DISMISSED_WITH_NOTE')
                """,
                (next_iso, now_iso, int(reminder_id)),
            )
            conn.commit()
            if cur.rowcount == 0:
                return None
            return self._row_to_dict(conn.execute("SELECT * FROM reminders WHERE id = ?", (int(reminder_id),)).fetchone())

    def mint_action_token(self, reminder_id: int, action: str, *, ttl_seconds: int = 86400) -> str:
        if action not in VALID_SIGNED_ACTIONS:
            raise ValueError(f"Unsupported signed action '{action}'.")
        payload = {"id": int(reminder_id), "act": action, "exp": int(time.time()) + int(ttl_seconds)}
        body_b64 = base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode("utf-8")).decode("ascii").rstrip("=")
        sig = hmac.new(self.hmac_secret, body_b64.encode("ascii"), hashlib.sha256).hexdigest()
        return f"{body_b64}.{sig}"

    def execute_signed_action(self, token: str) -> Tuple[int, Dict[str, Any]]:
        raw = (token or "").strip()
        if "." not in raw:
            return 400, {"ok": False, "error": "Malformed action token."}
        body_b64, supplied_sig = raw.split(".", 1)
        expected_sig = hmac.new(self.hmac_secret, body_b64.encode("ascii"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(supplied_sig, expected_sig):
            return 403, {"ok": False, "error": "Invalid action token signature."}
        try:
            padded = body_b64 + "=" * (-len(body_b64) % 4)
            payload = json.loads(base64.urlsafe_b64decode(padded).decode("utf-8"))
        except Exception:
            return 400, {"ok": False, "error": "Corrupt action token payload."}
        if int(payload.get("exp") or 0) < int(time.time()):
            return 403, {"ok": False, "error": "Action token expired."}

        rem_id = int(payload.get("id") or 0)
        act = str(payload.get("act") or "")
        if act == "done":
            res = self.mark_done(rem_id, note="Completed via lock-screen tap")
        elif act == "snooze_15m":
            res = self.snooze(rem_id, minutes=15)
        elif act == "snooze_60m":
            res = self.snooze(rem_id, minutes=60)
        elif act == "dismiss":
            res = self.dismiss(rem_id, note="Dismissed via lock-screen tap")
        else:
            return 400, {"ok": False, "error": f"Unknown signed action '{act}'."}

        if res is None:
            return 404, {"ok": False, "error": f"Reminder {rem_id} not found or already closed."}
        return 200, {"ok": True, "action": act, "reminder": res}

    def tick_due_reminders(
        self,
        *,
        now: Optional[datetime] = None,
        public_base_url: str = "",
        delivery_fn: Optional[Callable[[Dict[str, Any]], Any]] = None,
    ) -> List[Dict[str, Any]]:
        """Advances due/overdue reminders (`PENDING -> NOTIFIED -> ESCALATED`) and dispatches alerts."""
        ref_now = now or _now_utc()
        now_iso = _iso_utc(ref_now)
        fired: List[Dict[str, Any]] = []

        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM reminders
                WHERE status IN ('PENDING', 'NOTIFIED', 'SNOOZED', 'ESCALATED')
                  AND next_nag_at <= ?
                ORDER BY next_nag_at ASC
                """,
                (now_iso,),
            ).fetchall()

            for row in rows:
                r = self._row_to_dict(row)
                new_esc = int(r["escalation_count"] or 0) + 1
                new_status = "ESCALATED" if new_esc >= 2 else "NOTIFIED"
                interval_m = max(5, int(r["nag_interval_minutes"] or 15))
                next_nag = _iso_utc(ref_now + timedelta(minutes=interval_m))

                conn.execute(
                    """
                    UPDATE reminders
                    SET status = ?, escalation_count = ?, last_notified_at = ?, next_nag_at = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (new_status, new_esc, now_iso, next_nag, now_iso, r["id"]),
                )
                r["status"] = new_status
                r["escalation_count"] = new_esc
                r["last_notified_at"] = now_iso
                r["next_nag_at"] = next_nag

                action_tokens = {
                    act: self.mint_action_token(r["id"], act)
                    for act in ("done", "snooze_15m", "snooze_60m")
                }
                base = (public_base_url or "").strip().rstrip("/")
                action_urls = (
                    {
                        act: f"{base}/api/reminders/action?token={urllib.parse.quote(tok, safe='')}"
                        for act, tok in action_tokens.items()
                    }
                    if base
                    else {}
                )
                alert = {
                    "reminder_id": r["id"],
                    "title": r["title"],
                    "contact_name": r["contact_name"],
                    "phone": r["phone"],
                    "priority": r["priority"],
                    "assignee": r["assignee"],
                    "status": new_status,
                    "escalation_count": new_esc,
                    "fired_at": now_iso,
                    "notes": r["notes"],
                    "channels": r["channels"],
                    "notify_gcal": r["notify_gcal"],
                    "notify_ntfy": r["notify_ntfy"],
                    "gcal_event_id": r.get("gcal_event_id") or "",
                    "ntfy_dispatched": False,
                    "action_tokens": action_tokens,
                    "action_urls": action_urls,
                }
                fired.append(alert)
            conn.commit()

        for alert in fired:
            if delivery_fn is not None and alert.get("notify_ntfy", True):
                try:
                    delivery_fn(alert)
                    alert["ntfy_dispatched"] = True
                except Exception:
                    pass
            self._append_alert_log(alert)
        return fired

    def _append_alert_log(self, alert: Dict[str, Any]) -> None:
        try:
            os.makedirs(os.path.dirname(self.alerts_log_path), exist_ok=True)
            safe = {k: v for k, v in alert.items() if k not in ("action_tokens", "action_urls")}
            with open(self.alerts_log_path, "a", encoding="utf-8") as af:
                af.write(json.dumps(safe, ensure_ascii=False) + "\n")
        except OSError:
            pass

    def seed_from_signals(self, signals: List[Dict[str, Any]], *, default_assignee: str = "operator") -> Dict[str, Any]:
        """Idempotently inserts flagged business signals into the Focus Queue (deduped by source_key)."""
        created: List[Dict[str, Any]] = []
        skipped = 0
        for sig in signals or []:
            key_blob = f"{sig.get('source','')}|{sig.get('date','')}|{sig.get('time','')}|{str(sig.get('summary',''))[:80]}"
            skey = "sig_" + hashlib.sha256(key_blob.encode("utf-8")).hexdigest()[:16]
            existing_before = self._has_source_key(skey)
            if existing_before:
                skipped += 1
                continue
            label = str(sig.get("signal") or "ACTION")
            actor = str(sig.get("actor") or sig.get("kind") or "Contact")
            summary = str(sig.get("summary") or "").strip()
            prio = "urgent" if label == "RESCHEDULE / SCHEDULE" else ("high" if label == "HIGH-VALUE LEAD" else "normal")
            rem = self.create_reminder(
                title=f"[{label}] {actor}: {summary[:110]}",
                contact_name=actor,
                priority=prio,
                assignee=default_assignee,
                notes=f"Source: {sig.get('source')} {sig.get('date')} {sig.get('time')}\n{sig.get('details', '')[:300]}".strip(),
                source_key=skey,
            )
            created.append(rem)
        return {"created_count": len(created), "skipped_count": skipped, "created": created}

    def _has_source_key(self, source_key: str) -> bool:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT 1 FROM reminders WHERE source_key = ? LIMIT 1", (source_key,)).fetchone()
            return row is not None


def build_ntfy_delivery_sink(
    topic_url: str,
    *,
    bearer_token: str = "",
    http_session_factory: Optional[Callable[[], requests.Session]] = None,
) -> Callable[[Dict[str, Any]], bool]:
    """Builds a mobile push delivery sink targeting `ntfy` with Bypass-DND priority & one-tap actions."""
    clean_url = (topic_url or "").strip()

    def _deliver(alert: Dict[str, Any]) -> bool:
        if not clean_url:
            return False
        prio_map = {"normal": "3", "high": "4", "urgent": "5"}
        ntfy_prio = "5" if alert.get("status") == "ESCALATED" else prio_map.get(str(alert.get("priority")), "4")
        title_prefix = "ESCALATED: " if alert.get("status") == "ESCALATED" else ""
        headers: Dict[str, str] = {
            "Title": f"{title_prefix}{alert.get('title', 'A.I.M. Reminder')}"[:180],
            "Priority": ntfy_prio,
            "Tags": "rotating_light" if ntfy_prio == "5" else "bell",
        }
        if bearer_token:
            headers["Authorization"] = f"Bearer {bearer_token}"

        urls = alert.get("action_urls") or {}
        actions: List[str] = []
        if urls.get("done"):
            actions.append(f"http, Done, {urls['done']}, method=POST")
        if urls.get("snooze_15m"):
            actions.append(f"http, Snooze 15m, {urls['snooze_15m']}, method=POST")
        if urls.get("snooze_60m"):
            actions.append(f"http, Snooze 1h, {urls['snooze_60m']}, method=POST")
        if actions:
            headers["Actions"] = "; ".join(actions)

        body_lines = [
            f"Assignee: {alert.get('assignee', 'operator')} | Status: {alert.get('status')}",
        ]
        if alert.get("contact_name") or alert.get("phone"):
            body_lines.append(f"Contact: {alert.get('contact_name', '')} {alert.get('phone', '')}".strip())
        if alert.get("notes"):
            body_lines.append(str(alert["notes"])[:320])

        sess = http_session_factory() if http_session_factory else requests
        resp = sess.post(clean_url, data="\n".join(body_lines).encode("utf-8"), headers=headers, timeout=8)
        resp.raise_for_status()
        return True

    return _deliver


class ReminderWatchdog:
    """Zero-LLM background daemon thread checking due reminders every `interval_seconds`."""

    def __init__(
        self,
        store: ReminderStore,
        *,
        interval_seconds: int = DEFAULT_WATCHDOG_INTERVAL_S,
        public_base_url: str = "",
        delivery_fn: Optional[Callable[[Dict[str, Any]], Any]] = None,
    ):
        self.store = store
        self.interval_seconds = max(5, int(interval_seconds or DEFAULT_WATCHDOG_INTERVAL_S))
        self.public_base_url = public_base_url
        self.delivery_fn = delivery_fn
        self._stop_ev = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_ev.clear()
        self._thread = threading.Thread(target=self._loop, name="aim-reminder-watchdog", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_ev.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)

    def _loop(self) -> None:
        while not self._stop_ev.wait(self.interval_seconds):
            try:
                self.store.tick_due_reminders(
                    public_base_url=self.public_base_url,
                    delivery_fn=self.delivery_fn,
                )
            except Exception:
                continue
