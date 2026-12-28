#!/usr/bin/env python3
"""
A.I.M. Calendar — Modular Onboarding Wizard CLI & JSON Plugin Contract v1 (Issue #29)

Standalone CLI-first onboarding hub for A.I.M. Calendar that also exposes the
standardized A.I.M. Onboarding Wizard JSON Contract v1 so a unified ecosystem Hub
UI (e.g., `aim-connect`) can discover, render, test, and apply onboarding modules
without hardcoding tool internals.

Usage:
  python3 core/onboard.py                     # Interactive dashboard, wizards & User's Guide
  python3 core/onboard.py email               # Launch Email IMAP wizard directly
  python3 core/onboard.py gcal                # Launch Google Calendar wizard directly
  python3 core/onboard.py --guide             # Browse/print the built-in User's Guide
  python3 core/onboard.py --guide --json      # Machine-readable User's Guide JSON
  python3 core/onboard.py --status            # Human-readable onboarding status
  python3 core/onboard.py --status --json     # Machine-readable status JSON
  python3 core/onboard.py --schema --json     # Full tool + module JSON plugin schema
  python3 core/onboard.py email --test --json < payload.json
  python3 core/onboard.py email --apply --json < payload.json
"""

import argparse
import json
import os
import re
import sys
from typing import Any, Callable, Dict, List, Optional

_REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from core.wizards import get_wizard, list_wizards
from core.wizards.base import WIZARD_CONTRACT_NAME, WIZARD_CONTRACT_VERSION, build_tool_schema
from core.wizards.env_store import EnvStore

TOOL_ID = "aim-calendar"
TOOL_NAME = "A.I.M. Calendar"
TOOL_ENTRYPOINT = "core/onboard.py"
USER_GUIDE_REL_PATH = os.path.join("docs", "USER_GUIDE.md")
_SECTION_HEADING_RE = re.compile(r"^##\s+(?:(\d+)\.\s+)?(.+?)\s*$")


def resolve_user_guide_path(repo_root: str = _REPO_ROOT) -> str:
    """Resolves the canonical docs/USER_GUIDE.md path."""
    return os.path.join(os.path.abspath(repo_root), USER_GUIDE_REL_PATH)


def load_user_guide(repo_root: str = _REPO_ROOT) -> Dict[str, Any]:
    """
    Loads and parses `docs/USER_GUIDE.md` into structured sections so both the
    CLI dashboard (`core/onboard.py --guide`) and Web UI (`GET /api/docs/user-guide`)
    share a single source of truth.
    """
    path = resolve_user_guide_path(repo_root)
    if not os.path.isfile(path):
        return {
            "ok": False,
            "path": path,
            "title": "A.I.M. Calendar — User's Guide",
            "markdown": "",
            "sections": [],
            "error": f"User's Guide not found at {path}",
        }

    with open(path, "r", encoding="utf-8") as f:
        raw = f.read()

    title = "A.I.M. Calendar — User's Guide"
    sections: List[Dict[str, Any]] = []
    cur_sec: Optional[Dict[str, Any]] = None
    buf: List[str] = []

    def _flush() -> None:
        nonlocal cur_sec, buf
        if cur_sec is not None:
            cur_sec["body"] = "\n".join(buf).strip()
            sections.append(cur_sec)
        cur_sec = None
        buf = []

    for line in raw.splitlines():
        if line.startswith("# ") and not sections and cur_sec is None:
            title = line[2:].strip()
            continue
        m = _SECTION_HEADING_RE.match(line)
        if m:
            _flush()
            sec_num = int(m.group(1)) if m.group(1) else (len(sections) + 1)
            sec_title = m.group(2).strip()
            slug = re.sub(r"[^a-z0-9]+", "-", sec_title.lower()).strip("-") or f"section-{sec_num}"
            cur_sec = {
                "number": sec_num,
                "id": slug,
                "title": sec_title,
                "body": "",
            }
            continue
        if cur_sec is not None:
            buf.append(line)
    _flush()

    return {
        "ok": True,
        "path": path,
        "title": title,
        "markdown": raw,
        "sections": sections,
    }


def _find_guide_section(sections: List[Dict[str, Any]], query: str) -> Optional[Dict[str, Any]]:
    q = (query or "").strip().lower()
    if not q:
        return None
    if q.isdigit():
        num = int(q)
        for s in sections:
            if int(s.get("number", 0)) == num:
                return s
    for s in sections:
        if q == str(s.get("id", "")).lower() or q in str(s.get("title", "")).lower():
            return s
    return None


