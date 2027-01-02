#!/usr/bin/env python3
"""
A.I.M. Calendar — Optional Local-First aim-md / Obsidian Calendar Provider (Issue #70)

Enables Zero-Google (Local-First Only), Cloud-Only (Google Calendar), or Hybrid
operation by treating plain-text `aim-md` / Obsidian Markdown vaults as a first-class,
bi-directional calendar and scheduled-task backend.

Capabilities:
  1. Multi-Vault Config (Option B Isolated):
     - Reads `AIM_LOCAL_VAULT_PATHS` (comma/semicolon-separated `/path` or `name=/path`,
       alias `AIM_LOCAL_CALENDAR_VAULTS`) and numbered slots `AIM_LOCAL_VAULT_<N>_PATH`.
     - Validates containment (`os.path.realpath` inside vault root; rejects system dirs
       and symlinks escaping the vault).
  2. Bi-Directional Markdown Parser & Atomic Writer:
     - Reads YAML frontmatter event notes (`start:`, `end:`, `location:`, `reminders:`,
       `status:`), Daily Notes (`YYYY-MM-DD.md`), and scheduled Markdown tasks
       (`- [ ] ... 📅 YYYY-MM-DD`, `[due:: YYYY-MM-DD]`, `[start:: YYYY-MM-DD HH:MM]`,
       `- [ ] YYYY-MM-DD HH:MM ...`, or `#event`).
     - Writes, reschedules, and completes events/tasks atomically via temp file +
       `os.replace`, preserving Obsidian & `aim-md` compatibility.
  3. Local RFC-5545 `.ics` Feed Export:
     - Generates standards-compliant `.ics` feeds for offline calendar clients without
       Google credentials.
  4. Isolated Daily Notes & LanceDB Indexing (`vault:<slug>` namespace):
     - Syncs vault calendar summaries into `conversations/local_calendars/<slug>/daily_notes/`
       and optionally indexes them into LanceDB without polluting `primary` or clusters.
"""

from __future__ import annotations

import argparse
import glob
import hashlib
import json
import os
import re
import sys
import tempfile
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple
from zoneinfo import ZoneInfo

_REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from core.gcal_client import DEFAULT_TIMEZONE, normalize_timezone_name, parse_reminders_spec
from core.ingest_email import _sanitize_slug

LOCAL_ACCOUNT_PREFIX = "local:"
DEFAULT_EVENTS_SUBDIR = os.path.join("calendar", "events")
DATE_ONLY_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})$")
DAILY_NOTE_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})\.md$")
FENCE_LINE_RE = re.compile(r"^[ \t]*(`{3,}|~{3,})(.*)$")
ROLLUP_BLOCK_RE = re.compile(r"<!--\s*aim-rollup:start\s*-->.*?<!--\s*aim-rollup:end\s*-->", re.DOTALL)
TASK_LINE_RE = re.compile(r"^(\s*[-*+]\s+\[([ xX/\-])\]\s+)(.+?)\s*$")
EMOJI_DATE_RE = re.compile(r"(?:📅|🗓️?)\s*(\d{4}-\d{2}-\d{2})(?:[T\s]+(\d{1,2}:\d{2}))?")
EMOJI_TIME_RE = re.compile(r"⏰\s*(\d{1,2}:\d{2})")
DATAVIEW_FIELD_RE = re.compile(
    r"[\[(]\s*(?:due|start|scheduled)\s*::\s*(\d{4}-\d{2}-\d{2})(?:[T\s]+(\d{1,2}:\d{2}))?\s*[\])]",
    re.IGNORECASE,
)
BARE_DUE_FIELD_RE = re.compile(
    r"(?:^|(?<=\s))(?:due|start|scheduled)::\s*(\d{4}-\d{2}-\d{2})(?:[T\s]+(\d{1,2}:\d{2}))?",
    re.IGNORECASE,
)
INLINE_ISO_TASK_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})(?:[T\s]+(\d{1,2}:\d{2}))?\s+(.+)$")
INLINE_TIME_TASK_RE = re.compile(r"^(\d{1,2}:\d{2})\s+(.+)$")
WIN_DRIVE_PATH_RE = re.compile(r"^([A-Za-z]):[\\/](.*)$")
BLOCKED_ROOT_PREFIXES = ("/etc/", "/proc/", "/sys/", "/dev/")


def _tz(timezone_str: Optional[str]) -> ZoneInfo:
    return ZoneInfo(normalize_timezone_name(timezone_str, default=DEFAULT_TIMEZONE))


def is_local_calendar_account(account: Optional[str]) -> bool:
    return str(account or "").strip().lower().startswith(LOCAL_ACCOUNT_PREFIX)


def local_vault_name_from_account(account: Optional[str]) -> str:
    raw = str(account or "").strip()
    if raw.lower().startswith(LOCAL_ACCOUNT_PREFIX):
        return _sanitize_slug(raw[len(LOCAL_ACCOUNT_PREFIX):])
    return _sanitize_slug(raw)


def translate_cross_os_vault_path(raw_path: str) -> str:
    """Translates Windows `<Drive>:\\...` paths to WSL2 `/mnt/<drive>/...` when running on POSIX WSL2."""
    cleaned = (raw_path or "").strip()
    if not cleaned:
        return ""
    if os.name != "nt":
        m = WIN_DRIVE_PATH_RE.match(cleaned)
        if m:
            drive = m.group(1).lower()
            rest = m.group(2).replace("\\", "/")
            mnt_root = f"/mnt/{drive}"
            if os.path.isdir(mnt_root):
                return f"{mnt_root}/{rest}".rstrip("/")
    return cleaned


def _is_safe_vault_dir(raw_path: str) -> Optional[str]:
    cleaned = translate_cross_os_vault_path(raw_path)
    if not cleaned:
        return None
    expanded = os.path.expanduser(cleaned)
    try:
        real = os.path.realpath(expanded)
    except OSError:
        return None
    norm = real.replace("\\", "/")
    if norm in ("/", "") or any(norm.startswith(p) for p in BLOCKED_ROOT_PREFIXES):
        return None
    return real


def _candidate_aim_md_config_paths(env: Optional[Dict[str, str]] = None) -> List[str]:
    src = dict(os.environ if env is None else env)
    candidates: List[str] = []
    override = (src.get("AIM_MD_CONFIG") or "").strip()
    if override:
        candidates.append(translate_cross_os_vault_path(override))
    candidates.append(os.path.expanduser("~/.aim/aim-md.yaml"))
    if os.name != "nt" and os.path.isdir("/mnt/c/Users"):
        for p in sorted(glob.glob("/mnt/c/Users/*/.aim/aim-md.yaml")):
            candidates.append(p)
    seen: set[str] = set()
    unique: List[str] = []
    for c in candidates:
        if c and c not in seen and os.path.isfile(c):
            seen.add(c)
            unique.append(c)
    return unique


def _parse_aim_md_yaml_vaults(yaml_text: str) -> List[Dict[str, Any]]:
    """Stdlib parser for `aim-md.yaml` `vaults:` list entries (zero PyYAML requirement)."""
    vaults: List[Dict[str, Any]] = []
    in_vaults = False
    cur: Optional[Dict[str, Any]] = None
    for raw_line in (yaml_text or "").splitlines():
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if not raw_line.startswith((" ", "\t", "-")):
            if stripped.startswith("vaults:"):
                in_vaults = True
                continue
            if in_vaults:
                break
        if not in_vaults:
            continue
        if stripped.startswith("- "):
            if cur and cur.get("id") and cur.get("path"):
                vaults.append(cur)
            cur = {}
            rem = stripped[2:].strip()
            if ":" in rem:
                k, v = rem.split(":", 1)
                cur[k.strip()] = _unquote_yaml_scalar(v.strip())
            continue
        if cur is not None and ":" in stripped:
            k, v = stripped.split(":", 1)
            cur[k.strip()] = _unquote_yaml_scalar(v.strip())
    if cur and cur.get("id") and cur.get("path"):
        vaults.append(cur)
    return vaults


