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
import shutil
import subprocess
import sys
import urllib.parse
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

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
from core.local_calendar_provider import (
    build_ics_feed,
    create_local_event,
    delete_local_event,
    is_local_calendar_account,
    list_local_events,
    load_local_vaults_from_env,
    public_vault_summary,
    resolve_local_vault,
    update_local_event,
)
from core.onboard import collect_status, load_user_guide
from core.wizards import get_wizard, list_wizards
from core.wizards.base import build_tool_schema
from core.wizards.env_store import EnvStore

DEFAULT_UI_HOST = "127.0.0.1"
DEFAULT_UI_PORT = 8766
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
DATE_FILE_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})\.md$")
ENTRY_HEADER_RE = re.compile(
    r"^(?:-\s+)+(?:\*\*\[(?P<time>[^\]]+)\]\s*(?P<kind>[^*]+?)\*\*)\s*(?:\((?P<actor>[^)]*)\))?\s*(?:[:—-]\s*)?(?P<rest>.*)$"
)
MEDIA_REF_RE = re.compile(r"\(\.\./media/([^)]+)\)")
TRANSCRIPT_REF_RE = re.compile(r"\s*(?:—|-)?\s*\[Full Transcript\]\((?:[^)]*/)?([^/)]+\.md)\)")
AUDIO_FILENAME_TS_RE = re.compile(r"(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})(\d{2})(?:_+(.+))?$")
AUDIO_EXT_PRIORITY = (".m4a", ".ogg", ".opus", ".flac", ".wav", ".mp3", ".amr")
AUDIO_MIME_BY_EXT = {
    ".m4a": "audio/mp4",
    ".ogg": "audio/ogg",
    ".opus": "audio/ogg",
    ".flac": "audio/flac",
    ".wav": "audio/wav",
    ".mp3": "audio/mpeg",
    ".amr": "audio/amr",
}


PHONE_CANDIDATE_RE = re.compile(r"(?:\+?\d[\d\s().-]{6,}\d)")


def _digits_last10(raw: str) -> str:
    if not raw:
        return ""
    for m in PHONE_CANDIDATE_RE.finditer(raw):
        digits = re.sub(r"\D+", "", m.group(0))
        if len(digits) >= 7:
            return digits[-10:] if len(digits) > 10 else digits
    return ""


def _parse_entry_minute_of_day(time_str: str) -> Optional[int]:
    if not time_str:
        return None
    cleaned = time_str.strip()
    for fmt in ("%I:%M %p", "%H:%M", "%I:%M:%S %p", "%H:%M:%S"):
        try:
            dt = datetime.strptime(cleaned, fmt)
            return dt.hour * 60 + dt.minute
        except ValueError:
            continue
    return None


