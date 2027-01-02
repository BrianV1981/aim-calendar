#!/usr/bin/env python3
"""
A.I.M. Calendar — Direct Zero-tmux AI Office Manager / Analyst Engine (Issue #57)

Brings proven backend patterns from A.I.M. Analyst to `aim-calendar` with zero
extra runtime frameworks:
  - Provider-agnostic OpenAI-compatible tool-calling loop (DeepSeek / Gemini / local Ollama)
  - Talks directly to `aim-calendar`'s scoped Streamable HTTP MCP server (`:8767/mcp`)
    or an injected in-process MCP backend for deterministic testing
  - Two-Tier Autonomy: Tier-1 tools run autonomously; Tier-2 mutations (e.g. `update_calendar_event`)
    emit inline approval proposals and only execute after explicit human `POST /api/analyst/approve`
  - Persistent `turn_id` async execution with SQLite `conversations.db` + FTS5 history search,
    `300k/500k` Baton-Relay rollovers, 15s SSE keepalive streaming, and mobile poll reconnect
  - Customizable Macro Pills, `/` Slash Commands (with deterministic zero-LLM fallback),
    scrubbed tool events + deep-links into Timeline / Call Audio / Full Transcript / Schedule,
    and optional Neural TTS (`edge-tts` with clean browser Web Speech fallback).
"""

from __future__ import annotations

import dataclasses
import json
import os
import queue
import re
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import time
import urllib.parse
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

import requests

from core.reminder_engine import DEFAULT_GCAL_REMINDERS, ReminderStore, build_ntfy_delivery_sink

_REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

TIER2_TOOLS = frozenset({"update_calendar_event"})
DEFAULT_SOFT_TOKENS = 300_000
DEFAULT_HARD_TOKENS = 500_000
DEFAULT_MAX_TOOL_ROUNDS = 8
DEFAULT_SSE_KEEPALIVE_S = 15.0

DEFAULT_MACROS: List[Dict[str, Any]] = [
    {
        "id": "morning-briefing",
        "label": "Morning Briefing",
        "prompt": "Give me a concise Morning Briefing: summarize today's urgent business signals, unreturned calls, and upcoming schedule for the next 3 days.",
        "pinned": True,
        "voice_triggers": ["morning briefing", "brief me"],
    },
    {
        "id": "unreturned-calls",
        "label": "Unreturned Calls",
        "prompt": "Check today's timeline and recent business signals for missed calls, voicemails, or callbacks that still need follow-up.",
        "pinned": True,
        "voice_triggers": ["unreturned calls", "missed calls"],
    },
    {
        "id": "next-3-days",
        "label": "Next 3 Days",
        "prompt": "List all scheduled jobs and calendar events for the next 3 days with times, locations, and any reminders.",
        "pinned": True,
        "voice_triggers": ["next three days", "next 3 days"],
    },
    {
        "id": "open-estimates",
        "label": "Open Estimates",
        "prompt": "Search our business exocortex for recent estimate and quote requests and list any that need a follow-up.",
        "pinned": True,
        "voice_triggers": ["open estimates", "open quotes"],
    },
    {
        "id": "add-reminder",
        "label": "Add Reminder",
        "prompt": "/remind ",
        "pinned": True,
        "voice_triggers": ["add reminder"],
    },
]

DEFAULT_SLASH_COMMANDS: List[Dict[str, str]] = [
    {"command": "/briefing", "description": "Run deterministic + AI Morning Briefing (signals + 3-day schedule)"},
    {"command": "/signals", "description": "List today's classified business signals (leads, reschedules, callbacks)"},
    {"command": "/schedule", "description": "Show upcoming Google Calendar events for the next 7 days"},
    {"command": "/search", "description": "Search calls, SMS/MMS, emails, and calendar notes (usage: /search <query>)"},
    {"command": "/remind", "description": "Draft or create a Tier-1 internal reminder (usage: /remind <title> at <YYYY-MM-DDTHH:MM>)"},
    {"command": "/new", "description": "Seal current thread and start a fresh Baton-Relay generation"},
]

SYSTEM_PROMPT = (
    "You are the A.I.M. Calendar AI Office Manager — a concise, factual, local-first executive assistant "
    "operating strictly through scoped MCP tools. "
    "Never hallucinate dates, phone numbers, quotes, or calendar entries: call the provided MCP tools first. "
    "Tier-1 tools (read, search, signals, internal reminders, local drafts) are autonomous. "
    "Tier-2 mutations (like updating an existing booked calendar event) require explicit human operator approval "
    "via the approval card. Keep answers structured, concise, and end every reply with a short plain-English "
    "'🔊 <spoken summary>' line suitable for hands-free audio playback."
)


