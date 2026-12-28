#!/usr/bin/env python3
"""
A.I.M. Calendar — Standalone Emerald Matrix Local Web UI & Plugin API (Issue #40)

Zero-extra-dependency (Python stdlib ThreadingHTTPServer) local dashboard & JSON API:
  - Binds safely to `127.0.0.1:8766` by default (WSL2 mirrors localhost to Windows 11).
  - Exposes live endpoints for Sources/Clusters, Chronological Daily Timeline,
    Multimodal/LanceDB Search, Bi-Directional Google Calendar CRUD & Reminders,
    and Modular Onboarding Wizard Status/Schema.
  - Ready for standalone use AND automatic mounting inside `aim-connect` via `aim-plugin.json`.
"""

import argparse
import glob
import json
import mimetypes
import os
import re
import sys
import urllib.parse
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Dict, List, Optional, Tuple

import requests

_REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from core.gcal_client import (
    create_event,
    delete_event,
    list_events,
    load_gcal_accounts_from_env,
    load_gcal_config_from_env,
    resolve_gcal_access_token,
    update_event,
)
from core.ingest_email import _parse_csv_list, load_dotenv_into_dict
from core.ingest_to_lancedb import parse_daily_note
from core.onboard import collect_status, load_user_guide
from core.wizards import get_wizard, list_wizards
from core.wizards.base import build_tool_schema
from core.wizards.env_store import EnvStore

DEFAULT_UI_HOST = "127.0.0.1"
DEFAULT_UI_PORT = 8766
DATE_FILE_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})\.md$")
ENTRY_HEADER_RE = re.compile(
    r"^(?:-\s+)+(?:\*\*\[(?P<time>[^\]]+)\]\s*(?P<kind>[^*]+?)\*\*)\s*(?:\((?P<actor>[^)]*)\))?\s*(?:[:—-]\s*)?(?P<rest>.*)$"
)
MEDIA_REF_RE = re.compile(r"\(\.\./media/([^)]+)\)")


def _safe_count_files(directory: str, suffix: object = "") -> int:
    if not directory or not os.path.isdir(directory):
        return 0
    try:
        if not suffix:
            return sum(1 for e in os.scandir(directory) if e.is_file() and not e.name.startswith("."))
        return sum(1 for e in os.scandir(directory) if e.is_file() and e.name.lower().endswith(suffix))
    except OSError:
        return 0


def _classify_entry_type(kind_label: str) -> str:
    low = (kind_label or "").lower()
    if "google calendar" in low or "calendar" in low:
        return "gcal"
    if "email" in low:
        return "email"
    if "call" in low or "transcript" in low or "diarized" in low or "memo" in low:
        return "call"
    if "mms" in low:
        return "mms"
    if "text" in low or "sms" in low or "rcs" in low:
        return "sms"
    return "note"


def parse_timeline_entries(filepath: str, source_id: str) -> List[Dict[str, Any]]:
    """Parses a Daily Note markdown file into structured timeline event dicts for the UI."""
    _, raw_blocks = parse_daily_note(filepath)
    parsed: List[Dict[str, Any]] = []
    for idx, block in enumerate(raw_blocks):
        lines = block.splitlines()
        if not lines:
            continue
        first = lines[0].strip()
        body_lines = [ln.strip().lstrip(">").strip() for ln in lines[1:] if ln.strip()]
        media_files: List[str] = []
        clean_body: List[str] = []
        for bl in body_lines:
            found = MEDIA_REF_RE.findall(bl)
            if found:
                for mf in found:
                    mf_clean = os.path.basename(mf)
                    if mf_clean not in media_files:
                        media_files.append(mf_clean)
                # Keep visual context lines, skip raw markdown image syntax lines
                if not bl.startswith("![") and not bl.startswith("[MMS") and not bl.startswith("[Document"):
                    clean_body.append(bl)
            else:
                clean_body.append(bl)

        m = ENTRY_HEADER_RE.match(first)
        if m:
            time_str = m.group("time").strip()
            kind_str = m.group("kind").strip()
            actor = (m.group("actor") or "").strip()
            rest = (m.group("rest") or "").strip()
        else:
            time_str = ""
            kind_str = "Entry"
            actor = ""
            rest = first.lstrip("- ").strip()

        etype = _classify_entry_type(kind_str)
        parsed.append(
            {
                "id": f"{source_id}:{os.path.basename(filepath)}:{idx}",
                "time": time_str,
                "kind": kind_str,
                "type": etype,
                "actor": actor,
                "summary": rest,
                "details": "\n".join(clean_body),
                "media": [
                    f"/api/media/{urllib.parse.quote(source_id, safe='')}/{urllib.parse.quote(mf, safe='')}"
                    for mf in media_files
                ],
            }
        )
    return parsed


