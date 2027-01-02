#!/usr/bin/env python3
"""
A.I.M. Calendar — Hardened Scoped Streamable HTTP MCP Server (Issue #52)

Zero-extra-dependency (Python stdlib ThreadingHTTPServer) Model Context Protocol
(`2025-03-26` Streamable HTTP) server built directly over `WebUIContext`, designed
for Muse, Claude Code / Claude Desktop, Cursor, Antigravity, and external MCP clients:

Endpoints:
  - GET / HEAD /health  -> Unauthenticated JSON liveness check
  - OPTIONS    /mcp     -> Bounded CORS preflight for browser-hosted MCP clients
  - POST       /mcp     -> Authenticated Streamable HTTP JSON-RPC 2.0 endpoint
  - DELETE     /mcp     -> Authenticated session teardown

Security & Scope Guardrails:
  - Fail-closed Bearer token auth (`AIM_MCP_TOKEN`) verified via `hmac.compare_digest`.
    Non-loopback binds strictly refuse to run without a token.
  - Strict vault/source allowlist + denylist (`AIM_MCP_ALLOWED_SOURCES`,
    `AIM_MCP_FORBIDDEN_SOURCES`) and calendar account scoping
    (`AIM_MCP_ALLOWED_CALENDARS`, `AIM_MCP_FORBIDDEN_CALENDARS`).
  - Strictly Tier-1 safe tool catalog (7 tools): read-only timeline/vault/search/
    calendar inspection, internal-only reminders (`attendees=None`, `send_updates=none`),
    and local Markdown draft creation (`conversations/mcp_drafts/`). ZERO external
    sends, ZERO event deletions, and ZERO booked-job reschedules.
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import re
import secrets
import subprocess
import sys
import threading
import time
import urllib.parse
from dataclasses import dataclass, field
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

_REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from core.ingest_email import _parse_csv_list, _sanitize_slug
from core.web_ui import WebUIContext

SERVICE_NAME = "aim-calendar-mcp"
MCP_PROTOCOL_VERSION = "2025-03-26"
DEFAULT_MCP_HOST = "127.0.0.1"
DEFAULT_MCP_PORT = 8767
MAX_REQUEST_BYTES = 1 * 1024 * 1024  # 1 MiB JSON-RPC body guard
SESSION_TTL_SECONDS = 24 * 3600
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
DEFAULT_ALLOWED_CORS_ORIGINS = {
    "https://agent.meta.ai",
    "https://claude.ai",
    "https://chatgpt.com",
}
DEFAULT_AUTH_FAIL_LIMIT = 10
DEFAULT_AUTH_FAIL_WINDOW_SECONDS = 60


def _parse_csv_set(raw: Optional[str], *, lower: bool = False) -> Set[str]:
    items = _parse_csv_list(raw or "") or []
    return {x.lower() if lower else x for x in items if x}


@dataclass
class MCPScope:
    """Enforces strict namespace/vault and Google Calendar isolation boundaries."""

    allowed_sources: Set[str] = field(default_factory=set)
    forbidden_sources: Set[str] = field(default_factory=set)
    allowed_calendars: Set[str] = field(default_factory=set)
    forbidden_calendars: Set[str] = field(default_factory=set)

    def _forbidden_cal_slugs(self) -> Set[str]:
        return {f"gcal:{_sanitize_slug(c)}" for c in self.forbidden_calendars}

    def is_source_allowed(self, source_id: str) -> bool:
        sid = (source_id or "").strip()
        if not sid:
            return False
        sid_low = sid.lower()
        if sid_low in {s.lower() for s in self.forbidden_sources}:
            return False
        if sid_low in {s.lower() for s in self._forbidden_cal_slugs()}:
            return False
        if self.allowed_sources:
            return sid_low in {s.lower() for s in self.allowed_sources}
        return True

    def assert_source_allowed(self, source_id: str) -> None:
        if not self.is_source_allowed(source_id):
            raise PermissionError(f"Source '{source_id}' is blocked by MCP scope guardrails.")

    def is_calendar_allowed(self, account: str) -> bool:
        acct = (account or "").strip().lower()
        if not acct:
            return False
        if acct in self.forbidden_calendars:
            return False
        if self.allowed_calendars:
            return acct in self.allowed_calendars
        return True

    def assert_calendar_allowed(self, account: str) -> None:
        if not self.is_calendar_allowed(account):
            raise PermissionError(f"Calendar account '{account}' is outside MCP scope guardrails.")


@dataclass
class MCPConfig:
    host: str = DEFAULT_MCP_HOST
    port: int = DEFAULT_MCP_PORT
    token: str = ""
    no_auth_local: bool = False
    drafts_dir: str = ""
    scope: MCPScope = field(default_factory=MCPScope)
    allowed_approvers: Set[str] = field(default_factory=set)
    allowed_origins: Set[str] = field(default_factory=lambda: set(DEFAULT_ALLOWED_CORS_ORIGINS))
    auth_fail_limit: int = DEFAULT_AUTH_FAIL_LIMIT
    auth_fail_window_seconds: int = DEFAULT_AUTH_FAIL_WINDOW_SECONDS

    def __post_init__(self) -> None:
        if self.no_auth_local and self.host not in LOOPBACK_HOSTS:
            raise ValueError(
                f"Refusing to run with no_auth_local=True on non-loopback host '{self.host}'. "
                "Set AIM_MCP_TOKEN for non-loopback bindings."
            )

    @classmethod
    def from_env(
        cls,
        env: Optional[Dict[str, str]] = None,
        *,
        repo_root: str = _REPO_ROOT,
        host: Optional[str] = None,
        port: Optional[int] = None,
        no_auth_local: bool = False,
    ) -> "MCPConfig":
        if env is None:
            ctx = WebUIContext(repo_root=repo_root)
            merged = ctx._env_dict()
            merged.update(os.environ)
            env = merged
        resolved_host = (host or env.get("AIM_MCP_HOST") or DEFAULT_MCP_HOST).strip()
        resolved_port = int(port if port is not None else (env.get("AIM_MCP_PORT") or DEFAULT_MCP_PORT))
        token = (env.get("AIM_MCP_TOKEN") or "").strip()
        drafts_dir = (env.get("AIM_MCP_DRAFTS_DIR") or os.path.join(repo_root, "conversations", "mcp_drafts")).strip()
        scope = MCPScope(
            allowed_sources=_parse_csv_set(env.get("AIM_MCP_ALLOWED_SOURCES")),
            forbidden_sources=_parse_csv_set(env.get("AIM_MCP_FORBIDDEN_SOURCES")),
            allowed_calendars=_parse_csv_set(env.get("AIM_MCP_ALLOWED_CALENDARS"), lower=True),
            forbidden_calendars=_parse_csv_set(env.get("AIM_MCP_FORBIDDEN_CALENDARS"), lower=True),
        )
        approvers = _parse_csv_set(env.get("AIM_MCP_ALLOWED_APPROVERS"), lower=True)
        if not approvers and scope.allowed_calendars:
            approvers = set(scope.allowed_calendars)
        custom_origins = _parse_csv_set(env.get("AIM_MCP_ALLOWED_ORIGINS"), lower=True)
        allowed_origins = set(DEFAULT_ALLOWED_CORS_ORIGINS) | custom_origins
        fail_limit = max(1, int(env.get("AIM_MCP_AUTH_FAIL_LIMIT") or DEFAULT_AUTH_FAIL_LIMIT))
        fail_window = max(5, int(env.get("AIM_MCP_AUTH_FAIL_WINDOW_SECONDS") or DEFAULT_AUTH_FAIL_WINDOW_SECONDS))
        return cls(
            host=resolved_host,
            port=resolved_port,
            token=token,
            no_auth_local=no_auth_local,
            drafts_dir=drafts_dir,
            scope=scope,
            allowed_approvers=approvers,
            allowed_origins=allowed_origins,
            auth_fail_limit=fail_limit,
            auth_fail_window_seconds=fail_window,
        )


class ScopedCalendarMCPBackend:
    """Implements the 7 Tier-1 safe MCP tools over `WebUIContext` with strict scope enforcement."""

    def __init__(self, ui_ctx: WebUIContext, config: MCPConfig):
        self.ui_ctx = ui_ctx
        self.config = config
        self.scope = config.scope
        self.drafts_dir = os.path.abspath(
            config.drafts_dir or os.path.join(ui_ctx.repo_root, "conversations", "mcp_drafts")
        )

    def _allowed_source_objects(self) -> List[Dict[str, Any]]:
        return [
            {k: v for k, v in s.items() if k not in ("notes_dir", "media_dir")}
            for s in self.ui_ctx.discover_sources()
            if self.scope.is_source_allowed(s["id"])
        ]

    def _allowed_gcal_accounts(self) -> List[Dict[str, Any]]:
        return [
            a for a in self.ui_ctx.list_gcal_accounts()
            if self.scope.is_calendar_allowed(a.get("user") or "")
        ]

    def _allowed_local_vaults(self) -> List[Dict[str, Any]]:
        return [
            v for v in self.ui_ctx.list_local_vaults()
            if self.scope.is_calendar_allowed(v.get("account") or "")
            and self.scope.is_source_allowed(v.get("source_id") or "")
        ]

    def _resolve_default_calendar(self, requested: Optional[str]) -> str:
        allowed_gcal = self._allowed_gcal_accounts()
        allowed_local = self._allowed_local_vaults()
        if requested:
            req = requested.strip()
            if req.lower() == "all":
                if not allowed_gcal and not allowed_local:
                    raise PermissionError("No calendar accounts or local vaults are available inside MCP scope.")
                return "all"
            self.scope.assert_calendar_allowed(req)
            return req
        if allowed_gcal:
            best = self.ui_ctx.get_default_gcal_account(allowed_gcal)
            return best or str(allowed_gcal[0]["user"])
        if allowed_local:
            return str(allowed_local[0]["account"])
        raise PermissionError("No calendar accounts or local vaults are available inside MCP scope.")

    # --- Tool Handlers (Strictly Tier-1 Safe) ---

    def tool_get_exocortex_overview(self, _args: Dict[str, Any]) -> Dict[str, Any]:
        ov = self.ui_ctx.get_overview()
        allowed_sources = self._allowed_source_objects()
        allowed_cals = self._allowed_gcal_accounts()
        allowed_local = self._allowed_local_vaults()
        counts = dict(ov.get("counts") or {})
        default_cal = self.ui_ctx.get_default_gcal_account(allowed_cals) or (
            allowed_local[0]["account"] if allowed_local else None
        )
        if allowed_cals and allowed_local:
            cal_mode = "hybrid"
        elif allowed_local:
            cal_mode = "zero_google_local"
        elif allowed_cals:
            cal_mode = "cloud_only"
        else:
            cal_mode = "unconfigured"
        return {
            "version": ov.get("version", "1.5.0"),
            "calendar_mode": cal_mode,
            "scoped_vaults_count": len(allowed_sources),
            "scoped_vault_ids": [s["id"] for s in allowed_sources],
            "scoped_calendar_accounts": [a["user"] for a in allowed_cals] + [v["account"] for v in allowed_local],
            "scoped_local_vaults": [v["name"] for v in allowed_local],
            "default_calendar_account": default_cal,
            "lancedb_ready": bool(counts.get("lancedb_ready")),
            "daily_notes_primary": counts.get("daily_notes", 0) if self.scope.is_source_allowed("primary") else None,
            "diarized_transcripts": counts.get("diarized_transcripts", 0) if self.scope.is_source_allowed("primary") else None,
        }

    def tool_list_vaults(self, _args: Dict[str, Any]) -> Dict[str, Any]:
        sources = self._allowed_source_objects()
        return {"count": len(sources), "vaults": sources}

    def tool_get_daily_timeline(self, args: Dict[str, Any]) -> Dict[str, Any]:
        allowed_sources = self._allowed_source_objects()
        source_id = str(args.get("source") or "").strip()
        if not source_id:
            if not allowed_sources:
                raise PermissionError("No vaults available inside MCP scope.")
            source_id = allowed_sources[0]["id"]
        self.scope.assert_source_allowed(source_id)

        date_str = str(args.get("date") or "").strip() or None
        entry_type = str(args.get("entry_type") or "").strip().lower()
        limit = max(1, min(int(args.get("limit") or 50), 100))

        tl = self.ui_ctx.get_timeline(source_id=source_id, date_str=date_str)
        entries = list(tl.get("entries") or [])
        if entry_type and entry_type != "all":
            if entry_type == "sms":
                entries = [e for e in entries if e.get("type") in ("sms", "mms")]
            else:
                entries = [e for e in entries if e.get("type") == entry_type]
        return {
            "source": tl.get("source"),
            "date": tl.get("date"),
            "total_entries": len(entries),
            "entries": entries[:limit],
        }

    def tool_search_exocortex(self, args: Dict[str, Any]) -> Dict[str, Any]:
        query = str(args.get("query") or "").strip()
        if not query:
            raise ValueError("Missing required parameter 'query'.")
        limit = max(1, min(int(args.get("limit") or 20), 50))
        req_source = str(args.get("source") or "").strip() or None

        if req_source:
            self.scope.assert_source_allowed(req_source)
            res = self.ui_ctx.search_memories(query, source_id=req_source, limit=limit)
            filtered = [r for r in (res.get("results") or []) if self.scope.is_source_allowed(str(r.get("source") or req_source))]
            return {
                "query": query,
                "source": req_source,
                "engine": res.get("engine"),
                "count": len(filtered[:limit]),
                "results": filtered[:limit],
            }

        # Scoped search across all allowed sources without leaking forbidden vaults
        allowed_ids = [s["id"] for s in self._allowed_source_objects()]
        if not allowed_ids:
            return {"query": query, "engine": "scoped_empty", "count": 0, "results": []}

        merged_results: List[Dict[str, Any]] = []
        seen: Set[Tuple[str, str, str]] = set()
        engines: Set[str] = set()
        for sid in allowed_ids:
            if len(merged_results) >= limit:
                break
            res = self.ui_ctx.search_memories(query, source_id=sid, limit=limit)
            if res.get("engine"):
                engines.add(str(res["engine"]))
            for row in res.get("results") or []:
                row_src = str(row.get("source") or sid)
                if not self.scope.is_source_allowed(row_src):
                    continue
                dedup = (row_src, str(row.get("date") or ""), str(row.get("snippet") or "")[:80])
                if dedup in seen:
                    continue
                seen.add(dedup)
                merged_results.append(row)
                if len(merged_results) >= limit:
                    break

        return {
            "query": query,
            "engine": "+".join(sorted(engines)) or "scoped_scan",
            "count": len(merged_results),
            "results": merged_results,
        }

    def tool_list_calendar_events(self, args: Dict[str, Any]) -> Dict[str, Any]:
        account = self._resolve_default_calendar(args.get("account"))
        days = max(1, min(int(args.get("days") or 14), 90))
        from_date = str(args.get("from_date") or "").strip() or None
        to_date = str(args.get("to_date") or "").strip() or None
        query = str(args.get("query") or "").strip() or None
        return self.ui_ctx.gcal_list_events(
            account=account,
            days=days,
            from_date=from_date,
            to_date=to_date,
            query=query,
        )

    def tool_create_internal_reminder(self, args: Dict[str, Any]) -> Dict[str, Any]:
        account = self._resolve_default_calendar(args.get("account"))
        raw_title = str(args.get("title") or "").strip()
        start = str(args.get("start") or "").strip()
        if not raw_title:
            raise ValueError("Missing required parameter 'title'.")
        if not start:
            raise ValueError("Missing required parameter 'start' (ISO datetime e.g. '2026-12-29T09:00').")

        title = raw_title
        if not re.match(r"^(?:\[reminder\]|reminder:)", title, re.IGNORECASE):
            title = f"[Reminder] {title}"

        duration = max(5, min(int(args.get("duration_minutes") or 15), 240))
        description = str(args.get("description") or "").strip()
        reminders = str(args.get("reminders") or "30m:popup,30m:email,5m:popup").strip()
        dry_run = bool(args.get("dry_run", False))

        # Hard-locked Tier-1 safety: zero external attendees, send_updates="none"
        payload = {
            "account": account,
            "title": title,
            "start": start,
            "duration_minutes": duration,
            "description": description,
            "reminders": reminders,
            "attendees": None,
            "send_updates": "none",
            "dry_run": dry_run,
        }
        created = self.ui_ctx.gcal_create_event(payload)
        return {
            "status": "dry_run" if dry_run else "created",
            "tier": "tier1_internal_reminder",
            "account": account,
            "event": created,
        }

    def tool_draft_message(self, args: Dict[str, Any]) -> Dict[str, Any]:
        channel = str(args.get("channel") or "email").strip().lower()
        if channel not in ("email", "sms", "note"):
            raise ValueError("Parameter 'channel' must be 'email', 'sms', or 'note'.")
        recipient = str(args.get("recipient") or "").strip()
        subject = str(args.get("subject") or "").strip()
        body = str(args.get("body") or "").strip()
        notes = str(args.get("notes") or "").strip()
        if not body:
            raise ValueError("Missing required parameter 'body'.")

        os.makedirs(self.drafts_dir, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        slug_src = subject or recipient or channel
        slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", slug_src.lower()).strip("_")[:48] or "draft"
        filename = f"draft_{stamp}_{slug}.md"

        drafts_root = os.path.realpath(self.drafts_dir)
        target_path = os.path.realpath(os.path.join(drafts_root, filename))
        if not target_path.startswith(drafts_root + os.sep):
            raise PermissionError("Draft path escaped drafts directory.")

        md_lines = [
            f"# {channel.upper()} Draft (Tier 1 — NOT SENT)",
            "",
            f"- **Channel:** {channel}",
            f"- **Recipient:** {recipient or '(unspecified)'}",
            f"- **Subject:** {subject or '(none)'}",
            f"- **Created (UTC):** {datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')}",
            "- **Status:** Awaiting human review & approval before external send",
        ]
        if notes:
            md_lines.append(f"- **Internal Notes:** {notes}")
        md_lines.extend(["", "---", "", body, ""])

        with open(target_path, "w", encoding="utf-8") as df:
            df.write("\n".join(md_lines))

        return {
            "drafted": True,
            "sent": False,
            "channel": channel,
            "file_name": filename,
            "path": target_path,
        }

    @staticmethod
    def _classify_business_signal(entry: Dict[str, Any]) -> Optional[str]:
        kind_low = str(entry.get("kind") or "").lower()
        blob = " ".join(
            [
                kind_low,
                str(entry.get("actor") or ""),
                str(entry.get("summary") or ""),
                str(entry.get("details") or ""),
            ]
        ).lower()

        if any(
            kw in blob
            for kw in (
                "estimate",
                "quote",
                "roof wash",
                "soft wash",
                "pressure wash",
                "house wash",
                "paver",
                "driveway",
                "gutter",
                "hoa",
                "commercial",
                "proposal",
                "how much",
                "price",
            )
        ):
            return "HIGH-VALUE LEAD"
        if any(
            kw in blob
            for kw in (
                "referral",
                "referred",
                "partner",
                "realtor",
                "property manager",
                "subcontract",
                "vendor",
            )
        ):
            return "PARTNERSHIP / REFERRAL"
        if any(
            kw in blob
            for kw in (
                "reschedule",
                "cancel",
                "move appointment",
                "move your appointment",
                "rain delay",
                "confirm time",
                "appointment",
            )
        ):
            return "RESCHEDULE / SCHEDULE"
        if (
            "missed call" in kind_low
            or "voicemail" in kind_low
            or any(
                kw in blob
                for kw in (
                    "call back",
                    "callback",
                    "please call",
                    "give me a call",
                    "urgent",
                    "asap",
                    "follow up",
                    "follow-up",
                    "invoice",
                    "payment",
                )
            )
        ):
            return "CALLBACK / ACTION"
        return None

    def tool_get_recent_business_signals(self, args: Dict[str, Any]) -> Dict[str, Any]:
        date_str = str(args.get("date") or "").strip() or None
        raw_sources = args.get("sources")
        if raw_sources is None:
            default_candidates = ["primary", "cluster:business"]
            target_sources = [s for s in default_candidates if self.scope.is_source_allowed(s)]
            if not target_sources:
                target_sources = [s["id"] for s in self._allowed_source_objects()[:2]]
        else:
            if not isinstance(raw_sources, list):
                raise ValueError("Parameter 'sources' must be a list of vault IDs.")
            target_sources = []
            for raw_s in raw_sources:
                sid = str(raw_s or "").strip()
                if not sid:
                    continue
                self.scope.assert_source_allowed(sid)
                target_sources.append(sid)

        scanned_dates: Dict[str, str] = {}
        signals: List[Dict[str, Any]] = []
        seen_keys: Set[Tuple[str, str, str, str]] = set()

        for sid in target_sources:
            tl = self.ui_ctx.get_timeline(source_id=sid, date_str=date_str)
            if tl.get("error"):
                continue
            resolved_date = str(tl.get("date") or date_str or "")
            scanned_dates[sid] = resolved_date
            for entry in tl.get("entries") or []:
                label = self._classify_business_signal(entry)
                if not label:
                    continue
                dedup = (
                    sid,
                    resolved_date,
                    str(entry.get("time") or ""),
                    str(entry.get("summary") or "")[:90],
                )
                if dedup in seen_keys:
                    continue
                seen_keys.add(dedup)
                signals.append(
                    {
                        "signal": label,
                        "source": sid,
                        "date": resolved_date,
                        "time": str(entry.get("time") or ""),
                        "kind": str(entry.get("kind") or ""),
                        "actor": str(entry.get("actor") or ""),
                        "summary": str(entry.get("summary") or ""),
                        "details": str(entry.get("details") or "")[:400],
                    }
                )

        return {
            "scanned_dates": scanned_dates,
            "signal_count": len(signals),
            "signals": signals,
        }

    def tool_update_calendar_event(self, args: Dict[str, Any]) -> Dict[str, Any]:
        event_id = str(args.get("event_id") or "").strip()
        if not event_id:
            raise ValueError("Missing required parameter 'event_id'.")

        acct = self._resolve_default_calendar(args.get("account"))
        operator_approved = args.get("operator_approved") is True
        approved_by = str(args.get("approved_by") or "").strip().lower()
        allowed_approvers = set(self.config.allowed_approvers or self.scope.allowed_calendars)

        if not operator_approved or not approved_by or (allowed_approvers and approved_by not in allowed_approvers):
            return {
                "ok": False,
                "tier": "tier2_approval",
                "requires_approval": True,
                "message": (
                    "Tier-2 approval required: set operator_approved=true and approved_by to an allowlisted "
                    "operator email before mutating a calendar event."
                ),
            }

        payload: Dict[str, Any] = {
            "account": acct,
            "send_updates": "none",  # Hard-locked: never send external customer invites
            "dry_run": bool(args.get("dry_run", False)),
        }
        for field_name in ("title", "start", "end", "description", "reminders"):
            if args.get(field_name) is not None:
                payload[field_name] = args[field_name]

        ev = self.ui_ctx.gcal_update_event(event_id, payload)
        return {
            "ok": True,
            "tier": "tier2_approval",
            "approved_by": approved_by,
            "dry_run": bool(args.get("dry_run", False)),
            "event": ev,
        }

    def tool_definitions(self) -> List[Dict[str, Any]]:
        return [
            {
                "name": "get_exocortex_overview",
                "description": "Return scoped A.I.M. Calendar health, allowed vault IDs, calendar accounts, and LanceDB readiness.",
                "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
            },
            {
                "name": "list_vaults",
                "description": "List all Daily Notes vaults, clusters, mailboxes, and synced calendars permitted by MCP scope.",
                "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
            },
            {
                "name": "get_daily_timeline",
                "description": "Read chronological Daily Note entries (calls, SMS/MMS, emails, calendar events) for a scoped vault and date.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "source": {"type": "string", "description": "Vault ID (e.g. 'primary', 'cluster:business', 'mailbox:ops')."},
                        "date": {"type": "string", "description": "Date in YYYY-MM-DD format (defaults to latest available day)."},
                        "entry_type": {"type": "string", "enum": ["all", "call", "sms", "mms", "email", "gcal"], "description": "Optional entry filter."},
                        "limit": {"type": "integer", "minimum": 1, "maximum": 100, "description": "Max entries to return (default 50)."},
                    },
                    "additionalProperties": False,
                },
            },
            {
                "name": "search_exocortex",
                "description": "Search calls, SMS/RCS, MMS visual captions, emails, and calendar notes across scoped vaults.",
                "inputSchema": {
                    "type": "object",
                    "required": ["query"],
                    "properties": {
                        "query": {"type": "string", "description": "Keywords, customer name, address, phone number, or topic."},
                        "source": {"type": "string", "description": "Optional single vault ID to scope the search."},
                        "limit": {"type": "integer", "minimum": 1, "maximum": 50, "description": "Max results (default 20)."},
                    },
                    "additionalProperties": False,
                },
            },
            {
                "name": "list_calendar_events",
                "description": "List upcoming or date-range Google Calendar events from a scoped account.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "account": {"type": "string", "description": "Allowed Google Calendar email (defaults to busiest allowed account)."},
                        "days": {"type": "integer", "minimum": 1, "maximum": 90, "description": "Lookahead days from now (default 14)."},
                        "from_date": {"type": "string", "description": "Optional start date YYYY-MM-DD."},
                        "to_date": {"type": "string", "description": "Optional end date YYYY-MM-DD."},
                        "query": {"type": "string", "description": "Optional event search query."},
                    },
                    "additionalProperties": False,
                },
            },
            {
                "name": "create_internal_reminder",
                "description": "Create a Tier-1 internal reminder on an allowed Google Calendar (no external attendees or customer invites sent).",
                "inputSchema": {
                    "type": "object",
                    "required": ["title", "start"],
                    "properties": {
                        "title": {"type": "string", "description": "Reminder title (auto-prefixed with '[Reminder] ')."},
                        "start": {"type": "string", "description": "Start local datetime (e.g. '2026-12-29T09:00')."},
                        "duration_minutes": {"type": "integer", "minimum": 5, "maximum": 240, "description": "Duration in minutes (default 15)."},
                        "description": {"type": "string", "description": "Optional internal reminder notes."},
                        "account": {"type": "string", "description": "Allowed Google Calendar account email."},
                        "reminders": {"type": "string", "description": "Alert spec, e.g. '30m:popup,30m:email,5m:popup'."},
                        "dry_run": {"type": "boolean", "description": "If true, validate and preview without posting to Google Calendar."},
                    },
                    "additionalProperties": False,
                },
            },
            {
                "name": "draft_message",
                "description": "Write a Tier-1 email, SMS, or internal note draft to local disk for human approval (never sends externally).",
                "inputSchema": {
                    "type": "object",
                    "required": ["body"],
                    "properties": {
                        "channel": {"type": "string", "enum": ["email", "sms", "note"], "description": "Draft channel (default 'email')."},
                        "recipient": {"type": "string", "description": "Intended recipient name, email, or phone."},
                        "subject": {"type": "string", "description": "Subject or short label."},
                        "body": {"type": "string", "description": "Draft message content."},
                        "notes": {"type": "string", "description": "Optional internal context notes."},
                    },
                    "additionalProperties": False,
                },
            },
            {
                "name": "get_recent_business_signals",
                "description": "Scan allowed Daily Notes vaults and classify actionable business signals (HIGH-VALUE LEAD, PARTNERSHIP / REFERRAL, RESCHEDULE / SCHEDULE, CALLBACK / ACTION).",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "date": {"type": "string", "description": "Optional date in YYYY-MM-DD format (defaults to latest available day)."},
                        "sources": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "Optional subset of allowed vault IDs (defaults to ['primary', 'cluster:business']).",
                        },
                    },
                    "additionalProperties": False,
                },
            },
            {
                "name": "update_calendar_event",
                "description": "Tier-2 approval-gated update of an existing event on an allowed Google Calendar (requires operator_approved=true and allowlisted approved_by; send_updates hard-locked to 'none').",
                "inputSchema": {
                    "type": "object",
                    "required": ["event_id", "operator_approved", "approved_by"],
                    "properties": {
                        "event_id": {"type": "string", "description": "Existing Google Calendar event ID."},
                        "account": {"type": "string", "description": "Allowed Google Calendar email (defaults to busiest allowed account)."},
                        "title": {"type": "string", "description": "Updated event title."},
                        "start": {"type": "string", "description": "Updated start time ISO/local string."},
                        "end": {"type": "string", "description": "Updated end time ISO/local string."},
                        "description": {"type": "string", "description": "Updated event notes/description."},
                        "reminders": {"type": "string", "description": "Alert spec, e.g. '30m:popup,30m:email'."},
                        "operator_approved": {"type": "boolean", "description": "Must be true after explicit human operator approval."},
                        "approved_by": {"type": "string", "description": "Allowlisted operator email authorizing this Tier-2 change."},
                        "dry_run": {"type": "boolean", "description": "If true, validate and preview without posting to Google Calendar."},
                    },
                    "additionalProperties": False,
                },
            },
        ]

    def call_tool(self, name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        dispatch: Dict[str, Callable[[Dict[str, Any]], Dict[str, Any]]] = {
            "get_exocortex_overview": self.tool_get_exocortex_overview,
            "list_vaults": self.tool_list_vaults,
            "get_daily_timeline": self.tool_get_daily_timeline,
            "search_exocortex": self.tool_search_exocortex,
            "list_calendar_events": self.tool_list_calendar_events,
            "create_internal_reminder": self.tool_create_internal_reminder,
            "draft_message": self.tool_draft_message,
            "get_recent_business_signals": self.tool_get_recent_business_signals,
            "update_calendar_event": self.tool_update_calendar_event,
        }
        handler = dispatch.get(name)
        if handler is None:
            raise KeyError(f"Unknown tool '{name}'.")
        return handler(arguments or {})


class MCPSessionStore:
    """Thread-safe MCP Streamable HTTP session registry bound to caller token fingerprint."""

    def __init__(self, ttl_seconds: int = SESSION_TTL_SECONDS):
        self._lock = threading.Lock()
        self._ttl = ttl_seconds
        self._sessions: Dict[str, Tuple[str, float]] = {}

    def _prune_unlocked(self, now: float) -> None:
        expired = [sid for sid, (_, exp) in self._sessions.items() if exp <= now]
        for sid in expired:
            self._sessions.pop(sid, None)

    def create(self, token_fp: str) -> str:
        sid = secrets.token_hex(16)
        now = time.time()
        with self._lock:
            self._prune_unlocked(now)
            self._sessions[sid] = (token_fp, now + self._ttl)
        return sid

    def verify(self, sid: str, token_fp: str) -> str:
        """Returns 'ok', 'not_found', or 'forbidden'."""
        now = time.time()
        with self._lock:
            self._prune_unlocked(now)
            entry = self._sessions.get(sid)
            if entry is None:
                return "not_found"
            owner_fp, _ = entry
            if not hmac.compare_digest(owner_fp, token_fp):
                return "forbidden"
            self._sessions[sid] = (owner_fp, now + self._ttl)
            return "ok"

    def delete(self, sid: str, token_fp: str) -> str:
        now = time.time()
        with self._lock:
            self._prune_unlocked(now)
            entry = self._sessions.get(sid)
            if entry is None:
                return "not_found"
            owner_fp, _ = entry
            if not hmac.compare_digest(owner_fp, token_fp):
                return "forbidden"
            self._sessions.pop(sid, None)
            return "ok"


class AuthRateLimiter:
    """Thread-safe sliding-window per-IP throttle for repeated failed Bearer auth bursts."""

    def __init__(self, max_failures: int = DEFAULT_AUTH_FAIL_LIMIT, window_seconds: int = DEFAULT_AUTH_FAIL_WINDOW_SECONDS):
        self._lock = threading.Lock()
        self._max_failures = max(1, int(max_failures))
        self._window = max(1, int(window_seconds))
        self._failures: Dict[str, List[float]] = {}

    def _prune_unlocked(self, ip: str, now: float) -> List[float]:
        cutoff = now - self._window
        recent = [ts for ts in self._failures.get(ip, []) if ts > cutoff]
        if recent:
            self._failures[ip] = recent
        else:
            self._failures.pop(ip, None)
        return recent

    def is_limited(self, ip: str, *, now: Optional[float] = None) -> Tuple[bool, int]:
        ts = time.monotonic() if now is None else now
        with self._lock:
            recent = self._prune_unlocked(ip, ts)
            if len(recent) >= self._max_failures:
                retry_after = max(1, int(self._window - (ts - recent[0])) + 1)
                return True, retry_after
            return False, 0

    def record_failure(self, ip: str, *, now: Optional[float] = None) -> None:
        ts = time.monotonic() if now is None else now
        with self._lock:
            recent = self._prune_unlocked(ip, ts)
            recent.append(ts)
            self._failures[ip] = recent

    def record_success(self, ip: str) -> None:
        with self._lock:
            self._failures.pop(ip, None)


class AimCalendarMCPServer(ThreadingHTTPServer):
    allow_reuse_address = True

    def __init__(self, server_address, handler_cls, backend: ScopedCalendarMCPBackend, config: MCPConfig):
        self.backend = backend
        self.config = config
        self.sessions = MCPSessionStore()
        self.rate_limiter = AuthRateLimiter(
            max_failures=config.auth_fail_limit,
            window_seconds=config.auth_fail_window_seconds,
        )
        super().__init__(server_address, handler_cls)


def _extract_bearer(headers) -> str:
    auth = (headers.get("Authorization") or "").strip()
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return ""


def _token_fingerprint(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class MCPRequestHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format, *args):
        if os.environ.get("AIM_MCP_VERBOSE", "0") == "1":
            sys.stderr.write(f"[MCP] {self.address_string()} - {format % args}\n")

    def _client_ip(self) -> str:
        peer = str(self.client_address[0]) if self.client_address else "unknown"
        if peer in LOOPBACK_HOSTS:
            cf_ip = (self.headers.get("CF-Connecting-IP") or "").strip()
            if cf_ip:
                return cf_ip
            xff = (self.headers.get("X-Forwarded-For") or "").strip()
            if xff:
                return xff.split(",", 1)[0].strip() or peer
        return peer

    def _cors_headers(self) -> Dict[str, str]:
        origin = (self.headers.get("Origin") or "").strip()
        if not origin:
            return {}
        cfg: MCPConfig = self.server.config
        allowed = False
        try:
            parsed = urllib.parse.urlparse(origin)
            if parsed.scheme in ("http", "https") and parsed.hostname:
                host = parsed.hostname.lower()
                norm = f"{parsed.scheme.lower()}://{parsed.netloc.lower()}"
                if host in LOOPBACK_HOSTS or norm in cfg.allowed_origins or "*" in cfg.allowed_origins:
                    allowed = True
        except Exception:
            allowed = False
        if not allowed:
            return {"Vary": "Origin"}
        return {
            "Access-Control-Allow-Origin": origin,
            "Access-Control-Allow-Methods": "POST, GET, DELETE, OPTIONS",
            "Access-Control-Allow-Headers": "Authorization, Content-Type, Mcp-Session-Id, Accept",
            "Access-Control-Expose-Headers": "Mcp-Session-Id",
            "Access-Control-Max-Age": "600",
            "Vary": "Origin",
        }

    def _send_json(self, status_code: int, payload: Any, *, extra_headers: Optional[Dict[str, str]] = None) -> None:
        raw = json.dumps(payload).encode("utf-8")
        self.close_connection = True
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Connection", "close")
        merged = self._cors_headers()
        if extra_headers:
            merged.update(extra_headers)
        for k, v in merged.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(raw)
        self.wfile.flush()

    def _send_empty(self, status_code: int, *, extra_headers: Optional[Dict[str, str]] = None) -> None:
        self.close_connection = True
        self.send_response(status_code)
        self.send_header("Content-Length", "0")
        self.send_header("Connection", "close")
        merged = self._cors_headers()
        if extra_headers:
            merged.update(extra_headers)
        for k, v in merged.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.flush()

    def _authenticate(self) -> Optional[str]:
        """Verifies fail-closed Bearer auth with per-IP failed-attempt throttling."""
        cfg: MCPConfig = self.server.config
        if cfg.no_auth_local and cfg.host in LOOPBACK_HOSTS:
            return _token_fingerprint("local-dev-no-auth")
        if not cfg.token:
            self._send_json(503, {"error": "server_unconfigured", "message": "AIM_MCP_TOKEN is not configured."})
            return None
        client_ip = self._client_ip()
        limited, retry_after = self.server.rate_limiter.is_limited(client_ip)
        if limited:
            self._send_json(
                429,
                {"error": "too_many_requests", "message": "Too many failed authentication attempts. Retry later."},
                extra_headers={"Retry-After": str(retry_after)},
            )
            return None
        supplied = _extract_bearer(self.headers)
        if not supplied or not hmac.compare_digest(supplied, cfg.token):
            self.server.rate_limiter.record_failure(client_ip)
            self._send_json(401, {"error": "unauthorized", "message": "Missing or invalid Bearer token."})
            return None
        self.server.rate_limiter.record_success(client_ip)
        return _token_fingerprint(supplied)

    def do_OPTIONS(self):
        path = urllib.parse.urlsplit(self.path).path
        if path in ("/mcp", "/mcp/", "/health", "/api/health"):
            self._send_empty(204)
            return
        self._send_empty(404)

    def _health_payload(self) -> Dict[str, Any]:
        backend: ScopedCalendarMCPBackend = self.server.backend
        return {
            "status": "ok",
            "service": SERVICE_NAME,
            "protocol_version": MCP_PROTOCOL_VERSION,
            "transport": "streamable-http",
            "tools": len(backend.tool_definitions()),
        }

    def do_HEAD(self):
        path = urllib.parse.urlsplit(self.path).path
        if path in ("/health", "/api/health"):
            raw = json.dumps(self._health_payload()).encode("utf-8")
            self.close_connection = True
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Connection", "close")
            self.end_headers()
            return
        self._send_empty(404)

    def do_GET(self):
        path = urllib.parse.urlsplit(self.path).path
        if path in ("/health", "/api/health"):
            self._send_json(200, self._health_payload())
            return
        if path in ("/mcp", "/mcp/"):
            if self._authenticate() is None:
                return
            self._send_json(405, {"error": "method_not_allowed", "message": "Use POST /mcp for Streamable HTTP JSON-RPC."})
            return
        self._send_json(404, {"error": "not_found", "message": f"Unknown path: {path}"})

    def do_DELETE(self):
        path = urllib.parse.urlsplit(self.path).path
        if path not in ("/mcp", "/mcp/"):
            self._send_json(404, {"error": "not_found"})
            return
        fp = self._authenticate()
        if fp is None:
            return
        sid = (self.headers.get("Mcp-Session-Id") or "").strip()
        if not sid:
            self._send_json(400, {"error": "missing_session_id"})
            return
        res = self.server.sessions.delete(sid, fp)
        if res == "forbidden":
            self._send_json(403, {"error": "session_forbidden"})
            return
        if res == "not_found":
            self._send_json(404, {"error": "session_not_found"})
            return
        self._send_json(200, {"status": "terminated", "session_id": sid})

    def _dispatch_rpc(self, msg: Any, token_fp: str) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        """Handles a single JSON-RPC 2.0 message. Returns (response_obj_or_None, new_session_id_or_None)."""
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or "method" not in msg:
            return {
                "jsonrpc": "2.0",
                "id": msg.get("id") if isinstance(msg, dict) else None,
                "error": {"code": -32600, "message": "Invalid JSON-RPC 2.0 request."},
            }, None

        method = str(msg.get("method") or "")
        params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
        is_notification = "id" not in msg
        req_id = msg.get("id")

        if method == "notifications/initialized" or is_notification:
            return None, None

        if method == "initialize":
            new_sid = self.server.sessions.create(token_fp)
            ov = self.server.backend.ui_ctx.get_overview()
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": MCP_PROTOCOL_VERSION,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {
                        "name": SERVICE_NAME,
                        "version": str(ov.get("version") or "1.4.0"),
                    },
                },
            }, new_sid

        if method == "ping":
            return {"jsonrpc": "2.0", "id": req_id, "result": {}}, None

        if method == "tools/list":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"tools": self.server.backend.tool_definitions()},
            }, None

        if method == "tools/call":
            tool_name = str(params.get("name") or "").strip()
            tool_args = params.get("arguments")
            if tool_args is None:
                tool_args = {}
            if not tool_name or not isinstance(tool_args, dict):
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32602, "message": "tools/call requires string 'name' and object 'arguments'."},
                }, None
            try:
                out = self.server.backend.call_tool(tool_name, tool_args)
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": json.dumps(out, indent=2)}],
                        "structuredContent": out,
                        "isError": False,
                    },
                }, None
            except KeyError as exc:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32602, "message": str(exc)},
                }, None
            except PermissionError as exc:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": f"Forbidden: {exc}"}],
                        "isError": True,
                    },
                }, None
            except ValueError as exc:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": f"Invalid arguments: {exc}"}],
                        "isError": True,
                    },
                }, None
            except Exception as exc:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": f"Tool execution error: {exc}"}],
                        "isError": True,
                    },
                }, None

        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }, None

    def do_POST(self):
        path = urllib.parse.urlsplit(self.path).path
        if path not in ("/mcp", "/mcp/"):
            self._send_json(404, {"error": "not_found", "message": f"Unknown path: {path}"})
            return

        fp = self._authenticate()
        if fp is None:
            return

        raw_cl = self.headers.get("Content-Length")
        if raw_cl is None:
            self._send_json(411, {"error": "length_required"})
            return
        try:
            cl = int(raw_cl)
        except ValueError:
            self._send_json(400, {"error": "invalid_content_length"})
            return
        if cl <= 0 or cl > MAX_REQUEST_BYTES:
            self._send_json(413 if cl > MAX_REQUEST_BYTES else 400, {"error": "invalid_body_length"})
            return

        raw_body = self.rfile.read(cl)
        try:
            payload = json.loads(raw_body.decode("utf-8"))
        except Exception as exc:
            self._send_json(
                400,
                {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": f"Parse error: {exc}"}},
            )
            return

        # Verify session binding when Mcp-Session-Id is supplied (except during initialize)
        is_init = isinstance(payload, dict) and payload.get("method") == "initialize"
        req_sid = (self.headers.get("Mcp-Session-Id") or "").strip()
        if req_sid and not is_init:
            verdict = self.server.sessions.verify(req_sid, fp)
            if verdict == "forbidden":
                self._send_json(403, {"error": "session_forbidden", "message": "Session belongs to another credential."})
                return
            if verdict == "not_found":
                self._send_json(404, {"error": "session_not_found", "message": "Unknown or expired Mcp-Session-Id."})
                return

        if isinstance(payload, list):
            if not payload:
                self._send_json(400, {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Empty batch."}})
                return
            responses = []
            created_sid = None
            for item in payload:
                resp_obj, new_sid = self._dispatch_rpc(item, fp)
                if new_sid:
                    created_sid = new_sid
                if resp_obj is not None:
                    responses.append(resp_obj)
            extra = {"Mcp-Session-Id": created_sid} if created_sid else {}
            if not responses:
                self._send_empty(202, extra_headers=extra)
                return
            self._send_json(200, responses, extra_headers=extra)
            return

        resp_obj, new_sid = self._dispatch_rpc(payload, fp)
        extra = {"Mcp-Session-Id": new_sid} if new_sid else ({} if not req_sid else {"Mcp-Session-Id": req_sid})
        if resp_obj is None:
            self._send_empty(202, extra_headers=extra)
            return
        self._send_json(200, resp_obj, extra_headers=extra)


def create_mcp_server(
    *,
    ui_ctx: Optional[WebUIContext] = None,
    config: Optional[MCPConfig] = None,
) -> AimCalendarMCPServer:
    ctx = ui_ctx or WebUIContext(repo_root=_REPO_ROOT)
    cfg = config or MCPConfig.from_env(repo_root=ctx.repo_root)
    backend = ScopedCalendarMCPBackend(ctx, cfg)
    return AimCalendarMCPServer((cfg.host, cfg.port), MCPRequestHandler, backend, cfg)


def install_systemd_service(host: str, port: int) -> None:
    unit_dir = os.path.expanduser("~/.config/systemd/user")
    os.makedirs(unit_dir, exist_ok=True)
    py_bin = os.path.join(_REPO_ROOT, ".venv", "bin", "python3")
    if not os.path.isfile(py_bin):
        py_bin = sys.executable
    unit_path = os.path.join(unit_dir, "aim-calendar-mcp.service")
    unit_body = f"""[Unit]
