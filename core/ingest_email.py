#!/usr/bin/env python3
"""
A.I.M. Calendar — Harness-Agnostic IMAP Email Ingestion & Raw Vault Archiver (Issue #26)

Polls one or more standard RFC-3501 IMAP-over-TLS mailboxes (e.g., Google Workspace / Gmail
via 16-character App Password, Bluehost/cPanel domain mailboxes, or a dedicated forwarding
dropzone), optionally archives 100% of raw .eml messages for zero-loss mailbox migration,
filters out bulk marketing noise, extracts MD5-deduplicated attachments into conversations/media/,
and interleaves clean chronological email entries into conversations/daily_notes/YYYY-MM-DD.md.
"""

import argparse
import email
import email.policy
import email.utils
import hashlib
import html
import imaplib
import json
import mimetypes
import os
import re
import sys
from collections import defaultdict
from datetime import datetime, timezone
from email.parser import BytesParser
from typing import Callable, Dict, List, Optional, Set, Tuple

_REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from core.ingest_sms import MIME_MAP, append_to_daily_files

DEFAULT_LEAD_ALLOWLIST_TERMS = (
    "new entry",
    "contact form",
    "quote request",
    "free estimate",
    "estimate request",
    "new lead",
    "roof wash",
    "roof cleaning",
    "house wash",
    "soft wash",
    "pressure cleaning",
    "pressure washing",
)

AUTOMATED_LOCALPART_PREFIXES = (
    "no-reply@",
    "noreply@",
    "no.reply@",
    "donotreply@",
    "do-not-reply@",
    "newsletter@",
    "newsletters@",
    "marketing@",
    "promotions@",
    " automated@",
    "bounce@",
    "mailer-daemon@",
)

HTML_SCRIPT_STYLE_RE = re.compile(r"<(script|style|head)[^>]*>.*?</\1>", re.IGNORECASE | re.DOTALL)
HTML_BR_BLOCK_RE = re.compile(r"</?(?:p|div|br|li|tr|h[1-6]|blockquote)[^>]*>", re.IGNORECASE)
HTML_TAG_RE = re.compile(r"<[^>]+>")
REPLY_HEADER_RE = re.compile(
    r"^(?:On\s+.+wrote:\s*$|-{2,}\s*Original Message\s*-{2,}\s*$|From:\s+.+$)",
    re.IGNORECASE,
)
IMAP_LIST_RE = re.compile(r'^\((?P<flags>[^)]*)\)\s+"?(?P<delim>[^"\s]+)"?\s+(?P<name>.+)$')


def load_dotenv_into_dict(dotenv_path: str) -> Dict[str, str]:
    """Parses simple KEY=VALUE lines from an untracked .env file without external deps."""
    parsed: Dict[str, str] = {}
    if not dotenv_path or not os.path.isfile(dotenv_path):
        return parsed
    try:
        with open(dotenv_path, "r", encoding="utf-8") as f:
            for raw_line in f:
                line = raw_line.strip()
                if not line or line.startswith("#"):
                    continue
                if line.startswith("export "):
                    line = line[len("export "):].strip()
                if "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k = k.strip()
                v = v.strip()
                if len(v) >= 2 and ((v[0] == v[-1] == '"') or (v[0] == v[-1] == "'")):
                    v = v[1:-1]
                parsed[k] = v
    except Exception:
        pass
    return parsed


def _parse_csv_list(val: Optional[str]) -> Optional[List[str]]:
    if not val:
        return None
    items = [x.strip() for x in val.split(",") if x.strip()]
    return items or None