class WebUIContext:
    """Encapsulates workspace paths and injectable dependencies for core/web_ui.py."""

    def __init__(
        self,
        repo_root: str = _REPO_ROOT,
        *,
        env_path: Optional[str] = None,
        static_html_path: Optional[str] = None,
        http_session_factory: Optional[Callable[[], requests.Session]] = None,
        token_resolver: Optional[Callable[[Optional[str], Optional[Dict[str, str]]], str]] = None,
        wizard_resolver: Optional[Callable[[str], Any]] = None,
    ):
        self.repo_root = os.path.abspath(repo_root)
        self.env_path = os.path.abspath(env_path) if env_path else os.path.join(self.repo_root, ".env")
        self.static_html_path = (
            os.path.abspath(static_html_path)
            if static_html_path
            else os.path.join(os.path.dirname(os.path.abspath(__file__)), "web", "index.html")
        )
        self.plugin_manifest_path = os.path.join(self.repo_root, "aim-plugin.json")
        self.http_session_factory = http_session_factory
        self.token_resolver = token_resolver or resolve_gcal_access_token
        self.wizard_resolver = wizard_resolver or get_wizard

    def get_user_guide(self) -> Dict[str, Any]:
        """Loads canonical docs/USER_GUIDE.md for the in-app User's Guide viewer."""
        guide = load_user_guide(self.repo_root)
        if not guide.get("ok") and self.repo_root != _REPO_ROOT:
            guide = load_user_guide(_REPO_ROOT)
        return guide

    def run_wizard_action(self, module_id: str, mode: str, payload: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
        """Executes a WizardModule test/apply action using the shared CLI JSON contract."""
        mod = self.wizard_resolver(module_id)
        if mod is None:
            return 404, {
                "ok": False,
                "error": f"Unknown wizard module '{module_id}'.",
                "available_modules": [w.id for w in list_wizards()],
            }
        env_store = self._env_store()
        if mode == "test":
            res = mod.test(payload or {}, env_store)
        elif mode == "apply":
            res = mod.apply(payload or {}, env_store)
        else:
            return 400, {"ok": False, "error": f"Unsupported wizard mode '{mode}'."}
        return (200 if res.get("ok") else 400), res

    def _env_store(self) -> EnvStore:
        return EnvStore(self.env_path)

    def _env_dict(self) -> Dict[str, str]:
        return self._env_store().load()

    def _http_session(self) -> Optional[requests.Session]:
        return self.http_session_factory() if self.http_session_factory else None

    def get_plugin_manifest(self) -> Dict[str, Any]:
        if os.path.isfile(self.plugin_manifest_path):
            try:
                with open(self.plugin_manifest_path, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception:
                pass
        return {"contract": "aim-ecosystem-plugin", "contract_version": "1.0", "id": "aim-calendar"}

    def discover_sources(self) -> List[Dict[str, Any]]:
        """Discovers all available Daily Notes vaults (primary, clusters, mailboxes, gcal)."""
        conv = os.path.join(self.repo_root, "conversations")
        sources: List[Dict[str, Any]] = []

        def _add_source(sid: str, kind: str, label: str, notes_dir: str, media_dir: str) -> None:
            if not os.path.isdir(notes_dir):
                return
            dates = sorted(
                m.group(1)
                for fn in os.listdir(notes_dir)
                for m in [DATE_FILE_RE.match(fn)]
                if m
            )
            sources.append(
                {
                    "id": sid,
                    "kind": kind,
                    "label": label,
                    "notes_dir": notes_dir,
                    "media_dir": media_dir,
                    "note_count": len(dates),
                    "earliest_date": dates[0] if dates else None,
                    "latest_date": dates[-1] if dates else None,
                }
            )

        _add_source(
            "primary",
            "primary",
            "Primary Business Exocortex (Calls + SMS/MMS + Merged)",
            os.path.join(conv, "daily_notes"),
            os.path.join(conv, "media"),
        )

        clusters_root = os.path.join(conv, "clusters")
        if os.path.isdir(clusters_root):
            for name in sorted(os.listdir(clusters_root)):
                cdir = os.path.join(clusters_root, name)
                if os.path.isdir(os.path.join(cdir, "daily_notes")):
                    _add_source(
                        f"cluster:{name}",
                        "cluster",
                        f"Cluster: {name}",
                        os.path.join(cdir, "daily_notes"),
                        os.path.join(cdir, "media"),
                    )

        mailboxes_root = os.path.join(conv, "mailboxes")
        if os.path.isdir(mailboxes_root):
            for name in sorted(os.listdir(mailboxes_root)):
                mdir = os.path.join(mailboxes_root, name)
                if os.path.isdir(os.path.join(mdir, "daily_notes")):
                    _add_source(
                        f"mailbox:{name}",
                        "mailbox",
                        f"Mailbox: {name}",
                        os.path.join(mdir, "daily_notes"),
                        os.path.join(mdir, "media"),
                    )

        gcal_root = os.path.join(conv, "gcal")
        if os.path.isdir(gcal_root):
            for name in sorted(os.listdir(gcal_root)):
                gdir = os.path.join(gcal_root, name)
                if os.path.isdir(os.path.join(gdir, "daily_notes")):
                    _add_source(
                        f"gcal:{name}",
                        "gcal",
                        f"Calendar: {name.replace('_', ' ')}",
                        os.path.join(gdir, "daily_notes"),
                        os.path.join(conv, "media"),
                    )

        return sources

    def _resolve_source(self, source_id: str) -> Optional[Dict[str, Any]]:
        sources = self.discover_sources()
        if not source_id:
            return sources[0] if sources else None
        for s in sources:
            if s["id"] == source_id:
                return s
        return None

    def _load_gcal_manifest(self) -> Dict[str, Dict[str, Any]]:
        gcal_manifest_path = os.path.join(self.repo_root, "conversations", "gcal_archive", ".gcal_sync_manifest.json")
        if os.path.isfile(gcal_manifest_path):
            try:
                with open(gcal_manifest_path, "r", encoding="utf-8") as mf:
                    cals = json.load(mf).get("calendars")
                    if isinstance(cals, dict):
                        return cals
            except Exception:
                pass
        return {}

    def get_overview(self) -> Dict[str, Any]:
        conv = os.path.join(self.repo_root, "conversations")
        sources = self.discover_sources()
        gcal_cals = self._load_gcal_manifest()

        # Deduplicate shared calendars (e.g. en.usa#holiday synced by multiple accounts under acct::cal_id)
        unique_cal_counts: Dict[str, int] = {}
        for k, v in gcal_cals.items():
            if not isinstance(v, dict):
                continue
            cid = str(v.get("calendar_id") or (k.split("::", 1)[1] if "::" in k else k))
            cnt = int(v.get("active_events") or 0)
            if cid not in unique_cal_counts or cnt > unique_cal_counts[cid]:
                unique_cal_counts[cid] = cnt

        gcal_total_events = sum(unique_cal_counts.values())
        gcal_unique_count = len(unique_cal_counts)
        email_archive_root = os.path.join(conv, "email_archive")
        email_archived_accounts = (
            sorted(d for d in os.listdir(email_archive_root) if os.path.isdir(os.path.join(email_archive_root, d)))
            if os.path.isdir(email_archive_root)
            else []
        )

        version_path = os.path.join(self.repo_root, "VERSION")
        version = "1.3.0"
        if os.path.isfile(version_path):
            try:
                with open(version_path, "r", encoding="utf-8") as vf:
                    version = vf.read().strip() or version
            except OSError:
                pass

        return {
            "version": version,
            "counts": {
                "daily_notes": _safe_count_files(os.path.join(conv, "daily_notes"), ".md"),
                "talker_audio": _safe_count_files(os.path.join(self.repo_root, "TalkerACR", "All"), (".amr", ".m4a", ".ogg", ".flac")),
                "draft_transcripts": _safe_count_files(conv, ".md"),
                "diarized_transcripts": _safe_count_files(os.path.join(self.repo_root, "conversations_diarized"), ".md"),
                "media_files": _safe_count_files(os.path.join(conv, "media")),
                "sources_total": len(sources),
                "clusters": sum(1 for s in sources if s["kind"] == "cluster"),
                "mailboxes": sum(1 for s in sources if s["kind"] == "mailbox"),
                "email_archived_accounts": email_archived_accounts,
                "gcal_calendars": gcal_unique_count,
                "gcal_active_events": gcal_total_events,
                "lancedb_ready": os.path.isdir(os.path.join(self.repo_root, "talker_cartridge.lance")),
            },
            "onboarding": collect_status(self._env_store()),
        }

    def get_timeline(
        self,
        source_id: str = "primary",
        date_str: Optional[str] = None,
        month_str: Optional[str] = None,
    ) -> Dict[str, Any]:
        src = self._resolve_source(source_id)
        if not src:
            return {"error": f"Unknown source '{source_id}'", "entries": [], "month_days": {}}

        notes_dir = src["notes_dir"]
        all_dates = sorted(
            m.group(1)
            for fn in os.listdir(notes_dir)
            for m in [DATE_FILE_RE.match(fn)]
            if m
        )

        selected_date = date_str if (date_str and re.fullmatch(r"\d{4}-\d{2}-\d{2}", date_str)) else None
        if not selected_date:
            today_str = datetime.now().strftime("%Y-%m-%d")
            if today_str in all_dates:
                selected_date = today_str
            elif all_dates:
                # Pick latest date <= today if present, otherwise latest available
                past_or_today = [d for d in all_dates if d <= today_str]
                selected_date = past_or_today[-1] if past_or_today else all_dates[-1]
            else:
                selected_date = today_str

        target_month = (
            month_str
            if (month_str and re.fullmatch(r"\d{4}-\d{2}", month_str))
            else selected_date[:7]
        )

        month_days: Dict[str, int] = {}
        for d in all_dates:
            if d.startswith(target_month):
                fpath = os.path.join(notes_dir, f"{d}.md")
                try:
                    # Lightweight entry counter by bullet markers
                    with open(fpath, "r", encoding="utf-8", errors="ignore") as f:
                        cnt = sum(1 for ln in f if ln.startswith("- **[") or ln.startswith("- - **["))
                    month_days[d] = max(1, cnt)
                except OSError:
                    month_days[d] = 1

        day_path = os.path.join(notes_dir, f"{selected_date}.md")
        entries = parse_timeline_entries(day_path, src["id"]) if os.path.isfile(day_path) else []

        return {
            "source": {k: v for k, v in src.items() if k not in ("notes_dir", "media_dir")},
            "date": selected_date,
            "month": target_month,
            "month_days": month_days,
            "total_dates": len(all_dates),
            "entries": entries,
        }

    def search_memories(
        self,
        query: str,
        *,
        source_id: Optional[str] = None,
        limit: int = 25,
    ) -> Dict[str, Any]:
        q = (query or "").strip()
        if not q:
            return {"query": "", "engine": "none", "results": []}

        cap = max(1, min(int(limit), 100))
        results: List[Dict[str, Any]] = []
        engine = "markdown_scan"

        # 1. Try fast LanceDB FTS when searching globally or primary
        db_path = os.path.join(self.repo_root, "talker_cartridge.lance")
        if (not source_id or source_id == "primary") and os.path.isdir(db_path):
            try:
                import lancedb

                db = lancedb.connect(db_path)
                tbl = db.open_table("fragments")
                df = tbl.search(q, query_type="fts").limit(cap).to_pandas()
                if not df.empty:
                    engine = "lancedb_fts"
                    for _, row in df.iterrows():
                        meta_raw = str(row.get("metadata") or "{}")
                        try:
                            meta = json.loads(meta_raw)
                        except Exception:
                            meta = {}
                        content = str(row.get("content") or "")
                        snippet = " ".join(content.split())
                        if len(snippet) > 340:
                            snippet = snippet[:337] + "..."
                        src_db = str(row.get("source_db") or "aim_memory")
                        sess_id = str(row.get("session_id") or "")
                        date_val = str(row.get("timestamp") or meta.get("date") or "")[:10]
                        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date_val):
                            m_d = re.search(r"(\d{4}-\d{2}-\d{2})", sess_id)
                            date_val = m_d.group(1) if m_d else ""
                        results.append(
                            {
                                "source": src_db if src_db != "aim_memory" else "primary",
                                "date": date_val,
                                "session_id": sess_id,
                                "type": str(row.get("type") or "fragment"),
                                "snippet": snippet,
                            }
                        )
            except Exception:
                results = []

        # 2. Fast targeted Daily Notes scan (for specific source/cluster/gcal or fallback)
        if not results or (source_id and source_id != "primary"):
            target_sources = (
                [s for s in [self._resolve_source(source_id)] if s]
                if source_id
                else self.discover_sources()
            )
            q_terms = [t.lower() for t in q.split() if t.strip()]
            seen_keys = set()
            for src in target_sources:
                if len(results) >= cap:
                    break
                notes_dir = src["notes_dir"]
                files = sorted(glob.glob(os.path.join(notes_dir, "*.md")), reverse=True)
                for fpath in files:
                    if len(results) >= cap:
                        break
                    try:
                        with open(fpath, "r", encoding="utf-8", errors="ignore") as tf:
                            text = tf.read()
                    except OSError:
                        continue
                    low = text.lower()
                    if not all(t in low for t in q_terms):
                        continue
                    day_str = os.path.basename(fpath).replace(".md", "")
                    for entry in parse_timeline_entries(fpath, src["id"]):
                        blob = f"{entry['actor']} {entry['summary']} {entry['details']}".lower()
                        if all(t in blob for t in q_terms):
                            dedup_k = (src["id"], day_str, entry["summary"][:80])
                            if dedup_k in seen_keys:
                                continue
                            seen_keys.add(dedup_k)
                            snippet = f"[{entry['time']}] {entry['kind']} ({entry['actor']}): {entry['summary']}"
                            if entry["details"]:
                                snippet += f" — {entry['details']}"
                            if len(snippet) > 340:
                                snippet = snippet[:337] + "..."
                            results.append(
                                {
                                    "source": src["id"],
                                    "date": day_str,
                                    "session_id": os.path.basename(fpath),
                                    "type": entry["type"],
                                    "snippet": snippet,
                                }
                            )
                            if len(results) >= cap:
                                break

        return {"query": q, "engine": engine, "count": len(results), "results": results}

    def list_gcal_accounts(self) -> List[Dict[str, Any]]:
        env = self._env_dict()
        accts = load_gcal_accounts_from_env(env)
        gcal_cals = self._load_gcal_manifest()

        def _lookup_cal_events(user: str, cal_id: str) -> int:
            acct_key = f"{user.strip().lower()}::{cal_id}" if user else cal_id
            entry = gcal_cals.get(acct_key) or gcal_cals.get(cal_id)
            if isinstance(entry, dict):
                return int(entry.get("active_events") or 0)
            return 0

        enriched: List[Dict[str, Any]] = []
        for a in accts:
            user = str(a.get("user") or "")
            primary_id = str(a.get("primary_calendar_id") or "primary")
            cids = list(a.get("calendar_ids") or [])
            primary_ev = _lookup_cal_events(user, primary_id)
            if primary_ev == 0 and primary_id == "primary" and user:
                primary_ev = _lookup_cal_events(user, user)
            total_ev = sum(_lookup_cal_events(user, cid) for cid in cids)
            enriched.append(
                {
                    "slot": a["slot"],
                    "user": user,
                    "primary_calendar_id": primary_id,
                    "calendar_ids": cids,
                    "merge_clusters": a["merge_clusters"],
                    "timezone": a["timezone"],
                    "has_token_file": bool(a.get("token_file") and os.path.isfile(str(a["token_file"]))),
                    "primary_active_events": primary_ev,
                    "total_active_events": total_ev,
                }
            )
        return enriched

    def get_default_gcal_account(self, accounts: Optional[List[Dict[str, Any]]] = None) -> Optional[str]:
        accts = accounts if accounts is not None else self.list_gcal_accounts()
        if not accts:
            return None
        best = max(
            accts,
            key=lambda a: (
                int(a.get("primary_active_events") or 0),
                int(a.get("total_active_events") or 0),
                -int(a.get("slot") or 999),
            ),
        )
        return str(best.get("user") or "") or None

    def gcal_list_events(
        self,
        *,
        account: Optional[str] = None,
        calendar_id: Optional[str] = None,
        days: int = 14,
        from_date: Optional[str] = None,
        to_date: Optional[str] = None,
        query: Optional[str] = None,
    ) -> Dict[str, Any]:
        env = self._env_dict()
        cfg = load_gcal_config_from_env(env, account=account)
        if not cfg.get("token_file") and not env.get("AIM_GOOGLE_ACCESS_TOKEN"):
            return {"configured": False, "account": None, "events": []}
        tok = self.token_resolver(cfg.get("token_file") or None, env)
        cal_id = calendar_id or cfg.get("primary_calendar_id") or "primary"

        if from_date:
            time_min = f"{from_date}T00:00:00Z"
            time_max = f"{to_date}T23:59:59Z" if to_date else None
        else:
            now_utc = datetime.now(timezone.utc)
            time_min = (now_utc - timedelta(hours=12)).isoformat()
            time_max = (now_utc + timedelta(days=max(1, int(days)))).isoformat()

        evs = list_events(
            tok,
            cal_id,
            time_min=time_min,
            time_max=time_max,
            query=query,
            max_results=100,
            http_session=self._http_session(),
        )
        return {
            "configured": True,
            "account": cfg.get("user") or account or "default",
            "calendar_id": cal_id,
            "timezone": cfg.get("timezone", "America/New_York"),
            "events": evs,
        }

    def gcal_create_event(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        env = self._env_dict()
        cfg = load_gcal_config_from_env(env, account=payload.get("account"))
        tok = self.token_resolver(cfg.get("token_file") or None, env)
        cal_id = str(payload.get("calendar_id") or cfg.get("primary_calendar_id") or "primary")
        attendees = payload.get("attendees")
        if isinstance(attendees, str):
            attendees = _parse_csv_list(attendees)
        return create_event(
            tok,
            cal_id,
            title=str(payload["title"]),
            start=str(payload["start"]),
            end=payload.get("end") or None,
            duration_minutes=int(payload.get("duration_minutes") or payload.get("duration") or 60),
            all_day=bool(payload.get("all_day")),
            location=str(payload.get("location") or ""),
            description=str(payload.get("description") or ""),
            attendees=attendees,
            reminders=payload.get("reminders"),
            timezone_str=str(payload.get("timezone") or cfg.get("timezone") or "America/New_York"),
            send_updates=str(payload.get("send_updates") or "none"),
            dry_run=bool(payload.get("dry_run")),
            http_session=self._http_session(),
        )

    def gcal_update_event(self, event_id: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        env = self._env_dict()
        cfg = load_gcal_config_from_env(env, account=payload.get("account"))
        tok = self.token_resolver(cfg.get("token_file") or None, env)
        cal_id = str(payload.get("calendar_id") or cfg.get("primary_calendar_id") or "primary")
        attendees = payload.get("attendees")
        if isinstance(attendees, str):
            attendees = _parse_csv_list(attendees)
        return update_event(
            tok,
            cal_id,
            event_id,
            title=payload.get("title"),
            start=payload.get("start"),
            end=payload.get("end"),
            all_day=bool(payload.get("all_day")),
            location=payload.get("location"),
            description=payload.get("description"),
            attendees=attendees,
            reminders=payload.get("reminders"),
            timezone_str=str(payload.get("timezone") or cfg.get("timezone") or "America/New_York"),
            send_updates=str(payload.get("send_updates") or "none"),
            dry_run=bool(payload.get("dry_run")),
            http_session=self._http_session(),
        )

    def gcal_delete_event(
        self,
        event_id: str,
        *,
        account: Optional[str] = None,
        calendar_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        env = self._env_dict()
        cfg = load_gcal_config_from_env(env, account=account)
        tok = self.token_resolver(cfg.get("token_file") or None, env)
        cal_id = calendar_id or cfg.get("primary_calendar_id") or "primary"
        delete_event(tok, cal_id, event_id, http_session=self._http_session())
        return {"deleted": True, "calendar_id": cal_id, "event_id": event_id}

    def resolve_media_path(self, source_id: str, filename: str) -> Optional[str]:
        safe_name = os.path.basename(filename)
        if not safe_name or safe_name != filename or safe_name.startswith("."):
            return None
        src = self._resolve_source(source_id)
        candidates = []
        if src and src.get("media_dir"):
            candidates.append(os.path.join(src["media_dir"], safe_name))
        candidates.append(os.path.join(self.repo_root, "conversations", "media", safe_name))
        for cand in candidates:
            real_cand = os.path.realpath(cand)
            if os.path.isfile(real_cand) and real_cand.startswith(os.path.realpath(self.repo_root)):
                return real_cand
        return None


def make_handler_class(ctx: WebUIContext):
    class AIMWebUIHandler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def _send_cors_headers(self) -> None:
            origin = self.headers.get("Origin", "")
            if origin.startswith("http://127.0.0.1:") or origin.startswith("http://localhost:"):
                self.send_header("Access-Control-Allow-Origin", origin)
                self.send_header("Access-Control-Allow-Methods", "GET, POST, PATCH, DELETE, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "Content-Type")

        def _send_json(self, status: int, payload: Any) -> None:
            raw = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self._send_cors_headers()
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _read_json_body(self) -> Dict[str, Any]:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0:
                return {}
            if length > 2 * 1024 * 1024:
                raise ValueError("Request body exceeds 2 MB limit.")
            raw = self.rfile.read(length).decode("utf-8")
            data = json.loads(raw)
            if not isinstance(data, dict):
                raise ValueError("JSON body must be an object.")
            return data

        def do_OPTIONS(self):
            self.send_response(204)
            self._send_cors_headers()
            self.end_headers()

        def do_GET(self):
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            qs = urllib.parse.parse_qs(parsed.query)

            try:
                if path in ("/", "/index.html"):
                    if not os.path.isfile(ctx.static_html_path):
                        self._send_json(404, {"error": "UI index.html not found"})
                        return
                    with open(ctx.static_html_path, "rb") as f:
                        body = f.read()
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return

                if path in ("/icon.svg", "/favicon.svg"):
                    asset_path = os.path.join(os.path.dirname(ctx.static_html_path), path.lstrip("/"))
                    if not os.path.isfile(asset_path):
                        self._send_json(404, {"error": "Asset not found"})
                        return
                    with open(asset_path, "rb") as af:
                        body = af.read()
                    self.send_response(200)
                    self.send_header("Content-Type", "image/svg+xml; charset=utf-8")
                    self.send_header("Cache-Control", "public, max-age=3600")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return

                if path == "/api/health":
                    self._send_json(200, {"status": "ok", "service": "aim-calendar-ui", "version": "1.4.0"})
                    return

                if path == "/api/docs/user-guide":
                    guide = ctx.get_user_guide()
                    self._send_json(200 if guide.get("ok") else 404, guide)
                    return

                if path == "/api/plugin":
                    self._send_json(200, ctx.get_plugin_manifest())
                    return

                if path == "/api/overview":
                    self._send_json(200, ctx.get_overview())
                    return

                if path == "/api/sources":
                    srcs = [
                        {k: v for k, v in s.items() if k not in ("notes_dir", "media_dir")}
                        for s in ctx.discover_sources()
                    ]
                    self._send_json(200, {"sources": srcs})
                    return

                if path == "/api/timeline":
                    source_id = (qs.get("source") or ["primary"])[0]
                    date_str = (qs.get("date") or [None])[0]
                    month_str = (qs.get("month") or [None])[0]
                    self._send_json(200, ctx.get_timeline(source_id=source_id, date_str=date_str, month_str=month_str))
                    return

                if path == "/api/search":
                    q = (qs.get("q") or [""])[0]
                    src_id = (qs.get("source") or [None])[0] or None
                    limit = int((qs.get("limit") or ["25"])[0])
                    self._send_json(200, ctx.search_memories(q, source_id=src_id, limit=limit))
                    return

                if path == "/api/gcal/accounts":
                    accts = ctx.list_gcal_accounts()
                    self._send_json(200, {"accounts": accts, "default_account": ctx.get_default_gcal_account(accts)})
                    return

                if path == "/api/gcal/events":
                    acct = (qs.get("account") or [None])[0]
                    cal_id = (qs.get("calendar_id") or [None])[0]
                    days = int((qs.get("days") or ["14"])[0])
                    from_d = (qs.get("from") or [None])[0]
                    to_d = (qs.get("to") or [None])[0]
                    q = (qs.get("q") or [None])[0]
                    self._send_json(
                        200,
                        ctx.gcal_list_events(
                            account=acct,
                            calendar_id=cal_id,
                            days=days,
                            from_date=from_d,
                            to_date=to_d,
                            query=q,
                        ),
                    )
                    return

                if path == "/api/onboard/status":
                    self._send_json(200, collect_status(ctx._env_store()))
                    return

                if path == "/api/onboard/schema":
                    env_store = ctx._env_store()
                    self._send_json(
                        200,
                        build_tool_schema(
                            tool_id="aim-calendar",
                            tool_name="A.I.M. Calendar",
                            entrypoint="core/onboard.py",
                            modules=list_wizards(),
                            env_store=env_store,
                        ),
                    )
                    return

                if path.startswith("/api/media/"):
                    parts = path[len("/api/media/"):].split("/", 1)
                    if len(parts) != 2:
                        self._send_json(400, {"error": "Invalid media path"})
                        return
                    src_id = urllib.parse.unquote(parts[0])
                    fname = urllib.parse.unquote(parts[1])
                    fpath = ctx.resolve_media_path(src_id, fname)
                    if not fpath:
                        self._send_json(404, {"error": "Media file not found"})
                        return
                    ctype, _ = mimetypes.guess_type(fpath)
                    with open(fpath, "rb") as mf:
                        data = mf.read()
                    self.send_response(200)
                    self.send_header("Content-Type", ctype or "application/octet-stream")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return

                self._send_json(404, {"error": f"Not found: {path}"})
            except Exception as exc:
                self._send_json(500, {"error": str(exc)})

        def do_POST(self):
            parsed = urllib.parse.urlparse(self.path)
            try:
                if parsed.path == "/api/gcal/events":
                    payload = self._read_json_body()
                    if not payload.get("title") or not payload.get("start"):
                        self._send_json(400, {"error": "Both 'title' and 'start' are required."})
                        return
                    ev = ctx.gcal_create_event(payload)
                    self._send_json(201, ev)
                    return
                m_onboard = re.match(r"^/api/onboard/([a-zA-Z0-9_-]+)/(test|apply)$", parsed.path)
                if m_onboard:
                    mod_id, mode = m_onboard.group(1), m_onboard.group(2)
                    payload = self._read_json_body()
                    status_code, res = ctx.run_wizard_action(mod_id, mode, payload)
                    self._send_json(status_code, res)
                    return
                self._send_json(404, {"error": f"Not found: {parsed.path}"})
            except ValueError as exc:
                self._send_json(400, {"error": str(exc)})
            except Exception as exc:
                self._send_json(500, {"error": str(exc)})

        def do_PATCH(self):
            parsed = urllib.parse.urlparse(self.path)
            try:
                if parsed.path.startswith("/api/gcal/events/"):
                    ev_id = urllib.parse.unquote(parsed.path[len("/api/gcal/events/"):])
                    payload = self._read_json_body()
                    ev = ctx.gcal_update_event(ev_id, payload)
                    self._send_json(200, ev)
                    return
                self._send_json(404, {"error": f"Not found: {parsed.path}"})
            except ValueError as exc:
                self._send_json(400, {"error": str(exc)})
            except Exception as exc:
                self._send_json(500, {"error": str(exc)})

        def do_DELETE(self):
            parsed = urllib.parse.urlparse(self.path)
            qs = urllib.parse.parse_qs(parsed.query)
            try:
                if parsed.path.startswith("/api/gcal/events/"):
                    ev_id = urllib.parse.unquote(parsed.path[len("/api/gcal/events/"):])
                    acct = (qs.get("account") or [None])[0]
                    cal_id = (qs.get("calendar_id") or [None])[0]
                    res = ctx.gcal_delete_event(ev_id, account=acct, calendar_id=cal_id)
                    self._send_json(200, res)
                    return
                self._send_json(404, {"error": f"Not found: {parsed.path}"})
            except Exception as exc:
                self._send_json(500, {"error": str(exc)})

    return AIMWebUIHandler


def create_server(
    host: str = DEFAULT_UI_HOST,
    port: int = DEFAULT_UI_PORT,
    ctx: Optional[WebUIContext] = None,
) -> ThreadingHTTPServer:
    context = ctx or WebUIContext()
    handler_cls = make_handler_class(context)
    return ThreadingHTTPServer((host, int(port)), handler_cls)


def install_ui_systemd_service(host: str = DEFAULT_UI_HOST, port: int = DEFAULT_UI_PORT, repo_root: str = _REPO_ROOT) -> str:
    """Installs an optional user systemd service (`aim-calendar-ui.service`) for the local Web UI."""
    import subprocess

    unit_dir = os.path.expanduser("~/.config/systemd/user")
    os.makedirs(unit_dir, exist_ok=True)
    unit_path = os.path.join(unit_dir, "aim-calendar-ui.service")
    venv_py = os.path.join(repo_root, ".venv", "bin", "python3")
    py_bin = venv_py if os.path.isfile(venv_py) else sys.executable
    script_path = os.path.join(repo_root, "core", "web_ui.py")
    unit_content = (
        "[Unit]\n"
        "Description=A.I.M. Calendar Standalone Emerald Matrix Local Web UI\n"
        "After=network.target\n\n"
        "[Service]\n"
        "Type=simple\n"
        f"WorkingDirectory={repo_root}\n"
        f"ExecStart={py_bin} -u {script_path} --host {host} --port {port}\n"
        "Restart=on-failure\n"
        "RestartSec=3\n\n"
        "[Install]\n"
        "WantedBy=default.target\n"
    )
    with open(unit_path, "w", encoding="utf-8") as f:
        f.write(unit_content)
    subprocess.run(["systemctl", "--user", "daemon-reload"], check=False)
    subprocess.run(["systemctl", "--user", "enable", "--now", "aim-calendar-ui.service"], check=False)
    return unit_path


def main() -> int:
    parser = argparse.ArgumentParser(description="A.I.M. Calendar Standalone Emerald Matrix Local Web UI.")
    parser.add_argument("--host", default=os.environ.get("AIM_UI_HOST", DEFAULT_UI_HOST))
    parser.add_argument("--port", type=int, default=int(os.environ.get("AIM_UI_PORT", str(DEFAULT_UI_PORT))))
    parser.add_argument("--open-browser", action="store_true", help="Automatically open the UI in the default browser.")
    parser.add_argument(
        "--install-systemd",
        action="store_true",
        help="Install and start optional user systemd service (aim-calendar-ui.service).",
    )
    args = parser.parse_args()

    if args.install_systemd:
        unit_path = install_ui_systemd_service(host=args.host, port=args.port)
        print(f"[OK] Installed and started optional Web UI service: {unit_path}", flush=True)
        print(f"     Dashboard URL: http://{args.host}:{args.port}", flush=True)
        return 0

    srv = create_server(host=args.host, port=args.port)
    url = f"http://{args.host}:{srv.server_address[1]}"
    print(f"A.I.M. Calendar Emerald Matrix UI live at {url}", flush=True)
    if args.open_browser:
        try:
            from core.wizards.oauth_flow import open_browser

            open_browser(url)
        except Exception:
            pass
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