def discover_aim_md_registry_vaults(
    *,
    env: Optional[Dict[str, str]] = None,
    config_paths: Optional[Sequence[str]] = None,
    include_dev_memory_wiki: bool = True,
) -> List[Dict[str, Any]]:
    """
    Discovers local vaults registered in `aim-md` (`~/.aim/aim-md.yaml` or Windows
    `/mnt/c/Users/<user>/.aim/aim-md.yaml`), translating cross-OS paths automatically.
    """
    paths = list(config_paths) if config_paths is not None else _candidate_aim_md_config_paths(env)
    out: List[Dict[str, Any]] = []
    seen_real: set[str] = set()
    for cfg_p in paths:
        if not os.path.isfile(cfg_p):
            continue
        try:
            with open(cfg_p, "r", encoding="utf-8") as fh:
                entries = _parse_aim_md_yaml_vaults(fh.read())
        except OSError:
            continue
        for item in entries:
            safe_dir = _is_safe_vault_dir(str(item.get("path") or ""))
            if not safe_dir or safe_dir in seen_real:
                continue
            vid = _sanitize_slug(str(item.get("id") or os.path.basename(safe_dir))) or "aim_md"
            vname = str(item.get("name") or vid).strip()
            base_low = os.path.basename(safe_dir.rstrip(os.sep)).lower()
            parent_git = os.path.exists(os.path.join(os.path.dirname(safe_dir), ".git"))
            is_dev_wiki = bool(base_low == "memory-wiki" and parent_git)
            if is_dev_wiki and not include_dev_memory_wiki:
                continue
            seen_real.add(safe_dir)
            out.append(
                {
                    "id": vid,
                    "name": vname,
                    "path": safe_dir,
                    "exists": os.path.isdir(safe_dir),
                    "daily_folder": str(item.get("daily_folder") or "Daily Notes"),
                    "templates_folder": str(item.get("templates_folder") or "Templates"),
                    "read_only": bool(item.get("read_only", False)),
                    "is_dev_wiki": is_dev_wiki,
                }
            )
    return out


def _assert_within_vault(vault_root: str, candidate_path: str) -> str:
    root_real = os.path.realpath(vault_root)
    cand_real = os.path.realpath(candidate_path)
    if cand_real != root_real and not cand_real.startswith(root_real + os.sep):
        raise PermissionError(f"Path escapes configured local vault root: {candidate_path}")
    return cand_real


def _atomic_write_text(path: str, content: str, *, mode: Optional[int] = None) -> None:
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".aim_md_tmp_", dir=parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
        if mode is not None:
            try:
                os.chmod(tmp_path, mode)
            except OSError:
                pass
        os.replace(tmp_path, path)
    finally:
        if os.path.exists(tmp_path):
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def load_local_vaults_from_env(
    env: Optional[Dict[str, str]] = None,
    *,
    repo_root: str = _REPO_ROOT,
) -> List[Dict[str, Any]]:
    """
    Loads configured external `aim-md` / Obsidian vault definitions from `.env` / environment.

    Supports:
      - `AIM_LOCAL_VAULT_PATHS` (or alias `AIM_LOCAL_CALENDAR_VAULTS`): comma/semicolon-separated
        list of `/path/to/vault` or `name=/path/to/vault`.
      - Numbered slots `AIM_LOCAL_VAULT_<N>_PATH`, `AIM_LOCAL_VAULT_<N>_NAME`,
        `AIM_LOCAL_VAULT_<N>_TIMEZONE`, `AIM_LOCAL_VAULT_<N>_EVENTS_SUBDIR`.
    """
    source_env = dict(os.environ if env is None else env)
    default_tz = normalize_timezone_name(
        source_env.get("AIM_LOCAL_VAULT_TIMEZONE") or source_env.get("AIM_GCAL_TIMEZONE") or DEFAULT_TIMEZONE
    )
    default_subdir = (source_env.get("AIM_LOCAL_VAULT_EVENTS_SUBDIR") or DEFAULT_EVENTS_SUBDIR).strip() or DEFAULT_EVENTS_SUBDIR

    vaults: List[Dict[str, Any]] = []
    seen_slugs: set[str] = set()
    seen_paths: set[str] = set()

    def _register(name_hint: str, raw_path: str, tz_str: str, events_subdir: str, slot: int) -> None:
        safe_path = _is_safe_vault_dir(raw_path)
        if not safe_path or safe_path in seen_paths:
            return
        base_name = (name_hint or os.path.basename(safe_path.rstrip(os.sep)) or f"vault_{slot}").strip()
        slug = _sanitize_slug(base_name)
        if not slug:
            slug = f"vault_{slot}"
        orig_slug = slug
        idx = 2
        while slug in seen_slugs:
            slug = f"{orig_slug}_{idx}"
            idx += 1
        seen_slugs.add(slug)
        seen_paths.add(safe_path)
        clean_sub = events_subdir.strip().strip("/\\") or DEFAULT_EVENTS_SUBDIR
        ics_path = os.path.join(repo_root, "conversations", "local_calendars", slug, "calendar.ics")
        vaults.append(
            {
                "slot": slot,
                "name": slug,
                "label": base_name,
                "account": f"{LOCAL_ACCOUNT_PREFIX}{slug}",
                "source_id": f"vault:{slug}",
                "provider": "local_vault",
                "path": safe_path,
                "exists": os.path.isdir(safe_path),
                "timezone": normalize_timezone_name(tz_str, default=default_tz),
                "events_subdir": clean_sub,
                "ics_path": ics_path,
            }
        )

    # 1. Numbered slots (1..20)
    slot_num = 1
    for i in range(1, 21):
        raw_p = (source_env.get(f"AIM_LOCAL_VAULT_{i}_PATH") or "").strip()
        if not raw_p:
            continue
        raw_n = (source_env.get(f"AIM_LOCAL_VAULT_{i}_NAME") or "").strip()
        raw_tz = (source_env.get(f"AIM_LOCAL_VAULT_{i}_TIMEZONE") or default_tz).strip()
        raw_sub = (source_env.get(f"AIM_LOCAL_VAULT_{i}_EVENTS_SUBDIR") or default_subdir).strip()
        _register(raw_n, raw_p, raw_tz, raw_sub, slot=i)
        slot_num = max(slot_num, i + 1)

    # 2. CSV / semicolon list (`AIM_LOCAL_VAULT_PATHS` / `AIM_LOCAL_CALENDAR_VAULTS`)
    raw_list = (
        source_env.get("AIM_LOCAL_VAULT_PATHS")
        or source_env.get("AIM_LOCAL_CALENDAR_VAULTS")
        or ""
    ).strip()
    if raw_list:
        for item in re.split(r"[,;\n]+", raw_list):
            tok = item.strip()
            if not tok:
                continue
            if "=" in tok and not os.path.exists(os.path.expanduser(tok)):
                name_part, path_part = tok.split("=", 1)
                _register(name_part.strip(), path_part.strip(), default_tz, default_subdir, slot=slot_num)
            else:
                _register("", tok, default_tz, default_subdir, slot=slot_num)
            slot_num += 1

    return vaults


def resolve_local_vault(
    vault_ref: Optional[str] = None,
    *,
    env: Optional[Dict[str, str]] = None,
    repo_root: str = _REPO_ROOT,
) -> Optional[Dict[str, Any]]:
    """Resolves a local vault config by slug, `local:<slug>`, `vault:<slug>`, or default first vault."""
    vaults = load_local_vaults_from_env(env, repo_root=repo_root)
    if not vaults:
        return None
    if not vault_ref:
        return vaults[0]
    cleaned = vault_ref.strip().lower()
    if cleaned.startswith("local:"):
        cleaned = cleaned[len("local:"):]
    elif cleaned.startswith("vault:"):
        cleaned = cleaned[len("vault:"):]
    for v in vaults:
        if v["name"].lower() == cleaned or v["label"].lower() == cleaned or v["account"].lower() == vault_ref.strip().lower():
            return v
    return None