def load_accounts_from_env(env: Optional[Dict[str, str]] = None) -> List[Dict[str, object]]:
    """
    Loads IMAP account definitions from environment variables:
      1. AIM_EMAIL_ACCOUNTS_JSON (JSON list of account dicts),
      2. Indexed AIM_IMAP_<N>_HOST / USER / PASSWORD / PORT / FOLDERS (N=1..20),
      3. Single AIM_IMAP_HOST / AIM_IMAP_USER / AIM_IMAP_PASSWORD.
    """
    if env is None:
        repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        merged = load_dotenv_into_dict(os.path.join(repo_root, ".env"))
        merged.update(os.environ)
        env = merged

    accounts: List[Dict[str, object]] = []

    raw_json = (env.get("AIM_EMAIL_ACCOUNTS_JSON") or "").strip()
    if raw_json:
        try:
            items = json.loads(raw_json)
            if isinstance(items, list):
                for idx, item in enumerate(items, 1):
                    if isinstance(item, dict) and item.get("host") and item.get("user") and (item.get("password") or item.get("token_file")):
                        folders = item.get("folders")
                        if isinstance(folders, str):
                            folders = _parse_csv_list(folders)
                        tok_f = str(item.get("token_file") or "").strip() or None
                        auth_mode = str(item.get("auth") or ("oauth2" if tok_f else "password")).strip().lower()
                        accounts.append(
                            {
                                "name": str(item.get("name") or item["user"]),
                                "host": str(item["host"]).strip(),
                                "port": int(item.get("port") or 993),
                                "user": str(item["user"]).strip(),
                                "auth": auth_mode,
                                "password": str(item.get("password") or ""),
                                "token_file": tok_f,
                                "folders": folders,
                            }
                        )
        except Exception as exc:
            print(f"[WARN] Invalid AIM_EMAIL_ACCOUNTS_JSON: {exc}")

    # Indexed AIM_IMAP_1_*, AIM_IMAP_2_*, ...
    for idx in range(1, 21):
        prefix = f"AIM_IMAP_{idx}_"
        host = (env.get(f"{prefix}HOST") or "").strip()
        user = (env.get(f"{prefix}USER") or "").strip()
        password = env.get(f"{prefix}PASSWORD") or ""
        token_file = (env.get(f"{prefix}TOKEN_FILE") or "").strip() or None
        auth_mode = (env.get(f"{prefix}AUTH") or ("oauth2" if token_file else "password")).strip().lower()
        if host and user and (password or token_file):
            accounts.append(
                {
                    "name": (env.get(f"{prefix}NAME") or user).strip(),
                    "host": host,
                    "port": int(env.get(f"{prefix}PORT") or 993),
                    "user": user,
                    "auth": auth_mode,
                    "password": password,
                    "token_file": token_file,
                    "folders": _parse_csv_list(env.get(f"{prefix}FOLDERS")),
                }
            )

    # Single AIM_IMAP_HOST / USER / PASSWORD (or TOKEN_FILE) (if not already present)
    single_host = (env.get("AIM_IMAP_HOST") or "").strip()
    single_user = (env.get("AIM_IMAP_USER") or "").strip()
    single_pw = env.get("AIM_IMAP_PASSWORD") or ""
    single_tf = (env.get("AIM_IMAP_TOKEN_FILE") or "").strip() or None
    single_auth = (env.get("AIM_IMAP_AUTH") or ("oauth2" if single_tf else "password")).strip().lower()
    if single_host and single_user and (single_pw or single_tf):
        already = any(a["host"] == single_host and a["user"] == single_user for a in accounts)
        if not already:
            accounts.append(
                {
                    "name": (env.get("AIM_IMAP_NAME") or single_user).strip(),
                    "host": single_host,
                    "port": int(env.get("AIM_IMAP_PORT") or 993),
                    "user": single_user,
                    "auth": single_auth,
                    "password": single_pw,
                    "token_file": single_tf,
                    "folders": _parse_csv_list(env.get("AIM_IMAP_FOLDERS")),
                }
            )

    return accounts


def html_to_plain_text(html_content: str) -> str:
    """Strips script/style blocks and HTML tags into readable plain text."""
    if not html_content:
        return ""
    cleaned = HTML_SCRIPT_STYLE_RE.sub(" ", html_content)
    cleaned = HTML_BR_BLOCK_RE.sub("\n", cleaned)
    cleaned = HTML_TAG_RE.sub(" ", cleaned)
    cleaned = html.unescape(cleaned)
    lines = [" ".join(line.split()) for line in cleaned.splitlines()]
    return "\n".join(line for line in lines if line).strip()


def trim_reply_chain(text: str, max_chars: int = 1200) -> str:
    """Removes trailing quoted reply threads and caps excerpt length cleanly."""
    if not text:
        return ""
    kept_lines: List[str] = []
    lines = text.replace("\r\n", "\n").replace("\r", "\n").splitlines()
    for idx, line in enumerate(lines):
        stripped = line.strip()
        if REPLY_HEADER_RE.match(stripped):
            # Stop at 'On <date> <user> wrote:' or '-----Original Message-----'
            if kept_lines:
                break
        if stripped.startswith(">"):
            # Skip quoted reply lines once main message content has been captured
            if kept_lines:
                continue
        kept_lines.append(stripped)

    # Collapse consecutive blank lines
    compact: List[str] = []
    prev_blank = False
    for line in kept_lines:
        if not line:
            if not prev_blank and compact:
                compact.append("")
            prev_blank = True
        else:
            compact.append(line)
            prev_blank = False

    result = "\n".join(compact).strip()
    if max_chars > 0 and len(result) > max_chars:
        result = result[:max_chars].rstrip() + "…"
    return result