def _parse_byte_range(range_header: str, total_size: int) -> Optional[Tuple[int, int]]:
    """Parses a single HTTP Range header (bytes=start-end) into an inclusive (start, end) tuple."""
    if not range_header or total_size <= 0:
        return None
    m = re.match(r"^\s*bytes=(\d*)-(\d*)\s*$", range_header)
    if not m:
        return None
    start_s, end_s = m.group(1), m.group(2)
    if not start_s and not end_s:
        return None
    if start_s:
        start = int(start_s)
        end = int(end_s) if end_s else total_size - 1
    else:
        suffix_len = int(end_s)
        if suffix_len <= 0:
            return None
        start = max(0, total_size - suffix_len)
        end = total_size - 1
    if start >= total_size or start < 0 or end < start:
        return (-1, -1)
    return (start, min(end, total_size - 1))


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
        transcript_file = ""
        tm = TRANSCRIPT_REF_RE.search(rest)
        if tm:
            transcript_file = os.path.basename(tm.group(1))
            rest = TRANSCRIPT_REF_RE.sub("", rest).strip()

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
                "transcript_file": transcript_file,
                "transcript_url": (
                    f"/api/transcript/{urllib.parse.quote(transcript_file, safe='')}"
                    if transcript_file
                    else ""
                ),
                "audio_file": "",
                "audio_url": "",
                "audio_download_url": "",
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
        analyst_engine: Any = None,
        auth_manager: Any = None,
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
        self._analyst_engine = analyst_engine
        self._auth_manager = auth_manager

    def get_auth_manager(self):
        """Lazily initializes the Layer-2 3FA + WebAuthn AuthManager (Issue #64)."""
        if self._auth_manager is None:
            from core.auth_manager import AuthManager

            auth_path = os.path.join(self.repo_root, "conversations", "analyst", "auth.json")
            self._auth_manager = AuthManager(auth_path=auth_path, env=self._env_dict())
        return self._auth_manager

    def get_analyst(self):
        """Lazily initializes the AI Office Manager / Analyst engine (Issue #57, #61)."""
        if self._analyst_engine is None:
            from core.analyst_engine import AnalystEngine

            self._analyst_engine = AnalystEngine(
                repo_root=self.repo_root,
                env=self._env_dict(),
                gcal_ops={
                    "create": self.gcal_create_event,
                    "update": self.gcal_update_event,
                    "delete": self.gcal_delete_event,
                    "default_account": self.get_default_gcal_account,
                },
            )
        elif not getattr(self._analyst_engine, "gcal_ops", None):
            self._analyst_engine.gcal_ops = {
                "create": self.gcal_create_event,
                "update": self.gcal_update_event,
                "delete": self.gcal_delete_event,
                "default_account": self.get_default_gcal_account,
            }
        return self._analyst_engine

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

        local_cal_root = os.path.join(conv, "local_calendars")
        if os.path.isdir(local_cal_root):
            for name in sorted(os.listdir(local_cal_root)):
                ldir = os.path.join(local_cal_root, name)
                if os.path.isdir(os.path.join(ldir, "daily_notes")):
                    _add_source(
                        f"vault:{name}",
                        "local_vault",
                        f"Local Vault: {name.replace('_', ' ')}",
                        os.path.join(ldir, "daily_notes"),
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
        if entries:
            self._enrich_call_entries(entries, selected_date)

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

    def list_local_vaults(self) -> List[Dict[str, Any]]:
        """Returns host-path-redacted local aim-md / Obsidian calendar vaults configured in .env."""
        env = self._env_dict()
        vaults = load_local_vaults_from_env(env, repo_root=self.repo_root)
        manifest_path = os.path.join(self.repo_root, "conversations", "local_calendars", ".local_vault_manifest.json")
        manifest_vaults: Dict[str, Any] = {}
        if os.path.isfile(manifest_path):
            try:
                with open(manifest_path, "r", encoding="utf-8") as mf:
                    manifest_vaults = json.load(mf).get("vaults") or {}
            except Exception:
                manifest_vaults = {}
        out: List[Dict[str, Any]] = []
        for v in vaults:
            m_info = manifest_vaults.get(v["name"]) if isinstance(manifest_vaults, dict) else None
            ev_count = int(m_info.get("active_events") or 0) if isinstance(m_info, dict) else None
            out.append(public_vault_summary(v, event_count=ev_count))
        return out

    def get_calendar_mode(
        self,
        gcal_accounts: Optional[List[Dict[str, Any]]] = None,
        local_vaults: Optional[List[Dict[str, Any]]] = None,
    ) -> str:
        gc = gcal_accounts if gcal_accounts is not None else self.list_gcal_accounts()
        lv = local_vaults if local_vaults is not None else self.list_local_vaults()
        if gc and lv:
            return "hybrid"
        if lv:
            return "zero_google_local"
        if gc:
            return "cloud_only"
        return "unconfigured"

    def list_calendar_accounts(self) -> Dict[str, Any]:
        """Returns unified calendar accounts (Google Calendar + Local Vaults) and mode."""
        gcal_accts = [dict(a, provider="gcal") for a in self.list_gcal_accounts()]
        local_vaults = self.list_local_vaults()
        mode = self.get_calendar_mode(gcal_accts, local_vaults)
        default_acct = self.get_default_gcal_account(gcal_accts) or (
            local_vaults[0]["account"] if local_vaults else None
        )
        return {
            "calendar_mode": mode,
            "accounts": gcal_accts + local_vaults,
            "gcal_accounts": gcal_accts,
            "local_vaults": local_vaults,
            "default_account": default_acct,
        }

    def get_local_vault_ics(self, vault_name: Optional[str] = None) -> Tuple[str, str]:
        """Builds an up-to-date RFC-5545 `.ics` feed for a configured local vault."""
        env = self._env_dict()
        v = resolve_local_vault(vault_name, env=env, repo_root=self.repo_root)
        if v is None:
            raise FileNotFoundError("No matching local aim-md / Obsidian vault configured.")
        evs = list_local_events(
            v,
            from_date="2000-01-01",
            to_date="2099-12-31",
            include_completed=False,
            max_results=2000,
        )
        return v["name"], build_ics_feed(v, evs)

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
        acct_str = (account or "").strip()

        # Hybrid merged schedule (`account=all`)
        if acct_str.lower() == "all":
            merged: List[Dict[str, Any]] = []
            tz_used = "America/New_York"
            for a in self.list_gcal_accounts():
                try:
                    res = self.gcal_list_events(
                        account=a["user"],
                        days=days,
                        from_date=from_date,
                        to_date=to_date,
                        query=query,
                    )
                    if res.get("timezone"):
                        tz_used = str(res["timezone"])
                    for ev in res.get("events") or []:
                        ev_copy = dict(ev)
                        ev_copy.setdefault("provider", "gcal")
                        ev_copy.setdefault("account", a["user"])
                        merged.append(ev_copy)
                except Exception:
                    continue
            for v in load_local_vaults_from_env(env, repo_root=self.repo_root):
                tz_used = v["timezone"]
                merged.extend(
                    list_local_events(
                        v,
                        days=days,
                        from_date=from_date,
                        to_date=to_date,
                        query=query,
                    )
                )
            merged.sort(key=lambda e: str((e.get("start") or {}).get("dateTime") or (e.get("start") or {}).get("date") or "9999"))
            return {
                "configured": bool(merged or self.list_gcal_accounts() or self.list_local_vaults()),
                "provider": "hybrid",
                "account": "all",
                "calendar_id": "hybrid",
                "timezone": tz_used,
                "events": merged,
            }

        # Explicit Local Vault (`local:<slug>`)
        if is_local_calendar_account(acct_str):
            v = resolve_local_vault(acct_str, env=env, repo_root=self.repo_root)
            if v is None:
                return {"configured": False, "provider": "local_vault", "account": acct_str, "events": []}
            evs = list_local_events(
                v,
                days=days,
                from_date=from_date,
                to_date=to_date,
                query=query,
            )
            return {
                "configured": True,
                "provider": "local_vault",
                "account": v["account"],
                "calendar_id": v["name"],
                "timezone": v["timezone"],
                "ics_url": f"/api/calendar/ics?vault={v['name']}",
                "events": evs,
            }

        cfg = load_gcal_config_from_env(env, account=account)
        if not cfg.get("token_file") and not env.get("AIM_GOOGLE_ACCESS_TOKEN"):
            # Zero-Google fallback: automatically use first configured Local Vault!
            v_fallback = resolve_local_vault(None, env=env, repo_root=self.repo_root)
            if v_fallback is not None:
                evs = list_local_events(
                    v_fallback,
                    days=days,
                    from_date=from_date,
                    to_date=to_date,
                    query=query,
                )
                return {
                    "configured": True,
                    "provider": "local_vault",
                    "account": v_fallback["account"],
                    "calendar_id": v_fallback["name"],
                    "timezone": v_fallback["timezone"],
                    "ics_url": f"/api/calendar/ics?vault={v_fallback['name']}",
                    "events": evs,
                }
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
            "provider": "gcal",
            "account": cfg.get("user") or account or "default",
            "calendar_id": cal_id,
            "timezone": cfg.get("timezone", "America/New_York"),
            "events": evs,
        }

    def gcal_create_event(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        env = self._env_dict()
        acct_str = str(payload.get("account") or "").strip()
        if is_local_calendar_account(acct_str):
            use_local = True
            cfg: Dict[str, Any] = {}
        else:
            cfg = load_gcal_config_from_env(env, account=acct_str or None)
            use_local = not acct_str and not cfg.get("token_file") and not env.get("AIM_GOOGLE_ACCESS_TOKEN")
        if use_local:
            v = resolve_local_vault(acct_str or None, env=env, repo_root=self.repo_root)
            if v is None:
                raise ValueError("No local aim-md / Obsidian vault configured.")
            return create_local_event(
                v,
                title=str(payload["title"]),
                start=str(payload["start"]),
                end=payload.get("end") or None,
                duration_minutes=int(payload.get("duration_minutes") or payload.get("duration") or 60),
                all_day=bool(payload.get("all_day")),
                location=str(payload.get("location") or ""),
                description=str(payload.get("description") or ""),
                reminders=str(payload.get("reminders") or "") or None,
                timezone_str=str(payload.get("timezone") or v["timezone"]),
                dry_run=bool(payload.get("dry_run")),
            )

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
        acct_str = str(payload.get("account") or "").strip()
        if is_local_calendar_account(acct_str) or is_local_calendar_account(event_id):
            vault_ref = acct_str or (event_id.split(":", 2)[1] if event_id.count(":") >= 2 else None)
            v = resolve_local_vault(vault_ref, env=env, repo_root=self.repo_root)
            if v is None:
                raise ValueError("Target local aim-md / Obsidian vault not found.")
            return update_local_event(
                v,
                event_id,
                title=payload.get("title"),
                start=payload.get("start"),
                end=payload.get("end"),
                duration_minutes=payload.get("duration_minutes"),
                all_day=payload.get("all_day"),
                location=payload.get("location"),
                description=payload.get("description"),
                reminders=payload.get("reminders"),
                status=payload.get("status"),
                timezone_str=payload.get("timezone"),
                dry_run=bool(payload.get("dry_run")),
            )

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
        acct_str = (account or "").strip()
        if is_local_calendar_account(acct_str) or is_local_calendar_account(event_id):
            vault_ref = acct_str or (event_id.split(":", 2)[1] if event_id.count(":") >= 2 else None)
            v = resolve_local_vault(vault_ref, env=env, repo_root=self.repo_root)
            if v is None:
                raise ValueError("Target local aim-md / Obsidian vault not found.")
            return delete_local_event(v, event_id)

        cfg = load_gcal_config_from_env(env, account=account)
        tok = self.token_resolver(cfg.get("token_file") or None, env)
        cal_id = calendar_id or cfg.get("primary_calendar_id") or "primary"
        delete_event(tok, cal_id, event_id, http_session=self._http_session())
        return {"deleted": True, "calendar_id": cal_id, "event_id": event_id}

    # --- Optional External Focus Queue Bridge (Issue #59) ---

    def _concierge_connection(self) -> Tuple[str, str]:
        env = self._env_dict()
        url = (os.environ.get("AIM_CONCIERGE_URL") or env.get("AIM_CONCIERGE_URL") or "").strip().rstrip("/")
        token = (os.environ.get("AIM_CONCIERGE_TOKEN") or env.get("AIM_CONCIERGE_TOKEN") or "").strip()
        tok_file = (os.environ.get("AIM_CONCIERGE_TOKEN_FILE") or env.get("AIM_CONCIERGE_TOKEN_FILE") or "").strip()
        if not token and tok_file and os.path.isfile(tok_file):
            try:
                with open(tok_file, "r", encoding="utf-8") as tf:
                    token = tf.read().strip().splitlines()[0].strip()
            except Exception:
                token = ""
        if token and not url:
            url = "http://127.0.0.1:8770"
        return url, token

    def get_concierge_reminders(self, assignee: Optional[str] = None) -> Dict[str, Any]:
        url, token = self._concierge_connection()
        if not url or not token:
            return {"connected": False, "configured": False, "reminders": [], "message": "External Focus Queue not configured."}
        sess = self._http_session() or requests
        params = {"assignee": assignee} if assignee else None
        try:
            resp = sess.get(
                f"{url}/api/reminders",
                headers={"Authorization": f"Bearer {token}"},
                params=params,
                timeout=4,
            )
            resp.raise_for_status()
            data = resp.json()
            rems = data.get("reminders") if isinstance(data, dict) else (data if isinstance(data, list) else [])
            return {"connected": True, "configured": True, "url": url, "reminders": rems}
        except Exception as exc:
            return {"connected": False, "configured": True, "url": url, "reminders": [], "error": str(exc)}

    def act_on_concierge_reminder(self, reminder_id: int, action: str, payload: Optional[Dict[str, Any]] = None) -> Tuple[int, Dict[str, Any]]:
        if action not in ("done", "snooze", "dismiss"):
            return 400, {"ok": False, "error": f"Unsupported reminder action '{action}'."}
        url, token = self._concierge_connection()
        if not url or not token:
            return 503, {"ok": False, "error": "External Focus Queue is not configured."}
        sess = self._http_session() or requests
        try:
            resp = sess.post(
                f"{url}/api/reminders/{int(reminder_id)}/{action}",
                headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                json=payload or {},
                timeout=5,
            )
            resp.raise_for_status()
            return 200, resp.json()
        except Exception as exc:
            return 502, {"ok": False, "error": str(exc)}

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

    def _audio_dir(self) -> str:
        return os.path.join(self.repo_root, "TalkerACR", "All")

    def resolve_audio_path(self, name_or_stem: str) -> Optional[str]:
        """Safely resolves a recording filename or stem inside TalkerACR/All/."""
        if not name_or_stem or "/" in name_or_stem or "\\" in name_or_stem or ".." in name_or_stem:
            return None
        safe = os.path.basename(name_or_stem)
        if not safe or safe != name_or_stem or safe.startswith("."):
            return None
        audio_dir = self._audio_dir()
        if not os.path.isdir(audio_dir):
            return None
        real_audio_root = os.path.realpath(audio_dir)

        _, ext = os.path.splitext(safe)
        candidates: List[str] = []
        if ext.lower() in AUDIO_MIME_BY_EXT:
            candidates.append(os.path.join(audio_dir, safe))
        else:
            for cand_ext in AUDIO_EXT_PRIORITY:
                candidates.append(os.path.join(audio_dir, f"{safe}{cand_ext}"))

        for cand in candidates:
            real_cand = os.path.realpath(cand)
            if (
                os.path.isfile(real_cand)
                and (real_cand == real_audio_root or real_cand.startswith(real_audio_root + os.sep))
            ):
                return real_cand
        return None

    def load_audio_bytes(self, name_or_stem: str, *, download: bool = False) -> Tuple[int, Optional[bytes], str, str]:
        """
        Loads audio bytes for inline browser playback or raw download.
        Transcodes `.amr` on-the-fly to WAV via ffmpeg when `download=False` so browsers can play it inline.
        Returns `(status_code, data_or_none, mime_type, download_filename)`.
        """
        fpath = self.resolve_audio_path(name_or_stem)
        if not fpath:
            return 404, None, "application/json", ""
        fname = os.path.basename(fpath)
        ext = os.path.splitext(fname)[1].lower()
        mime = AUDIO_MIME_BY_EXT.get(ext, "application/octet-stream")

        if ext == ".amr" and not download:
            ffmpeg_bin = shutil.which("ffmpeg")
            if not ffmpeg_bin:
                return 501, None, "application/json", fname
            try:
                proc = subprocess.run(
                    [ffmpeg_bin, "-v", "error", "-i", fpath, "-f", "wav", "-ac", "1", "-ar", "16000", "pipe:1"],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    timeout=30,
                    check=True,
                )
                return 200, proc.stdout, "audio/wav", f"{os.path.splitext(fname)[0]}.wav"
            except Exception:
                return 500, None, "application/json", fname

        with open(fpath, "rb") as af:
            return 200, af.read(), mime, fname

    def resolve_transcript_path(self, filename: str) -> Optional[Tuple[str, str]]:
        """Safely resolves a `.md` transcript file in conversations_diarized/ or conversations/."""
        if not filename or "/" in filename or "\\" in filename or ".." in filename:
            return None
        safe = os.path.basename(filename)
        if not safe or safe != filename or safe.startswith(".") or not safe.lower().endswith(".md"):
            return None
        roots = [
            ("diarized", os.path.join(self.repo_root, "conversations_diarized")),
            ("draft", os.path.join(self.repo_root, "conversations")),
        ]
        for kind, root_dir in roots:
            if not os.path.isdir(root_dir):
                continue
            real_root = os.path.realpath(root_dir)
            cand = os.path.realpath(os.path.join(root_dir, safe))
            if os.path.isfile(cand) and cand.startswith(real_root + os.sep):
                return kind, cand
        return None

    def get_transcript_payload(self, filename: str) -> Optional[Dict[str, Any]]:
        resolved = self.resolve_transcript_path(filename)
        if not resolved:
            return None
        source_kind, fpath = resolved
        with open(fpath, "r", encoding="utf-8", errors="replace") as tf:
            raw = tf.read()

        frontmatter: Dict[str, str] = {}
        body = raw
        if raw.startswith("---"):
            parts = raw.split("---", 2)
            if len(parts) >= 3:
                for ln in parts[1].splitlines():
                    if ":" in ln:
                        k, v = ln.split(":", 1)
                        frontmatter[k.strip()] = v.strip().strip('"').strip("'")
                body = parts[2].strip()

        stem = os.path.splitext(os.path.basename(fpath))[0]
        audio_path = self.resolve_audio_path(stem)
        audio_file = os.path.basename(audio_path) if audio_path else ""
        return {
            "filename": os.path.basename(fpath),
            "stem": stem,
            "source": source_kind,
            "frontmatter": frontmatter,
            "body": body,
            "audio_file": audio_file,
            "audio_url": f"/api/audio/{urllib.parse.quote(audio_file, safe='')}" if audio_file else "",
            "audio_download_url": (
                f"/api/audio/{urllib.parse.quote(audio_file, safe='')}?download=1" if audio_file else ""
            ),
        }

    def _build_day_audio_index(self, date_str: str) -> List[Dict[str, Any]]:
        """Indexes audio files in TalkerACR/All/ belonging to `date_str` (local time)."""
        audio_dir = self._audio_dir()
        if not os.path.isdir(audio_dir) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date_str):
            return []
        try:
            day_dt = datetime.strptime(date_str, "%Y-%m-%d")
        except ValueError:
            return []

        day_compact = day_dt.strftime("%Y%m%d")
        next_compact = (day_dt + timedelta(days=1)).strftime("%Y%m%d")
        props_dir = os.path.join(audio_dir, ".props")
        records: List[Dict[str, Any]] = []

        try:
            entries = list(os.scandir(audio_dir))
        except OSError:
            return []

        for de in entries:
            if not de.is_file():
                continue
            fname = de.name
            ext = os.path.splitext(fname)[1].lower()
            if ext not in AUDIO_MIME_BY_EXT:
                continue
            if day_compact not in fname and next_compact not in fname:
                continue

            stem = os.path.splitext(fname)[0]
            local_date = ""
            minute_of_day: Optional[int] = None
            phone_digits = ""
            contact_low = ""

            # Prefer Schema v2/v2.1 .props/<stem>.json timestamp when present (handles UTC -> local cleanly)
            prop_path = os.path.join(props_dir, f"{stem}.json")
            if os.path.isfile(prop_path):
                try:
                    with open(prop_path, "r", encoding="utf-8") as pf:
                        sc = json.load(pf)
                    if isinstance(sc, dict):
                        iso = str(sc.get("started_at_iso") or "").strip()
                        if iso:
                            dt_parsed = datetime.fromisoformat(iso.replace("Z", "+00:00"))
                            if dt_parsed.tzinfo is not None:
                                dt_parsed = dt_parsed.astimezone()
                            local_date = dt_parsed.strftime("%Y-%m-%d")
                            minute_of_day = dt_parsed.hour * 60 + dt_parsed.minute
                        elif sc.get("timestamp"):
                            ts_ms = int(sc["timestamp"])
                            dt_parsed = datetime.fromtimestamp(ts_ms / 1000.0).astimezone()
                            local_date = dt_parsed.strftime("%Y-%m-%d")
                            minute_of_day = dt_parsed.hour * 60 + dt_parsed.minute
                        phone_digits = _digits_last10(str(sc.get("phone_number") or sc.get("phone") or ""))
                        contact_low = str(sc.get("contact_name") or sc.get("name") or "").strip().lower()
                except Exception:
                    pass

            if not local_date or minute_of_day is None:
                m_ts = AUDIO_FILENAME_TS_RE.search(stem)
                if m_ts:
                    local_date = f"{m_ts.group(1)}-{m_ts.group(2)}-{m_ts.group(3)}"
                    minute_of_day = int(m_ts.group(4)) * 60 + int(m_ts.group(5))
                    if not phone_digits and m_ts.group(7):
                        phone_digits = _digits_last10(m_ts.group(7))
                        if not phone_digits and not contact_low:
                            contact_low = m_ts.group(7).replace("_", " ").strip().lower()

            if local_date != date_str or minute_of_day is None:
                continue

            if not phone_digits:
                phone_digits = _digits_last10(stem)

            records.append(
                {
                    "filename": fname,
                    "stem": stem,
                    "ext": ext,
                    "priority": AUDIO_EXT_PRIORITY.index(ext),
                    "minute": minute_of_day,
                    "phone": phone_digits,
                    "contact": contact_low,
                }
            )
        return records

    def _enrich_call_entries(self, entries: List[Dict[str, Any]], date_str: str) -> None:
        """Attaches audio playback/download URLs and transcript links to call entries on `date_str`."""
        call_entries = [e for e in entries if e.get("type") == "call"]
        if not call_entries:
            return
        day_audio = self._build_day_audio_index(date_str)

        for entry in call_entries:
            audio_file = ""
            tx_file = entry.get("transcript_file") or ""
            stem_hint = os.path.splitext(tx_file)[0] if tx_file else ""

            # 1. Exact stem match from interleaved [Full Transcript](.../stem.md)
            if stem_hint:
                direct = self.resolve_audio_path(stem_hint)
                if direct:
                    audio_file = os.path.basename(direct)

            # 2. Match by time + phone/contact against TalkerACR/All/ recordings for this date
            if not audio_file and day_audio:
                entry_min = _parse_entry_minute_of_day(entry.get("time", ""))
                entry_blob = f"{entry.get('actor', '')} {entry.get('summary', '')}"
                entry_phone = _digits_last10(entry_blob)
                actor_clean = (entry.get("actor") or "").strip().lower()
                m_with = re.search(r"\bwith\s+([^\(]+)", entry.get("summary", ""), re.IGNORECASE)
                with_name = m_with.group(1).strip().lower() if m_with else ""
                name_hint = actor_clean or (with_name if not _digits_last10(with_name) else "")

                best: Optional[Tuple[int, int, int, Dict[str, Any]]] = None
                for rec in day_audio:
                    if entry_min is None:
                        continue
                    delta = abs(rec["minute"] - entry_min)
                    if delta > 3:
                        continue
                    if entry_phone and rec["phone"]:
                        if entry_phone != rec["phone"]:
                            continue
                        match_rank = 0
                    elif name_hint and rec["contact"] and (name_hint in rec["contact"] or rec["contact"] in name_hint):
                        match_rank = 1
                    elif not entry_phone and not name_hint and delta <= 1:
                        match_rank = 2
                    elif not entry_phone and delta == 0:
                        # Bare call log with contact alias not in filename (e.g. "Incoming Call with Alex")
                        match_rank = 3
                    else:
                        continue
                    cand_key = (match_rank, delta, rec["priority"])
                    if best is None or cand_key < best[:3]:
                        best = (*cand_key, rec)

                if best is not None:
                    matched_rec = best[3]
                    audio_file = matched_rec["filename"]
                    if not tx_file:
                        tx_resolved = self.resolve_transcript_path(f"{matched_rec['stem']}.md")
                        if tx_resolved:
                            tx_file = os.path.basename(tx_resolved[1])
                            entry["transcript_file"] = tx_file
                            entry["transcript_url"] = f"/api/transcript/{urllib.parse.quote(tx_file, safe='')}"

            if audio_file:
                entry["audio_file"] = audio_file
                entry["audio_url"] = f"/api/audio/{urllib.parse.quote(audio_file, safe='')}"
                entry["audio_download_url"] = f"/api/audio/{urllib.parse.quote(audio_file, safe='')}?download=1"


    def allowed_hosts(self) -> Set[str]:
        """Returns the Host header allowlist (loopback + configured AIM_PUBLIC_BASE_URL host)."""
        hosts: Set[str] = set(LOOPBACK_HOSTS)
        pub = (os.environ.get("AIM_PUBLIC_BASE_URL") or self._env_dict().get("AIM_PUBLIC_BASE_URL") or "").strip()
        if pub:
            parsed = urllib.parse.urlparse(pub)
            if parsed.hostname:
                hosts.add(parsed.hostname.lower())
        return hosts

    def public_origin(self) -> Optional[str]:
        """Returns normalized scheme://netloc for AIM_PUBLIC_BASE_URL when configured."""
        pub = (os.environ.get("AIM_PUBLIC_BASE_URL") or self._env_dict().get("AIM_PUBLIC_BASE_URL") or "").strip()
        if not pub:
            return None
        parsed = urllib.parse.urlparse(pub)
        if parsed.scheme in ("http", "https") and parsed.hostname:
            return f"{parsed.scheme.lower()}://{parsed.netloc.lower()}"
        return None