def public_vault_summary(vault: Dict[str, Any], *, event_count: Optional[int] = None) -> Dict[str, Any]:
    """Returns a host-path-redacted vault descriptor safe for HTTP responses."""
    out = {
        "slot": vault["slot"],
        "name": vault["name"],
        "label": vault["label"],
        "user": vault["account"],
        "account": vault["account"],
        "source_id": vault["source_id"],
        "provider": "local_vault",
        "timezone": vault["timezone"],
        "exists": bool(vault.get("exists", os.path.isdir(vault["path"]))),
        "events_subdir": vault["events_subdir"],
        "ics_url": f"/api/calendar/ics?vault={vault['name']}",
    }
    if event_count is not None:
        out["active_events"] = int(event_count)
    return out


# ---------------------------------------------------------------------------
# YAML Frontmatter & Datetime Helpers (Stdlib-only, Zero PyYAML Dependency)
# ---------------------------------------------------------------------------

def _split_frontmatter(text: str) -> Tuple[Dict[str, Any], str]:
    """Parses simple flat/list YAML frontmatter delimited by `---` without PyYAML."""
    if not text.startswith("---"):
        return {}, text
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, text
    end_idx = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() in ("---", "..."):
            end_idx = idx
            break
    if end_idx is None:
        return {}, text

    meta: Dict[str, Any] = {}
    cur_list_key: Optional[str] = None
    for raw_line in lines[1:end_idx]:
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("- ") and cur_list_key:
            val = _unquote_yaml_scalar(stripped[2:].strip())
            if isinstance(meta.get(cur_list_key), list):
                meta[cur_list_key].append(val)
            continue
        cur_list_key = None
        if ":" not in raw_line:
            continue
        key, val_raw = raw_line.split(":", 1)
        k = key.strip().lower().replace("-", "_")
        v = val_raw.strip()
        if not v:
            meta[k] = []
            cur_list_key = k
        elif v.startswith("[") and v.endswith("]"):
            inner = v[1:-1].strip()
            meta[k] = [_unquote_yaml_scalar(x.strip()) for x in inner.split(",") if x.strip()] if inner else []
        else:
            meta[k] = _unquote_yaml_scalar(v)

    body = "\n".join(lines[end_idx + 1:]).lstrip("\r\n")
    return meta, body


def _unquote_yaml_scalar(val: str) -> Any:
    if not val:
        return ""
    if (val.startswith('"') and val.endswith('"')) or (val.startswith("'") and val.endswith("'")):
        inner = val[1:-1]
        if val.startswith('"'):
            inner = inner.replace('\\"', '"').replace("\\n", "\n").replace("\\\\", "\\")
        return inner
    low = val.lower()
    if low == "true":
        return True
    if low == "false":
        return False
    return val


def _yaml_quote(val: Any) -> str:
    if isinstance(val, bool):
        return "true" if val else "false"
    s = str(val if val is not None else "")
    escaped = s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")
    return f'"{escaped}"'


def _format_frontmatter_note(meta: Dict[str, Any], body: str) -> str:
    key_order = [
        "aim_event_id",
        "type",
        "title",
        "start",
        "end",
        "all_day",
        "timezone",
        "location",
        "reminders",
        "status",
        "created_at",
        "updated_at",
    ]
    lines = ["---"]
    written = set()
    for k in key_order:
        if k in meta and meta[k] not in (None, ""):
            val = meta[k]
            if isinstance(val, list):
                lines.append(f"{k}: [{', '.join(_yaml_quote(x) for x in val)}]")
            else:
                lines.append(f"{k}: {_yaml_quote(val)}")
            written.add(k)
    for k, val in meta.items():
        if k in written or val in (None, ""):
            continue
        if isinstance(val, list):
            lines.append(f"{k}: [{', '.join(_yaml_quote(x) for x in val)}]")
        else:
            lines.append(f"{k}: {_yaml_quote(val)}")
    lines.append("---")
    lines.append("")
    clean_body = (body or "").strip()
    if clean_body:
        lines.append(clean_body)
        lines.append("")
    return "\n".join(lines)


def _parse_dt_flexible(
    raw: Optional[str],
    *,
    timezone_str: str = DEFAULT_TIMEZONE,
) -> Tuple[Optional[datetime], bool]:
    cleaned = str(raw or "").strip()
    if not cleaned:
        return None, False
    tzinfo = _tz(timezone_str)
    if DATE_ONLY_RE.match(cleaned):
        try:
            dt = datetime.strptime(cleaned, "%Y-%m-%d").replace(tzinfo=tzinfo)
            return dt, True
        except ValueError:
            return None, False
    try:
        dt = datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=tzinfo)
        return dt, False
    except ValueError:
        pass
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M"):
        try:
            dt = datetime.strptime(cleaned, fmt).replace(tzinfo=tzinfo)
            return dt, False
        except ValueError:
            continue
    return None, False


def _build_dt_obj(dt: datetime, all_day: bool, timezone_str: str) -> Dict[str, str]:
    if all_day:
        return {"date": dt.strftime("%Y-%m-%d")}
    tzinfo = _tz(timezone_str)
    localized = dt.astimezone(tzinfo) if dt.tzinfo else dt.replace(tzinfo=tzinfo)
    return {"dateTime": localized.isoformat(), "timeZone": normalize_timezone_name(timezone_str)}


def _extract_heading_title(body: str, fallback: str) -> str:
    for line in (body or "").splitlines():
        s = line.strip()
        if s.startswith("# "):
            return s[2:].strip() or fallback
    return fallback


def _iter_vault_markdown_files(vault_root: str) -> List[Tuple[str, str]]:
    """Walks a vault safely without following symlinks and skipping hidden `.obsidian`/`.git` dirs."""
    root_real = os.path.realpath(vault_root)
    if not os.path.isdir(root_real):
        return []
    out: List[Tuple[str, str]] = []
    for cur_dir, dirs, files in os.walk(root_real, topdown=True, followlinks=False):
        dirs[:] = sorted(
            d for d in dirs
            if not d.startswith(".")
            and d not in ("node_modules", "__pycache__", ".obsidian", ".trash")
            and not os.path.islink(os.path.join(cur_dir, d))
        )
        for fn in sorted(files):
            if not fn.lower().endswith(".md") or fn.startswith("."):
                continue
            full = os.path.join(cur_dir, fn)
            if os.path.islink(full):
                continue
            try:
                safe = _assert_within_vault(root_real, full)
            except PermissionError:
                continue
            rel = os.path.relpath(safe, root_real).replace("\\", "/")
            out.append((rel, safe))
    return out


# ---------------------------------------------------------------------------
# Read / Parse Local Vault Events & Scheduled Markdown Tasks
# ---------------------------------------------------------------------------