def _extract_email_addr(header_val: str) -> str:
    _, addr = email.utils.parseaddr(header_val or "")
    return addr.lower().strip()


def _format_party(header_val: str) -> str:
    name, addr = email.utils.parseaddr(header_val or "")
    name = " ".join((name or "").split()).strip('"')
    addr = (addr or "").strip()
    if name and addr and name.lower() != addr.lower():
        return f"{name} <{addr}>"
    return addr or name or "Unknown"


def is_bulk_or_newsletter(
    msg: email.message.Message,
    account_user: str,
    is_sent_folder: bool = False,
    allowlist_terms: Optional[Tuple[str, ...]] = None,
    blocklist_terms: Optional[Tuple[str, ...]] = None,
) -> bool:
    """
    Returns True if the email is automated bulk/marketing noise that should be
    excluded from Daily Notes (while still optionally saved to raw .eml archive).
    """
    sender_raw = str(msg.get("From", "") or "")
    sender_addr = _extract_email_addr(sender_raw)
    acct_addr = (account_user or "").lower().strip()

    # Never filter outbound mail sent by the account owner
    if is_sent_folder or (acct_addr and sender_addr == acct_addr):
        return False

    subject = str(msg.get("Subject", "") or "")
    haystack = f"{sender_raw} {subject}".lower()

    if blocklist_terms:
        for bterm in blocklist_terms:
            if bterm and bterm.lower() in haystack:
                return True

    effective_allow = allowlist_terms if allowlist_terms is not None else DEFAULT_LEAD_ALLOWLIST_TERMS
    for aterm in effective_allow:
        if aterm and aterm.lower() in subject.lower():
            return False

    precedence = str(msg.get("Precedence", "") or "").lower().strip()
    if precedence in ("bulk", "list", "junk"):
        return True

    auto_submitted = str(msg.get("Auto-Submitted", "") or "").lower().strip()
    if auto_submitted and auto_submitted != "no":
        return True

    has_list_unsub = bool(msg.get("List-Unsubscribe") or msg.get("List-Id"))
    in_reply_to = str(msg.get("In-Reply-To", "") or "").strip()
    if has_list_unsub and not in_reply_to:
        return True

    for prefix in AUTOMATED_LOCALPART_PREFIXES:
        if sender_addr.startswith(prefix.strip()):
            return True

    return False