def estimate_tokens(text: str) -> int:
    if not text:
        return 0
    return max(1, len(text) // 4)


def extract_spoken_summary(text: str) -> str:
    """Extracts the plain-English spoken summary following `🔊`, or builds a clean fallback."""
    if not text:
        return ""
    m = re.search(r"🔊\s*(.+)$", text, re.DOTALL)
    raw = m.group(1).strip() if m else text.strip()
    cleaned = re.sub(r"```[\s\S]*?```", " ", raw)
    cleaned = re.sub(r"`([^`]+)`", r"\1", cleaned)
    cleaned = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", cleaned)
    cleaned = re.sub(r"[*_~]+", "", cleaned)
    cleaned = re.sub(r"[#>]+", " ", cleaned)
    cleaned = " ".join(cleaned.split())
    if not m and len(cleaned) > 360:
        cleaned = cleaned[:357].rsplit(" ", 1)[0] + "..."
    return cleaned


@dataclasses.dataclass(frozen=True)
class AnalystLLMConfig:
    provider: str
    base_url: str
    model: str
    api_key: str
    temperature: float = 0.2
    timeout_s: int = 60

    @classmethod
    def from_env(cls, env: Optional[Dict[str, str]] = None) -> "AnalystLLMConfig":
        em = dict(env or {})
        em.update({k: v for k, v in os.environ.items() if k.startswith(("AIM_ANALYST_", "DEEPSEEK_", "OLLAMA_"))})

        api_key = (
            em.get("AIM_ANALYST_API_KEY")
            or em.get("DEEPSEEK_API_KEY")
            or ""
        ).strip()
        base_url = (em.get("AIM_ANALYST_BASE_URL") or "").strip().rstrip("/")
        model = (em.get("AIM_ANALYST_MODEL") or "").strip()
        provider = (em.get("AIM_ANALYST_PROVIDER") or "").strip().lower()

        if not base_url:
            if api_key and (not provider or provider == "deepseek"):
                base_url = "https://api.deepseek.com/v1"
                provider = "deepseek"
                model = model or "deepseek-chat"
            else:
                ollama_host = (em.get("OLLAMA_HOST") or "http://127.0.0.1:11434").strip().rstrip("/")
                if not ollama_host.startswith("http"):
                    ollama_host = f"http://{ollama_host}"
                base_url = f"{ollama_host}/v1"
                provider = provider or "ollama"
                model = model or "qwen3.5:4b"
        else:
            if not provider:
                if "deepseek" in base_url:
                    provider = "deepseek"
                elif "11434" in base_url or "ollama" in base_url:
                    provider = "ollama"
                elif "generativelanguage" in base_url:
                    provider = "gemini"
                else:
                    provider = "openai_compatible"
            model = model or ("deepseek-chat" if provider == "deepseek" else "qwen3.5:4b")

        temp = float(em.get("AIM_ANALYST_TEMPERATURE") or 0.2)
        timeout_s = int(em.get("AIM_ANALYST_TIMEOUT_S") or 60)
        return cls(
            provider=provider,
            base_url=base_url,
            model=model,
            api_key=api_key,
            temperature=temp,
            timeout_s=timeout_s,
        )


class ScopedMCPBridge:
    """Calls `aim-calendar` `:8767/mcp` over Streamable HTTP (or an in-process MCP backend)."""

    def __init__(
        self,
        *,
        mcp_url: str = "http://127.0.0.1:8767/mcp",
        mcp_token: str = "",
        in_process_backend: Any = None,
        http_session_factory: Optional[Callable[[], requests.Session]] = None,
    ):
        self.mcp_url = (mcp_url or "http://127.0.0.1:8767/mcp").strip()
        self.mcp_token = (mcp_token or "").strip()
        self.in_process_backend = in_process_backend
        self.http_session_factory = http_session_factory
        self._session_id: Optional[str] = None
        self._lock = threading.Lock()
        self._req_id = 0

    def _next_id(self) -> int:
        self._req_id += 1
        return self._req_id

    def _rpc(self, method: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        sess = self.http_session_factory() if self.http_session_factory else requests
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        if self.mcp_token:
            headers["Authorization"] = f"Bearer {self.mcp_token}"
        if self._session_id:
            headers["Mcp-Session-Id"] = self._session_id

        payload: Dict[str, Any] = {"jsonrpc": "2.0", "id": self._next_id(), "method": method}
        if params is not None:
            payload["params"] = params

        resp = sess.post(self.mcp_url, json=payload, headers=headers, timeout=15)
        if resp.status_code == 404 and self._session_id:
            self._session_id = None
            headers.pop("Mcp-Session-Id", None)
            resp = sess.post(self.mcp_url, json=payload, headers=headers, timeout=15)
        resp.raise_for_status()
        new_sid = resp.headers.get("Mcp-Session-Id") or resp.headers.get("mcp-session-id")
        if new_sid:
            self._session_id = new_sid
        return resp.json()

    def _ensure_initialized(self) -> None:
        if self.in_process_backend is not None or self._session_id:
            return
        with self._lock:
            if self._session_id:
                return
            self._rpc(
                "initialize",
                {
                    "protocolVersion": "2025-03-26",
                    "clientInfo": {"name": "aim-calendar-analyst", "version": "1.4.0"},
                    "capabilities": {},
                },
            )

    def list_tools(self) -> List[Dict[str, Any]]:
        if self.in_process_backend is not None:
            return list(self.in_process_backend.tool_definitions())
        self._ensure_initialized()
        data = self._rpc("tools/list")
        return list((data.get("result") or {}).get("tools") or [])

    def call_tool(self, name: str, arguments: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        args = dict(arguments or {})
        if self.in_process_backend is not None:
            try:
                return {"ok": True, "data": self.in_process_backend.call_tool(name, args)}
            except Exception as exc:
                return {"ok": False, "error": str(exc)}
        self._ensure_initialized()
        data = self._rpc("tools/call", {"name": name, "arguments": args})
        if "error" in data:
            return {"ok": False, "error": (data["error"] or {}).get("message") or "MCP RPC error"}
        res = data.get("result") or {}
        if res.get("isError"):
            content_list = res.get("content") or []
            msg = content_list[0].get("text") if content_list else "MCP tool error"
            return {"ok": False, "error": str(msg)}
        structured = res.get("structuredContent")
        if structured is not None:
            return {"ok": True, "data": structured}
        content_list = res.get("content") or []
        txt = content_list[0].get("text") if content_list else "{}"
        try:
            return {"ok": True, "data": json.loads(txt)}
        except Exception:
            return {"ok": True, "data": {"text": txt}}


class AnalystThreadStore:
    """SQLite-backed multi-thread conversation, Baton-Relay, FTS5 history & persistent `turn_id` store."""

    def __init__(self, db_path: str):
        self.db_path = os.path.abspath(db_path)
        os.makedirs(os.path.dirname(self.db_path), exist_ok=True)
        self._lock = threading.RLock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=15.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        return conn

    def _init_db(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS threads (
                    thread_id TEXT PRIMARY KEY,
                    gen_number INTEGER NOT NULL,
                    title TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'active',
                    tokens_est INTEGER NOT NULL DEFAULT 0,
                    handoff_summary TEXT NOT NULL DEFAULT '',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    sealed_at REAL
                );
                CREATE TABLE IF NOT EXISTS messages (
                    message_id TEXT PRIMARY KEY,
                    thread_id TEXT NOT NULL REFERENCES threads(thread_id) ON DELETE CASCADE,
                    gen_number INTEGER NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    spoken_summary TEXT NOT NULL DEFAULT '',
                    tool_events_json TEXT NOT NULL DEFAULT '[]',
                    pending_approvals_json TEXT NOT NULL DEFAULT '[]',
                    created_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_messages_thread ON messages(thread_id, created_at);
                CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5(
                    message_id UNINDEXED,
                    thread_id UNINDEXED,
                    role UNINDEXED,
                    content
                );
                CREATE TABLE IF NOT EXISTS turns (
                    turn_id TEXT PRIMARY KEY,
                    thread_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    prompt TEXT NOT NULL,
                    content TEXT NOT NULL DEFAULT '',
                    spoken_summary TEXT NOT NULL DEFAULT '',
                    tool_events_json TEXT NOT NULL DEFAULT '[]',
                    pending_approvals_json TEXT NOT NULL DEFAULT '[]',
                    action_links_json TEXT NOT NULL DEFAULT '[]',
                    error TEXT NOT NULL DEFAULT '',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS pending_approvals (
                    approval_id TEXT PRIMARY KEY,
                    thread_id TEXT NOT NULL,
                    turn_id TEXT NOT NULL,
                    tool TEXT NOT NULL,
                    arguments_json TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    approved_by TEXT NOT NULL DEFAULT '',
                    result_json TEXT NOT NULL DEFAULT '{}',
                    created_at REAL NOT NULL,
                    resolved_at REAL
                );
                """
            )
            try:
                os.chmod(self.db_path, 0o600)
            except OSError:
                pass

    def get_or_create_active_thread(self) -> Dict[str, Any]:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM threads WHERE status = 'active' ORDER BY gen_number DESC LIMIT 1"
            ).fetchone()
            if row:
                return dict(row)
            return self.create_new_thread(title="Gen 1 — Office Manager", conn=conn)

    def create_new_thread(
        self,
        *,
        title: Optional[str] = None,
        handoff_summary: str = "",
        seal_previous: bool = False,
        conn: Optional[sqlite3.Connection] = None,
    ) -> Dict[str, Any]:
        now = time.time()
        with self._lock:
            own_conn = conn is None
            c = conn or self._connect()
            try:
                if seal_previous:
                    c.execute(
                        "UPDATE threads SET status = 'sealed', sealed_at = ?, updated_at = ? WHERE status = 'active'",
                        (now, now),
                    )
                max_row = c.execute("SELECT COALESCE(MAX(gen_number), 0) AS mx FROM threads").fetchone()
                next_gen = int(max_row["mx"]) + 1
                tid = f"thr_{uuid.uuid4().hex[:12]}"
                resolved_title = title or f"Gen {next_gen} — Office Manager"
                c.execute(
                    """
                    INSERT INTO threads(thread_id, gen_number, title, status, tokens_est, handoff_summary, created_at, updated_at)
                    VALUES (?, ?, ?, 'active', ?, ?, ?, ?)
                    """,
                    (tid, next_gen, resolved_title, estimate_tokens(handoff_summary), handoff_summary, now, now),
                )
                if own_conn:
                    c.commit()
                return {
                    "thread_id": tid,
                    "gen_number": next_gen,
                    "title": resolved_title,
                    "status": "active",
                    "tokens_est": estimate_tokens(handoff_summary),
                    "handoff_summary": handoff_summary,
                    "created_at": now,
                    "updated_at": now,
                    "sealed_at": None,
                }
            finally:
                if own_conn:
                    c.close()

    def list_threads(self, limit: int = 30) -> List[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT t.*,
                       (SELECT COUNT(*) FROM messages m WHERE m.thread_id = t.thread_id) AS message_count,
                       (SELECT content FROM messages m WHERE m.thread_id = t.thread_id ORDER BY m.created_at DESC LIMIT 1) AS last_preview
                FROM threads t
                ORDER BY t.gen_number DESC
                LIMIT ?
                """,
                (max(1, min(int(limit), 100)),),
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["last_preview"] = (d.get("last_preview") or "")[:140]
                out.append(d)
            return out

    def get_thread_messages(self, thread_id: str, limit: int = 100) -> List[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM messages WHERE thread_id = ? ORDER BY created_at ASC LIMIT ?",
                (thread_id, max(1, min(int(limit), 500))),
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["tool_events"] = json.loads(d.pop("tool_events_json", "[]") or "[]")
                d["pending_approvals"] = json.loads(d.pop("pending_approvals_json", "[]") or "[]")
                out.append(d)
            return out

    def append_message(
        self,
        thread_id: str,
        gen_number: int,
        role: str,
        content: str,
        *,
        spoken_summary: str = "",
        tool_events: Optional[List[Dict[str, Any]]] = None,
        pending_approvals: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        now = time.time()
        mid = f"msg_{uuid.uuid4().hex[:12]}"
        toks = estimate_tokens(content)
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO messages(
                    message_id, thread_id, gen_number, role, content, spoken_summary,
                    tool_events_json, pending_approvals_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    mid,
                    thread_id,
                    gen_number,
                    role,
                    content,
                    spoken_summary,
                    json.dumps(tool_events or []),
                    json.dumps(pending_approvals or []),
                    now,
                ),
            )
            conn.execute(
                "INSERT INTO messages_fts(message_id, thread_id, role, content) VALUES (?, ?, ?, ?)",
                (mid, thread_id, role, content),
            )
            conn.execute(
                "UPDATE threads SET tokens_est = tokens_est + ?, updated_at = ? WHERE thread_id = ?",
                (toks, now, thread_id),
            )
            conn.commit()
        return {
            "message_id": mid,
            "thread_id": thread_id,
            "gen_number": gen_number,
            "role": role,
            "content": content,
            "spoken_summary": spoken_summary,
            "tool_events": tool_events or [],
            "pending_approvals": pending_approvals or [],
            "created_at": now,
        }

    def search_history(self, query: str, limit: int = 20) -> List[Dict[str, Any]]:
        q = (query or "").strip()
        if not q:
            return []
        safe_q = " ".join(re.findall(r"[A-Za-z0-9_]+", q))
        if not safe_q:
            return []
        with self._lock, self._connect() as conn:
            try:
                rows = conn.execute(
                    """
                    SELECT m.message_id, m.thread_id, m.gen_number, m.role, m.content, m.created_at, t.title AS thread_title
                    FROM messages_fts f
                    JOIN messages m ON m.message_id = f.message_id
                    JOIN threads t ON t.thread_id = m.thread_id
                    WHERE messages_fts MATCH ?
                    ORDER BY m.created_at DESC
                    LIMIT ?
                    """,
                    (safe_q, max(1, min(int(limit), 50))),
                ).fetchall()
            except sqlite3.OperationalError:
                rows = conn.execute(
                    """
                    SELECT m.message_id, m.thread_id, m.gen_number, m.role, m.content, m.created_at, t.title AS thread_title
                    FROM messages m
                    JOIN threads t ON t.thread_id = m.thread_id
                    WHERE lower(m.content) LIKE ?
                    ORDER BY m.created_at DESC
                    LIMIT ?
                    """,
                    (f"%{q.lower()}%", max(1, min(int(limit), 50))),
                ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["snippet"] = " ".join(str(d.get("content") or "").split())[:220]
                out.append(d)
            return out

    def create_turn(self, turn_id: str, thread_id: str, prompt: str) -> Dict[str, Any]:
        now = time.time()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO turns(
                    turn_id, thread_id, status, prompt, content, spoken_summary,
                    tool_events_json, pending_approvals_json, action_links_json, error, created_at, updated_at
                ) VALUES (?, ?, 'running', ?, '', '', '[]', '[]', '[]', '', ?, ?)
                """,
                (turn_id, thread_id, prompt, now, now),
            )
            conn.commit()
        return {"turn_id": turn_id, "thread_id": thread_id, "status": "running", "prompt": prompt}

    def update_turn(
        self,
        turn_id: str,
        *,
        status: str,
        content: str = "",
        spoken_summary: str = "",
        tool_events: Optional[List[Dict[str, Any]]] = None,
        pending_approvals: Optional[List[Dict[str, Any]]] = None,
        action_links: Optional[List[Dict[str, Any]]] = None,
        error: str = "",
    ) -> None:
        now = time.time()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                UPDATE turns
                SET status = ?, content = ?, spoken_summary = ?, tool_events_json = ?,
                    pending_approvals_json = ?, action_links_json = ?, error = ?, updated_at = ?
                WHERE turn_id = ?
                """,
                (
                    status,
                    content,
                    spoken_summary,
                    json.dumps(tool_events or []),
                    json.dumps(pending_approvals or []),
                    json.dumps(action_links or []),
                    error,
                    now,
                    turn_id,
                ),
            )
            conn.commit()

    def get_turn(self, turn_id: str) -> Optional[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM turns WHERE turn_id = ?", (turn_id,)).fetchone()
            if not row:
                return None
            d = dict(row)
            d["tool_events"] = json.loads(d.pop("tool_events_json", "[]") or "[]")
            d["pending_approvals"] = json.loads(d.pop("pending_approvals_json", "[]") or "[]")
            d["action_links"] = json.loads(d.pop("action_links_json", "[]") or "[]")
            return d

    def create_approval(
        self,
        *,
        thread_id: str,
        turn_id: str,
        tool: str,
        arguments: Dict[str, Any],
        summary: str,
    ) -> Dict[str, Any]:
        aid = f"apr_{uuid.uuid4().hex[:10]}"
        now = time.time()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO pending_approvals(
                    approval_id, thread_id, turn_id, tool, arguments_json, summary, status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'pending', ?)
                """,
                (aid, thread_id, turn_id, tool, json.dumps(arguments), summary, now),
            )
            conn.commit()
        return {
            "approval_id": aid,
            "thread_id": thread_id,
            "turn_id": turn_id,
            "tool": tool,
            "arguments": arguments,
            "summary": summary,
            "status": "pending",
            "created_at": now,
        }

    def get_approval(self, approval_id: str) -> Optional[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM pending_approvals WHERE approval_id = ?", (approval_id,)).fetchone()
            if not row:
                return None
            d = dict(row)
            d["arguments"] = json.loads(d.pop("arguments_json", "{}") or "{}")
            d["result"] = json.loads(d.pop("result_json", "{}") or "{}")
            return d

    def resolve_approval(self, approval_id: str, *, status: str, approved_by: str, result: Dict[str, Any]) -> None:
        now = time.time()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                UPDATE pending_approvals
                SET status = ?, approved_by = ?, result_json = ?, resolved_at = ?
                WHERE approval_id = ?
                """,
                (status, approved_by, json.dumps(result), now, approval_id),
            )
            conn.commit()

    def list_pending_approvals(self) -> List[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM pending_approvals WHERE status = 'pending' ORDER BY created_at DESC LIMIT 20"
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["arguments"] = json.loads(d.pop("arguments_json", "{}") or "{}")
                d["result"] = json.loads(d.pop("result_json", "{}") or "{}")
                out.append(d)
            return out


def _mcp_tool_to_openai_spec(tool: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": tool["name"],
            "description": tool.get("description", ""),
            "parameters": tool.get("inputSchema") or {"type": "object", "properties": {}},
        },
    }


def _extract_action_links(tool_name: str, payload: Dict[str, Any]) -> List[Dict[str, str]]:
    """Builds scrubbed, clickable UI deep-links from MCP tool outputs (Timeline, Audio, Transcript, GCal)."""
    links: List[Dict[str, str]] = []
    seen = set()

    def _add(link: Dict[str, str]) -> None:
        k = (link.get("kind"), link.get("label"), link.get("date"), link.get("url"))
        if k not in seen and len(links) < 8:
            seen.add(k)
            links.append(link)

    if tool_name == "get_daily_timeline":
        src = ((payload.get("source") or {}).get("id")) or "primary"
        dt = payload.get("date") or ""
        if dt:
            _add({"kind": "timeline", "label": f"Open {dt} ({src})", "source": src, "date": dt})
        for ent in (payload.get("entries") or [])[:12]:
            if ent.get("transcript_url"):
                _add({
                    "kind": "transcript",
                    "label": f"Transcript: {ent.get('time', '')} {ent.get('actor') or ent.get('kind', 'Call')}".strip(),
                    "url": ent["transcript_url"],
                })
    elif tool_name == "search_exocortex":
        for hit in (payload.get("results") or [])[:5]:
            dt = hit.get("date") or ""
            src = hit.get("source") or "primary"
            if dt:
                _add({"kind": "timeline", "label": f"Open {dt} ({src})", "source": src, "date": dt})
    elif tool_name == "get_recent_business_signals":
        for sig in (payload.get("signals") or [])[:5]:
            dt = sig.get("date") or ""
            src = sig.get("source") or "primary"
            if dt:
                _add({"kind": "timeline", "label": f"{sig.get('signal')}: {dt}", "source": src, "date": dt})
    elif tool_name == "list_calendar_events":
        _add({"kind": "schedule", "label": "Open Live Schedule & Notices"})
    return links


def _summarize_tool_event(tool_name: str, result: Dict[str, Any]) -> Dict[str, Any]:
    if not result.get("ok"):
        return {"tool": tool_name, "ok": False, "summary": f"{tool_name}: {result.get('error', 'error')}"}
    data = result.get("data") or {}
    if tool_name == "get_daily_timeline":
        return {"tool": tool_name, "ok": True, "summary": f"Timeline {data.get('date')}: {data.get('total_entries', 0)} entries"}
    if tool_name == "search_exocortex":
        return {"tool": tool_name, "ok": True, "summary": f"Exocortex search: {data.get('count', 0)} matches"}
    if tool_name == "get_recent_business_signals":
        return {"tool": tool_name, "ok": True, "summary": f"Business signals: {data.get('signal_count', 0)} flagged"}
    if tool_name == "list_calendar_events":
        return {"tool": tool_name, "ok": True, "summary": f"Schedule ({data.get('account', 'gcal')}): {len(data.get('events') or [])} events"}
    if tool_name == "create_internal_reminder":
        return {"tool": tool_name, "ok": True, "summary": f"Internal reminder queued/created"}
    if tool_name == "draft_message":
        return {"tool": tool_name, "ok": True, "summary": f"Draft saved ({data.get('file_name', 'draft.md')}) — NOT SENT"}
    return {"tool": tool_name, "ok": True, "summary": f"{tool_name} completed"}


class AnalystEngine:
    """Orchestrates persistent `turn_id` async chat turns, MCP tool execution, SSE streams, and TTS."""

    def __init__(
        self,
        *,
        repo_root: str = _REPO_ROOT,
        env: Optional[Dict[str, str]] = None,
        mcp_bridge: Optional[ScopedMCPBridge] = None,
        llm_caller: Optional[Callable[[AnalystLLMConfig, List[Dict[str, Any]], List[Dict[str, Any]]], Dict[str, Any]]] = None,
        gcal_ops: Optional[Dict[str, Callable[..., Any]]] = None,
        soft_tokens: int = DEFAULT_SOFT_TOKENS,
        hard_tokens: int = DEFAULT_HARD_TOKENS,
        sse_keepalive_s: float = DEFAULT_SSE_KEEPALIVE_S,
    ):
        self.repo_root = os.path.abspath(repo_root)
        self.env = dict(env or {})
        self.gcal_ops = dict(gcal_ops or {})
        self.llm_config = AnalystLLMConfig.from_env(self.env)
        self.soft_tokens = soft_tokens
        self.hard_tokens = hard_tokens
        self.sse_keepalive_s = sse_keepalive_s

        analyst_dir = os.path.join(self.repo_root, "conversations", "analyst")
        os.makedirs(analyst_dir, exist_ok=True)
        self.store = AnalystThreadStore(os.path.join(analyst_dir, "conversations.db"))
        self.reminders = ReminderStore(os.path.join(analyst_dir, "reminders.db"))
        self.macros_path = os.path.join(analyst_dir, "macros.json")
        self.persona_path = os.path.join(analyst_dir, "persona.json")

        if mcp_bridge is not None:
            self.mcp = mcp_bridge
        else:
            mcp_url = (
                os.environ.get("AIM_ANALYST_MCP_URL")
                or self.env.get("AIM_ANALYST_MCP_URL")
                or "http://127.0.0.1:8767/mcp"
            )
            mcp_tok = (
                os.environ.get("AIM_MCP_TOKEN")
                or self.env.get("AIM_MCP_TOKEN")
                or ""
            )
            self.mcp = ScopedMCPBridge(mcp_url=mcp_url, mcp_token=mcp_tok)

        self.llm_caller = llm_caller or self._default_openai_chat
        self._pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="aim-analyst")
        self._turn_queues: Dict[str, List[queue.Queue]] = {}
        self._q_lock = threading.Lock()

    @staticmethod
    def _default_openai_chat(
        cfg: AnalystLLMConfig,
        messages: List[Dict[str, Any]],
        tools: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        url = cfg.base_url.rstrip("/")
        if not url.endswith("/chat/completions"):
            url += "/chat/completions"
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if cfg.api_key:
            headers["Authorization"] = f"Bearer {cfg.api_key}"
        payload: Dict[str, Any] = {
            "model": cfg.model,
            "messages": messages,
            "temperature": cfg.temperature,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        resp = requests.post(url, json=payload, headers=headers, timeout=cfg.timeout_s)
        resp.raise_for_status()
        return resp.json()

    @staticmethod
    def _normalize_macro(m: Any) -> Optional[Dict[str, Any]]:
        if not isinstance(m, dict):
            return None
        lbl = str(m.get("label") or "").strip()[:48]
        raw_pr = str(m.get("prompt") or "")
        if not lbl or not raw_pr.strip():
            return None
        keep_trail = raw_pr.endswith(" ")
        pr = raw_pr.strip()[:599] + (" " if keep_trail else "")
        pinned = True if "pinned" not in m else bool(m.get("pinned"))
        raw_vt = m.get("voice_triggers")
        if isinstance(raw_vt, str):
            vt_list = [x.strip().lower()[:64] for x in raw_vt.split(",") if x.strip()]
        elif isinstance(raw_vt, list):
            vt_list = [str(x).strip().lower()[:64] for x in raw_vt if str(x).strip()]
        else:
            vt_list = []
        dedup_vt: List[str] = []
        for phrase in vt_list:
            if phrase and phrase not in dedup_vt:
                dedup_vt.append(phrase)
            if len(dedup_vt) >= 6:
                break
        return {
            "id": str(m.get("id") or uuid.uuid4().hex[:8]).strip()[:40] or uuid.uuid4().hex[:8],
            "label": lbl,
            "prompt": pr,
            "pinned": pinned,
            "voice_triggers": dedup_vt,
        }

    def get_macros(self) -> List[Dict[str, Any]]:
        if os.path.isfile(self.macros_path):
            try:
                with open(self.macros_path, "r", encoding="utf-8") as mf:
                    data = json.load(mf)
                if isinstance(data, list) and data:
                    normalized = [n for n in (self._normalize_macro(x) for x in data[:32]) if n]
                    if normalized:
                        return normalized
            except Exception:
                pass
        return [dict(m, voice_triggers=list(m.get("voice_triggers") or [])) for m in DEFAULT_MACROS]

    def save_macros(self, macros: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        cleaned: List[Dict[str, Any]] = []
        for m in (macros or [])[:32]:
            norm = self._normalize_macro(m)
            if norm:
                cleaned.append(norm)
        out = cleaned or [dict(m, voice_triggers=list(m.get("voice_triggers") or [])) for m in DEFAULT_MACROS]
        with open(self.macros_path, "w", encoding="utf-8") as mf:
            json.dump(out, mf, indent=2)
        return out

    def reset_macros(self) -> List[Dict[str, Any]]:
        defaults = [dict(m, voice_triggers=list(m.get("voice_triggers") or [])) for m in DEFAULT_MACROS]
        with open(self.macros_path, "w", encoding="utf-8") as mf:
            json.dump(defaults, mf, indent=2)
        return defaults

    @staticmethod
    def _is_safe_profile_path(raw_path: str) -> bool:
        """Validates server-configured AIM_ANALYST_PROFILE_PATH against secret/sensitive files."""
        cleaned = (raw_path or "").strip()
        if not cleaned:
            return False
        try:
            real = os.path.realpath(cleaned)
        except OSError:
            return False
        if not os.path.isfile(real):
            return False
        low_real = real.lower()
        if low_real.startswith(("/etc/", "/proc/", "/sys/", "/dev/")):
            return False
        base = os.path.basename(real)
        base_low = base.lower()
        if base.startswith("."):
            return False
        _, ext = os.path.splitext(base_low)
        if ext not in (".md", ".txt"):
            return False
        parts_low = {p.lower() for p in real.replace("\\", "/").split("/") if p}
        blocked_segments = {
            ".ssh",
            ".gnupg",
            ".aws",
            ".oauth_tokens",
            ".cloudflared",
            ".config",
            ".git",
        }
        if parts_low & blocked_segments:
            return False
        if any(p.startswith(".cloudflared") for p in parts_low):
            return False
        if base_low.startswith(("id_rsa", "id_ed25519", "client_secret", "credentials", "token")):
            return False
        return True

    @staticmethod
    def public_persona(persona: Dict[str, Any]) -> Dict[str, Any]:
        """Strips internal filesystem paths and profile excerpts from HTTP responses."""
        return {k: v for k, v in persona.items() if k not in ("profile_excerpt", "profile_path")}

    def get_persona(self) -> Dict[str, Any]:
        """Returns customizable local assistant persona (defaults to generic 'AI Office Manager')."""
        em = dict(self.env)
        em.update({k: v for k, v in os.environ.items() if k.startswith(("AIM_ANALYST_", "AIM_NTFY_", "AIM_PUBLIC_"))})
        saved: Dict[str, Any] = {}
        if os.path.isfile(self.persona_path):
            try:
                with open(self.persona_path, "r", encoding="utf-8") as pf:
                    loaded = json.load(pf)
                if isinstance(loaded, dict):
                    saved = loaded
            except Exception:
                saved = {}

        name = str(saved.get("name") or em.get("AIM_ANALYST_NAME") or "AI Office Manager").strip() or "AI Office Manager"
        subtitle = str(saved.get("subtitle") or em.get("AIM_ANALYST_SUBTITLE") or "Sovereign Exocortex Assistant").strip()
        # Server-side .env / process environment ONLY (never writable via HTTP or persona.json)
        profile_path = str(em.get("AIM_ANALYST_PROFILE_PATH") or "").strip()
        raw_assignees = saved.get("assignees")
        if not isinstance(raw_assignees, list) or not raw_assignees:
            csv_a = (em.get("AIM_ANALYST_ASSIGNEES") or "operator").strip()
            raw_assignees = [x.strip().lower() for x in csv_a.split(",") if x.strip()] or ["operator"]

        profile_excerpt = ""
        if profile_path and self._is_safe_profile_path(profile_path):
            try:
                with open(os.path.realpath(profile_path), "r", encoding="utf-8", errors="ignore") as prf:
                    profile_excerpt = prf.read()[:3000].strip()
            except OSError:
                profile_excerpt = ""

        ntfy_url = str(em.get("AIM_NTFY_TOPIC_URL") or "").strip()
        return {
            "name": name,
            "subtitle": subtitle,
            "assignees": [str(a).strip().lower() for a in raw_assignees if str(a).strip()],
            "profile_loaded": bool(profile_excerpt),
            "profile_excerpt": profile_excerpt,
            "ntfy_configured": bool(ntfy_url),
        }

    def save_persona(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        cur = self.get_persona()
        name = str(payload.get("name") if payload.get("name") is not None else cur["name"]).strip()[:40] or "AI Office Manager"
        subtitle = str(payload.get("subtitle") if payload.get("subtitle") is not None else cur["subtitle"]).strip()[:90]
        assignees = payload.get("assignees")
        if isinstance(assignees, str):
            assignees = [a.strip().lower() for a in assignees.split(",") if a.strip()]
        elif not isinstance(assignees, list):
            assignees = cur["assignees"]
        # Explicitly ignore any `profile_path` supplied over HTTP (server-side .env only)
        cleaned = {
            "name": name,
            "subtitle": subtitle,
            "assignees": [str(a).strip().lower() for a in assignees if str(a).strip()][:6] or ["operator"],
        }
        with open(self.persona_path, "w", encoding="utf-8") as pf:
            json.dump(cleaned, pf, indent=2)
        return self.get_persona()

    def build_system_prompt(self) -> str:
        p = self.get_persona()
        parts = [f"Your name is {p['name']} ({p['subtitle']}).", SYSTEM_PROMPT]
        if p.get("profile_excerpt"):
            parts.append(f"\n## Operator Profile & Operating Preferences\n{p['profile_excerpt']}")
        return "\n".join(parts)

    def _local_focus_tool_specs(self) -> List[Dict[str, Any]]:
        return [
            {
                "name": "create_focus_reminder",
                "description": "Create a persistent Tier-1 Focus Queue reminder supporting dual-channel delivery (Google Calendar, ntfy mobile push, or both).",
                "inputSchema": {
                    "type": "object",
                    "required": ["title"],
                    "properties": {
                        "title": {"type": "string", "description": "Short actionable follow-up title."},
                        "contact_name": {"type": "string", "description": "Optional contact name."},
                        "phone": {"type": "string", "description": "Optional phone number for tap-to-dial."},
                        "due_at": {"type": "string", "description": "Optional ISO/local due time (defaults to now)."},
                        "priority": {"type": "string", "enum": ["normal", "high", "urgent"]},
                        "assignee": {"type": "string", "description": "Who should handle this reminder."},
                        "nag_interval_minutes": {"type": "integer", "minimum": 5, "maximum": 240},
                        "notes": {"type": "string", "description": "Extra context or quote details."},
                        "channels": {
                            "type": "array",
                            "items": {"type": "string", "enum": ["gcal", "ntfy", "local_vault"]},
                            "description": "Delivery channels (e.g., ['local_vault'], ['gcal'], ['ntfy'], or combinations).",
                        },
                        "notify_gcal": {"type": "boolean", "description": "Also create an internal-only Google Calendar reminder event."},
                        "notify_local_vault": {"type": "boolean", "description": "Also write a Markdown calendar reminder note into the configured aim-md / Obsidian local vault."},
                        "local_vault_name": {"type": "string", "description": "Optional target local vault slug when notify_local_vault is true."},
                        "notify_ntfy": {"type": "boolean", "description": "Send mobile push escalation alerts via ntfy."},
                        "gcal_account": {"type": "string", "description": "Optional target Google Calendar account email."},
                        "gcal_reminders": {"type": "string", "description": "Optional GCal alert spec (e.g., '30m:popup,30m:email,5m:popup')."},
                    },
                    "additionalProperties": False,
                },
            }
        ]

    def _is_gcal_account_allowed(self, account: str) -> bool:
        acct_low = (account or "").strip().lower()
        if not acct_low:
            return True
        em = dict(self.env)
        em.update({k: v for k, v in os.environ.items() if k.startswith("AIM_MCP_")})
        allowed_raw = (em.get("AIM_MCP_ALLOWED_CALENDARS") or "").strip()
        forbidden_raw = (em.get("AIM_MCP_FORBIDDEN_CALENDARS") or "").strip()
        forbidden = {x.strip().lower() for x in forbidden_raw.split(",") if x.strip()}
        if acct_low in forbidden:
            return False
        if allowed_raw:
            allowed = {x.strip().lower() for x in allowed_raw.split(",") if x.strip()}
            return acct_low in allowed
        return True

    def create_focus_reminder_dual(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Creates a Focus Queue reminder and optionally mirrors it to Google Calendar (internal-only)."""
        default_assignee = (self.get_persona().get("assignees") or ["operator"])[0]
        raw_gcal_acct = str(payload.get("gcal_account") or "").strip()
        if not raw_gcal_acct and callable(self.gcal_ops.get("default_account")):
            try:
                raw_gcal_acct = str(self.gcal_ops["default_account"]() or "").strip()
            except Exception:
                raw_gcal_acct = ""

        rem = self.reminders.create_reminder(
            title=str(payload.get("title") or ""),
            contact_name=str(payload.get("contact_name") or ""),
            phone=str(payload.get("phone") or ""),
            due_at=payload.get("due_at"),
            priority=str(payload.get("priority") or "high"),
            assignee=str(payload.get("assignee") or default_assignee),
            nag_interval_minutes=int(payload.get("nag_interval_minutes") or 15),
            notes=str(payload.get("notes") or ""),
            channels=payload.get("channels"),
            notify_gcal=payload.get("notify_gcal"),
            notify_ntfy=payload.get("notify_ntfy"),
            notify_local_vault=payload.get("notify_local_vault"),
            gcal_account=raw_gcal_acct,
            gcal_calendar_id=str(payload.get("gcal_calendar_id") or ""),
            gcal_reminders=str(payload.get("gcal_reminders") or DEFAULT_GCAL_REMINDERS),
            local_vault_name=str(payload.get("local_vault_name") or ""),
        )

        gcal_sync: Dict[str, Any] = {"requested": bool(rem.get("notify_gcal")), "ok": False}
        if rem.get("notify_gcal"):
            acct = rem.get("gcal_account") or raw_gcal_acct
            if acct and not self._is_gcal_account_allowed(acct):
                gcal_sync["error"] = f"Calendar account '{acct}' is blocked by allowlist/forbidden policy."
            else:
                desc_parts = [f"A.I.M. Focus Queue #{rem['id']} · Assignee: {rem['assignee']} · Priority: {rem['priority']}"]
                if rem.get("contact_name") or rem.get("phone"):
                    desc_parts.append(f"Contact: {rem.get('contact_name', '')} {rem.get('phone', '')}".strip())
                if rem.get("notes"):
                    desc_parts.append(rem["notes"])
                ev_payload = {
                    "account": acct or None,
                    "calendar_id": rem.get("gcal_calendar_id") or None,
                    "title": f"[Focus] {rem['title']}",
                    "start": rem["due_at"],
                    "duration_minutes": 30,
                    "description": "\n".join(desc_parts),
                    "attendees": None,
                    "send_updates": "none",
                    "reminders": rem.get("gcal_reminders") or DEFAULT_GCAL_REMINDERS,
                }
                try:
                    created_ev: Optional[Dict[str, Any]] = None
                    if callable(self.gcal_ops.get("create")):
                        created_ev = self.gcal_ops["create"](ev_payload)
                    else:
                        mcp_res = self.mcp.call_tool(
                            "create_internal_reminder",
                            {
                                "title": ev_payload["title"],
                                "start": ev_payload["start"],
                                "duration_minutes": 30,
                                "description": ev_payload["description"],
                                "reminders": ev_payload["reminders"],
                                **({"account": acct} if acct else {}),
                            },
                        )
                        if mcp_res.get("ok"):
                            created_ev = (mcp_res.get("data") or {}).get("event") or mcp_res.get("data")
                        else:
                            gcal_sync["error"] = mcp_res.get("error", "GCal MCP create failed")
                    if isinstance(created_ev, dict):
                        ev_obj = created_ev.get("event") if isinstance(created_ev.get("event"), dict) else created_ev
                        ev_id = str(ev_obj.get("id") or "").strip()
                        html_link = str(ev_obj.get("htmlLink") or "").strip()
                        cal_id = str(created_ev.get("calendar_id") or rem.get("gcal_calendar_id") or "primary")
                        if ev_id:
                            updated = self.reminders.link_gcal_event(
                                rem["id"],
                                gcal_account=acct,
                                gcal_calendar_id=cal_id,
                                gcal_event_id=ev_id,
                                gcal_html_link=html_link,
                            )
                            if updated:
                                rem = updated
                            gcal_sync.update({"ok": True, "event_id": ev_id, "html_link": html_link})
                        elif "error" not in gcal_sync:
                            gcal_sync["error"] = "Google Calendar did not return an event ID."
                except Exception as exc:
                    gcal_sync["error"] = str(exc)

        local_vault_sync: Dict[str, Any] = {"requested": bool(rem.get("notify_local_vault")), "ok": False}
        if rem.get("notify_local_vault"):
            try:
                from core.local_calendar_provider import create_local_event, resolve_local_vault

                em = dict(self.env)
                em.update({k: v for k, v in os.environ.items() if k.startswith("AIM_LOCAL_")})
                vault = resolve_local_vault(
                    rem.get("local_vault_name") or None,
                    env=em,
                    repo_root=self.repo_root,
                )
                if vault is None:
                    local_vault_sync["error"] = "No local aim-md / Obsidian vault configured (set AIM_LOCAL_VAULT_PATHS)."
                else:
                    desc_parts = [f"A.I.M. Focus Queue #{rem['id']} · Assignee: {rem['assignee']} · Priority: {rem['priority']}"]
                    if rem.get("contact_name") or rem.get("phone"):
                        desc_parts.append(f"Contact: {rem.get('contact_name', '')} {rem.get('phone', '')}".strip())
                    if rem.get("notes"):
                        desc_parts.append(rem["notes"])
                    created_lv = create_local_event(
                        vault,
                        title=f"[Focus] {rem['title']}",
                        start=rem["due_at"],
                        duration_minutes=30,
                        description="\n".join(desc_parts),
                        reminders=rem.get("gcal_reminders") or DEFAULT_GCAL_REMINDERS,
                    )
                    lv_id = str(created_lv.get("id") or "").strip()
                    lv_rel = str(created_lv.get("rel_path") or "").strip()
                    if lv_id:
                        updated = self.reminders.link_local_vault_event(
                            rem["id"],
                            local_vault_name=vault["name"],
                            local_event_id=lv_id,
                            local_rel_path=lv_rel,
                        )
                        if updated:
                            rem = updated
                        local_vault_sync.update(
                            {"ok": True, "vault": vault["name"], "event_id": lv_id, "rel_path": lv_rel}
                        )
            except Exception as exc:
                local_vault_sync["error"] = str(exc)

        return {"reminder": rem, "gcal_sync": gcal_sync, "local_vault_sync": local_vault_sync}

    def sync_reminder_lifecycle_to_local_vault(self, rem: Optional[Dict[str, Any]], action: str) -> Dict[str, Any]:
        """Synchronizes Focus Queue `snooze`/`done`/`dismiss` back to a linked Local Vault Markdown event."""
        if not isinstance(rem, dict):
            return {"synced": False}
        lv_id = str(rem.get("local_event_id") or "").strip()
        if not lv_id:
            return {"synced": False}
        try:
            from core.local_calendar_provider import delete_local_event, resolve_local_vault, update_local_event

            em = dict(self.env)
            em.update({k: v for k, v in os.environ.items() if k.startswith("AIM_LOCAL_")})
            vault = resolve_local_vault(
                str(rem.get("local_vault_name") or "").strip() or None,
                env=em,
                repo_root=self.repo_root,
            )
            if vault is None:
                return {"synced": False, "error": "Local vault not found."}
            if action == "done":
                delete_local_event(vault, lv_id, mark_completed=True)
                return {"synced": True, "operation": "completed", "event_id": lv_id, "vault": vault["name"]}
            if action == "dismiss":
                delete_local_event(vault, lv_id, mark_completed=False)
                return {"synced": True, "operation": "deleted", "event_id": lv_id, "vault": vault["name"]}
            if action == "snooze":
                new_start = str(rem.get("next_nag_at") or "").strip()
                if new_start:
                    dt_start = datetime.fromisoformat(new_start.replace("Z", "+00:00"))
                    dt_end = dt_start + timedelta(minutes=30)
                    update_local_event(
                        vault,
                        lv_id,
                        start=dt_start.strftime("%Y-%m-%dT%H:%M:%SZ"),
                        end=dt_end.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    )
                    return {"synced": True, "operation": "rescheduled", "event_id": lv_id, "vault": vault["name"]}
        except Exception as exc:
            return {"synced": False, "error": str(exc)}
        return {"synced": False}

    def sync_reminder_lifecycle_to_gcal(self, rem: Optional[Dict[str, Any]], action: str) -> Dict[str, Any]:
        """Synchronizes Focus Queue `snooze`/`done`/`dismiss` actions back to linked GCal and Local Vault events."""
        local_res = self.sync_reminder_lifecycle_to_local_vault(rem, action)
        if not isinstance(rem, dict):
            return {"synced": False, "local_vault": local_res}
        ev_id = str(rem.get("gcal_event_id") or "").strip()
        if not ev_id:
            return {"synced": bool(local_res.get("synced")), "local_vault": local_res}
        acct = str(rem.get("gcal_account") or "").strip() or None
        cal_id = str(rem.get("gcal_calendar_id") or "").strip() or None
        try:
            if action in ("done", "dismiss") and callable(self.gcal_ops.get("delete")):
                self.gcal_ops["delete"](ev_id, account=acct, calendar_id=cal_id)
                return {"synced": True, "operation": "deleted", "event_id": ev_id, "local_vault": local_res}
            if action == "snooze" and callable(self.gcal_ops.get("update")):
                new_start = str(rem.get("next_nag_at") or "").strip()
                if new_start:
                    dt_start = datetime.fromisoformat(new_start.replace("Z", "+00:00"))
                    dt_end = dt_start + timedelta(minutes=30)
                    self.gcal_ops["update"](
                        ev_id,
                        {
                            "account": acct,
                            "calendar_id": cal_id,
                            "start": dt_start.strftime("%Y-%m-%dT%H:%M:%SZ"),
                            "end": dt_end.strftime("%Y-%m-%dT%H:%M:%SZ"),
                            "send_updates": "none",
                        },
                    )
                    return {"synced": True, "operation": "rescheduled", "event_id": ev_id, "local_vault": local_res}
        except Exception as exc:
            return {"synced": False, "error": str(exc), "local_vault": local_res}
        return {"synced": bool(local_res.get("synced")), "local_vault": local_res}

    def build_ntfy_sink(self):
        em = dict(self.env)
        em.update({k: v for k, v in os.environ.items() if k.startswith(("AIM_NTFY_", "AIM_PUBLIC_"))})
        topic_url = str(em.get("AIM_NTFY_TOPIC_URL") or "").strip()
        token = str(em.get("AIM_NTFY_TOKEN") or "").strip()
        return build_ntfy_delivery_sink(topic_url, bearer_token=token) if topic_url else None

    def public_base_url(self) -> str:
        return str(os.environ.get("AIM_PUBLIC_BASE_URL") or self.env.get("AIM_PUBLIC_BASE_URL") or "").strip().rstrip("/")

    def seed_focus_queue_from_mcp(self, *, date_str: Optional[str] = None, default_assignee: Optional[str] = None) -> Dict[str, Any]:
        args: Dict[str, Any] = {}
        if date_str:
            args["date"] = date_str
        res = self.mcp.call_tool("get_recent_business_signals", args)
        if not res.get("ok"):
            return {"ok": False, "error": res.get("error", "Unable to query business signals"), "created_count": 0}
        signals = (res.get("data") or {}).get("signals") or []
        assignee = default_assignee or (self.get_persona()["assignees"][0] if self.get_persona().get("assignees") else "operator")
        seeded = self.reminders.seed_from_signals(signals, default_assignee=assignee)
        return {"ok": True, "scanned_dates": (res.get("data") or {}).get("scanned_dates") or {}, **seeded}

    def bootstrap(self) -> Dict[str, Any]:
        active = self.store.get_or_create_active_thread()
        threads = self.store.list_threads(limit=25)
        messages = self.store.get_thread_messages(active["thread_id"], limit=80)
        approvals = self.store.list_pending_approvals()
        persona = self.get_persona()
        persona_public = self.public_persona(persona)
        mcp_tools: List[str] = []
        mcp_connected = False
        try:
            mcp_tools = [t["name"] for t in self.mcp.list_tools()]
            mcp_connected = True
        except Exception:
            mcp_connected = False
        return {
            "persona": persona_public,
            "active_thread": active,
            "threads": threads,
            "messages": messages,
            "pending_approvals": approvals,
            "open_reminders_count": len(self.reminders.list_reminders()),
            "macros": self.get_macros(),
            "slash_commands": DEFAULT_SLASH_COMMANDS,
            "provider": {
                "name": self.llm_config.provider,
                "model": self.llm_config.model,
                "mcp_connected": mcp_connected,
                "mcp_tool_count": len(mcp_tools),
            },
            "baton": {
                "tokens_est": active.get("tokens_est", 0),
                "soft_limit": self.soft_tokens,
                "hard_limit": self.hard_tokens,
            },
        }

    def _emit(self, turn_id: str, event: str, data: Dict[str, Any]) -> None:
        with self._q_lock:
            queues = list(self._turn_queues.get(turn_id, []))
        for q in queues:
            try:
                q.put_nowait((event, data))
            except Exception:
                pass

    def _subscribe(self, turn_id: str) -> queue.Queue:
        q: queue.Queue = queue.Queue()
        with self._q_lock:
            self._turn_queues.setdefault(turn_id, []).append(q)
        return q

    def _unsubscribe(self, turn_id: str, q: queue.Queue) -> None:
        with self._q_lock:
            qs = self._turn_queues.get(turn_id)
            if qs and q in qs:
                qs.remove(q)
            if qs == []:
                self._turn_queues.pop(turn_id, None)

    def _maybe_rollover_baton(self, thread: Dict[str, Any]) -> Dict[str, Any]:
        if int(thread.get("tokens_est") or 0) < self.hard_tokens:
            return thread
        recent = self.store.get_thread_messages(thread["thread_id"], limit=6)
        summary_lines = [f"- {m['role']}: {m['content'][:160]}" for m in recent[-4:]]
        summary = f"Auto Baton-Relay rollover from Gen {thread['gen_number']}:\n" + "\n".join(summary_lines)
        return self.store.create_new_thread(handoff_summary=summary, seal_previous=True)

    def _try_deterministic_slash(
        self,
        prompt: str,
        thread: Dict[str, Any],
        turn_id: str,
    ) -> Optional[Tuple[str, List[Dict[str, Any]], List[Dict[str, str]]]]:
        """Handles instant slash commands deterministically (zero LLM required if offline)."""
        stripped = prompt.strip()
        low = stripped.lower()
        tool_events: List[Dict[str, Any]] = []
        action_links: List[Dict[str, str]] = []

        if low == "/new":
            new_thr = self.store.create_new_thread(
                handoff_summary=f"Operator manually started fresh Gen {thread['gen_number'] + 1} via /new.",
                seal_previous=True,
            )
            reply = (
                f"Started fresh Baton-Relay generation **Gen {new_thr['gen_number']}** (`{new_thr['thread_id']}`).\n\n"
                f"🔊 Ready on Generation {new_thr['gen_number']} with a clean context window."
            )
            return reply, tool_events, action_links

        if low == "/signals":
            self._emit(turn_id, "status", {"message": "Scanning today's business signals via :8767 MCP..."})
            res = self.mcp.call_tool("get_recent_business_signals", {})
            tool_events.append(_summarize_tool_event("get_recent_business_signals", res))
            if not res.get("ok"):
                return f"Unable to scan signals: {res.get('error')}\n\n🔊 Could not reach the scoped MCP server.", tool_events, action_links
            data = res["data"]
            action_links.extend(_extract_action_links("get_recent_business_signals", data))
            sigs = data.get("signals") or []
            if not sigs:
                return "No flagged business signals on the latest scanned day.\n\n🔊 No urgent business signals flagged today.", tool_events, action_links
            lines = [f"### Business Signals ({len(sigs)} flagged)"]
            for s in sigs[:12]:
                lines.append(f"- **[{s['signal']}]** `{s['date']} {s['time']}` ({s['source']}) — {s['actor'] or s['kind']}: {s['summary'][:160]}")
            lines.append(f"\n🔊 Found {len(sigs)} flagged business signals on your latest timeline.")
            return "\n".join(lines), tool_events, action_links

        if low == "/schedule":
            self._emit(turn_id, "status", {"message": "Fetching upcoming 7-day Google Calendar schedule..."})
            res = self.mcp.call_tool("list_calendar_events", {"days": 7})
            tool_events.append(_summarize_tool_event("list_calendar_events", res))
            if not res.get("ok"):
                return f"Unable to load schedule: {res.get('error')}\n\n🔊 Could not load Google Calendar events.", tool_events, action_links
            data = res["data"]
            action_links.extend(_extract_action_links("list_calendar_events", data))
            evs = data.get("events") or []
            lines = [f"### Next 7 Days Schedule ({data.get('account', 'primary')}, {len(evs)} events)"]
            for ev in evs[:12]:
                st = (ev.get("start") or {}).get("dateTime") or (ev.get("start") or {}).get("date") or ""
                loc = f" · {ev['location']}" if ev.get("location") else ""
                lines.append(f"- `{st[:16].replace('T', ' ')}` **{ev.get('summary', '(No Title)')}**{loc}")
            if not evs:
                lines.append("- No upcoming events in the next 7 days.")
            lines.append(f"\n🔊 You have {len(evs)} upcoming events over the next seven days.")
            return "\n".join(lines), tool_events, action_links

        if low.startswith("/search "):
            q = stripped[8:].strip()
            self._emit(turn_id, "status", {"message": f"Searching exocortex for '{q}'..."})
            res = self.mcp.call_tool("search_exocortex", {"query": q, "limit": 10})
            tool_events.append(_summarize_tool_event("search_exocortex", res))
            if not res.get("ok"):
                return f"Search failed: {res.get('error')}\n\n🔊 Search could not complete.", tool_events, action_links
            data = res["data"]
            action_links.extend(_extract_action_links("search_exocortex", data))
            hits = data.get("results") or []
            lines = [f"### Search Results for \"{q}\" ({len(hits)} matches)"]
            for h in hits[:8]:
                lines.append(f"- `{h.get('date', '')}` [{h.get('source', 'primary')}] {h.get('snippet', '')[:180]}")
            if not hits:
                lines.append("- No matches found.")
            lines.append(f"\n🔊 Found {len(hits)} matches for {q}.")
            return "\n".join(lines), tool_events, action_links

        if low == "/briefing":
            self._emit(turn_id, "status", {"message": "Compiling Morning Briefing (signals + 3-day schedule)..."})
            sig_res = self.mcp.call_tool("get_recent_business_signals", {})
            cal_res = self.mcp.call_tool("list_calendar_events", {"days": 3})
            tool_events.append(_summarize_tool_event("get_recent_business_signals", sig_res))
            tool_events.append(_summarize_tool_event("list_calendar_events", cal_res))
            sigs = (sig_res.get("data") or {}).get("signals") or [] if sig_res.get("ok") else []
            evs = (cal_res.get("data") or {}).get("events") or [] if cal_res.get("ok") else []
            if sig_res.get("ok"):
                action_links.extend(_extract_action_links("get_recent_business_signals", sig_res["data"]))
            if cal_res.get("ok"):
                action_links.extend(_extract_action_links("list_calendar_events", cal_res["data"]))
            lines = ["### Morning Briefing"]
            lines.append(f"**Upcoming 3-Day Schedule ({len(evs)} events):**")
            for ev in evs[:6]:
                st = (ev.get("start") or {}).get("dateTime") or (ev.get("start") or {}).get("date") or ""
                lines.append(f"- `{st[:16].replace('T', ' ')}` {ev.get('summary', '(No Title)')}")
            if not evs:
                lines.append("- Clear calendar for the next 3 days.")
            lines.append(f"\n**Business Signals & Follow-Ups ({len(sigs)} flagged):**")
            for s in sigs[:8]:
                lines.append(f"- **[{s['signal']}]** `{s['time']}` {s['actor'] or s['kind']}: {s['summary'][:150]}")
            if not sigs:
                lines.append("- No flagged signals on the latest day.")
            lines.append(
                f"\n🔊 Morning briefing ready: {len(evs)} upcoming events over the next three days and {len(sigs)} flagged business signals to review."
            )
            return "\n".join(lines), tool_events, action_links

        return None

    def _run_turn_worker(self, turn_id: str, thread_id: str, prompt: str) -> None:
        tool_events: List[Dict[str, Any]] = []
        pending_approvals: List[Dict[str, Any]] = []
        action_links: List[Dict[str, str]] = []
        try:
            thread = self.store.get_or_create_active_thread()
            if thread["thread_id"] != thread_id:
                found = [t for t in self.store.list_threads(limit=50) if t["thread_id"] == thread_id]
                if found:
                    thread = found[0]
            thread = self._maybe_rollover_baton(thread)
            active_tid = thread["thread_id"]
            active_gen = int(thread["gen_number"])

            self.store.append_message(active_tid, active_gen, "user", prompt)

            # 1. Instant deterministic slash commands
            slash_res = self._try_deterministic_slash(prompt, thread, turn_id)
            if slash_res is not None:
                reply_text, tool_events, action_links = slash_res
                spoken = extract_spoken_summary(reply_text)
                self.store.append_message(
                    active_tid, active_gen, "assistant", reply_text,
                    spoken_summary=spoken, tool_events=tool_events, pending_approvals=[],
                )
                self.store.update_turn(
                    turn_id, status="done", content=reply_text, spoken_summary=spoken,
                    tool_events=tool_events, pending_approvals=[], action_links=action_links,
                )
                self._emit(turn_id, "done", self.store.get_turn(turn_id) or {})
                return

            # 2. Load scoped MCP tools + native Focus Queue tool & recent conversation window
            self._emit(turn_id, "status", {"message": "Connecting to scoped :8767 MCP tools..."})
            mcp_tools = self.mcp.list_tools() + self._local_focus_tool_specs()
            openai_tools = [_mcp_tool_to_openai_spec(t) for t in mcp_tools]

            messages: List[Dict[str, Any]] = [{"role": "system", "content": self.build_system_prompt()}]
            if thread.get("handoff_summary"):
                messages.append({"role": "system", "content": f"Prior Baton-Relay Context:\n{thread['handoff_summary']}"})
            history = self.store.get_thread_messages(active_tid, limit=18)
            for h in history:
                if h["role"] in ("user", "assistant"):
                    messages.append({"role": h["role"], "content": h["content"]})

            final_text = ""
            for round_idx in range(DEFAULT_MAX_TOOL_ROUNDS):
                self._emit(turn_id, "status", {"message": f"Thinking ({self.llm_config.model}, step {round_idx + 1})..."})
                resp = self.llm_caller(self.llm_config, messages, openai_tools)
                choice = (resp.get("choices") or [{}])[0]
                msg = choice.get("message") or {}
                tool_calls = msg.get("tool_calls") or []

                if not tool_calls:
                    final_text = str(msg.get("content") or "").strip()
                    break

                messages.append(
                    {
                        "role": "assistant",
                        "content": msg.get("content") or "",
                        "tool_calls": tool_calls,
                    }
                )
                for tc in tool_calls:
                    fn = tc.get("function") or {}
                    tname = str(fn.get("name") or "")
                    raw_args = fn.get("arguments") or "{}"
                    try:
                        parsed_args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
                    except Exception:
                        parsed_args = {}

                    # Two-Tier Autonomy Gate: NEVER auto-execute Tier-2 mutations
                    if tname in TIER2_TOOLS:
                        summary = f"Proposed {tname}: event={parsed_args.get('event_id', '?')} title={parsed_args.get('title', '(unchanged)')}"
                        apr = self.store.create_approval(
                            thread_id=active_tid,
                            turn_id=turn_id,
                            tool=tname,
                            arguments=parsed_args,
                            summary=summary,
                        )
                        pending_approvals.append(apr)
                        ev_meta = {"tool": tname, "ok": True, "summary": f"Awaiting operator approval ({apr['approval_id']})"}
                        tool_events.append(ev_meta)
                        self._emit(turn_id, "tool", ev_meta)
                        tool_result_payload = {
                            "ok": False,
                            "tier": "tier2_approval",
                            "requires_approval": True,
                            "approval_id": apr["approval_id"],
                            "message": "Queued for explicit human operator approval via UI card.",
                        }
                    elif tname == "create_focus_reminder":
                        self._emit(turn_id, "status", {"message": "Adding persistent Focus Queue reminder..."})
                        try:
                            created_bundle = self.create_focus_reminder_dual(parsed_args)
                            rem = created_bundle["reminder"]
                            g_sync = created_bundle["gcal_sync"]
                            ch_lbl = "+".join(rem.get("channels") or ["ntfy"])
                            ev_meta = {"tool": tname, "ok": True, "summary": f"Focus Queue reminder #{rem['id']} created ({ch_lbl})"}
                            tool_result_payload = {"ok": True, "reminder": rem, "gcal_sync": g_sync}
                        except Exception as exc:
                            ev_meta = {"tool": tname, "ok": False, "summary": f"{tname}: {exc}"}
                            tool_result_payload = {"ok": False, "error": str(exc)}
                        tool_events.append(ev_meta)
                        self._emit(turn_id, "tool", ev_meta)
                    else:
                        self._emit(turn_id, "status", {"message": f"Running {tname}..."})
                        res = self.mcp.call_tool(tname, parsed_args)
                        ev_meta = _summarize_tool_event(tname, res)
                        tool_events.append(ev_meta)
                        self._emit(turn_id, "tool", ev_meta)
                        if res.get("ok") and isinstance(res.get("data"), dict):
                            action_links.extend(_extract_action_links(tname, res["data"]))
                        tool_result_payload = res.get("data") if res.get("ok") else {"error": res.get("error")}

                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": tc.get("id") or f"call_{uuid.uuid4().hex[:8]}",
                            "content": json.dumps(tool_result_payload, default=str)[:8000],
                        }
                    )
            else:
                final_text = final_text or "Reached maximum tool-calling steps; please refine your request."

            if not final_text:
                final_text = "Completed tool checks with no additional message."
            spoken = extract_spoken_summary(final_text)

            self.store.append_message(
                active_tid,
                active_gen,
                "assistant",
                final_text,
                spoken_summary=spoken,
                tool_events=tool_events,
                pending_approvals=pending_approvals,
            )
            self.store.update_turn(
                turn_id,
                status="done",
                content=final_text,
                spoken_summary=spoken,
                tool_events=tool_events,
                pending_approvals=pending_approvals,
                action_links=action_links,
            )
            self._emit(turn_id, "done", self.store.get_turn(turn_id) or {})
        except Exception as exc:
            err_msg = str(exc)
            self.store.update_turn(
                turn_id,
                status="error",
                error=err_msg,
                tool_events=tool_events,
                pending_approvals=pending_approvals,
                action_links=action_links,
            )
            self._emit(turn_id, "error", {"turn_id": turn_id, "error": err_msg})

    def start_turn(self, prompt: str, *, thread_id: Optional[str] = None, turn_id: Optional[str] = None) -> Dict[str, Any]:
        cleaned = (prompt or "").strip()
        if not cleaned:
            raise ValueError("Prompt cannot be empty.")
        active = self.store.get_or_create_active_thread()
        tid = thread_id or active["thread_id"]
        resolved_turn_id = (turn_id or "").strip() or f"turn_{uuid.uuid4().hex[:14]}"
        self.store.create_turn(resolved_turn_id, tid, cleaned)
        self._pool.submit(self._run_turn_worker, resolved_turn_id, tid, cleaned)
        return {"turn_id": resolved_turn_id, "thread_id": tid, "status": "running"}

    def stream_turn_sse(self, turn_id: str) -> Iterator[bytes]:
        """Yields RFC-8895 SSE chunks with 15s keepalives until the persistent turn finishes."""
        q = self._subscribe(turn_id)
        try:
            current = self.store.get_turn(turn_id)
            if current is None:
                yield f"event: error\ndata: {json.dumps({'error': 'Unknown turn_id'})}\n\n".encode("utf-8")
                return
            if current["status"] in ("done", "error"):
                ev = "done" if current["status"] == "done" else "error"
                yield f"event: {ev}\ndata: {json.dumps(current)}\n\n".encode("utf-8")
                return

            yield f"event: started\ndata: {json.dumps({'turn_id': turn_id, 'thread_id': current['thread_id']})}\n\n".encode("utf-8")
            while True:
                try:
                    ev_name, payload = q.get(timeout=self.sse_keepalive_s)
                    yield f"event: {ev_name}\ndata: {json.dumps(payload)}\n\n".encode("utf-8")
                    if ev_name in ("done", "error"):
                        return
                except queue.Empty:
                    latest = self.store.get_turn(turn_id)
                    if latest and latest["status"] in ("done", "error"):
                        ev = "done" if latest["status"] == "done" else "error"
                        yield f"event: {ev}\ndata: {json.dumps(latest)}\n\n".encode("utf-8")
                        return
                    yield b": keepalive\n\n"
        finally:
            self._unsubscribe(turn_id, q)

    def resolve_approval(self, approval_id: str, *, approve: bool, approved_by: str) -> Tuple[int, Dict[str, Any]]:
        apr = self.store.get_approval(approval_id)
        if not apr:
            return 404, {"ok": False, "error": f"Unknown approval_id '{approval_id}'."}
        if apr["status"] != "pending":
            return 409, {"ok": False, "error": f"Approval '{approval_id}' is already {apr['status']}."}

        if not approve:
            self.store.resolve_approval(approval_id, status="cancelled", approved_by=approved_by, result={"cancelled": True})
            return 200, {"ok": True, "approval_id": approval_id, "status": "cancelled"}

        approver = (approved_by or "").strip()
        if not approver:
            return 400, {"ok": False, "error": "approved_by operator email is required to authorize Tier-2 actions."}

        args = dict(apr["arguments"] or {})
        args["operator_approved"] = True
        args["approved_by"] = approver
        res = self.mcp.call_tool(apr["tool"], args)
        ok = bool(res.get("ok") and (res.get("data") or {}).get("ok", True))
        self.store.resolve_approval(
            approval_id,
            status="approved" if ok else "failed",
            approved_by=approver,
            result=res,
        )
        return (200 if ok else 400), {"ok": ok, "approval_id": approval_id, "status": "approved" if ok else "failed", "result": res}

    @staticmethod
    def synthesize_tts(text: str, voice: str = "en-US-AriaNeural") -> Tuple[int, str, bytes]:
        """Synthesizes spoken summary via `edge-tts` if installed, else returns JSON fallback payload for browser TTS."""
        spoken = extract_spoken_summary(text)
        if not spoken:
            return 400, "application/json", json.dumps({"error": "No text to synthesize"}).encode("utf-8")
        edge_bin = shutil.which("edge-tts")
        if edge_bin:
            tmp_mp3 = None
            try:
                fd, tmp_mp3 = tempfile.mkstemp(prefix="aim_tts_", suffix=".mp3")
                os.close(fd)
                subprocess.run(
                    [edge_bin, "--voice", voice, "--text", spoken[:1200], "--write-media", tmp_mp3],
                    timeout=20,
                    check=True,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                with open(tmp_mp3, "rb") as af:
                    data = af.read()
                if data:
                    return 200, "audio/mpeg", data
            except Exception:
                pass
            finally:
                if tmp_mp3 and os.path.exists(tmp_mp3):
                    try:
                        os.unlink(tmp_mp3)
                    except OSError:
                        pass
        payload = {"fallback": "browser_speech_synthesis", "voice": voice, "text": spoken}
        return 200, "application/json", json.dumps(payload).encode("utf-8")