def render_user_guide_cli(
    guide: Dict[str, Any],
    *,
    section_query: Optional[str] = None,
    interactive: bool = False,
    input_fn: Optional[Callable[[str], str]] = None,
    output_fn: Optional[Callable[[str], None]] = None,
) -> int:
    """Renders the User's Guide either as a specific section, full dump, or interactive TOC browser."""
    say = output_fn or print
    ask = input_fn or input

    if not guide.get("ok"):
        say(f"[ERROR] {guide.get('error', 'User guide unavailable.')}")
        return 1

    sections: List[Dict[str, Any]] = guide.get("sections") or []

    if section_query:
        matched = _find_guide_section(sections, section_query)
        if not matched:
            say(f"[WARN] Guide section '{section_query}' not found.")
            return 1
        say("")
        say("=" * 64)
        say(f"  {matched['number']}. {matched['title']}")
        say("=" * 64)
        say(matched["body"])
        say("")
        return 0

    if not interactive:
        say(guide["markdown"])
        return 0

    while True:
        say("")
        say("=" * 64)
        say(f"  {guide['title']}")
        say("=" * 64)
        for s in sections:
            say(f"    {s['number']}) {s['title']}")
        say("    a) Read full User's Guide")
        say("    0) Back to Dashboard")
        say("")
        try:
            pick = ask(f"Select section [0-{len(sections)}, a]: ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            say("")
            return 0

        if pick in ("0", "b", "back", "q", "quit", ""):
            return 0
        if pick in ("a", "all"):
            say("")
            say(guide["markdown"])
            continue
        matched = _find_guide_section(sections, pick)
        if not matched:
            say(f"[WARN] Unknown guide section: '{pick}'.")
            continue
        say("")
        say("=" * 64)
        say(f"  {matched['number']}. {matched['title']}")
        say("=" * 64)
        say(matched["body"])
        say("")


def resolve_default_env_path(repo_root: str = _REPO_ROOT) -> str:
    """Resolves the target `.env` path (supports running inside a git worktree)."""
    local_env = os.path.join(repo_root, ".env")
    if os.path.isfile(local_env):
        return local_env
    # Check if inside a git worktree whose main repo has `.env`
    git_file = os.path.join(repo_root, ".git")
    if os.path.isfile(git_file):
        try:
            with open(git_file, "r", encoding="utf-8") as f:
                first_line = f.read().strip()
            if first_line.startswith("gitdir:"):
                gitdir = first_line.split(":", 1)[1].strip()
                if not os.path.isabs(gitdir):
                    gitdir = os.path.abspath(os.path.join(repo_root, gitdir))
                commondir_file = os.path.join(gitdir, "commondir")
                if os.path.isfile(commondir_file):
                    with open(commondir_file, "r", encoding="utf-8") as cf:
                        rel_common = cf.read().strip()
                    common_git = os.path.abspath(os.path.join(gitdir, rel_common))
                    main_root = os.path.dirname(common_git)
                    main_env = os.path.join(main_root, ".env")
                    if os.path.isfile(main_env):
                        return main_env
        except Exception:
            pass
    return local_env


def collect_status(env_store: EnvStore, module_filter: Optional[str] = None) -> Dict[str, object]:
    """Builds the standardized non-secret status payload across registered wizards."""
    modules = list_wizards()
    if module_filter:
        mod = get_wizard(module_filter)
        modules = [mod] if mod else []

    module_statuses = {m.id: m.status(env_store) for m in modules}

    # Read-only glance at sibling A.I.M. Calendar avenues (future wizard modules)
    env = env_store.load()
    ecosystem_glance: Dict[str, Dict[str, object]] = {
        "mobile_delta_receiver": {
            "configured": bool(env.get("AIM_DELTA_TOKEN") or env.get("AIM_CONNECT_WEBHOOK_SECRET")),
            "state": "ready" if (env.get("AIM_DELTA_TOKEN") or env.get("AIM_CONNECT_WEBHOOK_SECRET")) else "unconfigured",
            "summary": (
                f"Port {env.get('AIM_RECEIVER_PORT', '8765')}, prod_devices={env.get('AIM_PROD_DEVICES', '(none)')}"
                if (env.get("AIM_DELTA_TOKEN") or env.get("AIM_CONNECT_WEBHOOK_SECRET"))
                else "AIM_DELTA_TOKEN not configured"
            ),
            "wizard_available": False,
        },
        "calendar_ical_feed": {
            "configured": bool(env.get("GCAL_SECRET_ICAL_URL")),
            "state": "ready" if env.get("GCAL_SECRET_ICAL_URL") else "unconfigured",
            "summary": "Private .ics feed configured" if env.get("GCAL_SECRET_ICAL_URL") else "Not configured",
            "wizard_available": False,
        },
    }

    return {
        "contract": WIZARD_CONTRACT_NAME,
        "contract_version": WIZARD_CONTRACT_VERSION,
        "tool": TOOL_ID,
        "env_file": env_store.env_path,
        "modules": module_statuses,
        "avenues": ecosystem_glance,
    }


def _read_stdin_json(stdin_stream=None) -> Dict[str, object]:
    stream = stdin_stream if stdin_stream is not None else sys.stdin
    if stream is None:
        return {}
    if hasattr(stream, "isatty") and stream.isatty():
        return {}
    raw = stream.read()
    if not raw or not raw.strip():
        return {}
    parsed = json.loads(raw)
    if not isinstance(parsed, dict):
        raise ValueError("JSON payload on stdin must be a JSON object.")
    return parsed


def _render_status_text(status_payload: Dict[str, object], output_fn: Callable[[str], None] = print) -> None:
    output_fn("=" * 64)
    output_fn(f"  {TOOL_NAME} — Onboarding Status")
    output_fn("=" * 64)
    output_fn(f"  Env File: {status_payload['env_file']}")
    output_fn("")
    output_fn("  Active Onboarding Wizards:")
    for mod_id, st in status_payload["modules"].items():
        badge = "[READY]" if st["state"] == "ready" else ("[WARN]" if st["state"] == "warning" else "[TODO]")
        output_fn(f"    {badge:<8} {mod_id:<12} — {st['summary']}")
    output_fn("")
    output_fn("  Other Avenues (read-only status; modular wizards planned):")
    for ave_id, st in status_payload["avenues"].items():
        badge = "[READY]" if st["state"] == "ready" else "[TODO]"
        output_fn(f"    {badge:<8} {ave_id:<22} — {st['summary']}")


def run_interactive_hub(
    env_store: EnvStore,
    *,
    input_fn: Optional[Callable[[str], str]] = None,
    getpass_fn: Optional[Callable[[str], str]] = None,
    output_fn: Optional[Callable[[str], None]] = None,
) -> int:
    ask = input_fn or input
    say = output_fn or print
    wizards = list_wizards()

    while True:
        st = collect_status(env_store)
        say("")
        _render_status_text(st, output_fn=say)
        say("")
        say("  Launch a Wizard Module or Guide:")
        for idx, mod in enumerate(wizards, 1):
            say(f"    {idx}) {mod.id} — {mod.title}")
        say("    g) guide — Operator & User's Guide (Headless Ops, Clusters, UI)")
        say("    0) Exit")
        say("")

        try:
            choice = ask(f"Select option [0-{len(wizards)}, g]: ").strip()
        except (EOFError, KeyboardInterrupt):
            say("")
            return 0

        if choice in ("0", "q", "quit", "exit", ""):
            return 0

        if choice.lower() in ("g", "guide", "help", "?"):
            guide = load_user_guide()
            render_user_guide_cli(
                guide,
                interactive=True,
                input_fn=ask,
                output_fn=say,
            )
            continue

        selected = get_wizard(choice)
        if selected is None and choice.isdigit():
            c_idx = int(choice)
            if 1 <= c_idx <= len(wizards):
                selected = wizards[c_idx - 1]

        if selected is None:
            say(f"[WARN] Unknown selection: '{choice}'.")
            continue

        selected.run_interactive(
            env_store,
            input_fn=input_fn,
            getpass_fn=getpass_fn,
            output_fn=output_fn,
        )


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="A.I.M. Calendar Modular Onboarding Wizard CLI & JSON Plugin Contract v1"
    )
    parser.add_argument(
        "module",
        nargs="?",
        default=None,
        help="Optional wizard module id to launch or query directly (e.g., 'email').",
    )
    parser.add_argument(
        "--env-file",
        default=None,
        help="Path to target .env file (default: auto-resolved repo .env).",
    )
    parser.add_argument(
        "--schema",
        action="store_true",
        help="Output declarative A.I.M. Onboarding Wizard Contract v1 schema.",
    )
    parser.add_argument(
        "--status",
        action="store_true",
        help="Output live onboarding status (non-secret).",
    )
    parser.add_argument(
        "--test",
        action="store_true",
        help="Run live verification for <module> (reads optional JSON payload from stdin).",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Apply configuration action for <module> (reads JSON payload from stdin).",
    )
    parser.add_argument(
        "--guide",
        action="store_true",
        help="Display or interactively browse the A.I.M. Calendar User's Guide (docs/USER_GUIDE.md).",
    )
    parser.add_argument(
        "--guide-section",
        default=None,
        help="Print a specific User's Guide section by number or keyword (implies --guide).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Emit machine-readable JSON output (required for hub plugin integration).",
    )
    return parser