def parse_email_bytes(
    raw_bytes: bytes,
    account_user: str,
    media_dir: str,
    notes_dir: str,
    md5_cache: Dict[str, str],
    is_sent_folder: bool = False,
    save_attachments: bool = True,
    max_body_chars: int = 1200,
) -> Dict[str, object]:
    """
    Parses raw RFC-5322 email bytes into normalized metadata, trimmed plain-text body,
    MD5-deduplicated attachment links compatible with translate_media.py, and a Daily Note entry.
    """
    msg = BytesParser(policy=email.policy.default).parsebytes(raw_bytes)

    raw_msg_id = str(msg.get("Message-ID", "") or "").strip()
    if raw_msg_id:
        norm_msg_id = " ".join(raw_msg_id.split())
    else:
        fallback_seed = (
            f"{msg.get('Date','')}|{msg.get('From','')}|{msg.get('To','')}|{msg.get('Subject','')}"
        ).encode("utf-8", errors="ignore")
        norm_msg_id = f"<sha256:{hashlib.sha256(fallback_seed).hexdigest()[:24]}>"

    # Parse Date header into local timezone
    dt_obj: Optional[datetime] = None
    date_hdr = str(msg.get("Date", "") or "").strip()
    if date_hdr:
        try:
            dt_obj = email.utils.parsedate_to_datetime(date_hdr)
        except Exception:
            dt_obj = None
    if dt_obj is None:
        dt_obj = datetime.now(timezone.utc)
    if dt_obj.tzinfo is not None:
        local_dt = dt_obj.astimezone()
    else:
        local_dt = dt_obj

    day_key = local_dt.strftime("%Y-%m-%d")
    time_str = local_dt.strftime("%I:%M %p")
    timestamp_ms = int(local_dt.timestamp() * 1000)

    sender_raw = str(msg.get("From", "") or "")
    to_raw = str(msg.get("To", "") or "")
    subject = " ".join(str(msg.get("Subject", "") or "(No Subject)").split())

    sender_addr = _extract_email_addr(sender_raw)
    outbound = is_sent_folder or (account_user and sender_addr == account_user.lower().strip())

    plain_parts: List[str] = []
    html_parts: List[str] = []
    media_links: List[str] = []

    for part in msg.walk():
        if part.is_multipart():
            continue
        ct = (part.get_content_type() or "application/octet-stream").lower()
        disp = str(part.get_content_disposition() or "").lower()
        filename = part.get_filename()

        is_att = disp == "attachment" or (
            bool(filename) and ct not in ("text/plain", "text/html")
        )

        if not is_att and ct == "text/plain":
            try:
                txt = part.get_content()
                if isinstance(txt, bytes):
                    txt = txt.decode("utf-8", errors="replace")
                if txt and txt.strip():
                    plain_parts.append(txt)
            except Exception:
                pass
            continue

        if not is_att and ct == "text/html":
            try:
                htxt = part.get_content()
                if isinstance(htxt, bytes):
                    htxt = htxt.decode("utf-8", errors="replace")
                if htxt and htxt.strip():
                    html_parts.append(htxt)
            except Exception:
                pass
            continue

        if is_att or (disp == "inline" and (ct.startswith("image/") or ct == "application/pdf") and filename):
            payload = part.get_payload(decode=True)
            if not payload:
                continue
            # Skip tiny 1x1 tracking pixels (< 256 bytes image without explicit attachment disposition)
            if disp != "attachment" and ct.startswith("image/") and len(payload) < 256:
                continue

            md5_hex = hashlib.md5(payload).hexdigest()
            ext = None
            if filename:
                _, fext = os.path.splitext(filename)
                if fext and len(fext) <= 8:
                    ext = fext.lower()
            if not ext:
                ext = MIME_MAP.get(ct) or mimetypes.guess_extension(ct) or ".bin"
                if ext == ".jpe":
                    ext = ".jpg"

            if md5_hex in md5_cache:
                saved_name = md5_cache[md5_hex]
            else:
                saved_name = f"email_{timestamp_ms}_{md5_hex[:8]}{ext}"
                if save_attachments:
                    os.makedirs(media_dir, exist_ok=True)
                    dest_path = os.path.join(media_dir, saved_name)
                    if not os.path.exists(dest_path):
                        with open(dest_path, "wb") as f_out:
                            f_out.write(payload)
                md5_cache[md5_hex] = saved_name

            dest_path = os.path.join(media_dir, saved_name)
            rel_path = os.path.relpath(dest_path, notes_dir).replace("\\", "/")
            if ct.startswith("image/"):
                media_links.append(f"  ![Media]({rel_path})")
            else:
                media_links.append(f"  [Document]({rel_path})")

    raw_body = "\n".join(plain_parts).strip()
    if not raw_body and html_parts:
        raw_body = html_to_plain_text("\n".join(html_parts))
    clean_body = trim_reply_chain(raw_body, max_chars=max_body_chars)

    if outbound:
        direction_label = "Sent Email"
        counterparty = _format_party(to_raw)
    else:
        direction_label = "Received Email"
        counterparty = _format_party(sender_raw)

    single_line_excerpt = " ".join(clean_body.split())
    header_line = f'**[{time_str}] {direction_label}** ({counterparty}) — Subject: "{subject}"'
    entry_lines = [header_line]
    if single_line_excerpt:
        entry_lines.append(f"  > {single_line_excerpt}")
    entry_lines.extend(media_links)

    return {
        "message": msg,
        "message_id": norm_msg_id,
        "day_key": day_key,
        "time_str": time_str,
        "timestamp_ms": timestamp_ms,
        "local_dt": local_dt,
        "outbound": outbound,
        "subject": subject,
        "counterparty": counterparty,
        "body": clean_body,
        "media_links": media_links,
        "daily_entry": "\n".join(entry_lines),
    }


def sort_daily_note_files(file_paths: Set[str]) -> None:
    """Chronologically sorts entries in modified Daily Note files without touching unmodified notes."""
    for file_path in sorted(file_paths):
        if not os.path.isfile(file_path):
            continue
        with open(file_path, "r", encoding="utf-8") as f:
            lines = f.readlines()

        header: List[str] = []
        entries: List[str] = []
        current_entry: List[str] = []
        in_header = True

        for line in lines:
            if in_header:
                header.append(line)
                if line.startswith("# Daily Log:"):
                    in_header = False
            else:
                if line.startswith("- **["):
                    if current_entry:
                        entries.append("".join(current_entry))
                        current_entry = []
                    current_entry.append(line)
                elif current_entry:
                    current_entry.append(line)

        if current_entry:
            entries.append("".join(current_entry))

        seen: Set[str] = set()
        unique_entries: List[str] = []
        for entry in entries:
            norm = entry.strip()
            if norm not in seen:
                seen.add(norm)
                unique_entries.append(entry)

        def _entry_time(entry_text: str) -> datetime:
            try:
                t_str = entry_text.split("**[", 1)[1].split("]", 1)[0]
                return datetime.strptime(t_str, "%I:%M %p")
            except Exception:
                return datetime.min

        unique_entries.sort(key=_entry_time)

        with open(file_path, "w", encoding="utf-8") as f:
            for h in header:
                f.write(h)
            if header and not header[-1].endswith("\n\n"):
                f.write("\n")
            for entry in unique_entries:
                f.write(entry)
                if not entry.endswith("\n"):
                    f.write("\n")


