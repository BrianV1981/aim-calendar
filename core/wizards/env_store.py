#!/usr/bin/env python3
"""
A.I.M. Calendar — Atomic .env Store for Modular Onboarding Wizards (Issue #29)

Safely reads, updates, and removes keys in the untracked local `.env` file while:
  - Preserving existing comments, ordering, and unrelated configuration keys.
  - Enforcing strict POSIX `0600` file permissions so secrets are owner-only.
  - Writing atomically via temp file + `fsync` + `os.replace`.
  - Never echoing plaintext passwords in status/summary views.
"""

import os
import re
import tempfile
from typing import Dict, List, Optional, Tuple, Union

KEY_LINE_RE = re.compile(r"^(?P<prefix>\s*(?:export\s+)?)(?P<key>[A-Za-z_][A-Za-z0-9_]*)\s*=(?P<rest>.*)$")

IMAP_SLOT_SUFFIXES = ("NAME", "HOST", "PORT", "USER", "PASSWORD", "AUTH", "TOKEN_FILE", "FOLDERS")
GCAL_SLOT_SUFFIXES = (
    "USER",
    "TOKEN_FILE",
    "CALENDAR_IDS",
    "PRIMARY_CALENDAR_ID",
    "MERGE_CLUSTERS",
    "MERGE_PRIMARY",
    "TIMEZONE",
)


def mask_secret(value: str) -> str:
    """Returns a non-reversible masked representation of a secret value."""
    if not value:
        return ""
    if len(value) <= 6:
        return "••••••••"
    return f"••••••••{value[-4:]}"


def _parse_env_value(raw_val: str) -> str:
    val = raw_val.strip()
    if len(val) >= 2 and val[0] == val[-1] == '"':
        inner = val[1:-1]
        return inner.replace('\\"', '"').replace("\\\\", "\\")
    if len(val) >= 2 and val[0] == val[-1] == "'":
        return val[1:-1]
    return val


def format_env_value(value: str) -> str:
    """Formats a value safely for .env files (double-quoted with escaping)."""
    escaped = value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\r", "")
    return f'"{escaped}"'