def _parse_frontmatter_event(
    vault: Dict[str, Any],
    rel_path: str,
    full_path: str,
    meta: Dict[str, Any],
    body: str,
) -> Optional[Dict[str, Any]]:
    raw_start = str(meta.get("start") or meta.get("start_at") or "").strip()
    raw_date = str(meta.get("date") or "").strip()
    note_type = str(meta.get("type") or "").strip().lower()
    has_event_markers = bool(
        raw_start
        or meta.get("aim_event_id")
        or note_type in ("event", "calendar", "calendar_event", "reminder")
        or (raw_date and (meta.get("end") or meta.get("location") or meta.get("reminders")))
    )
    if not has_event_markers:
        return None
    start_str = raw_start or raw_date
    if not start_str:
        return None

    tz_str = normalize_timezone_name(str(meta.get("timezone") or vault["timezone"]))
    start_dt, inferred_all_day = _parse_dt_flexible(start_str, timezone_str=tz_str)
    if start_dt is None:
        return None
    all_day = bool(meta.get("all_day")) if "all_day" in meta else inferred_all_day

    end_dt: Optional[datetime] = None
    if meta.get("end"):
        end_dt, _ = _parse_dt_flexible(str(meta["end"]), timezone_str=tz_str)
    if end_dt is None:
        if all_day:
            end_dt = start_dt + timedelta(days=1)
        else:
            dur = int(meta.get("duration_minutes") or 60) if str(meta.get("duration_minutes") or "").isdigit() else 60
            end_dt = start_dt + timedelta(minutes=max(5, dur))

    raw_id = str(meta.get("aim_event_id") or meta.get("id") or "").strip()
    if not raw_id:
        raw_id = f"note_{hashlib.sha1(rel_path.encode('utf-8')).hexdigest()[:12]}"
    event_id = f"local:{vault['name']}:{raw_id}" if not raw_id.startswith("local:") else raw_id

    fallback_title = os.path.splitext(os.path.basename(rel_path))[0].replace("_", " ").replace("-", " ").strip()
    title = str(meta.get("title") or meta.get("summary") or "").strip() or _extract_heading_title(body, fallback_title)
    status = str(meta.get("status") or ("completed" if meta.get("completed") is True else "confirmed")).strip().lower()
    if status in ("cancelled", "canceled"):
        return None

    # Clean description (strip duplicate H1 title line if it matches)
    body_lines = body.splitlines()
    if body_lines and body_lines[0].strip() == f"# {title}":
        body_clean = "\n".join(body_lines[1:]).strip()
    else:
        body_clean = body.strip()

    rem_raw = meta.get("reminders")
    reminders_obj = None
    if isinstance(rem_raw, str) and rem_raw.strip():
        reminders_obj = parse_reminders_spec(rem_raw.strip())
    elif isinstance(rem_raw, list) and rem_raw:
        reminders_obj = parse_reminders_spec(",".join(str(x) for x in rem_raw))

    return {
        "id": event_id,
        "summary": title,
        "start": _build_dt_obj(start_dt, all_day, tz_str),
        "end": _build_dt_obj(end_dt, all_day, tz_str),
        "location": str(meta.get("location") or "").strip(),
        "description": body_clean,
        "status": status,
        "provider": "local_vault",
        "account": vault["account"],
        "calendar_id": vault["name"],
        "vault": vault["name"],
        "rel_path": rel_path,
        "source_kind": "frontmatter_note",
        "reminders": reminders_obj or {"useDefault": True},
        "reminders_spec": str(rem_raw or "") if not isinstance(rem_raw, list) else ",".join(str(x) for x in rem_raw),
        "htmlLink": "",
        "_sort_dt": start_dt.astimezone(timezone.utc),
    }


def _mask_fenced_and_rollup_blocks(body: str) -> List[str]:
    """
    Preserves exact 1-based line numbers while blanking out CommonMark fenced code blocks
    and `aim-md` periodic rollup aggregation blocks (`<!-- aim-rollup:start/end -->`)
    so code examples and Weekly/Monthly task rollups are never double-counted.
    """
    cleaned = ROLLUP_BLOCK_RE.sub(lambda m: "\n" * m.group(0).count("\n"), body or "")
    out: List[str] = []
    in_fence = False
    fence_char = ""
    fence_len = 0
    for raw_line in cleaned.splitlines():
        fm = FENCE_LINE_RE.match(raw_line)
        if not in_fence:
            if fm and not (fm.group(1)[0] == "`" and "`" in fm.group(2)):
                in_fence = True
                fence_char = fm.group(1)[0]
                fence_len = len(fm.group(1))
                out.append("")
                continue
            out.append(raw_line)
        else:
            out.append("")
            if fm and fm.group(1)[0] == fence_char and len(fm.group(1)) >= fence_len and fm.group(2).strip() == "":
                in_fence = False
                fence_char = ""
                fence_len = 0
    return out


def _parse_scheduled_tasks(
    vault: Dict[str, Any],
    rel_path: str,
    body: str,
    *,
    include_completed: bool = False,
    body_start_line: int = 1,
) -> List[Dict[str, Any]]:
    tz_str = vault["timezone"]
    tzinfo = _tz(tz_str)
    fname = os.path.basename(rel_path)
    daily_m = DAILY_NOTE_RE.match(fname)
    daily_date = daily_m.group(1) if daily_m else None

    events: List[Dict[str, Any]] = []
    masked_lines = _mask_fenced_and_rollup_blocks(body)
    for rel_idx, raw_line in enumerate(masked_lines):
        line_no = body_start_line + rel_idx
        if not raw_line:
            continue
        m = TASK_LINE_RE.match(raw_line)
        if not m:
            continue
        mark = m.group(2).lower()
        is_closed = mark in ("x", "-")
        if is_closed and not include_completed:
            continue
        text = m.group(3).strip()
        if not text:
            continue

        date_str: Optional[str] = None
        time_str: Optional[str] = None
        clean_title = text

        em = EMOJI_DATE_RE.search(text)
        dv = DATAVIEW_FIELD_RE.search(text)
        bare_dv = BARE_DUE_FIELD_RE.search(text) if not dv else None
        iso_m = INLINE_ISO_TASK_RE.match(text)
        tm_m = INLINE_TIME_TASK_RE.match(text) if daily_date else None
        has_event_tag = any(t in text.lower() for t in ("#event", "#calendar", "#schedule"))

        if em:
            date_str = em.group(1)
            time_str = em.group(2)
            clean_title = (text[:em.start()] + text[em.end():]).strip()
            tm_emoji = EMOJI_TIME_RE.search(clean_title)
            if tm_emoji and not time_str:
                time_str = tm_emoji.group(1)
                clean_title = (clean_title[:tm_emoji.start()] + clean_title[tm_emoji.end():]).strip()
        elif dv:
            date_str = dv.group(1)
            time_str = dv.group(2)
            clean_title = (text[:dv.start()] + text[dv.end():]).strip()
            tm_emoji = EMOJI_TIME_RE.search(clean_title)
            if tm_emoji and not time_str:
                time_str = tm_emoji.group(1)
                clean_title = (clean_title[:tm_emoji.start()] + clean_title[tm_emoji.end():]).strip()
        elif bare_dv:
            date_str = bare_dv.group(1)
            time_str = bare_dv.group(2)
            clean_title = (text[:bare_dv.start()] + text[bare_dv.end():]).strip()
            tm_emoji = EMOJI_TIME_RE.search(clean_title)
            if tm_emoji and not time_str:
                time_str = tm_emoji.group(1)
                clean_title = (clean_title[:tm_emoji.start()] + clean_title[tm_emoji.end():]).strip()
        elif iso_m:
            date_str = iso_m.group(1)
            time_str = iso_m.group(2)
            clean_title = iso_m.group(3).strip()
        elif daily_date and (tm_m or has_event_tag):
            date_str = daily_date
            if tm_m:
                time_str = tm_m.group(1)
                clean_title = tm_m.group(2).strip()
        else:
            continue

        if not date_str:
            continue

        clean_title = re.sub(r"\s{2,}", " ", clean_title).strip(" -|·")
        if not clean_title:
            clean_title = text

        all_day = not bool(time_str)
        if all_day:
            try:
                start_dt = datetime.strptime(date_str, "%Y-%m-%d").replace(tzinfo=tzinfo)
                end_dt = start_dt + timedelta(days=1)
            except ValueError:
                continue
        else:
            try:
                hh, mm = [int(p) for p in time_str.split(":", 1)]
                start_dt = datetime.strptime(date_str, "%Y-%m-%d").replace(hour=hh, minute=mm, tzinfo=tzinfo)
                end_dt = start_dt + timedelta(minutes=30)
            except ValueError:
                continue

        path_hash = hashlib.sha1(rel_path.encode("utf-8")).hexdigest()[:10]
        sig_hash = hashlib.sha1(f"{rel_path}:{line_no}:{clean_title}".encode("utf-8")).hexdigest()[:10]
        event_id = f"local:{vault['name']}:task:{path_hash}:{line_no}:{sig_hash}"
        task_status = "completed" if mark == "x" else ("cancelled" if mark == "-" else ("in_progress" if mark == "/" else "confirmed"))

        events.append(
            {
                "id": event_id,
                "summary": clean_title,
                "start": _build_dt_obj(start_dt, all_day, tz_str),
                "end": _build_dt_obj(end_dt, all_day, tz_str),
                "location": "",
                "description": f"Markdown task in {rel_path} (line {line_no})",
                "status": task_status,
                "provider": "local_vault",
                "account": vault["account"],
                "calendar_id": vault["name"],
                "vault": vault["name"],
                "rel_path": rel_path,
                "line_no": line_no,
                "source_kind": "markdown_task",
                "reminders": {"useDefault": True},
                "htmlLink": "",
                "_sort_dt": start_dt.astimezone(timezone.utc),
            }
        )
    return events