def load_email_manifest(manifest_path: str) -> Dict[str, dict]:
    if manifest_path and os.path.exists(manifest_path):
        try:
            with open(manifest_path, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    data.setdefault("folders", {})
                    data.setdefault("message_ids", {})
                    return data
        except Exception:
            pass
    return {"folders": {}, "message_ids": {}}


def save_email_manifest(manifest_path: str, manifest: Dict[str, dict]) -> None:
    if not manifest_path:
        return
    os.makedirs(os.path.dirname(os.path.abspath(manifest_path)), exist_ok=True)
    tmp_path = f"{manifest_path}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2, sort_keys=True)
    os.replace(tmp_path, manifest_path)


def _build_md5_cache(media_dir: str) -> Dict[str, str]:
    cache: Dict[str, str] = {}
    if not os.path.isdir(media_dir):
        return cache
    for fname in os.listdir(media_dir):
        if fname.startswith("."):
            continue
        fpath = os.path.join(media_dir, fname)
        if os.path.isfile(fpath):
            try:
                h = hashlib.md5()
                with open(fpath, "rb") as f:
                    for chunk in iter(lambda: f.read(65536), b""):
                        h.update(chunk)
                cache[h.hexdigest()] = fname
            except Exception:
                pass
    return cache


def discover_default_folders(conn) -> Tuple[List[str], Set[str]]:
    """
    Auto-discovers INBOX plus any Sent mailbox (via RFC-6154 \\Sent flag or common names).
    Returns (ordered_folders, sent_folder_names).
    """
    folders: List[str] = ["INBOX"]
    sent_folders: Set[str] = set()
    try:
        typ, raw_list = conn.list()
        if typ == "OK" and raw_list:
            for item in raw_list:
                if not item:
                    continue
                line = item.decode("utf-8", errors="replace") if isinstance(item, bytes) else str(item)
                m = IMAP_LIST_RE.match(line.strip())
                if not m:
                    continue
                flags = m.group("flags")
                name = m.group("name").strip().strip('"')
                flags_lower = flags.lower()
                name_lower = name.lower()
                if "\\noselect" in flags_lower:
                    continue
                is_sent = (
                    "\\sent" in flags_lower
                    or name_lower in ("sent", "sent items", "sent messages", "inbox.sent", "[gmail]/sent mail")
                )
                if is_sent:
                    sent_folders.add(name)
                    if name not in folders:
                        folders.append(name)
    except Exception:
        pass
    return folders, sent_folders


def _quote_imap_folder(folder: str) -> str:
    clean = folder.strip()
    if " " in clean and not (clean.startswith('"') and clean.endswith('"')):
        return f'"{clean}"'
    return clean


def _sanitize_slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", text.strip()).strip("_") or "default"


def authenticate_imap_account(conn, acct: Dict[str, object]) -> None:
    """Authenticates an IMAP connection via SASL XOAUTH2 (OAuth2) or standard password login."""
    user = str(acct["user"])
    auth_mode = str(acct.get("auth") or ("oauth2" if acct.get("token_file") else "password")).strip().lower()
    if auth_mode == "oauth2" or acct.get("token_file"):
        from core.wizards.oauth_flow import authenticate_imap_xoauth2

        token_file = str(acct.get("token_file") or "").strip()
        if not token_file:
            raise ValueError(f"OAuth2 account '{user}' is missing token_file.")
        authenticate_imap_xoauth2(conn, user, token_file)
    else:
        conn.login(user, str(acct.get("password") or ""))


def test_imap_connections(
    accounts: List[Dict[str, object]],
    imap_factory: Optional[Callable[[str, int], object]] = None,
) -> int:
    """Verifies login and lists discovered folders + message counts for each configured account."""
    if not accounts:
        print("[INFO] No IMAP accounts configured in environment / .env.")
        return 1
    factory = imap_factory or (lambda host, port: imaplib.IMAP4_SSL(host, port))
    failures = 0
    for acct in accounts:
        host = str(acct["host"])
        port = int(acct.get("port") or 993)
        user = str(acct["user"])
        print(f"[TEST] Connecting to {host}:{port} as {user}...")
        try:
            conn = factory(host, port)
            authenticate_imap_account(conn, acct)
            auto_folders, sent_set = discover_default_folders(conn)
            target_folders = list(acct.get("folders") or auto_folders)
            for folder in target_folders:
                typ, data = conn.select(_quote_imap_folder(folder), readonly=True)
                if typ == "OK":
                    cnt = data[0].decode() if data and isinstance(data[0], bytes) else str(data[0])
                    role = " (Sent)" if folder in sent_set else ""
                    print(f"  [OK] Folder '{folder}'{role}: {cnt} messages")
                else:
                    print(f"  [WARN] Could not select folder '{folder}': {data}")
            conn.logout()
        except Exception as exc:
            print(f"  [ERROR] Connection failed for {user}@{host}: {exc}")
            failures += 1
    return 0 if failures == 0 else 1


def ingest_emails(
    accounts: Optional[List[Dict[str, object]]] = None,
    notes_dir: str = "conversations/daily_notes",
    media_dir: str = "conversations/media",
    manifest_path: str = "conversations/.processed_email_manifest.json",
    archive_raw: bool = False,
    archive_dir: str = "conversations/email_archive",
    include_bulk: bool = False,
    since_date: Optional[str] = None,
    max_messages: int = 0,
    dry_run: bool = False,
    allowlist_terms: Optional[Tuple[str, ...]] = None,
    blocklist_terms: Optional[Tuple[str, ...]] = None,
    imap_factory: Optional[Callable[[str, int], object]] = None,
) -> Dict[str, int]:
    """
    Polls configured IMAP accounts incrementally, optionally saves verbatim .eml files,
    interleaves clean email timelines into Daily Notes, and updates the manifest atomically.
    """
    if accounts is None:
        accounts = load_accounts_from_env()

    summary = {
        "accounts": len(accounts),
        "fetched": 0,
        "archived_raw": 0,
        "ingested": 0,
        "filtered_bulk": 0,
        "skipped_duplicate": 0,
        "errors": 0,
    }

    if not accounts:
        return summary

    factory = imap_factory or (lambda host, port: imaplib.IMAP4_SSL(host, port))
    manifest = load_email_manifest(manifest_path)
    folders_state: Dict[str, dict] = manifest.setdefault("folders", {})
    seen_message_ids: Dict[str, str] = manifest.setdefault("message_ids", {})

    since_dt: Optional[datetime] = None
    imap_since_str: Optional[str] = None
    if since_date:
        since_dt = datetime.strptime(since_date, "%Y-%m-%d")
        imap_since_str = since_dt.strftime("%d-%b-%Y")

    md5_cache = _build_md5_cache(media_dir) if not dry_run else {}
    buffer = defaultdict(list)
    touched_days: Set[str] = set()

    if not dry_run:
        os.makedirs(notes_dir, exist_ok=True)

    for acct in accounts:
        host = str(acct["host"])
        port = int(acct.get("port") or 993)
        user = str(acct["user"])
        acct_slug = _sanitize_slug(str(acct.get("name") or user))

        conn = None
        try:
            conn = factory(host, port)
            authenticate_imap_account(conn, acct)
            auto_folders, sent_folders = discover_default_folders(conn)
            target_folders = list(acct.get("folders") or auto_folders)

            for folder in target_folders:
                is_sent_folder = (
                    folder in sent_folders
                    or "sent" in folder.lower()
                )
                typ, _ = conn.select(_quote_imap_folder(folder), readonly=True)
                if typ != "OK":
                    continue

                _, uv_data = conn.response("UIDVALIDITY")
                uidvalidity = ""
                if uv_data and uv_data[0] is not None:
                    uidvalidity = (
                        uv_data[0].decode("utf-8", errors="ignore")
                        if isinstance(uv_data[0], bytes)
                        else str(uv_data[0])
                    ).strip()

                state_key = f"{user}@{host}::{folder}"
                prev_state = folders_state.get(state_key, {})
                last_uid = int(prev_state.get("last_uid") or 0)
                if prev_state.get("uidvalidity") and uidvalidity and prev_state["uidvalidity"] != uidvalidity:
                    # Mailbox recreated or migrated — reset UID cursor while Message-ID map prevents duplicates
                    last_uid = 0

                if imap_since_str and last_uid > 0:
                    typ, search_data = conn.uid("SEARCH", None, f"(UID {last_uid + 1}:* SINCE {imap_since_str})")
                elif imap_since_str:
                    typ, search_data = conn.uid("SEARCH", None, f"(SINCE {imap_since_str})")
                elif last_uid > 0:
                    typ, search_data = conn.uid("SEARCH", "UID", f"{last_uid + 1}:*")
                else:
                    typ, search_data = conn.uid("SEARCH", None, "ALL")

                if typ != "OK" or not search_data or not search_data[0]:
                    continue

                raw_uids = (
                    search_data[0].decode("utf-8", errors="ignore")
                    if isinstance(search_data[0], bytes)
                    else str(search_data[0])
                ).split()
                uids = sorted(int(u) for u in raw_uids if u.isdigit() and int(u) > last_uid)
                if max_messages > 0:
                    uids = uids[:max_messages]

                max_processed_uid = last_uid
                folder_slug = _sanitize_slug(folder)

                for uid_val in uids:
                    ftyp, fdata = conn.uid("FETCH", str(uid_val), "(RFC822)")
                    if ftyp != "OK" or not fdata:
                        continue
                    raw_msg_bytes: Optional[bytes] = None
                    for piece in fdata:
                        if isinstance(piece, tuple) and len(piece) >= 2 and isinstance(piece[1], (bytes, bytearray)):
                            raw_msg_bytes = bytes(piece[1])
                            break
                    if not raw_msg_bytes:
                        continue

                    summary["fetched"] += 1

                    # Parse once (without saving attachments yet until we know it passes dedup & bulk filter)
                    preview = parse_email_bytes(
                        raw_msg_bytes,
                        account_user=user,
                        media_dir=media_dir,
                        notes_dir=notes_dir,
                        md5_cache=md5_cache,
                        is_sent_folder=is_sent_folder,
                        save_attachments=False,
                    )

                    if since_dt and preview["local_dt"].replace(tzinfo=None) < since_dt:
                        max_processed_uid = max(max_processed_uid, uid_val)
                        continue

                    msg_id = str(preview["message_id"])
                    msg_hash8 = hashlib.sha256(msg_id.encode("utf-8", errors="ignore")).hexdigest()[:8]

                    # 1. Zero-Loss Raw .eml Vault Archival (saves ALL fetched mail, including bulk!)
                    if archive_raw and not dry_run:
                        dest_folder_dir = os.path.join(archive_dir, acct_slug, folder_slug)
                        os.makedirs(dest_folder_dir, exist_ok=True)
                        stamp = preview["local_dt"].strftime("%Y%m%d-%H%M%S")
                        eml_name = f"{stamp}_uid{uid_val}_{msg_hash8}.eml"
                        eml_path = os.path.join(dest_folder_dir, eml_name)
                        if not os.path.exists(eml_path):
                            with open(eml_path, "wb") as f_eml:
                                f_eml.write(raw_msg_bytes)
                        summary["archived_raw"] += 1
                    elif archive_raw and dry_run:
                        summary["archived_raw"] += 1

                    # 2. Cross-mailbox / cross-migration Message-ID deduplication
                    if msg_id in seen_message_ids:
                        summary["skipped_duplicate"] += 1
                        max_processed_uid = max(max_processed_uid, uid_val)
                        continue

                    # 3. Bulk / Newsletter noise filter for Daily Notes
                    if not include_bulk and is_bulk_or_newsletter(
                        preview["message"],
                        account_user=user,
                        is_sent_folder=is_sent_folder,
                        allowlist_terms=allowlist_terms,
                        blocklist_terms=blocklist_terms,
                    ):
                        summary["filtered_bulk"] += 1
                        seen_message_ids[msg_id] = f"filtered:{preview['day_key']}"
                        max_processed_uid = max(max_processed_uid, uid_val)
                        continue

                    # 4. Re-parse with attachment persistence enabled (when not dry_run)
                    parsed = parse_email_bytes(
                        raw_msg_bytes,
                        account_user=user,
                        media_dir=media_dir,
                        notes_dir=notes_dir,
                        md5_cache=md5_cache,
                        is_sent_folder=is_sent_folder,
                        save_attachments=(not dry_run),
                    )

                    day_key = str(parsed["day_key"])
                    if not dry_run:
                        buffer[day_key].append(
                            {
                                "timestamp_ms": parsed["timestamp_ms"],
                                "content": parsed["daily_entry"],
                            }
                        )
                        touched_days.add(os.path.join(notes_dir, f"{day_key}.md"))
                        seen_message_ids[msg_id] = day_key

                    summary["ingested"] += 1
                    max_processed_uid = max(max_processed_uid, uid_val)

                if not dry_run and max_processed_uid > last_uid:
                    folders_state[state_key] = {
                        "uidvalidity": uidvalidity,
                        "last_uid": max_processed_uid,
                        "updated_at": datetime.now(timezone.utc).isoformat(),
                    }

                try:
                    conn.close()
                except Exception:
                    pass
        except Exception as exc:
            print(f"[ERROR] IMAP ingestion error for {user}@{host}: {exc}")
            summary["errors"] += 1
        finally:
            if conn is not None:
                try:
                    conn.logout()
                except Exception:
                    pass

    if not dry_run and buffer:
        append_to_daily_files(buffer, notes_dir)
        sort_daily_note_files(touched_days)

    if not dry_run and (summary["fetched"] > 0):
        save_email_manifest(manifest_path, manifest)

    return summary


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Poll standard IMAP mailboxes, archive raw .eml files, and weave emails into Daily Notes."
    )
    parser.add_argument("--notes-dir", default="conversations/daily_notes", help="Target Daily Notes directory.")
    parser.add_argument("--media-dir", default="conversations/media", help="Target attachment media directory.")
    parser.add_argument(
        "--manifest",
        default="conversations/.processed_email_manifest.json",
        help="Path to incremental IMAP UID and Message-ID manifest.",
    )
    parser.add_argument(
        "--archive-raw",
        action="store_true",
        default=os.environ.get("AIM_EMAIL_ARCHIVE_RAW", "").strip() in ("1", "true", "TRUE", "yes"),
        help="Save verbatim .eml copies of every fetched email into --archive-dir.",
    )
    parser.add_argument(
        "--archive-dir",
        default="conversations/email_archive",
        help="Destination directory for verbatim .eml archival.",
    )
    parser.add_argument("--include-bulk", action="store_true", help="Include newsletters/promotions in Daily Notes.")
    parser.add_argument("--since", default=None, help="Only ingest emails on or after YYYY-MM-DD.")
    parser.add_argument("--max-messages", type=int, default=0, help="Cap messages fetched per folder (0 = all).")
    parser.add_argument("--dry-run", action="store_true", help="Preview counts without modifying files.")
    parser.add_argument("--test-connection", action="store_true", help="Test IMAP login and folder discovery only.")
    parser.add_argument("--json-summary", action="store_true", help="Print machine-readable JSON summary line.")

    args = parser.parse_args()

    repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    env_map = load_dotenv_into_dict(os.path.join(repo_root, ".env"))
    env_map.update(os.environ)
    accounts = load_accounts_from_env(env_map)

    if not args.archive_raw and env_map.get("AIM_EMAIL_ARCHIVE_RAW", "").strip() in ("1", "true", "TRUE", "yes"):
        args.archive_raw = True

    allow_csv = _parse_csv_list(env_map.get("AIM_EMAIL_ALLOWLIST"))
    allow_terms = tuple(list(DEFAULT_LEAD_ALLOWLIST_TERMS) + (allow_csv or []))
    block_csv = _parse_csv_list(env_map.get("AIM_EMAIL_BLOCKLIST"))
    block_terms = tuple(block_csv) if block_csv else None

    if args.test_connection:
        return test_imap_connections(accounts)

    if not accounts:
        if args.json_summary:
            print(json.dumps({"accounts": 0, "fetched": 0, "archived_raw": 0, "ingested": 0}))
        else:
            print("[INFO] No IMAP accounts configured in .env (AIM_IMAP_*). Skipping email ingestion.")
        return 0

    summary = ingest_emails(
        accounts=accounts,
        notes_dir=args.notes_dir,
        media_dir=args.media_dir,
        manifest_path=args.manifest,
        archive_raw=args.archive_raw,
        archive_dir=args.archive_dir,
        include_bulk=args.include_bulk,
        since_date=args.since,
        max_messages=args.max_messages,
        dry_run=args.dry_run,
        allowlist_terms=allow_terms,
        blocklist_terms=block_terms,
    )

    if args.json_summary:
        print(json.dumps(summary))
    else:
        prefix = "[DRY-RUN] " if args.dry_run else ""
        print(
            f"{prefix}Email sync complete: accounts={summary['accounts']} "
            f"fetched={summary['fetched']} archived_raw={summary['archived_raw']} "
            f"ingested={summary['ingested']} filtered_bulk={summary['filtered_bulk']} "
            f"duplicates={summary['skipped_duplicate']} errors={summary['errors']}"
        )
    return 0 if summary["errors"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