Description=A.I.M. Calendar — Scoped Streamable HTTP MCP Server (:{port})
After=network-online.target

[Service]
Type=simple
WorkingDirectory={_REPO_ROOT}
ExecStart={py_bin} -u {_REPO_ROOT}/core/mcp_server.py --host {host} --port {port}
Restart=on-failure
RestartSec=3

[Install]
WantedBy=default.target
"""
    with open(unit_path, "w", encoding="utf-8") as f:
        f.write(unit_body)
    subprocess.run(["systemctl", "--user", "daemon-reload"], check=False)
    subprocess.run(["systemctl", "--user", "enable", "--now", "aim-calendar-mcp.service"], check=False)
    print(f"[OK] Installed and enabled {unit_path} (http://{host}:{port}/mcp)")


def main() -> int:
    parser = argparse.ArgumentParser(description="A.I.M. Calendar Scoped Streamable HTTP MCP Server.")
    parser.add_argument("--host", default=None, help=f"Bind host (default: {DEFAULT_MCP_HOST}).")
    parser.add_argument("--port", type=int, default=None, help=f"Bind port (default: {DEFAULT_MCP_PORT}).")
    parser.add_argument("--no-auth-local", action="store_true", help="Allow unauthenticated loopback-only access for local testing.")
    parser.add_argument("--install-systemd", action="store_true", help="Install & enable user aim-calendar-mcp.service.")
    args = parser.parse_args()

    cfg = MCPConfig.from_env(host=args.host, port=args.port, no_auth_local=args.no_auth_local)
    if args.install_systemd:
        install_systemd_service(cfg.host, cfg.port)
        return 0

    srv = create_mcp_server(config=cfg)
    print(f"[A.I.M. Calendar MCP] Streamable HTTP listening on http://{cfg.host}:{cfg.port}/mcp (tools: {len(srv.backend.tool_definitions())})")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n[A.I.M. Calendar MCP] Shutting down cleanly.")
    finally:
        srv.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