def list_local_events(
    vault: Dict[str, Any],
    *,
    days: int = 14,
    from_date: Optional[str] = None,
    to_date: Optional[str] = None,
    query: Optional[str] = None,
    include_completed: bool = False,
    max_results: int = 200,
) -> List[Dict[str, Any]]:
    """Lists all parsed frontmatter events and scheduled Markdown tasks from a local vault."""
    if not os.path.isdir(vault["path"]):
        return []

    tzinfo = _tz(vault["timezone"])
    if from_date:
        start_bound = datetime.strptime(from_date, "%Y-%m-%d").replace(tzinfo=tzinfo).astimezone(timezone.utc)
        end_bound = (
            (datetime.strptime(to_date, "%Y-%m-%d").replace(tzinfo=tzinfo) + timedelta(days=1)).astimezone(timezone.utc)
            if to_date
            else None
        )
    else:
        now_utc = datetime.now(timezone.utc)
        start_bound = now_utc - timedelta(hours=12)
        end_bound = now_utc + timedelta(days=max(1, int(days)))

    q_low = (query or "").strip().lower()
    collected: List[Dict[str, Any]] = []

    for rel_path, full_path in _iter_vault_markdown_files(vault["path"]):
        try:
            with open(full_path, "r", encoding="utf-8", errors="ignore") as fh:
                raw = fh.read()
        except OSError:
            continue
        meta, body = _split_frontmatter(raw)
        # Compute 1-based line offset of body in the full file so task updates hit the exact file line!
        body_start_line = 1
        if meta and raw.startswith("---"):
            raw_lines = raw.splitlines()
            for idx in range(1, len(raw_lines)):
                if raw_lines[idx].strip() in ("---", "..."):
                    # Account for blank lines stripped by _split_frontmatter
                    next_idx = idx + 1
                    while next_idx < len(raw_lines) and raw_lines[next_idx] == "":
                        next_idx += 1
                    body_start_line = next_idx + 1
                    break
        fm_ev = _parse_frontmatter_event(vault, rel_path, full_path, meta, body)
        if fm_ev is not None:
            if include_completed or fm_ev.get("status") != "completed":
                collected.append(fm_ev)
        # Also parse scheduled tasks inside the body (e.g., Daily Notes or project task lists)
        task_evs = _parse_scheduled_tasks(
            vault,
            rel_path,
            body,
            include_completed=include_completed,
            body_start_line=body_start_line,
        )
        collected.extend(task_evs)

    filtered: List[Dict[str, Any]] = []
    for ev in collected:
        sort_dt = ev.get("_sort_dt")
        if sort_dt is not None:
            if sort_dt < start_bound:
                continue
            if end_bound is not None and sort_dt > end_bound:
                continue
        if q_low:
            hay = " ".join(
                [
                    str(ev.get("summary") or ""),
                    str(ev.get("location") or ""),
                    str(ev.get("description") or ""),
                    str(ev.get("rel_path") or ""),
                ]
            ).lower()
            if q_low not in hay:
                continue
        filtered.append(ev)

    filtered.sort(key=lambda e: e.get("_sort_dt") or datetime.max.replace(tzinfo=timezone.utc))
    out: List[Dict[str, Any]] = []
    for ev in filtered[: max(1, int(max_results))]:
        clean = {k: v for k, v in ev.items() if k != "_sort_dt"}
        out.append(clean)
    return out


# ---------------------------------------------------------------------------
# Write / Update / Complete / Delete Local Markdown Events
# ---------------------------------------------------------------------------