def _fsync_dir(dir_path: str) -> None:
    if os.name != "posix":
        return
    try:
        fd = os.open(dir_path, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except Exception:
        pass


class EnvStore:
    """Atomic, comment-preserving reader/writer for a local `.env` file."""

    def __init__(self, env_path: str):
        self.env_path = os.path.abspath(env_path)

    def exists(self) -> bool:
        return os.path.isfile(self.env_path)

    def load(self) -> Dict[str, str]:
        parsed: Dict[str, str] = {}
        if not os.path.isfile(self.env_path):
            return parsed
        with open(self.env_path, "r", encoding="utf-8") as f:
            for raw_line in f:
                stripped = raw_line.strip()
                if not stripped or stripped.startswith("#"):
                    continue
                m = KEY_LINE_RE.match(raw_line.rstrip("\r\n"))
                if not m:
                    continue
                parsed[m.group("key")] = _parse_env_value(m.group("rest"))
        return parsed

    def get(self, key: str, default: str = "") -> str:
        return self.load().get(key, default)

    def set_values(
        self,
        updates: Dict[str, Optional[str]],
        section_header: Optional[str] = None,
    ) -> None:
        """
        Atomically updates keys in `.env`.
        - Keys mapped to a `str` are updated in place or appended if missing.
        - Keys mapped to `None` are deleted.
        """
        existing_lines: List[str] = []
        if os.path.isfile(self.env_path):
            with open(self.env_path, "r", encoding="utf-8") as f:
                existing_lines = f.read().splitlines()

        remaining = dict(updates)
        new_lines: List[str] = []

        for line in existing_lines:
            m = KEY_LINE_RE.match(line)
            if m and m.group("key") in remaining:
                key = m.group("key")
                val = remaining.pop(key)
                if val is None:
                    # Delete this key line
                    continue
                prefix = m.group("prefix")
                new_lines.append(f"{prefix}{key}={format_env_value(str(val))}")
            else:
                new_lines.append(line)

        # Append any new non-None keys not already present
        to_append: List[Tuple[str, str]] = [
            (k, str(v)) for k, v in remaining.items() if v is not None
        ]
        if to_append:
            if new_lines and new_lines[-1].strip() != "":
                new_lines.append("")
            if section_header:
                header_line = f"# {section_header}"
                if header_line not in new_lines:
                    new_lines.append(header_line)
            for k, v in to_append:
                new_lines.append(f"{k}={format_env_value(v)}")

        content = "\n".join(new_lines)
        if content and not content.endswith("\n"):
            content += "\n"

        parent_dir = os.path.dirname(self.env_path)
        os.makedirs(parent_dir, exist_ok=True)
        fd, tmp_path = tempfile.mkstemp(prefix=".env_onboard_", suffix=".tmp", dir=parent_dir)
        try:
            if os.name == "posix":
                os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f_tmp:
                f_tmp.write(content)
                f_tmp.flush()
                os.fsync(f_tmp.fileno())
            os.replace(tmp_path, self.env_path)
            if os.name == "posix":
                os.chmod(self.env_path, 0o600)
            _fsync_dir(parent_dir)
        except Exception:
            if os.path.exists(tmp_path):
                try:
                    os.unlink(tmp_path)
                except Exception:
                    pass
            raise

    # ------------------------------------------------------------------
    # Indexed IMAP Slot Helpers (compatible with core/ingest_email.py)
    # ------------------------------------------------------------------

    def list_imap_slots(self) -> List[Dict[str, object]]:
        """
        Lists all configured IMAP mailboxes from `.env` (indexed `AIM_IMAP_1..20_*`
        plus legacy single `AIM_IMAP_*`) with secrets masked for safe inspection.
        """
        env = self.load()
        slots: List[Dict[str, object]] = []

        for idx in range(1, 21):
            prefix = f"AIM_IMAP_{idx}_"
            host = env.get(f"{prefix}HOST", "").strip()
            user = env.get(f"{prefix}USER", "").strip()
            pw = env.get(f"{prefix}PASSWORD", "")
            token_file = env.get(f"{prefix}TOKEN_FILE", "").strip()
            auth = (env.get(f"{prefix}AUTH", "").strip().lower() or ("oauth2" if token_file else "password"))
            if host or user or pw or token_file:
                folders_raw = env.get(f"{prefix}FOLDERS", "").strip()
                folders = [x.strip() for x in folders_raw.split(",") if x.strip()] if folders_raw else []
                slots.append(
                    {
                        "slot": idx,
                        "name": env.get(f"{prefix}NAME", "").strip() or user or f"mailbox-{idx}",
                        "host": host,
                        "port": int(env.get(f"{prefix}PORT", "993") or 993),
                        "user": user,
                        "auth": auth,
                        "has_password": bool(pw),
                        "has_token_file": bool(token_file),
                        "token_file": token_file or None,
                        "has_credentials": bool(token_file) if auth == "oauth2" else bool(pw),
                        "password_masked": mask_secret(pw),
                        "folders": folders,
                    }
                )

        s_host = env.get("AIM_IMAP_HOST", "").strip()
        s_user = env.get("AIM_IMAP_USER", "").strip()
        s_pw = env.get("AIM_IMAP_PASSWORD", "")
        s_token_file = env.get("AIM_IMAP_TOKEN_FILE", "").strip()
        s_auth = (env.get("AIM_IMAP_AUTH", "").strip().lower() or ("oauth2" if s_token_file else "password"))
        if s_host or s_user or s_pw or s_token_file:
            folders_raw = env.get("AIM_IMAP_FOLDERS", "").strip()
            folders = [x.strip() for x in folders_raw.split(",") if x.strip()] if folders_raw else []
            slots.append(
                {
                    "slot": "single",
                    "name": env.get("AIM_IMAP_NAME", "").strip() or s_user or "default",
                    "host": s_host,
                    "port": int(env.get("AIM_IMAP_PORT", "993") or 993),
                    "user": s_user,
                    "auth": s_auth,
                    "has_password": bool(s_pw),
                    "has_token_file": bool(s_token_file),
                    "token_file": s_token_file or None,
                    "has_credentials": bool(s_token_file) if s_auth == "oauth2" else bool(s_pw),
                    "password_masked": mask_secret(s_pw),
                    "folders": folders,
                }
            )

        return slots

    def get_imap_slot_raw(self, slot: Union[int, str]) -> Optional[Dict[str, object]]:
        """Returns the raw (including password/token_file) config for a specific slot, or None."""
        env = self.load()
        prefix = "AIM_IMAP_" if str(slot) == "single" else f"AIM_IMAP_{int(slot)}_"
        host = env.get(f"{prefix}HOST", "").strip()
        user = env.get(f"{prefix}USER", "").strip()
        pw = env.get(f"{prefix}PASSWORD", "")
        token_file = env.get(f"{prefix}TOKEN_FILE", "").strip()
        auth = (env.get(f"{prefix}AUTH", "").strip().lower() or ("oauth2" if token_file else "password"))
        if not (host or user or pw or token_file):
            return None
        folders_raw = env.get(f"{prefix}FOLDERS", "").strip()
        folders = [x.strip() for x in folders_raw.split(",") if x.strip()] if folders_raw else None
        return {
            "slot": "single" if str(slot) == "single" else int(slot),
            "name": env.get(f"{prefix}NAME", "").strip() or user,
            "host": host,
            "port": int(env.get(f"{prefix}PORT", "993") or 993),
            "user": user,
            "auth": auth,
            "password": pw,
            "token_file": token_file or None,
            "folders": folders,
        }

    def next_free_imap_slot(self) -> int:
        used = {s["slot"] for s in self.list_imap_slots() if isinstance(s["slot"], int)}
        for idx in range(1, 21):
            if idx not in used:
                return idx
        raise ValueError("Maximum of 20 indexed AIM_IMAP_<N> accounts reached.")

    def upsert_imap_account(
        self,
        *,
        host: str,
        user: str,
        password: str = "",
        auth: str = "password",
        token_file: Optional[str] = None,
        name: str = "",
        port: int = 993,
        folders: Optional[List[str]] = None,
        slot: Optional[Union[int, str]] = None,
    ) -> Union[int, str]:
        """Adds or updates an IMAP account slot in `.env` and returns the slot ID."""
        if slot is None:
            target_slot: Union[int, str] = self.next_free_imap_slot()
        elif str(slot) == "single":
            target_slot = "single"
        else:
            target_slot = int(slot)
            if target_slot < 1 or target_slot > 20:
                raise ValueError("IMAP slot must be between 1 and 20.")

        prefix = "AIM_IMAP_" if target_slot == "single" else f"AIM_IMAP_{target_slot}_"
        auth_mode = (auth or ("oauth2" if token_file else "password")).strip().lower()
        updates: Dict[str, Optional[str]] = {
            f"{prefix}NAME": (name or user).strip(),
            f"{prefix}HOST": host.strip(),
            f"{prefix}PORT": str(int(port)),
            f"{prefix}USER": user.strip(),
        }
        if auth_mode == "oauth2":
            updates[f"{prefix}AUTH"] = "oauth2"
            updates[f"{prefix}TOKEN_FILE"] = (token_file or "").strip() or None
            updates[f"{prefix}PASSWORD"] = None
        else:
            updates[f"{prefix}AUTH"] = None
            updates[f"{prefix}TOKEN_FILE"] = None
            updates[f"{prefix}PASSWORD"] = password
        if folders:
            clean_folders = [f.strip() for f in folders if f.strip()]
            updates[f"{prefix}FOLDERS"] = ",".join(clean_folders) if clean_folders else None
        else:
            updates[f"{prefix}FOLDERS"] = None

        self.set_values(
            updates,
            section_header=f"A.I.M. Calendar Email IMAP ({target_slot})",
        )
        return target_slot

    def remove_imap_account(self, slot: Union[int, str]) -> bool:
        """Removes all keys belonging to an IMAP slot from `.env`."""
        existing = self.get_imap_slot_raw(slot)
        if existing is None:
            return False
        prefix = "AIM_IMAP_" if str(slot) == "single" else f"AIM_IMAP_{int(slot)}_"
        updates: Dict[str, Optional[str]] = {f"{prefix}{suffix}": None for suffix in IMAP_SLOT_SUFFIXES}
        self.set_values(updates)
        return True

    # ------------------------------------------------------------------
    # Indexed Google Calendar Slot Helpers (AIM_GCAL_1..20_* + legacy)
    # ------------------------------------------------------------------

    def list_gcal_slots(self) -> List[Dict[str, object]]:
        """Lists all configured Google Calendar accounts (indexed AIM_GCAL_1..20_* plus legacy AIM_GCAL_*)."""
        env = self.load()
        slots: List[Dict[str, object]] = []

        def _parse_slot(slot_id: Union[int, str], prefix: str) -> Optional[Dict[str, object]]:
            user = env.get(f"{prefix}USER", "").strip()
            token_file = env.get(f"{prefix}TOKEN_FILE", "").strip()
            cal_ids_raw = env.get(f"{prefix}CALENDAR_IDS", "").strip()
            primary_cal = env.get(f"{prefix}PRIMARY_CALENDAR_ID", "").strip()
            merge_clusters_raw = env.get(f"{prefix}MERGE_CLUSTERS", "").strip()
            merge_primary = env.get(f"{prefix}MERGE_PRIMARY", "").strip().lower() in ("1", "true", "yes")
            tz_name = env.get(f"{prefix}TIMEZONE", "").strip() or "America/New_York"
            if not (user or token_file or cal_ids_raw):
                return None
            cal_ids = [x.strip() for x in cal_ids_raw.split(",") if x.strip()] if cal_ids_raw else ([primary_cal] if primary_cal else [])
            merge_clusters = [x.strip() for x in merge_clusters_raw.split(",") if x.strip()] if merge_clusters_raw else []
            return {
                "slot": slot_id,
                "user": user,
                "token_file": token_file or None,
                "has_token_file": bool(token_file and os.path.isfile(token_file)),
                "calendar_ids": cal_ids,
                "primary_calendar_id": primary_cal or (cal_ids[0] if cal_ids else "primary"),
                "merge_clusters": merge_clusters,
                "merge_primary": merge_primary,
                "timezone": tz_name,
            }

        for idx in range(1, 21):
            parsed = _parse_slot(idx, f"AIM_GCAL_{idx}_")
            if parsed is not None:
                slots.append(parsed)

        legacy = _parse_slot("single", "AIM_GCAL_")
        if legacy is not None:
            slots.append(legacy)

        return slots

    def next_free_gcal_slot(self) -> int:
        used = {s["slot"] for s in self.list_gcal_slots() if isinstance(s["slot"], int)}
        for idx in range(1, 21):
            if idx not in used:
                return idx
        raise ValueError("Maximum of 20 indexed AIM_GCAL_<N> accounts reached.")

    def upsert_gcal_account(
        self,
        *,
        user: str,
        token_file: str,
        calendar_ids: List[str],
        primary_calendar_id: str = "primary",
        merge_clusters: Optional[List[str]] = None,
        merge_primary: Optional[bool] = None,
        timezone_str: str = "America/New_York",
        slot: Optional[Union[int, str]] = None,
    ) -> Union[int, str]:
        """Adds or updates a Google Calendar account slot in `.env` and returns the slot ID."""
        if slot is None:
            existing_match = next(
                (s["slot"] for s in self.list_gcal_slots() if str(s.get("user") or "").lower() == user.strip().lower()),
                None,
            )
            target_slot: Union[int, str] = existing_match if existing_match is not None else self.next_free_gcal_slot()
        elif str(slot) == "single":
            target_slot = "single"
        else:
            target_slot = int(slot)
            if target_slot < 1 or target_slot > 20:
                raise ValueError("GCal slot must be between 1 and 20.")

        prefix = "AIM_GCAL_" if target_slot == "single" else f"AIM_GCAL_{target_slot}_"
        clean_cals = [c.strip() for c in calendar_ids if c and c.strip()] or [primary_calendar_id or "primary"]
        clean_clusters = [c.strip() for c in (merge_clusters or []) if c and c.strip()]
        updates: Dict[str, Optional[str]] = {
            f"{prefix}USER": user.strip(),
            f"{prefix}TOKEN_FILE": token_file.strip(),
            f"{prefix}CALENDAR_IDS": ",".join(clean_cals),
            f"{prefix}PRIMARY_CALENDAR_ID": (primary_calendar_id or clean_cals[0]).strip(),
            f"{prefix}MERGE_CLUSTERS": ",".join(clean_clusters),
            f"{prefix}TIMEZONE": (timezone_str or "America/New_York").strip(),
        }
        if merge_primary is not None:
            updates[f"{prefix}MERGE_PRIMARY"] = "1" if merge_primary else "0"

        self.set_values(
            updates,
            section_header=f"A.I.M. Calendar Google Calendar ({target_slot})",
        )
        return target_slot

    def remove_gcal_account(self, slot: Union[int, str]) -> bool:
        """Removes all keys belonging to a Google Calendar slot from `.env`."""
        existing = [s for s in self.list_gcal_slots() if str(s["slot"]) == str(slot)]
        if not existing:
            return False
        prefix = "AIM_GCAL_" if str(slot) == "single" else f"AIM_GCAL_{int(slot)}_"
        updates: Dict[str, Optional[str]] = {f"{prefix}{suffix}": None for suffix in GCAL_SLOT_SUFFIXES}
        self.set_values(updates)
        return True