def _extract_host_only(host_header: str) -> str:
    raw = (host_header or "").strip()
    if not raw:
        return ""
    try:
        parsed = urllib.parse.urlsplit(f"//{raw}")
        return (parsed.hostname or "").lower()
    except Exception:
        return ""


def _is_allowed_origin(origin: str, ctx: WebUIContext) -> bool:
    raw = (origin or "").strip()
    if not raw:
        return False
    try:
        parsed = urllib.parse.urlparse(raw)
    except Exception:
        return False
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return False
    host = parsed.hostname.lower()
    if host in LOOPBACK_HOSTS:
        return True
    pub_origin = ctx.public_origin()
    if pub_origin:
        norm = f"{parsed.scheme.lower()}://{parsed.netloc.lower()}"
        if norm == pub_origin:
            return True
        pub_parsed = urllib.parse.urlparse(pub_origin)
        if parsed.scheme.lower() == pub_parsed.scheme and host == (pub_parsed.hostname or ""):
            default_port = 443 if parsed.scheme.lower() == "https" else 80
            if (parsed.port or default_port) == (pub_parsed.port or default_port):
                return True
    return False


_REDACT_PATH_KEYS = frozenset(
    {
        "env_file",
        "token_file",
        "credentials_file",
        "credentials_path",
        "oauth_credentials_file",
        "oauth_credentials_path",
    }
)