def create_local_event(
    vault: Dict[str, Any],
    *,
    title: str,
    start: str,
    end: Optional[str] = None,
    duration_minutes: int = 60,
    all_day: bool = False,
    location: str = "",
    description: str = "",
    reminders: Optional[str] = None,
    timezone_str: Optional[str] = None,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Creates a clean YAML-frontmatter Markdown event note inside `<vault>/<events_subdir>/`."""
    clean_title = (title or "").strip()
    if not clean_title:
        raise ValueError("Event 'title' is required.")
    tz_str = normalize_timezone_name(timezone_str or vault["timezone"])
    start_dt, inferred_all_day = _parse_dt_flexible(start, timezone_str=tz_str)
    if start_dt is None:
        raise ValueError(f"Could not parse event start datetime: '{start}'")
    is_all_day = bool(all_day) or inferred_all_day

    if end:
        end_dt, _ = _parse_dt_flexible(end, timezone_str=tz_str)
        if end_dt is None:
            raise ValueError(f"Could not parse event end datetime: '{end}'")
    else:
        end_dt = (start_dt + timedelta(days=1)) if is_all_day else (start_dt + timedelta(minutes=max(5, int(duration_minutes or 60))))

    short_id = uuid.uuid4().hex[:10]
    event_id = f"local:{vault['name']}:{short_id}"
    date_prefix = start_dt.astimezone(_tz(tz_str)).strftime("%Y-%m-%d")
    slug = _sanitize_slug(clean_title)[:48] or "event"
    rel_path = os.path.join(vault["events_subdir"], f"{date_prefix}_{slug}_{short_id}.md").replace("\\", "/")
    full_path = _assert_within_vault(vault["path"], os.path.join(vault["path"], rel_path))

    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    start_val = date_prefix if is_all_day else start_dt.astimezone(_tz(tz_str)).isoformat()
    end_val = end_dt.astimezone(_tz(tz_str)).strftime("%Y-%m-%d") if is_all_day else end_dt.astimezone(_tz(tz_str)).isoformat()

    meta: Dict[str, Any] = {
        "aim_event_id": event_id,
        "type": "event",
        "title": clean_title,
        "start": start_val,
        "end": end_val,
        "all_day": is_all_day,
        "timezone": tz_str,
        "location": (location or "").strip(),
        "reminders": (reminders or "").strip(),
        "status": "confirmed",
        "created_at": now_iso,
        "updated_at": now_iso,
    }
    body_parts = [f"# {clean_title}"]
    if (description or "").strip():
        body_parts.extend(["", description.strip()])
    content = _format_frontmatter_note(meta, "\n".join(body_parts))

    ev_obj = {
        "id": event_id,
        "summary": clean_title,
        "start": _build_dt_obj(start_dt, is_all_day, tz_str),
        "end": _build_dt_obj(end_dt, is_all_day, tz_str),
        "location": (location or "").strip(),
        "description": (description or "").strip(),
        "status": "confirmed",
        "provider": "local_vault",
        "account": vault["account"],
        "calendar_id": vault["name"],
        "vault": vault["name"],
        "rel_path": rel_path,
        "source_kind": "frontmatter_note",
        "reminders": parse_reminders_spec(reminders) if reminders else {"useDefault": True},
        "htmlLink": "",
    }
    if dry_run:
        return {"dry_run": True, "event": ev_obj, "rel_path": rel_path}

    _atomic_write_text(full_path, content)
    try:
        export_vault_ics(vault)
    except Exception:
        pass
    return ev_obj


def _locate_event_file(vault: Dict[str, Any], event_id: str) -> Optional[Tuple[str, str, Dict[str, Any], str]]:
    """Finds a frontmatter event note by `event_id`."""
    target_id = (event_id or "").strip()
    if not target_id:
        return None
    for rel_path, full_path in _iter_vault_markdown_files(vault["path"]):
        try:
            with open(full_path, "r", encoding="utf-8", errors="ignore") as fh:
                raw = fh.read()
        except OSError:
            continue
        meta, body = _split_frontmatter(raw)
        parsed = _parse_frontmatter_event(vault, rel_path, full_path, meta, body)
        if parsed and parsed["id"] == target_id:
            return rel_path, full_path, meta, body
        # Also match raw aim_event_id even if completed/cancelled
        cand_id = str(meta.get("aim_event_id") or meta.get("id") or "").strip()
        if cand_id and (cand_id == target_id or f"local:{vault['name']}:{cand_id}" == target_id):
            return rel_path, full_path, meta, body
    return None


def _locate_task_event(vault: Dict[str, Any], event_id: str) -> Optional[Tuple[str, str, int]]:
    """Finds a scheduled Markdown task by `local:<vault>:task:<path_hash>:<line_no>:<sig_hash>`."""
    parts = (event_id or "").split(":")
    if len(parts) < 6 or parts[2] != "task":
        return None
    target_path_hash = parts[3]
    try:
        target_line = int(parts[4])
    except ValueError:
        return None
    for rel_path, full_path in _iter_vault_markdown_files(vault["path"]):
        if hashlib.sha1(rel_path.encode("utf-8")).hexdigest()[:10] == target_path_hash:
            return rel_path, full_path, target_line
    return None


def update_local_event(
    vault: Dict[str, Any],
    event_id: str,
    *,
    title: Optional[str] = None,
    start: Optional[str] = None,
    end: Optional[str] = None,
    duration_minutes: Optional[int] = None,
    all_day: Optional[bool] = None,
    location: Optional[str] = None,
    description: Optional[str] = None,
    reminders: Optional[str] = None,
    status: Optional[str] = None,
    timezone_str: Optional[str] = None,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Updates an existing local Markdown event note or scheduled Markdown task atomically."""
    tz_str = normalize_timezone_name(timezone_str or vault["timezone"])
    located = _locate_event_file(vault, event_id)
    if located is not None:
        rel_path, full_path, meta, body = located
        meta = dict(meta)
        cur_tz = normalize_timezone_name(str(meta.get("timezone") or tz_str))
        if title is not None and str(title).strip():
            meta["title"] = str(title).strip()
        if start is not None and str(start).strip():
            s_dt, inferred_all_day = _parse_dt_flexible(str(start), timezone_str=cur_tz)
            if s_dt is None:
                raise ValueError(f"Could not parse start datetime: '{start}'")
            is_all_day = bool(all_day) if all_day is not None else inferred_all_day
            meta["all_day"] = is_all_day
            meta["start"] = s_dt.astimezone(_tz(cur_tz)).strftime("%Y-%m-%d") if is_all_day else s_dt.astimezone(_tz(cur_tz)).isoformat()
            if end is None:
                dur = int(duration_minutes or 60)
                e_dt = (s_dt + timedelta(days=1)) if is_all_day else (s_dt + timedelta(minutes=max(5, dur)))
                meta["end"] = e_dt.astimezone(_tz(cur_tz)).strftime("%Y-%m-%d") if is_all_day else e_dt.astimezone(_tz(cur_tz)).isoformat()
        if end is not None and str(end).strip():
            e_dt, e_all = _parse_dt_flexible(str(end), timezone_str=cur_tz)
            if e_dt is None:
                raise ValueError(f"Could not parse end datetime: '{end}'")
            meta["end"] = e_dt.astimezone(_tz(cur_tz)).strftime("%Y-%m-%d") if e_all else e_dt.astimezone(_tz(cur_tz)).isoformat()
        if location is not None:
            meta["location"] = str(location).strip()
        if reminders is not None:
            meta["reminders"] = str(reminders).strip()
        if status is not None and str(status).strip():
            meta["status"] = str(status).strip().lower()
        meta["updated_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

        new_body = body
        if description is not None:
            hdr = str(meta.get("title") or "Event")
            new_body = f"# {hdr}\n\n{description.strip()}" if description.strip() else f"# {hdr}"
        content = _format_frontmatter_note(meta, new_body)
        if not dry_run:
            _atomic_write_text(full_path, content)
            try:
                export_vault_ics(vault)
            except Exception:
                pass
        parsed = _parse_frontmatter_event(vault, rel_path, full_path, meta, new_body)
        if parsed:
            parsed.pop("_sort_dt", None)
            return parsed
        return {
            "id": event_id,
            "summary": str(meta.get("title") or ""),
            "status": str(meta.get("status") or "confirmed"),
            "provider": "local_vault",
            "account": vault["account"],
            "vault": vault["name"],
            "rel_path": rel_path,
        }

    # Try scheduled Markdown task
    task_loc = _locate_task_event(vault, event_id)
    if task_loc is not None:
        rel_path, full_path, line_no = task_loc
        with open(full_path, "r", encoding="utf-8", errors="ignore") as fh:
            lines = fh.read().splitlines()
        idx = line_no - 1
        if 0 <= idx < len(lines):
            orig = lines[idx]
            m = TASK_LINE_RE.match(orig)
            if m:
                prefix, check_char, rest = m.group(1), m.group(2), m.group(3)
                if status and str(status).strip().lower() in ("completed", "done", "cancelled"):
                    prefix = re.sub(r"\[[ xX/\-]\]", "[x]", prefix, count=1)
                elif status and str(status).strip().lower() in ("confirmed", "open", "pending"):
                    prefix = re.sub(r"\[[ xX/\-]\]", "[ ]", prefix, count=1)
                new_rest = rest
                if start is not None and str(start).strip():
                    s_dt, is_all_day = _parse_dt_flexible(str(start), timezone_str=tz_str)
                    if s_dt is None:
                        raise ValueError(f"Could not parse start datetime: '{start}'")
                    loc_dt = s_dt.astimezone(_tz(tz_str))
                    new_date_tok = loc_dt.strftime("%Y-%m-%d") if is_all_day else loc_dt.strftime("%Y-%m-%d %H:%M")
                    if EMOJI_DATE_RE.search(new_rest):
                        new_rest = EMOJI_DATE_RE.sub(f"📅 {new_date_tok}", new_rest, count=1)
                    elif DATAVIEW_FIELD_RE.search(new_rest):
                        new_rest = DATAVIEW_FIELD_RE.sub(f"[due:: {new_date_tok}]", new_rest, count=1)
                    elif BARE_DUE_FIELD_RE.search(new_rest):
                        new_rest = BARE_DUE_FIELD_RE.sub(f"due:: {new_date_tok}", new_rest, count=1)
                    else:
                        new_rest = f"{new_rest} 📅 {new_date_tok}"
                if title is not None and str(title).strip():
                    # Preserve date token while replacing title text
                    em = EMOJI_DATE_RE.search(new_rest)
                    dv = DATAVIEW_FIELD_RE.search(new_rest)
                    suffix = f" {em.group(0)}" if em else (f" {dv.group(0)}" if dv else "")
                    new_rest = f"{str(title).strip()}{suffix}"
                lines[idx] = f"{prefix}{new_rest}"
                if not dry_run:
                    _atomic_write_text(full_path, "\n".join(lines) + "\n")
                    try:
                        export_vault_ics(vault)
                    except Exception:
                        pass
                return {
                    "id": event_id,
                    "summary": str(title or new_rest),
                    "status": str(status or ("completed" if "[x]" in prefix.lower() else "confirmed")),
                    "provider": "local_vault",
                    "account": vault["account"],
                    "vault": vault["name"],
                    "rel_path": rel_path,
                    "line_no": line_no,
                }

    raise FileNotFoundError(f"Local calendar event '{event_id}' not found in vault '{vault['name']}'.")


def delete_local_event(
    vault: Dict[str, Any],
    event_id: str,
    *,
    mark_completed: bool = False,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Deletes a vault-owned event note or completes a Markdown task/note safely."""
    if mark_completed:
        updated = update_local_event(vault, event_id, status="completed", dry_run=dry_run)
        return {"deleted": False, "completed": True, "event_id": event_id, "event": updated}

    located = _locate_event_file(vault, event_id)
    if located is not None:
        rel_path, full_path, _meta, _body = located
        sub_prefix = vault["events_subdir"].replace("\\", "/").strip("/") + "/"
        if rel_path.startswith(sub_prefix):
            if not dry_run:
                os.unlink(full_path)
                try:
                    export_vault_ics(vault)
                except Exception:
                    pass
            return {"deleted": True, "event_id": event_id, "rel_path": rel_path}
        # External user note outside events_subdir -> mark cancelled instead of deleting user's note!
        updated = update_local_event(vault, event_id, status="cancelled", dry_run=dry_run)
        return {"deleted": True, "soft_cancelled": True, "event_id": event_id, "event": updated}

    task_loc = _locate_task_event(vault, event_id)
    if task_loc is not None:
        updated = update_local_event(vault, event_id, status="completed", dry_run=dry_run)
        return {"deleted": True, "task_completed": True, "event_id": event_id, "event": updated}

    raise FileNotFoundError(f"Local calendar event '{event_id}' not found in vault '{vault['name']}'.")


# ---------------------------------------------------------------------------
# RFC-5545 `.ics` Feed Export
# ---------------------------------------------------------------------------

def _ics_escape(text: str) -> str:
    return (
        str(text or "")
        .replace("\\", "\\\\")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace("\r\n", "\\n")
        .replace("\n", "\\n")
    )


def _ics_fold(line: str) -> str:
    encoded = line.encode("utf-8")
    if len(encoded) <= 75:
        return line
    chunks: List[str] = []
    cur = ""
    limit = 75
    for ch in line:
        if len((cur + ch).encode("utf-8")) > limit:
            chunks.append(cur)
            cur = ch
            limit = 74  # account for leading space on continuation lines
        else:
            cur += ch
    if cur:
        chunks.append(cur)
    return "\r\n ".join(chunks)


def build_ics_feed(vault: Dict[str, Any], events: Sequence[Dict[str, Any]]) -> str:
    """Renders a list of unified local calendar events into an RFC-5545 `.ics` VCALENDAR string."""
    now_stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//A.I.M. Calendar//Local Vault Provider//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        f"X-WR-CALNAME:{_ics_escape(vault.get('label') or vault['name'])}",
        f"X-WR-TIMEZONE:{_ics_escape(vault.get('timezone') or DEFAULT_TIMEZONE)}",
    ]

    for ev in events:
        if str(ev.get("status") or "").lower() in ("cancelled", "canceled"):
            continue
        uid = hashlib.sha1(str(ev.get("id") or "").encode("utf-8")).hexdigest()[:24] + "@aim-calendar.local"
        lines.append("BEGIN:VEVENT")
        lines.append(f"UID:{uid}")
        lines.append(f"DTSTAMP:{now_stamp}")
        start_obj = ev.get("start") or {}
        end_obj = ev.get("end") or {}
        if start_obj.get("date"):
            d_start = str(start_obj["date"]).replace("-", "")
            d_end = str(end_obj.get("date") or start_obj["date"]).replace("-", "")
            lines.append(f"DTSTART;VALUE=DATE:{d_start}")
            lines.append(f"DTEND;VALUE=DATE:{d_end}")
        elif start_obj.get("dateTime"):
            s_dt, _ = _parse_dt_flexible(str(start_obj["dateTime"]), timezone_str=vault["timezone"])
            e_dt, _ = _parse_dt_flexible(str(end_obj.get("dateTime") or start_obj["dateTime"]), timezone_str=vault["timezone"])
            if s_dt is not None:
                lines.append(f"DTSTART:{s_dt.astimezone(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}")
            if e_dt is not None:
                lines.append(f"DTEND:{e_dt.astimezone(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}")

        lines.append(_ics_fold(f"SUMMARY:{_ics_escape(ev.get('summary') or '(Untitled)')}"))
        if ev.get("location"):
            lines.append(_ics_fold(f"LOCATION:{_ics_escape(ev['location'])}"))
        if ev.get("description"):
            lines.append(_ics_fold(f"DESCRIPTION:{_ics_escape(ev['description'])}"))
        st = "CONFIRMED" if str(ev.get("status") or "confirmed").lower() != "tentative" else "TENTATIVE"
        lines.append(f"STATUS:{st}")

        rem = ev.get("reminders") or {}
        for ov in rem.get("overrides") or []:
            try:
                mins = max(1, int(ov.get("minutes") or 15))
                lines.extend(
                    [
                        "BEGIN:VALARM",
                        "ACTION:DISPLAY",
                        f"TRIGGER:-PT{mins}M",
                        _ics_fold(f"DESCRIPTION:{_ics_escape(ev.get('summary') or 'Reminder')}"),
                        "END:VALARM",
                    ]
                )
            except Exception:
                continue
        lines.append("END:VEVENT")

    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"


def export_vault_ics(
    vault: Dict[str, Any],
    *,
    events: Optional[Sequence[Dict[str, Any]]] = None,
    output_path: Optional[str] = None,
) -> str:
    """Exports an up-to-date `.ics` feed for a local vault and returns the written file path."""
    if events is None:
        events = list_local_events(
            vault,
            from_date="2000-01-01",
            to_date="2099-12-31",
            include_completed=False,
            max_results=2000,
        )
    ics_text = build_ics_feed(vault, events)
    target = output_path or vault["ics_path"]
    _atomic_write_text(target, ics_text)
    return target


# ---------------------------------------------------------------------------
# Option B Isolated Daily Notes Ingestion + LanceDB Indexing (`vault:<slug>`)
# ---------------------------------------------------------------------------

def _format_local_event_for_daily_note(ev: Dict[str, Any], vault_label: str, timezone_str: str) -> Tuple[str, str]:
    start_obj = ev.get("start") or {}
    if start_obj.get("date"):
        day = str(start_obj["date"])
        time_lbl = "12:00 AM"
        is_all_day = True
    else:
        is_all_day = False
        dt, _ = _parse_dt_flexible(str(start_obj.get("dateTime") or ""), timezone_str=timezone_str)
        if dt is None:
            day = datetime.now(_tz(timezone_str)).strftime("%Y-%m-%d")
            time_lbl = "12:00 AM"
        else:
            loc = dt.astimezone(_tz(timezone_str))
            day = loc.strftime("%Y-%m-%d")
            time_lbl = loc.strftime("%I:%M %p")

    title = " ".join(str(ev.get("summary") or "(Untitled)").split())
    meta_parts: List[str] = []
    if is_all_day:
        meta_parts.append("All-Day")
    loc_str = " ".join(str(ev.get("location") or "").split())
    if loc_str:
        meta_parts.append(f"Location: {loc_str}")
    rel = str(ev.get("rel_path") or "").strip()
    if rel:
        meta_parts.append(f"Note: {rel}")
    if ev.get("source_kind") == "markdown_task":
        meta_parts.append("Task")
    if ev.get("id"):
        meta_parts.append(f"LocalID: {ev['id']}")

    suffix = f" | {' | '.join(meta_parts)}" if meta_parts else ""
    lines = [f'- **[{time_lbl}] Local Vault Calendar** ({vault_label}): "{title}"{suffix}']
    desc = " ".join(str(ev.get("description") or "").split())
    if desc:
        if len(desc) > 500:
            desc = desc[:497] + "..."
        lines.append(f"  > {desc}")
    return day, "\n".join(lines)


def sync_local_vaults(
    *,
    env: Optional[Dict[str, str]] = None,
    repo_root: str = _REPO_ROOT,
    index_lancedb: bool = False,
) -> Dict[str, Any]:
    """
    Syncs all configured `aim-md` / Obsidian vaults into isolated Option B Daily Notes
    (`conversations/local_calendars/<slug>/daily_notes/`), exports `.ics` feeds,
    and optionally indexes them into LanceDB under `vault:<slug>`.
    """
    vaults = load_local_vaults_from_env(env, repo_root=repo_root)
    base_dir = os.path.join(repo_root, "conversations", "local_calendars")
    os.makedirs(base_dir, exist_ok=True)
    manifest_path = os.path.join(base_dir, ".local_vault_manifest.json")

    vault_reports: List[Dict[str, Any]] = []
    manifest_vaults: Dict[str, Any] = {}
    total_events = 0

    for v in vaults:
        if not os.path.isdir(v["path"]):
            vault_reports.append({"vault": v["name"], "ok": False, "error": "Vault directory not found"})
            continue

        all_events = list_local_events(
            v,
            from_date="2000-01-01",
            to_date="2099-12-31",
            include_completed=False,
            max_results=2000,
        )
        total_events += len(all_events)

        # Write isolated Option B Daily Notes
        notes_dir = os.path.join(base_dir, v["name"], "daily_notes")
        os.makedirs(notes_dir, exist_ok=True)
        by_day: Dict[str, List[str]] = {}
        for ev in all_events:
            day, block = _format_local_event_for_daily_note(ev, v["label"], v["timezone"])
            by_day.setdefault(day, []).append(block)

        written_days = set()
        for day, blocks in sorted(by_day.items()):
            note_path = os.path.join(notes_dir, f"{day}.md")
            header = (
                f"---\n"
                f"date: {day}\n"
                f"type: local_vault_calendar\n"
                f"vault: {v['name']}\n"
                f"---\n\n"
                f"# Daily Log: {day} — Local Calendar Vault ({v['label']})\n\n"
            )
            _atomic_write_text(note_path, header + "\n".join(blocks) + "\n")
            written_days.add(f"{day}.md")

        # Prune stale generated daily note files for days that no longer have events
        for existing in os.listdir(notes_dir):
            if DAILY_NOTE_RE.match(existing) and existing not in written_days:
                try:
                    os.unlink(os.path.join(notes_dir, existing))
                except OSError:
                    pass

        ics_file = export_vault_ics(v, events=all_events)

        indexed_chunks = 0
        if index_lancedb and written_days:
            try:
                from core.ingest_to_lancedb import ingest_daily_notes

                db_path = os.path.join(repo_root, "talker_cartridge.lance")
                res = ingest_daily_notes(
                    db_path=db_path,
                    input_dir=notes_dir,
                    namespace=f"vault:{v['name']}",
                    force=True,
                )
                indexed_chunks = int(res or 0) if isinstance(res, int) else int((res or {}).get("chunks_added") or 0)
            except Exception:
                indexed_chunks = 0

        report = {
            "vault": v["name"],
            "label": v["label"],
            "source_id": v["source_id"],
            "ok": True,
            "events_synced": len(all_events),
            "daily_notes_written": len(written_days),
            "ics_exported": os.path.isfile(ics_file),
            "indexed_chunks": indexed_chunks,
        }
        vault_reports.append(report)
        manifest_vaults[v["name"]] = {
            "label": v["label"],
            "source_id": v["source_id"],
            "active_events": len(all_events),
            "daily_notes": len(written_days),
            "synced_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }

    _atomic_write_text(
        manifest_path,
        json.dumps({"schema": "aim-local-vault-manifest-v1", "vaults": manifest_vaults}, indent=2) + "\n",
    )
    return {
        "ok": True,
        "vaults_synced": len([r for r in vault_reports if r.get("ok")]),
        "events_synced": total_events,
        "vaults": vault_reports,
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="local_calendar_provider",
        description="A.I.M. Calendar — Optional Local-First aim-md / Obsidian Calendar Provider",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_sync = sub.add_parser("sync", help="Sync all configured local Markdown vaults into Option B Daily Notes & .ics")
    p_sync.add_argument("--index-lancedb", action="store_true", help="Index synced vault notes into LanceDB")
    p_sync.add_argument("--json", action="store_true", dest="as_json")

    p_list = sub.add_parser("list", help="List upcoming events from a local Markdown vault")
    p_list.add_argument("--vault", default=None, help="Vault slug (defaults to first configured vault)")
    p_list.add_argument("--days", type=int, default=14)
    p_list.add_argument("--query", default=None)
    p_list.add_argument("--json", action="store_true", dest="as_json")

    p_create = sub.add_parser("create", help="Create a new Markdown calendar event note in a local vault")
    p_create.add_argument("--vault", default=None)
    p_create.add_argument("--title", required=True)
    p_create.add_argument("--start", required=True)
    p_create.add_argument("--end", default=None)
    p_create.add_argument("--duration", type=int, default=60)
    p_create.add_argument("--location", default="")
    p_create.add_argument("--description", default="")
    p_create.add_argument("--reminders", default="")
    p_create.add_argument("--json", action="store_true", dest="as_json")

    p_ics = sub.add_parser("export-ics", help="Export RFC-5545 .ics feed for a local vault")
    p_ics.add_argument("--vault", default=None)
    p_ics.add_argument("--output", default=None)

    args = parser.parse_args(argv)
    # Load .env cleanly if present
    from core.wizards.env_store import EnvStore

    env_path = os.path.join(_REPO_ROOT, ".env")
    env_map = EnvStore(env_path).load() if os.path.isfile(env_path) else {}
    env_map.update(os.environ)

    if args.cmd == "sync":
        res = sync_local_vaults(env=env_map, repo_root=_REPO_ROOT, index_lancedb=bool(args.index_lancedb))
        print(json.dumps(res, indent=2) if args.as_json else f"[OK] Synced {res['vaults_synced']} local vault(s), {res['events_synced']} event(s).")
        return 0

    v = resolve_local_vault(getattr(args, "vault", None), env=env_map, repo_root=_REPO_ROOT)
    if v is None:
        print("[ERROR] No local vault configured (set AIM_LOCAL_VAULT_PATHS in .env).", file=sys.stderr)
        return 1

    if args.cmd == "list":
        evs = list_local_events(v, days=args.days, query=args.query)
        if args.as_json:
            print(json.dumps({"vault": v["name"], "events": evs}, indent=2))
        else:
            for e in evs:
                when = (e.get("start") or {}).get("dateTime") or (e.get("start") or {}).get("date") or ""
                print(f"- [{when}] {e.get('summary')} ({e.get('source_kind')})")
        return 0

    if args.cmd == "create":
        ev = create_local_event(
            v,
            title=args.title,
            start=args.start,
            end=args.end,
            duration_minutes=args.duration,
            location=args.location,
            description=args.description,
            reminders=args.reminders or None,
        )
        print(json.dumps(ev, indent=2) if args.as_json else f"[OK] Created local event: {ev['id']} ({ev['rel_path']})")
        return 0

    if args.cmd == "export-ics":
        out_p = export_vault_ics(v, output_path=args.output)
        print(f"[OK] Exported local .ics feed: {out_p}")
        return 0

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