def main(
    argv: Optional[List[str]] = None,
    *,
    stdin_stream=None,
    input_fn=None,
    getpass_fn=None,
    output_fn=None,
) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    say = output_fn or print

    if args.guide or args.guide_section or (args.module and args.module.lower() in ("guide", "help")):
        guide = load_user_guide()
        if args.as_json:
            say(json.dumps(guide, indent=2))
            return 0 if guide.get("ok") else 1
        if args.guide_section:
            return render_user_guide_cli(guide, section_query=args.guide_section, interactive=False, output_fn=say)
        is_interactive = input_fn is not None or (hasattr(sys.stdin, "isatty") and sys.stdin.isatty())
        return render_user_guide_cli(
            guide,
            interactive=is_interactive,
            input_fn=input_fn,
            output_fn=say,
        )

    env_path = args.env_file or resolve_default_env_path()
    env_store = EnvStore(env_path)

    # Validate module filter if supplied
    target_mod = None
    if args.module:
        target_mod = get_wizard(args.module)
        if target_mod is None:
            available = [m.id for m in list_wizards()]
            err_obj = {
                "ok": False,
                "error": f"Unknown wizard module '{args.module}'.",
                "available_modules": available,
            }
            if args.as_json:
                say(json.dumps(err_obj, indent=2))
            else:
                say(f"[ERROR] {err_obj['error']} Available: {', '.join(available)}")
            return 2

    if args.schema:
        schema_obj = build_tool_schema(
            tool_id=TOOL_ID,
            tool_name=TOOL_NAME,
            entrypoint=TOOL_ENTRYPOINT,
            modules=list_wizards(),
            env_store=env_store,
            module_filter=target_mod.id if target_mod else None,
        )
        say(json.dumps(schema_obj, indent=2))
        return 0

    if args.status:
        st_obj = collect_status(env_store, module_filter=target_mod.id if target_mod else None)
        if args.as_json:
            say(json.dumps(st_obj, indent=2))
        else:
            _render_status_text(st_obj, output_fn=say)
        return 0

    if args.test or args.apply:
        if target_mod is None:
            err_obj = {"ok": False, "error": "--test and --apply require a <module> argument (e.g., 'email')."}
            if args.as_json:
                say(json.dumps(err_obj, indent=2))
            else:
                say(f"[ERROR] {err_obj['error']}")
            return 2
        try:
            payload = _read_stdin_json(stdin_stream)
        except Exception as exc:
            err_obj = {"ok": False, "error": f"Invalid JSON payload on stdin: {exc}"}
            if args.as_json:
                say(json.dumps(err_obj, indent=2))
            else:
                say(f"[ERROR] {err_obj['error']}")
            return 2

        result = target_mod.test(payload, env_store) if args.test else target_mod.apply(payload, env_store)
        if args.as_json:
            say(json.dumps(result, indent=2))
        else:
            say(json.dumps(result, indent=2))
        return 0 if result.get("ok") else 1

    # Interactive mode
    if target_mod is not None:
        return target_mod.run_interactive(
            env_store,
            input_fn=input_fn,
            getpass_fn=getpass_fn,
            output_fn=output_fn,
        )

    return run_interactive_hub(
        env_store,
        input_fn=input_fn,
        getpass_fn=getpass_fn,
        output_fn=output_fn,
    )


if __name__ == "__main__":
    raise SystemExit(main())