def _redact_status_value(val: Any, key_hint: str = "") -> Any:
    if isinstance(val, dict):
        return {k: _redact_status_value(v, k) for k, v in val.items()}
    if isinstance(val, list):
        return [_redact_status_value(item, key_hint) for item in val]
    if isinstance(val, str) and val:
        if key_hint in _REDACT_PATH_KEYS or (
            ("/" in val or "\\" in val)
            and (val.endswith("credentials.json") or ".oauth_tokens" in val)
        ):
            return os.path.basename(val.replace("\\", "/")) or val
    return val


def _redact_status_paths(status_payload: Dict[str, Any]) -> Dict[str, Any]:
    """Recursively redacts absolute local filesystem paths from HTTP status payloads (CAL-014)."""
    return _redact_status_value(status_payload)


_AUTH_EXEMPT_GET_PATHS = frozenset(
    {
        "/",
        "/index.html",
        "/icon.svg",
        "/favicon.svg",
        "/manifest.webmanifest",
        "/sw.js",
        "/api/health",
        "/api/reminders/action",
        "/api/auth/status",
    }
)
_AUTH_EXEMPT_POST_PATHS = frozenset(
    {
        "/api/reminders/action",
        "/api/auth/login",
        "/api/auth/logout",
        "/api/auth/webauthn/login/options",
        "/api/auth/webauthn/login/verify",
    }
)


