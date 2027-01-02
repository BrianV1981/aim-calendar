#!/usr/bin/env python3
"""
A.I.M. Calendar — Local-First aim-md / Obsidian Vault Onboarding Wizard (Issue #70)

Implements the A.I.M. Onboarding Wizard JSON Plugin Contract v1 (`core/wizards/base.py`)
so operators can configure local plain-text Markdown vaults (`aim-md` / Obsidian) for
Zero-Google (Local-First Only) or Hybrid calendar operation from CLI or Web UI.
"""

from __future__ import annotations

import os
from typing import Any, Callable, Dict, List, Optional

from core.gcal_client import DEFAULT_TIMEZONE, normalize_timezone_name
from core.ingest_email import _sanitize_slug
from core.local_calendar_provider import (
    DEFAULT_EVENTS_SUBDIR,
    _is_safe_vault_dir,
    discover_aim_md_registry_vaults,
    list_local_events,
    load_local_vaults_from_env,
    public_vault_summary,
    sync_local_vaults,
)
from core.wizards.base import WizardModule
from core.wizards.env_store import EnvStore


class LocalVaultWizard(WizardModule):
    id = "local-vault"
    title = "Local Vault Calendar (aim-md / Obsidian)"
    description = (
        "Connect local plain-text aim-md or Obsidian Markdown vaults for Zero-Google "
        "local-first scheduling, scheduled task parsing, and offline .ics export."
    )
    category = "calendar"

    @staticmethod
    def _env_with_os(env_store: EnvStore) -> Dict[str, str]:
        return env_store.load()

    def status(self, env_store: EnvStore) -> Dict[str, object]:
        env = self._env_with_os(env_store)
        vaults = load_local_vaults_from_env(env)
        connected_paths = {v["path"] for v in vaults}
        discovered_raw = discover_aim_md_registry_vaults(env=env, include_dev_memory_wiki=True)
        discovered_public = [
            {
                "id": d["id"],
                "name": d["name"],
                "daily_folder": d["daily_folder"],
                "read_only": d["read_only"],
                "exists": d["exists"],
                "is_dev_wiki": d["is_dev_wiki"],
                "already_connected": d["path"] in connected_paths,
            }
            for d in discovered_raw
        ]
        if not vaults:
            return {
                "configured": False,
                "state": "not_configured",
                "summary": "No local aim-md / Obsidian vaults configured (optional; Google Calendar stays primary when connected).",
                "details": {
                    "vault_count": 0,
                    "vaults": [],
                    "aim_md_registry_vaults": discovered_public,
                },
            }
        summaries = [public_vault_summary(v) for v in vaults]
        names = ", ".join(v["name"] for v in vaults)
        return {
            "configured": True,
            "state": "configured",
            "summary": f"{len(vaults)} local vault(s) connected: {names}",
            "details": {
                "vault_count": len(vaults),
                "vaults": summaries,
                "aim_md_registry_vaults": discovered_public,
            },
        }

    def schema(self, env_store: EnvStore) -> Dict[str, object]:
        return {
            "id": self.id,
            "title": self.title,
            "description": self.description,
            "category": self.category,
            "status": self.status(env_store),
            "actions": [
                {
                    "id": "add",
                    "label": "Connect Local Markdown Vault",
                    "description": "Attach an aim-md or Obsidian vault folder (created if needed) as a bi-directional local calendar.",
                    "fields": [
                        {"name": "name", "label": "Vault Name (slug)", "type": "text", "required": False, "placeholder": "notes"},
                        {"name": "path", "label": "Local Vault Directory", "type": "text", "required": True, "placeholder": "~/aim-md-vault"},
                        {"name": "events_subdir", "label": "Events Subfolder", "type": "text", "required": False, "default": DEFAULT_EVENTS_SUBDIR},
                        {"name": "timezone", "label": "Timezone (IANA)", "type": "text", "required": False, "default": DEFAULT_TIMEZONE},
                        {"name": "create_if_missing", "label": "Create directory if missing", "type": "boolean", "required": False, "default": True},
                    ],
                },
                {
                    "id": "remove",
                    "label": "Disconnect Local Vault",
                    "description": "Remove a vault reference from .env (never deletes local Markdown files).",
                    "fields": [
                        {"name": "name", "label": "Vault Name (slug)", "type": "text", "required": True},
                    ],
                },
                {
                    "id": "import_aim_md",
                    "label": "Import Vaults from aim-md Registry (~/.aim/aim-md.yaml)",
                    "description": "Auto-connect non-dev vaults registered in aim-md while keeping Google Calendar primary.",
                    "fields": [
                        {"name": "vault_id", "label": "Optional specific aim-md vault ID", "type": "text", "required": False},
                        {"name": "include_dev_wiki", "label": "Include repo memory-wiki dev vaults", "type": "boolean", "required": False, "default": False},
                    ],
                },
                {
                    "id": "sync",
                    "label": "Sync Local Vaults & Export .ics",
                    "description": "Parse all configured local vaults into isolated Daily Notes and refresh local .ics feeds.",
                    "fields": [],
                },
            ],
        }

    def test(self, payload: Dict[str, object], env_store: EnvStore) -> Dict[str, object]:
        raw_path = str(payload.get("path") or "").strip()
        if not raw_path:
            return {"ok": False, "error": "Field 'path' is required."}
        safe = _is_safe_vault_dir(raw_path)
        if not safe:
            return {"ok": False, "error": "Vault path is invalid or points to a blocked system directory."}
        exists = os.path.isdir(safe)
        create_ok = bool(payload.get("create_if_missing", True))
        if not exists and not create_ok:
            return {"ok": False, "error": "Vault directory does not exist (enable create_if_missing to initialize it)."}
        name_hint = str(payload.get("name") or os.path.basename(safe.rstrip(os.sep)) or "vault").strip()
        slug = _sanitize_slug(name_hint) or "vault"
        tz_str = normalize_timezone_name(str(payload.get("timezone") or DEFAULT_TIMEZONE))
        events_found = 0
        if exists:
            probe_vault = {
                "slot": 1,
                "name": slug,
                "label": name_hint,
                "account": f"local:{slug}",
                "source_id": f"vault:{slug}",
                "provider": "local_vault",
                "path": safe,
                "exists": True,
                "timezone": tz_str,
                "events_subdir": str(payload.get("events_subdir") or DEFAULT_EVENTS_SUBDIR).strip() or DEFAULT_EVENTS_SUBDIR,
                "ics_path": "",
            }
            events_found = len(
                list_local_events(
                    probe_vault,
                    from_date="2000-01-01",
                    to_date="2099-12-31",
                    max_results=500,
                )
            )
        return {
            "ok": True,
            "vault": slug,
            "exists": exists,
            "timezone": tz_str,
            "events_detected": events_found,
            "message": f"Local vault '{slug}' validated ({events_found} calendar event(s)/task(s) detected).",
        }

    def apply(self, payload: Dict[str, object], env_store: EnvStore) -> Dict[str, object]:
        action = str(payload.get("action") or "add").strip().lower()
        if action == "sync":
            env = self._env_with_os(env_store)
            res = sync_local_vaults(env=env, repo_root=os.path.dirname(os.path.abspath(env_store.env_path)))
            return {"ok": True, "action": "sync", "result": res, "status": self.status(env_store)}

        if action == "import_aim_md":
            env = self._env_with_os(env_store)
            target_id = _sanitize_slug(str(payload.get("vault_id") or "").strip()) if payload.get("vault_id") else ""
            inc_dev = bool(payload.get("include_dev_wiki", False)) or bool(target_id)
            cfg_override = [str(payload["config_path"])] if payload.get("config_path") else None
            discovered = discover_aim_md_registry_vaults(
                env=env,
                config_paths=cfg_override,
                include_dev_memory_wiki=inc_dev,
            )
            if target_id:
                discovered = [d for d in discovered if d["id"] == target_id]
            if not discovered:
                return {
                    "ok": False,
                    "error": "No eligible user vaults found in aim-md.yaml (create or add a vault first, or pass include_dev_wiki=true).",
                }
            existing = list(load_local_vaults_from_env(env))
            existing_paths = {v["path"] for v in existing}
            existing_names = {v["name"] for v in existing}
            imported: List[str] = []
            for d in discovered:
                if not d["exists"] or d["path"] in existing_paths:
                    continue
                slug = d["id"] if d["id"] not in existing_names else f"{d['id']}_md"
                os.makedirs(os.path.join(d["path"], DEFAULT_EVENTS_SUBDIR), exist_ok=True)
                existing.append(
                    {
                        "name": slug,
                        "label": d["name"],
                        "path": d["path"],
                        "timezone": DEFAULT_TIMEZONE,
                        "events_subdir": DEFAULT_EVENTS_SUBDIR,
                    }
                )
                existing_paths.add(d["path"])
                existing_names.add(slug)
                imported.append(slug)
            self._write_vaults_to_env(env_store, existing)
            return {
                "ok": True,
                "action": "import_aim_md",
                "imported": imported,
                "status": self.status(env_store),
            }

        if action == "remove":
            target = _sanitize_slug(str(payload.get("name") or "").strip())
            if not target:
                return {"ok": False, "error": "Field 'name' is required to disconnect a vault."}
            env = self._env_with_os(env_store)
            existing = load_local_vaults_from_env(env)
            remaining = [v for v in existing if v["name"] != target]
            if len(remaining) == len(existing):
                return {"ok": False, "error": f"Local vault '{target}' is not configured."}
            self._write_vaults_to_env(env_store, remaining)
            return {
                "ok": True,
                "action": "remove",
                "removed": target,
                "status": self.status(env_store),
            }

        # Default: add / update vault
        raw_path = str(payload.get("path") or "").strip()
        if not raw_path:
            return {"ok": False, "error": "Field 'path' is required."}
        safe = _is_safe_vault_dir(raw_path)
        if not safe:
            return {"ok": False, "error": "Vault path is invalid or points to a blocked system directory."}
        if not os.path.isdir(safe):
            if bool(payload.get("create_if_missing", True)):
                os.makedirs(safe, exist_ok=True)
            else:
                return {"ok": False, "error": "Vault directory does not exist."}

        name_hint = str(payload.get("name") or os.path.basename(safe.rstrip(os.sep)) or "vault").strip()
        slug = _sanitize_slug(name_hint) or "vault"
        tz_str = normalize_timezone_name(str(payload.get("timezone") or DEFAULT_TIMEZONE))
        subdir = str(payload.get("events_subdir") or DEFAULT_EVENTS_SUBDIR).strip().strip("/\\") or DEFAULT_EVENTS_SUBDIR
        os.makedirs(os.path.join(safe, subdir), exist_ok=True)

        env = self._env_with_os(env_store)
        existing = [v for v in load_local_vaults_from_env(env) if v["name"] != slug and v["path"] != safe]
        existing.append(
            {
                "name": slug,
                "label": name_hint,
                "path": safe,
                "timezone": tz_str,
                "events_subdir": subdir,
            }
        )
        self._write_vaults_to_env(env_store, existing)
        return {
            "ok": True,
            "action": "add",
            "vault": slug,
            "timezone": tz_str,
            "status": self.status(env_store),
        }

    @staticmethod
    def _write_vaults_to_env(env_store: EnvStore, vaults: List[Dict[str, Any]]) -> None:
        # Clear legacy numbered slots and rewrite cleanly
        unset_keys: List[str] = ["AIM_LOCAL_VAULT_PATHS", "AIM_LOCAL_CALENDAR_VAULTS"]
        for i in range(1, 21):
            unset_keys.extend(
                [
                    f"AIM_LOCAL_VAULT_{i}_NAME",
                    f"AIM_LOCAL_VAULT_{i}_PATH",
                    f"AIM_LOCAL_VAULT_{i}_TIMEZONE",
                    f"AIM_LOCAL_VAULT_{i}_EVENTS_SUBDIR",
                ]
            )
        updates: Dict[str, Optional[str]] = {k: None for k in unset_keys}
        if vaults:
            updates["AIM_LOCAL_VAULT_PATHS"] = ",".join(f"{v['name']}={v['path']}" for v in vaults)
            for idx, v in enumerate(vaults, start=1):
                updates[f"AIM_LOCAL_VAULT_{idx}_NAME"] = str(v["name"])
                updates[f"AIM_LOCAL_VAULT_{idx}_PATH"] = str(v["path"])
                updates[f"AIM_LOCAL_VAULT_{idx}_TIMEZONE"] = str(v.get("timezone") or DEFAULT_TIMEZONE)
                updates[f"AIM_LOCAL_VAULT_{idx}_EVENTS_SUBDIR"] = str(v.get("events_subdir") or DEFAULT_EVENTS_SUBDIR)
        env_store.set_values(updates, section_header="Local Vault Calendars (aim-md / Obsidian)")

    def run_interactive(
        self,
        env_store: EnvStore,
        *,
        input_fn: Optional[Callable[[str], str]] = None,
        getpass_fn: Optional[Callable[[str], str]] = None,
        output_fn: Optional[Callable[[str], None]] = None,
    ) -> int:
        ask = input_fn or input
        say = output_fn or print
        st = self.status(env_store)
        say("")
        say(f"=== {self.title} ===")
        say(f"Status: {st['summary']}")
        try:
            raw_path = ask("Local aim-md / Obsidian vault directory (leave blank to cancel): ").strip()
            if not raw_path:
                say("Cancelled.")
                return 0
            name = ask("Short vault name/slug (blank = folder name): ").strip()
            tz_in = ask(f"Timezone [{DEFAULT_TIMEZONE}]: ").strip() or DEFAULT_TIMEZONE
        except (EOFError, KeyboardInterrupt):
            say("")
            return 0

        res = self.apply({"action": "add", "path": raw_path, "name": name, "timezone": tz_in, "create_if_missing": True}, env_store)
        if not res.get("ok"):
            say(f"[ERROR] {res.get('error')}")
            return 1
        say(f"[OK] Connected local vault '{res['vault']}' ({res['timezone']}).")
        return 0