def make_handler_class(ctx: WebUIContext):
    class AIMWebUIHandler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def _client_ip(self) -> str:
            cf_ip = (self.headers.get("CF-Connecting-IP") or "").strip()
            if cf_ip:
                return cf_ip
            xff = (self.headers.get("X-Forwarded-For") or "").split(",")[0].strip()
            if xff:
                return xff
            return str(self.client_address[0] if self.client_address else "127.0.0.1")

        def _is_https_request(self) -> bool:
            proto = (self.headers.get("X-Forwarded-Proto") or "").strip().lower()
            if proto == "https":
                return True
            cf_vis = (self.headers.get("CF-Visitor") or "").lower()
            if '"https"' in cf_vis:
                return True
            pub = ctx.public_origin() or ""
            host = _extract_host_only(self.headers.get("Host") or "")
            if pub.startswith("https://") and host and host not in LOOPBACK_HOSTS:
                return True
            return False

        def _rp_id(self) -> str:
            host = _extract_host_only(self.headers.get("Host") or "")
            return host or "localhost"

        def _expected_origins(self) -> List[str]:
            origins: List[str] = []
            origin_hdr = (self.headers.get("Origin") or "").strip()
            if origin_hdr and _is_allowed_origin(origin_hdr, ctx):
                origins.append(origin_hdr)
            raw_host = (self.headers.get("Host") or "").strip()
            if raw_host:
                scheme = "https" if self._is_https_request() else "http"
                origins.append(f"{scheme}://{raw_host}")
            pub = ctx.public_origin()
            if pub:
                origins.append(pub)
            return origins

        def _current_session(self) -> Optional[Dict[str, Any]]:
            auth = ctx.get_auth_manager()
            return auth.authenticate_cookie_header(self.headers.get("Cookie") or "")

        def _check_layer2_auth(self, method: str, path: str) -> bool:
            """Fail-closed Layer-2 3FA/Passkey gate when enabled (Issue #64)."""
            auth = ctx.get_auth_manager()
            hdrs = {k: v for k, v in self.headers.items()}
            if not auth.is_enabled(request_headers=hdrs):
                return True
            if method == "GET" and path in _AUTH_EXEMPT_GET_PATHS:
                return True
            if method == "POST" and path in _AUTH_EXEMPT_POST_PATHS:
                return True
            if self._current_session() is not None:
                return True
            self._send_json(
                401,
                {
                    "error": "auth_required",
                    "setup_required": not auth.has_users(),
                    "message": "Layer-2 authentication required.",
                },
            )
            return False

        def _send_cors_headers(self) -> None:
            origin = (self.headers.get("Origin") or "").strip()
            if origin and _is_allowed_origin(origin, ctx):
                self.send_header("Access-Control-Allow-Origin", origin)
                self.send_header("Access-Control-Allow-Methods", "GET, POST, PATCH, DELETE, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "Content-Type")
                self.send_header("Access-Control-Allow-Credentials", "true")
                self.send_header("Vary", "Origin")

        def _send_security_headers(self) -> None:
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "same-origin")

        def _check_host_header(self) -> bool:
            host = _extract_host_only(self.headers.get("Host") or "")
            if not host or host not in ctx.allowed_hosts():
                self._send_json(403, {"error": "forbidden_host", "message": "Host header not allowed."})
                return False
            return True

        def _check_mutation_guards(self, path: str) -> bool:
            """Blocks simple-POST browser CSRF and cross-site state mutations on :8766."""
            if path == "/api/reminders/action":
                # HMAC-signed lock-screen action endpoint; validated cryptographically by ReminderStore
                return True
            sec_fetch_site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
            if sec_fetch_site and sec_fetch_site not in ("same-origin", "none"):
                self._send_json(
                    403,
                    {"error": "csrf_blocked", "message": "Cross-site state mutation rejected."},
                )
                return False
            origin = (self.headers.get("Origin") or "").strip()
            if origin and not _is_allowed_origin(origin, ctx):
                self._send_json(
                    403,
                    {"error": "csrf_origin_mismatch", "message": "Origin header is not allowed for state mutation."},
                )
                return False
            ctype_raw = (self.headers.get("Content-Type") or "").strip()
            media_type = ctype_raw.split(";", 1)[0].strip().lower()
            if media_type != "application/json":
                self._send_json(
                    415,
                    {
                        "error": "unsupported_media_type",
                        "message": "Content-Type: application/json is required for state-mutating requests.",
                    },
                )
                return False
            return True

        def _send_json(self, status: int, payload: Any, *, extra_headers: Optional[List[Tuple[str, str]]] = None) -> None:
            raw = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self._send_cors_headers()
            self._send_security_headers()
            for hk, hv in (extra_headers or []):
                self.send_header(hk, hv)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _send_sse_stream(self, chunks) -> None:
            self.send_response(200)
            self._send_cors_headers()
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()
            try:
                for chunk in chunks:
                    self.wfile.write(chunk)
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                return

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
            if not self._check_host_header():
                return
            self.send_response(204)
            self._send_cors_headers()
            self.end_headers()

        def do_GET(self):
            if not self._check_host_header():
                return
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            qs = urllib.parse.parse_qs(parsed.query)
            if not self._check_layer2_auth("GET", path):
                return

            try:
                if path == "/api/auth/status":
                    from core.auth_manager import CRYPTO_AVAILABLE

                    auth = ctx.get_auth_manager()
                    hdrs = {k: v for k, v in self.headers.items()}
                    enabled = auth.is_enabled(request_headers=hdrs)
                    session = self._current_session()
                    self._send_json(
                        200,
                        {
                            "enabled": enabled,
                            "authenticated": (not enabled) or (session is not None),
                            "setup_required": enabled and not auth.has_users(),
                            "user": session,
                            "session_days": auth.session_days(),
                            "passkeys_available": CRYPTO_AVAILABLE and auth.has_any_passkeys(),
                            "webauthn_supported": CRYPTO_AVAILABLE,
                            "enrolled_passkeys": auth.list_user_passkeys(session["username"]) if session else [],
                        },
                    )
                    return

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

                if path in ("/icon.svg", "/favicon.svg", "/manifest.webmanifest", "/sw.js"):
                    asset_path = os.path.join(os.path.dirname(ctx.static_html_path), path.lstrip("/"))
                    if not os.path.isfile(asset_path):
                        self._send_json(404, {"error": "Asset not found"})
                        return
                    with open(asset_path, "rb") as af:
                        body = af.read()
                    mime_map = {
                        "/icon.svg": "image/svg+xml; charset=utf-8",
                        "/favicon.svg": "image/svg+xml; charset=utf-8",
                        "/manifest.webmanifest": "application/manifest+json; charset=utf-8",
                        "/sw.js": "application/javascript; charset=utf-8",
                    }
                    self.send_response(200)
                    self.send_header("Content-Type", mime_map[path])
                    if path == "/sw.js":
                        self.send_header("Cache-Control", "no-cache")
                    else:
                        self.send_header("Cache-Control", "public, max-age=3600")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return

                if path == "/api/health":
                    auth = ctx.get_auth_manager()
                    hdrs = {k: v for k, v in self.headers.items()}
                    self._send_json(
                        200,
                        {
                            "status": "ok",
                            "service": "aim-calendar-ui",
                            "version": ctx.get_overview().get("version", "1.5.0"),
                            "auth_enabled": auth.is_enabled(request_headers=hdrs),
                        },
                    )
                    return

                if path == "/api/docs/user-guide":
                    guide = dict(ctx.get_user_guide())
                    if "path" in guide:
                        guide["path"] = "docs/USER_GUIDE.md"
                    self._send_json(200 if guide.get("ok") else 404, guide)
                    return

                if path == "/api/plugin":
                    self._send_json(200, ctx.get_plugin_manifest())
                    return

                if path == "/api/overview":
                    ov = dict(ctx.get_overview())
                    if isinstance(ov.get("onboarding"), dict):
                        ov["onboarding"] = _redact_status_paths(ov["onboarding"])
                    self._send_json(200, ov)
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
                    lvs = ctx.list_local_vaults()
                    mode = ctx.get_calendar_mode(accts, lvs)
                    default_acct = ctx.get_default_gcal_account(accts) or (lvs[0]["account"] if lvs else None)
                    self._send_json(
                        200,
                        {
                            "accounts": accts,
                            "local_vaults": lvs,
                            "calendar_mode": mode,
                            "default_account": default_acct,
                        },
                    )
                    return

                if path == "/api/calendar/accounts":
                    self._send_json(200, ctx.list_calendar_accounts())
                    return

                if path == "/api/calendar/ics":
                    v_name = (qs.get("vault") or [None])[0]
                    try:
                        slug, ics_text = ctx.get_local_vault_ics(v_name)
                        raw = ics_text.encode("utf-8")
                        self.send_response(200)
                        self.send_header("Content-Type", "text/calendar; charset=utf-8")
                        self.send_header("Content-Disposition", f'inline; filename="{slug}.ics"')
                        self.send_header("Content-Length", str(len(raw)))
                        self.send_header("Cache-Control", "no-store")
                        self.end_headers()
                        self.wfile.write(raw)
                    except FileNotFoundError as exc:
                        self._send_json(404, {"error": str(exc)})
                    return

                if path in ("/api/gcal/events", "/api/calendar/events"):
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
                    self._send_json(200, _redact_status_paths(collect_status(ctx._env_store())))
                    return

                if path == "/api/concierge/reminders":
                    assignee = (qs.get("assignee") or [None])[0]
                    self._send_json(200, ctx.get_concierge_reminders(assignee=assignee))
                    return

                if path == "/api/reminders":
                    assignee = (qs.get("assignee") or [None])[0]
                    inc_closed = (qs.get("include_closed") or ["0"])[0] in ("1", "true", "yes")
                    analyst = ctx.get_analyst()
                    rems = analyst.reminders.list_reminders(assignee=assignee, include_closed=inc_closed)
                    self._send_json(200, {"reminders": rems, "count": len(rems)})
                    return

                if path == "/api/reminders/action":
                    tok = (qs.get("token") or [""])[0]
                    analyst = ctx.get_analyst()
                    st_code, res = analyst.reminders.execute_signed_action(tok)
                    if st_code == 200 and res.get("reminder"):
                        act_raw = str(res.get("action") or "")
                        sync_act = "snooze" if act_raw.startswith("snooze") else act_raw
                        res["gcal_sync"] = analyst.sync_reminder_lifecycle_to_gcal(res["reminder"], sync_act)
                    self._send_json(st_code, res)
                    return

                if path == "/api/analyst/persona":
                    p = ctx.get_analyst().get_persona()
                    self._send_json(200, ctx.get_analyst().public_persona(p))
                    return

                if path == "/api/analyst/bootstrap":
                    self._send_json(200, ctx.get_analyst().bootstrap())
                    return

                if path == "/api/analyst/threads":
                    self._send_json(200, {"threads": ctx.get_analyst().store.list_threads()})
                    return

                if path.startswith("/api/analyst/threads/"):
                    tid = urllib.parse.unquote(path[len("/api/analyst/threads/"):])
                    self._send_json(
                        200,
                        {"thread_id": tid, "messages": ctx.get_analyst().store.get_thread_messages(tid)},
                    )
                    return

                if path == "/api/analyst/history/search":
                    q = (qs.get("q") or [""])[0]
                    limit = int((qs.get("limit") or ["20"])[0])
                    hits = ctx.get_analyst().store.search_history(q, limit=limit)
                    self._send_json(200, {"query": q, "count": len(hits), "results": hits})
                    return

                if path == "/api/analyst/macros":
                    self._send_json(200, {"macros": ctx.get_analyst().get_macros()})
                    return

                if path == "/api/analyst/slash-commands":
                    from core.analyst_engine import DEFAULT_SLASH_COMMANDS

                    self._send_json(200, {"commands": DEFAULT_SLASH_COMMANDS})
                    return

                if path.startswith("/api/analyst/turns/"):
                    rest_t = path[len("/api/analyst/turns/"):]
                    if rest_t.endswith("/stream"):
                        turn_id = urllib.parse.unquote(rest_t[:-len("/stream")])
                        self._send_sse_stream(ctx.get_analyst().stream_turn_sse(turn_id))
                        return
                    turn_id = urllib.parse.unquote(rest_t)
                    turn = ctx.get_analyst().store.get_turn(turn_id)
                    if not turn:
                        self._send_json(404, {"error": f"Unknown turn_id '{turn_id}'"})
                        return
                    self._send_json(200, turn)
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

                if path.startswith("/api/audio/"):
                    raw_name = urllib.parse.unquote(path[len("/api/audio/"):])
                    download_flag = (qs.get("download") or ["0"])[0] in ("1", "true", "yes")
                    status_code, data, mime, dl_name = ctx.load_audio_bytes(raw_name, download=download_flag)
                    if status_code != 200 or data is None:
                        err_msg = (
                            "Audio file not found"
                            if status_code == 404
                            else ("ffmpeg required for .amr inline playback; use ?download=1" if status_code == 501 else "Audio transcode error")
                        )
                        self._send_json(status_code, {"error": err_msg})
                        return
                    total = len(data)
                    range_hdr = self.headers.get("Range")
                    if range_hdr and not download_flag:
                        br = _parse_byte_range(range_hdr, total)
                        if br == (-1, -1):
                            self.send_response(416)
                            self.send_header("Content-Range", f"bytes */{total}")
                            self.end_headers()
                            return
                        if br is not None:
                            start, end = br
                            chunk = data[start : end + 1]
                            self.send_response(206)
                            self._send_cors_headers()
                            self.send_header("Content-Type", mime)
                            self.send_header("Accept-Ranges", "bytes")
                            self.send_header("Content-Range", f"bytes {start}-{end}/{total}")
                            self.send_header("Content-Length", str(len(chunk)))
                            self.end_headers()
                            self.wfile.write(chunk)
                            return
                    self.send_response(200)
                    self._send_cors_headers()
                    self.send_header("Content-Type", mime)
                    self.send_header("Accept-Ranges", "bytes")
                    if download_flag and dl_name:
                        safe_dl = dl_name.replace('"', "")
                        self.send_header("Content-Disposition", f'attachment; filename="{safe_dl}"')
                    self.send_header("Content-Length", str(total))
                    self.end_headers()
                    self.wfile.write(data)
                    return

                if path.startswith("/api/transcript/"):
                    raw_name = urllib.parse.unquote(path[len("/api/transcript/"):])
                    payload = ctx.get_transcript_payload(raw_name)
                    if not payload:
                        self._send_json(404, {"error": "Transcript not found"})
                        return
                    self._send_json(200, payload)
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
            if not self._check_host_header():
                return
            parsed = urllib.parse.urlparse(self.path)
            if not self._check_mutation_guards(parsed.path):
                return
            if not self._check_layer2_auth("POST", parsed.path):
                return
            try:
                if parsed.path == "/api/auth/login":
                    payload = self._read_json_body()
                    auth = ctx.get_auth_manager()
                    st_code, body, sess_info = auth.login_3fa(
                        username=str(payload.get("username") or ""),
                        passphrase=str(payload.get("passphrase") or ""),
                        password=str(payload.get("password") or ""),
                        totp=str(payload.get("totp") or ""),
                        client_ip=self._client_ip(),
                    )
                    extra: List[Tuple[str, str]] = []
                    if sess_info:
                        tok, max_age = sess_info
                        extra.append(("Set-Cookie", auth.build_set_cookie_header(tok, max_age, secure=self._is_https_request())))
                    if st_code == 429 and body.get("retry_after"):
                        extra.append(("Retry-After", str(body["retry_after"])))
                    self._send_json(st_code, body, extra_headers=extra)
                    return

                if parsed.path == "/api/auth/logout":
                    payload = self._read_json_body()
                    auth = ctx.get_auth_manager()
                    sess = self._current_session()
                    if sess and payload.get("revoke_all"):
                        auth.revoke_user_sessions(sess["username"])
                    self._send_json(
                        200,
                        {"ok": True, "logged_out": True},
                        extra_headers=[("Set-Cookie", auth.build_clear_cookie_header(secure=self._is_https_request()))],
                    )
                    return

                if parsed.path == "/api/auth/webauthn/register/options":
                    auth = ctx.get_auth_manager()
                    sess = self._current_session()
                    if not sess:
                        self._send_json(401, {"ok": False, "error": "auth_required", "message": "Sign in with 3FA first to enroll a passkey."})
                        return
                    st_code, body = auth.begin_passkey_registration(
                        username=sess["username"],
                        rp_id=self._rp_id(),
                        origin=(self.headers.get("Origin") or "").strip(),
                    )
                    self._send_json(st_code, body)
                    return

                if parsed.path == "/api/auth/webauthn/register/verify":
                    auth = ctx.get_auth_manager()
                    sess = self._current_session()
                    if not sess:
                        self._send_json(401, {"ok": False, "error": "auth_required"})
                        return
                    payload = self._read_json_body()
                    st_code, body = auth.complete_passkey_registration(
                        username=sess["username"],
                        payload=payload,
                        expected_origins=self._expected_origins(),
                    )
                    self._send_json(st_code, body)
                    return

                if parsed.path == "/api/auth/webauthn/login/options":
                    payload = self._read_json_body()
                    auth = ctx.get_auth_manager()
                    st_code, body = auth.begin_passkey_login(
                        username=str(payload.get("username") or ""),
                        rp_id=self._rp_id(),
                        origin=(self.headers.get("Origin") or "").strip(),
                    )
                    self._send_json(st_code, body)
                    return

                if parsed.path == "/api/auth/webauthn/login/verify":
                    payload = self._read_json_body()
                    auth = ctx.get_auth_manager()
                    st_code, body, sess_info = auth.complete_passkey_login(
                        payload=payload,
                        client_ip=self._client_ip(),
                        expected_origins=self._expected_origins(),
                    )
                    extra = []
                    if sess_info:
                        tok, max_age = sess_info
                        extra.append(("Set-Cookie", auth.build_set_cookie_header(tok, max_age, secure=self._is_https_request())))
                    if st_code == 429 and body.get("retry_after"):
                        extra.append(("Retry-After", str(body["retry_after"])))
                    self._send_json(st_code, body, extra_headers=extra)
                    return

                if parsed.path in ("/api/gcal/events", "/api/calendar/events"):
                    payload = self._read_json_body()
                    if not payload.get("title") or not payload.get("start"):
                        self._send_json(400, {"error": "Both 'title' and 'start' are required."})
                        return
                    ev = ctx.gcal_create_event(payload)
                    self._send_json(201, ev)
                    return
                if parsed.path == "/api/reminders":
                    payload = self._read_json_body()
                    analyst = ctx.get_analyst()
                    created = analyst.create_focus_reminder_dual(payload)
                    self._send_json(
                        201,
                        {
                            "ok": True,
                            "reminder": created["reminder"],
                            "gcal_sync": created["gcal_sync"],
                            "local_vault_sync": created.get("local_vault_sync"),
                        },
                    )
                    return

                if parsed.path == "/api/reminders/tick":
                    analyst = ctx.get_analyst()
                    fired = analyst.reminders.tick_due_reminders(
                        public_base_url=analyst.public_base_url(),
                        delivery_fn=analyst.build_ntfy_sink(),
                    )
                    self._send_json(200, {"ok": True, "fired_count": len(fired), "fired": fired})
                    return

                if parsed.path == "/api/reminders/seed":
                    payload = self._read_json_body()
                    res = ctx.get_analyst().seed_focus_queue_from_mcp(
                        date_str=payload.get("date") or None,
                        default_assignee=payload.get("assignee") or None,
                    )
                    self._send_json(200 if res.get("ok") else 502, res)
                    return

                if parsed.path == "/api/reminders/action":
                    qs = urllib.parse.parse_qs(parsed.query)
                    payload = self._read_json_body()
                    tok = str(payload.get("token") or (qs.get("token") or [""])[0]).strip()
                    analyst = ctx.get_analyst()
                    st_code, res = analyst.reminders.execute_signed_action(tok)
                    if st_code == 200 and res.get("reminder"):
                        act_raw = str(res.get("action") or "")
                        sync_act = "snooze" if act_raw.startswith("snooze") else act_raw
                        res["gcal_sync"] = analyst.sync_reminder_lifecycle_to_gcal(res["reminder"], sync_act)
                    self._send_json(st_code, res)
                    return

                m_native_rem = re.match(r"^/api/reminders/(\d+)/(done|snooze|dismiss)$", parsed.path)
                if m_native_rem:
                    rem_id, rem_action = int(m_native_rem.group(1)), m_native_rem.group(2)
                    payload = self._read_json_body()
                    analyst = ctx.get_analyst()
                    store = analyst.reminders
                    if rem_action == "done":
                        updated = store.mark_done(rem_id, note=str(payload.get("note") or ""))
                    elif rem_action == "snooze":
                        updated = store.snooze(rem_id, minutes=int(payload.get("minutes") or 15))
                    else:
                        updated = store.dismiss(rem_id, note=str(payload.get("note") or ""))
                    if not updated:
                        self._send_json(404, {"ok": False, "error": f"Reminder {rem_id} not found."})
                        return
                    gcal_sync = analyst.sync_reminder_lifecycle_to_gcal(updated, rem_action)
                    self._send_json(200, {"ok": True, "reminder": updated, "gcal_sync": gcal_sync})
                    return

                if parsed.path == "/api/analyst/persona":
                    payload = self._read_json_body()
                    saved = ctx.get_analyst().save_persona(payload)
                    self._send_json(200, ctx.get_analyst().public_persona(saved))
                    return

                if parsed.path == "/api/analyst/chat":
                    payload = self._read_json_body()
                    prompt = str(payload.get("prompt") or "").strip()
                    if not prompt:
                        self._send_json(400, {"error": "Missing required 'prompt'."})
                        return
                    analyst = ctx.get_analyst()
                    started = analyst.start_turn(
                        prompt,
                        thread_id=payload.get("thread_id") or None,
                        turn_id=payload.get("turn_id") or None,
                    )
                    want_stream = bool(payload.get("stream")) or ("text/event-stream" in (self.headers.get("Accept") or ""))
                    if want_stream:
                        self._send_sse_stream(analyst.stream_turn_sse(started["turn_id"]))
                        return
                    self._send_json(202, started)
                    return

                if parsed.path == "/api/analyst/threads":
                    payload = self._read_json_body()
                    thr = ctx.get_analyst().store.create_new_thread(
                        title=payload.get("title") or None,
                        handoff_summary=str(payload.get("handoff_summary") or ""),
                        seal_previous=True,
                    )
                    self._send_json(201, thr)
                    return

                if parsed.path == "/api/analyst/macros":
                    payload = self._read_json_body()
                    if payload.get("reset"):
                        saved = ctx.get_analyst().reset_macros()
                    else:
                        saved = ctx.get_analyst().save_macros(payload.get("macros") or [])
                    self._send_json(200, {"macros": saved})
                    return

                if parsed.path == "/api/analyst/approve":
                    payload = self._read_json_body()
                    aid = str(payload.get("approval_id") or "").strip()
                    if not aid:
                        self._send_json(400, {"error": "Missing required 'approval_id'."})
                        return
                    approve_flag = bool(payload.get("approve", True))
                    approved_by = str(payload.get("approved_by") or "").strip()
                    st_code, res = ctx.get_analyst().resolve_approval(
                        aid, approve=approve_flag, approved_by=approved_by
                    )
                    self._send_json(st_code, res)
                    return

                if parsed.path == "/api/analyst/tts":
                    payload = self._read_json_body()
                    st_code, ctype, raw_bytes = ctx.get_analyst().synthesize_tts(
                        str(payload.get("text") or ""),
                        voice=str(payload.get("voice") or "en-US-AriaNeural"),
                    )
                    self.send_response(st_code)
                    self._send_cors_headers()
                    self.send_header("Content-Type", ctype)
                    self.send_header("Content-Length", str(len(raw_bytes)))
                    self.end_headers()
                    self.wfile.write(raw_bytes)
                    return

                m_rem = re.match(r"^/api/concierge/reminders/(\d+)/(done|snooze|dismiss)$", parsed.path)
                if m_rem:
                    rem_id, rem_action = int(m_rem.group(1)), m_rem.group(2)
                    payload = self._read_json_body()
                    status_code, res = ctx.act_on_concierge_reminder(rem_id, rem_action, payload)
                    self._send_json(status_code, res)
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
            if not self._check_host_header():
                return
            parsed = urllib.parse.urlparse(self.path)
            if not self._check_mutation_guards(parsed.path):
                return
            if not self._check_layer2_auth("PATCH", parsed.path):
                return
            try:
                if parsed.path.startswith("/api/gcal/events/") or parsed.path.startswith("/api/calendar/events/"):
                    prefix = "/api/gcal/events/" if parsed.path.startswith("/api/gcal/events/") else "/api/calendar/events/"
                    ev_id = urllib.parse.unquote(parsed.path[len(prefix):])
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
            if not self._check_host_header():
                return
            parsed = urllib.parse.urlparse(self.path)
            if not self._check_mutation_guards(parsed.path):
                return
            if not self._check_layer2_auth("DELETE", parsed.path):
                return
            qs = urllib.parse.parse_qs(parsed.query)
            try:
                if parsed.path.startswith("/api/auth/webauthn/passkeys/"):
                    sess = self._current_session()
                    if not sess:
                        self._send_json(401, {"ok": False, "error": "auth_required"})
                        return
                    cred_id = urllib.parse.unquote(parsed.path[len("/api/auth/webauthn/passkeys/"):])
                    ok = ctx.get_auth_manager().remove_passkey(username=sess["username"], cred_id=cred_id)
                    self._send_json(200 if ok else 404, {"ok": ok, "id": cred_id})
                    return
                if parsed.path.startswith("/api/gcal/events/") or parsed.path.startswith("/api/calendar/events/"):
                    prefix = "/api/gcal/events/" if parsed.path.startswith("/api/gcal/events/") else "/api/calendar/events/"
                    ev_id = urllib.parse.unquote(parsed.path[len(prefix):])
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

    ctx = WebUIContext()
    srv = create_server(host=args.host, port=args.port, ctx=ctx)
    watchdog = None
    try:
        from core.reminder_engine import ReminderWatchdog

        analyst = ctx.get_analyst()
        interval_s = int(os.environ.get("AIM_WATCHDOG_INTERVAL_SEC") or "60")
        if interval_s > 0:
            watchdog = ReminderWatchdog(
                analyst.reminders,
                interval_seconds=interval_s,
                public_base_url=analyst.public_base_url(),
                delivery_fn=analyst.build_ntfy_sink(),
            )
            watchdog.start()
    except Exception:
        watchdog = None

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
        if watchdog is not None:
            watchdog.stop()
        srv.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
