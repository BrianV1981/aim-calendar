#!/usr/bin/env python3
"""
A.I.M. Calendar — Self-Hosted HTTP/Tailscale Delta Sync v1 Receiver (Issue #27)

Implements the locked A.I.M. Delta Sync v1 wire contract for direct incremental
pushes from Android (aim-mobile-backup / Ad-Free-SMS-Backup-Restore#24):
  - GET  /api/v1/health
  - POST /api/v1/delta  (streaming application/zip, 250MB guard -> HTTP 413)

Security & Durability Guarantees:
  - Constant-time auth supporting both `Authorization: Bearer <token>` (primary)
    and `Aim-Connect-Webhook-Secret: <token>` (compatibility).
  - Strict device-ID allowlisting (`AIM_ALLOWED_DEVICES`) + production isolation
    (`AIM_PROD_DEVICES`) so dev test phones NEVER touch production Daily Notes.
  - Streaming SHA-256 verification (64 KiB chunks), zip-slip + symlink rejection,
    `manifest.json` (schema_version "1.0") validation, `fsync` + atomic move into
    `conversations/delta_inbox/<device_id>/<bundle_id>.zip` BEFORE HTTP 200 ACK.
"""

import argparse
import hashlib
import hmac
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import urllib.parse
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Dict, Optional, Set, Tuple

try:
    import fcntl
except ImportError:  # pragma: no cover (non-POSIX fallback)
    fcntl = None

_INGEST_LOCK = threading.Lock()
PENDING_PIPELINE_FILENAME = ".pending_pipeline.json"
PENDING_PIPELINE_LOCK_FILENAME = ".pending_pipeline.lock"

_REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from core.batch_diarize import SUPPORTED_AUDIO_EXTENSIONS, is_supported_audio_file
from core.ingest_sms import parse_large_xml, sort_daily_notes

SERVICE_NAME = "aim-calendar-receiver"
CONTRACT_VERSION = "1.0"
DEFAULT_PORT = 8765
DEFAULT_MAX_BUNDLE_MB = 250
STREAM_CHUNK_BYTES = 65536

DEVICE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
BUNDLE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")


def load_dotenv(dotenv_path: str) -> Dict[str, str]:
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


def _parse_csv_set(raw: Optional[str]) -> Set[str]:
    if not raw:
        return set()
    return {item.strip() for item in raw.split(",") if item.strip()}


@dataclass
class ReceiverConfig:
    host: str = "0.0.0.0"
    port: int = DEFAULT_PORT
    token: str = ""
    inbox_dir: str = "conversations/delta_inbox"
    staging_dir: str = "conversations/delta_staging"
    notes_dir: str = "conversations/daily_notes"
    media_dir: str = "conversations/media"
    audio_dir: str = "TalkerACR/All"
    allowed_devices: Set[str] = field(default_factory=set)
    prod_devices: Set[str] = field(default_factory=set)
    max_bundle_bytes: int = DEFAULT_MAX_BUNDLE_MB * 1024 * 1024
    auto_ingest: bool = True
    cleanup_prod_staging: bool = True

    @classmethod
    def from_env(cls, env: Optional[Dict[str, str]] = None) -> "ReceiverConfig":
        if env is None:
            repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
            merged = load_dotenv(os.path.join(repo_root, ".env"))
            merged.update(os.environ)
            env = merged
        token = (env.get("AIM_DELTA_TOKEN") or env.get("AIM_CONNECT_WEBHOOK_SECRET") or "").strip()
        max_mb = int(env.get("AIM_MAX_BUNDLE_MB") or DEFAULT_MAX_BUNDLE_MB)
        return cls(
            host=(env.get("AIM_RECEIVER_HOST") or "0.0.0.0").strip(),
            port=int(env.get("AIM_RECEIVER_PORT") or DEFAULT_PORT),
            token=token,
            inbox_dir=(env.get("AIM_DELTA_INBOX_DIR") or "conversations/delta_inbox").strip(),
            staging_dir=(env.get("AIM_DELTA_STAGING_DIR") or "conversations/delta_staging").strip(),
            notes_dir=(env.get("AIM_NOTES_DIR") or "conversations/daily_notes").strip(),
            media_dir=(env.get("AIM_MEDIA_DIR") or "conversations/media").strip(),
            audio_dir=(env.get("LOCAL_AUDIO_DIR") or "TalkerACR/All").strip(),
            allowed_devices=_parse_csv_set(env.get("AIM_ALLOWED_DEVICES")),
            prod_devices=_parse_csv_set(env.get("AIM_PROD_DEVICES")),
            max_bundle_bytes=max_mb * 1024 * 1024,
            auto_ingest=(env.get("AIM_RECEIVER_AUTO_INGEST", "1").strip() not in ("0", "false", "FALSE", "no")),
            cleanup_prod_staging=(env.get("AIM_CLEANUP_PROD_STAGING", "1").strip() not in ("0", "false", "FALSE", "no")),
        )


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


class ReceiptStore:
    """Thread-safe atomic receipt ledger persisted in <inbox_dir>/.receiver_receipts.json."""

    def __init__(self, inbox_dir: str):
        self.inbox_dir = inbox_dir
        self.path = os.path.join(inbox_dir, ".receiver_receipts.json")
        self._lock = threading.Lock()
        self._data: Dict[str, dict] = self._load()

    def _load(self) -> Dict[str, dict]:
        if os.path.isfile(self.path):
            try:
                with open(self.path, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                    if isinstance(loaded, dict):
                        return loaded
            except Exception:
                pass
        return {}

    def _save_unlocked(self) -> None:
        os.makedirs(self.inbox_dir, exist_ok=True)
        tmp_path = f"{self.path}.tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(self._data, f, indent=2, sort_keys=True)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, self.path)
        _fsync_dir(self.inbox_dir)

    def get(self, device_id: str, bundle_id: str) -> Optional[dict]:
        key = f"{device_id}::{bundle_id}"
        with self._lock:
            val = self._data.get(key)
            return dict(val) if val else None

    def put(self, device_id: str, bundle_id: str, receipt: dict) -> None:
        key = f"{device_id}::{bundle_id}"
        with self._lock:
            self._data[key] = dict(receipt)
            self._save_unlocked()


def validate_zip_bundle(zip_path: str, expected_device: str, expected_bundle: str) -> Tuple[Optional[dict], Optional[Tuple[int, str, str]]]:
    """
    Validates ZIP integrity, zip-slip safety, symlink rejection, and manifest.json (schema_version 1.0).
    Returns (manifest_dict, None) on success or (None, (http_code, error_code, message)) on failure.
    """
    try:
        zf = zipfile.ZipFile(zip_path, "r")
    except (zipfile.BadZipFile, OSError) as exc:
        return None, (400, "invalid_zip", f"Corrupt or invalid ZIP archive: {exc}")

    with zf:
        has_manifest = False
        for info in zf.infolist():
            name = info.filename
            norm = name.replace("\\", "/")
            if norm.startswith("/") or re.match(r"^[A-Za-z]:", norm):
                return None, (400, "unsafe_zip_path", f"Absolute path rejected in ZIP: {name}")
            parts = [p for p in norm.split("/") if p]
            if any(p == ".." for p in parts):
                return None, (400, "unsafe_zip_path", f"Path traversal rejected in ZIP: {name}")
            # Reject symlinks encoded in UNIX external_attr
            mode = info.external_attr >> 16
            if stat.S_ISLNK(mode):
                return None, (400, "unsafe_zip_path", f"Symlink entry rejected in ZIP: {name}")
            if norm == "manifest.json":
                has_manifest = True

        if not has_manifest:
            return None, (400, "invalid_manifest", "Missing required manifest.json at ZIP root.")

        try:
            manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        except Exception as exc:
            return None, (400, "invalid_manifest", f"Malformed manifest.json: {exc}")

        if not isinstance(manifest, dict) or str(manifest.get("schema_version")) != CONTRACT_VERSION:
            return None, (400, "invalid_manifest", f"manifest.json must declare schema_version '{CONTRACT_VERSION}'.")

        m_dev = manifest.get("device_id")
        if m_dev and str(m_dev) != expected_device:
            return None, (400, "invalid_manifest", f"manifest.json device_id '{m_dev}' does not match X-AIM-Device-ID '{expected_device}'.")

        m_bundle = manifest.get("bundle_id")
        if m_bundle and str(m_bundle) != expected_bundle:
            return None, (400, "invalid_manifest", f"manifest.json bundle_id '{m_bundle}' does not match X-AIM-Bundle-ID '{expected_bundle}'.")

        return manifest, None


def record_pending_pipeline_activity(
    inbox_dir: str,
    *,
    device_id: str,
    bundle_id: str,
    sms_records: int,
    audio_files: int,
) -> Dict[str, object]:
    """
    Atomically increments pending downstream pipeline counters in
    `<inbox_dir>/.pending_pipeline.json` using an inter-process flock so
    `core/sync_daemon.sh` can safely consume and clear them without losing updates.
    """
    os.makedirs(inbox_dir, exist_ok=True)
    marker_path = os.path.join(inbox_dir, PENDING_PIPELINE_FILENAME)
    lock_path = os.path.join(inbox_dir, PENDING_PIPELINE_LOCK_FILENAME)

    with open(lock_path, "a+", encoding="utf-8") as lock_f:
        if fcntl is not None:
            fcntl.flock(lock_f.fileno(), fcntl.LOCK_EX)
        try:
            current: Dict[str, object] = {
                "sms_records": 0,
                "audio_files": 0,
                "bundles": 0,
            }
            if os.path.isfile(marker_path):
                try:
                    with open(marker_path, "r", encoding="utf-8") as mf:
                        loaded = json.load(mf)
                        if isinstance(loaded, dict):
                            current.update(loaded)
                except Exception:
                    pass

            current["sms_records"] = int(current.get("sms_records") or 0) + int(sms_records)
            current["audio_files"] = int(current.get("audio_files") or 0) + int(audio_files)
            current["bundles"] = int(current.get("bundles") or 0) + 1
            current["last_device_id"] = device_id
            current["last_bundle_id"] = bundle_id
            current["updated_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

            tmp_path = f"{marker_path}.tmp"
            with open(tmp_path, "w", encoding="utf-8") as tf:
                json.dump(current, tf, indent=2, sort_keys=True)
                tf.flush()
                os.fsync(tf.fileno())
            os.replace(tmp_path, marker_path)
            _fsync_dir(inbox_dir)
            return current
        finally:
            if fcntl is not None:
                fcntl.flock(lock_f.fileno(), fcntl.LOCK_UN)


def process_delta_bundle(zip_path: str, device_id: str, config: ReceiverConfig) -> Dict[str, object]:
    """
    Extracts and processes a verified delta bundle (serialized behind `_INGEST_LOCK`
    so multi-chunk burst uploads never race on Daily Notes or TalkerACR copies).
    - If `device_id` is in `config.prod_devices`, ingests SMS/MMS/Calls into production
      `config.notes_dir` + `config.media_dir`, copies TalkerACR / A.I.M. Recorder audio
      (`.amr`/`.m4a`/`.ogg`/`.flac`) + `.props/*.json` + `.props/media/*` into
      `config.audio_dir`, records pending pipeline counters for `sync_daemon.sh`,
      and optionally cleans up the extracted staging directory to avoid 2x disk usage.
    - Otherwise (dev/test devices), unpacks strictly into `config.staging_dir/<device_id>/`
      so development pushes never contaminate production Daily Notes or TalkerACR audio.
    """
    is_prod = device_id in config.prod_devices
    bundle_name = os.path.splitext(os.path.basename(zip_path))[0]
    extract_root = os.path.join(config.staging_dir, device_id, bundle_name)

    with _INGEST_LOCK:
        os.makedirs(extract_root, exist_ok=True)
        with zipfile.ZipFile(zip_path, "r") as zf:
            zf.extractall(extract_root)

        if not is_prod:
            return {
                "target": "staging",
                "device_id": device_id,
                "extract_root": extract_root,
                "xml_ingested": 0,
                "audio_copied": 0,
                "staging_cleaned": False,
            }

        xml_ingested = 0
        for rel_xml in ("sms/sms_delta.xml", "calls/calls_delta.xml"):
            xml_full = os.path.join(extract_root, rel_xml)
            if os.path.isfile(xml_full):
                xml_ingested += parse_large_xml(
                    xml_full,
                    output_dir=config.notes_dir,
                    media_dir=config.media_dir,
                    bundle_root=extract_root,
                )
        if xml_ingested > 0:
            sort_daily_notes(output_dir=config.notes_dir)

        audio_copied = 0
        src_audio_root = os.path.join(extract_root, "audio", "TalkerACR", "All")
        if os.path.isdir(src_audio_root):
            os.makedirs(config.audio_dir, exist_ok=True)
            for root_dir, _, files in os.walk(src_audio_root):
                rel_sub = os.path.relpath(root_dir, src_audio_root)
                dest_sub = config.audio_dir if rel_sub == "." else os.path.join(config.audio_dir, rel_sub)
                os.makedirs(dest_sub, exist_ok=True)
                for fname in files:
                    src_f = os.path.join(root_dir, fname)
                    dst_f = os.path.join(dest_sub, fname)
                    if not os.path.exists(dst_f):
                        shutil.copy2(src_f, dst_f)
                        if is_supported_audio_file(fname):
                            audio_copied += 1

        if xml_ingested > 0 or audio_copied > 0:
            record_pending_pipeline_activity(
                config.inbox_dir,
                device_id=device_id,
                bundle_id=bundle_name,
                sms_records=xml_ingested,
                audio_files=audio_copied,
            )

        staging_cleaned = False
        if config.cleanup_prod_staging and os.path.isdir(extract_root):
            shutil.rmtree(extract_root, ignore_errors=True)
            staging_cleaned = not os.path.exists(extract_root)

        return {
            "target": "production",
            "device_id": device_id,
            "extract_root": extract_root,
            "xml_ingested": xml_ingested,
            "audio_copied": audio_copied,
            "staging_cleaned": staging_cleaned,
        }


def _extract_auth_token(headers) -> str:
    auth = (headers.get("Authorization") or "").strip()
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    compat = (headers.get("Aim-Connect-Webhook-Secret") or "").strip()
    if compat:
        return compat
    return ""


ALLOWED_BUNDLE_EXTENSIONS = (".zip.aimenc", ".zip")


def _bundle_id_from_filename(file_name: str) -> Optional[str]:
    """Extracts bundle_id stem for allowed bundle extensions (.zip / .zip.aimenc), or None if unsupported."""
    for ext in ALLOWED_BUNDLE_EXTENSIONS:
        if file_name.endswith(ext) and len(file_name) > len(ext):
            return file_name[: -len(ext)]
    return None


def _is_safe_bundle_filename(file_name: str) -> bool:
    """Validates a bundle filename strictly against path traversal, hidden files, and unsupported extensions."""
    if not file_name or file_name.startswith("."):
        return False
    if "/" in file_name or "\\" in file_name or ".." in file_name or "\x00" in file_name:
        return False
    return _bundle_id_from_filename(file_name) is not None


class DeltaHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True

    def __init__(self, server_address, handler_cls, config: ReceiverConfig):
        self.config = config
        self.receipts = ReceiptStore(config.inbox_dir)
        super().__init__(server_address, handler_cls)


class DeltaReceiverHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format, *args):
        # Structured stderr logging without noisy default format during unit tests
        if os.environ.get("AIM_RECEIVER_VERBOSE", "0") == "1":
            sys.stderr.write(f"[RECEIVER] {self.address_string()} - {format % args}\n")

    def _drain_body_safely(self, max_drain_bytes: int = 4 * 1024 * 1024) -> None:
        """Drains a bounded unread request body before early error responses to avoid TCP RST / BrokenPipe on HTTP clients."""
        raw_cl = self.headers.get("Content-Length")
        if not raw_cl:
            return
        try:
            remaining = int(raw_cl)
        except ValueError:
            return
        if remaining <= 0 or remaining > max_drain_bytes:
            return
        while remaining > 0:
            chunk = self.rfile.read(min(STREAM_CHUNK_BYTES, remaining))
            if not chunk:
                break
            remaining -= len(chunk)

    def _send_json(self, status_code: int, payload: dict) -> None:
        raw = json.dumps(payload).encode("utf-8")
        self.close_connection = True
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(raw)
        self.wfile.flush()

    def _require_auth(self, *, drain_body: bool = False) -> bool:
        cfg: ReceiverConfig = self.server.config
        if not cfg.token:
            if drain_body:
                self._drain_body_safely()
            self._send_json(503, {"status": "error", "code": "server_unconfigured", "message": "AIM_DELTA_TOKEN is not configured."})
            return False
        supplied_token = _extract_auth_token(self.headers)
        if not supplied_token or not hmac.compare_digest(supplied_token, cfg.token):
            if drain_body:
                self._drain_body_safely()
            self._send_json(401, {"status": "error", "code": "unauthorized", "message": "Invalid or missing authentication token."})
            return False
        return True

    def _validate_device_id(self, device_id: str, *, source_label: str = "device_id") -> bool:
        cfg: ReceiverConfig = self.server.config
        if not device_id or not DEVICE_ID_RE.match(device_id):
            self._send_json(400, {"status": "error", "code": "invalid_device_id", "message": f"Missing or invalid {source_label}."})
            return False
        if cfg.allowed_devices and device_id not in cfg.allowed_devices:
            self._send_json(403, {"status": "error", "code": "device_not_allowed", "message": f"Device '{device_id}' is not in AIM_ALLOWED_DEVICES."})
            return False
        return True

    def _handle_list_bundles(self, query_string: str) -> None:
        if not self._require_auth():
            return
        qs = urllib.parse.parse_qs(query_string, keep_blank_values=False)
        device_id = (qs.get("device_id") or [""])[0].strip()
        if not self._validate_device_id(device_id, source_label="device_id query parameter"):
            return

        cfg: ReceiverConfig = self.server.config
        receipts: ReceiptStore = self.server.receipts
        device_dir = os.path.join(cfg.inbox_dir, device_id)
        bundles = []

        if os.path.isdir(device_dir):
            device_root = os.path.realpath(device_dir)
            for fname in sorted(os.listdir(device_dir)):
                if not _is_safe_bundle_filename(fname):
                    continue
                raw_path = os.path.join(device_dir, fname)
                if os.path.islink(raw_path):
                    continue
                real_path = os.path.realpath(raw_path)
                if not real_path.startswith(device_root + os.sep) or not os.path.isfile(real_path):
                    continue
                bundle_id = _bundle_id_from_filename(fname) or ""
                st = os.stat(real_path)
                receipt = receipts.get(device_id, bundle_id)
                sha256 = str((receipt or {}).get("sha256") or "")
                bundles.append(
                    {
                        "bundle_id": bundle_id,
                        "file_name": fname,
                        "size_bytes": int(st.st_size),
                        "sha256": sha256,
                        "modified_at_ms": int(round(st.st_mtime * 1000)),
                    }
                )

        self._send_json(
            200,
            {
                "status": "ok",
                "device_id": device_id,
                "bundles": bundles,
            },
        )

    def _handle_download_bundle(self, raw_remainder: str) -> None:
        if not self._require_auth():
            return

        parts = raw_remainder.split("/")
        if len(parts) != 2:
            self._send_json(400, {"status": "error", "code": "invalid_bundle_path", "message": "Expected /api/v1/bundles/<device_id>/<file_name>."})
            return

        device_id = urllib.parse.unquote(parts[0]).strip()
        file_name = urllib.parse.unquote(parts[1])
        if not self._validate_device_id(device_id, source_label="device_id path segment"):
            return

        if not _is_safe_bundle_filename(file_name):
            self._send_json(400, {"status": "error", "code": "invalid_file_name", "message": "Invalid bundle file_name or unsupported extension."})
            return

        cfg: ReceiverConfig = self.server.config
        receipts: ReceiptStore = self.server.receipts
        device_dir = os.path.join(cfg.inbox_dir, device_id)
        device_root = os.path.realpath(device_dir)
        raw_target = os.path.join(device_dir, file_name)

        if os.path.islink(raw_target):
            self._send_json(400, {"status": "error", "code": "invalid_file_name", "message": "Symlink bundle entries are rejected."})
            return

        real_target = os.path.realpath(raw_target)
        if not real_target.startswith(device_root + os.sep):
            self._send_json(400, {"status": "error", "code": "invalid_file_name", "message": "Resolved bundle path escapes device inbox."})
            return

        if not os.path.isfile(real_target):
            self._send_json(404, {"status": "error", "code": "bundle_not_found", "message": f"Bundle '{file_name}' not found for device '{device_id}'."})
            return

        size_bytes = os.path.getsize(real_target)
        content_type = "application/octet-stream" if file_name.endswith(".aimenc") else "application/zip"
        bundle_id = _bundle_id_from_filename(file_name) or ""
        receipt = receipts.get(device_id, bundle_id)
        sha256 = str((receipt or {}).get("sha256") or "").strip()

        self.close_connection = True
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(size_bytes))
        self.send_header("Connection", "close")
        if sha256:
            self.send_header("X-AIM-SHA256", sha256)
        self.end_headers()

        with open(real_target, "rb") as bf:
            while True:
                chunk = bf.read(STREAM_CHUNK_BYTES)
                if not chunk:
                    break
                self.wfile.write(chunk)
        self.wfile.flush()

    def do_GET(self):
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path
        if path == "/api/v1/health":
            self._send_json(
                200,
                {
                    "status": "ok",
                    "service": SERVICE_NAME,
                    "version": CONTRACT_VERSION,
                },
            )
            return
        if path == "/api/v1/bundles":
            self._handle_list_bundles(parsed.query)
            return
        if path.startswith("/api/v1/bundles/"):
            self._handle_download_bundle(path[len("/api/v1/bundles/"):])
            return
        self._send_json(404, {"status": "error", "code": "not_found", "message": f"Unknown path: {path}"})

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        if path != "/api/v1/delta":
            self._send_json(404, {"status": "error", "code": "not_found", "message": f"Unknown path: {path}"})
            return

        cfg: ReceiverConfig = self.server.config
        receipts: ReceiptStore = self.server.receipts

        # 1. Fail-closed Bearer / Compat Webhook Secret auth
        if not cfg.token:
            self._drain_body_safely()
            self._send_json(503, {"status": "error", "code": "server_unconfigured", "message": "AIM_DELTA_TOKEN is not configured."})
            return

        supplied_token = _extract_auth_token(self.headers)
        if not supplied_token or not hmac.compare_digest(supplied_token, cfg.token):
            self._drain_body_safely()
            self._send_json(401, {"status": "error", "code": "unauthorized", "message": "Invalid or missing authentication token."})
            return

        # 2. Validate required headers
        device_id = (self.headers.get("X-AIM-Device-ID") or "").strip()
        bundle_id = (self.headers.get("X-AIM-Bundle-ID") or "").strip()
        expected_sha = (self.headers.get("X-AIM-SHA256") or "").strip().lower()

        if not device_id or not DEVICE_ID_RE.match(device_id):
            self._drain_body_safely()
            self._send_json(400, {"status": "error", "code": "invalid_device_id", "message": "Missing or invalid X-AIM-Device-ID header."})
            return

        if cfg.allowed_devices and device_id not in cfg.allowed_devices:
            self._drain_body_safely()
            self._send_json(403, {"status": "error", "code": "device_not_allowed", "message": f"Device '{device_id}' is not in AIM_ALLOWED_DEVICES."})
            return

        if not bundle_id or not BUNDLE_ID_RE.match(bundle_id):
            self._drain_body_safely()
            self._send_json(400, {"status": "error", "code": "invalid_bundle_id", "message": "Missing or invalid X-AIM-Bundle-ID header."})
            return

        if not expected_sha or not SHA256_HEX_RE.match(expected_sha):
            self._drain_body_safely()
            self._send_json(400, {"status": "error", "code": "invalid_sha256", "message": "Missing or malformed 64-hex X-AIM-SHA256 header."})
            return

        # 3. Check Content-Length upfront before reading
        raw_cl = self.headers.get("Content-Length")
        if raw_cl is None:
            self._send_json(411, {"status": "error", "code": "length_required", "message": "Content-Length header is required."})
            return
        try:
            content_length = int(raw_cl)
        except ValueError:
            self._send_json(400, {"status": "error", "code": "invalid_content_length", "message": "Invalid Content-Length header."})
            return

        if content_length <= 0:
            self._send_json(400, {"status": "error", "code": "empty_body", "message": "Request body must not be empty."})
            return

        if content_length > cfg.max_bundle_bytes:
            self._drain_body_safely()
            self._send_json(
                413,
                {
                    "status": "error",
                    "code": "payload_too_large",
                    "max_bytes": cfg.max_bundle_bytes,
                    "received_content_length": content_length,
                },
            )
            return

        # 4. Idempotency check (drain body cleanly on duplicate so client socket closes cleanly)
        existing = receipts.get(device_id, bundle_id)
        if existing is not None:
            # Drain body up to content_length
            remaining = content_length
            while remaining > 0:
                chunk = self.rfile.read(min(STREAM_CHUNK_BYTES, remaining))
                if not chunk:
                    break
                remaining -= len(chunk)
            if existing.get("sha256") != expected_sha:
                self._send_json(
                    409,
                    {
                        "status": "error",
                        "code": "bundle_id_conflict",
                        "message": "Bundle ID already accepted with a different SHA-256.",
                        "bundle_id": bundle_id,
                    },
                )
                return
            dup_resp = dict(existing)
            dup_resp["duplicate"] = True
            self._send_json(200, dup_resp)
            return

        # 5. Stream body to temporary file on target filesystem while computing SHA-256
        device_dir = os.path.join(cfg.inbox_dir, device_id)
        os.makedirs(device_dir, exist_ok=True)
        final_path = os.path.join(device_dir, f"{bundle_id}.zip")

        tmp_fd, tmp_path = tempfile.mkstemp(prefix=f".{bundle_id}_", suffix=".tmp", dir=device_dir)
        hasher = hashlib.sha256()
        bytes_received = 0
        try:
            with os.fdopen(tmp_fd, "wb") as f_tmp:
                remaining = content_length
                while remaining > 0:
                    chunk = self.rfile.read(min(STREAM_CHUNK_BYTES, remaining))
                    if not chunk:
                        break
                    bytes_received += len(chunk)
                    if bytes_received > cfg.max_bundle_bytes:
                        raise OverflowError("payload_too_large")
                    hasher.update(chunk)
                    f_tmp.write(chunk)
                    remaining -= len(chunk)
                f_tmp.flush()
                os.fsync(f_tmp.fileno())

            if bytes_received != content_length:
                os.unlink(tmp_path)
                self._send_json(
                    400,
                    {
                        "status": "error",
                        "code": "truncated_upload",
                        "expected_bytes": content_length,
                        "bytes_received": bytes_received,
                    },
                )
                return

            actual_sha = hasher.hexdigest()
            if actual_sha != expected_sha:
                os.unlink(tmp_path)
                self._send_json(
                    400,
                    {
                        "status": "error",
                        "code": "sha256_mismatch",
                        "expected": expected_sha,
                        "actual": actual_sha,
                    },
                )
                return

            # 6. Validate ZIP structure, zip-slip safety, and manifest.json
            _, zip_err = validate_zip_bundle(tmp_path, expected_device=device_id, expected_bundle=bundle_id)
            if zip_err is not None:
                os.unlink(tmp_path)
                code_http, err_code, err_msg = zip_err
                self._send_json(code_http, {"status": "error", "code": err_code, "message": err_msg})
                return

            # 7. Two-phase durable commit: atomic move + directory fsync + receipt ledger
            os.replace(tmp_path, final_path)
            _fsync_dir(device_dir)

            received_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            receipt = {
                "status": "accepted",
                "bundle_id": bundle_id,
                "device_id": device_id,
                "sha256": actual_sha,
                "bytes_received": bytes_received,
                "duplicate": False,
                "received_at": received_at,
            }
            receipts.put(device_id, bundle_id, receipt)

        except OverflowError:
            if os.path.exists(tmp_path):
                os.unlink(tmp_path)
            self._send_json(413, {"status": "error", "code": "payload_too_large", "max_bytes": cfg.max_bundle_bytes})
            return
        except Exception as exc:
            if os.path.exists(tmp_path):
                try:
                    os.unlink(tmp_path)
                except Exception:
                    pass
            self._send_json(500, {"status": "error", "code": "storage_error", "message": str(exc)})
            return

        # 8. Return HTTP 200 ACK immediately before optional async extraction/ingestion
        self._send_json(200, receipt)

        if cfg.auto_ingest:
            worker = threading.Thread(
                target=self._run_async_ingest,
                args=(final_path, device_id, cfg),
                daemon=True,
            )
            worker.start()

    @staticmethod
    def _run_async_ingest(zip_path: str, device_id: str, cfg: ReceiverConfig) -> None:
        try:
            process_delta_bundle(zip_path, device_id, cfg)
        except Exception as exc:
            sys.stderr.write(f"[RECEIVER] Async ingest error for {zip_path}: {exc}\n")


def create_receiver_server(config: ReceiverConfig) -> DeltaHTTPServer:
    return DeltaHTTPServer((config.host, config.port), DeltaReceiverHandler, config)


def install_systemd_service() -> int:
    repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    python_bin = sys.executable
    systemd_dir = os.path.expanduser("~/.config/systemd/user")
    os.makedirs(systemd_dir, exist_ok=True)
    service_path = os.path.join(systemd_dir, "aim-receiver.service")
    unit_text = (
        "[Unit]\n"
        "Description=A.I.M. Calendar Delta Sync v1 Receiver (HTTP/Tailscale)\n"
        "After=network-online.target\n"
        "Wants=network-online.target\n\n"
        "[Service]\n"
        "Type=simple\n"
        f"WorkingDirectory={repo_root}\n"
        f"ExecStart={python_bin} {repo_root}/core/ingest_receiver.py\n"
        "Restart=on-failure\n"
        "RestartSec=5\n"
        "StandardOutput=journal\n"
        "StandardError=journal\n\n"
        "[Install]\n"
        "WantedBy=default.target\n"
    )
    with open(service_path, "w", encoding="utf-8") as f:
        f.write(unit_text)
    print(f"[*] Installed systemd user unit: {service_path}")
    if shutil.which("systemctl"):
        subprocess.run(["systemctl", "--user", "daemon-reload"], check=False)
        subprocess.run(["systemctl", "--user", "enable", "--now", "aim-receiver.service"], check=False)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="A.I.M. Calendar Delta Sync v1 HTTP/Tailscale Receiver")
    parser.add_argument("--host", default=None, help="Bind host (default: AIM_RECEIVER_HOST or 0.0.0.0)")
    parser.add_argument("--port", type=int, default=None, help="Bind port (default: AIM_RECEIVER_PORT or 8765)")
    parser.add_argument("--no-auto-ingest", action="store_true", help="Store verified ZIPs in delta_inbox only.")
    parser.add_argument("--install-systemd", action="store_true", help="Install & enable user systemd service.")
    args = parser.parse_args()

    if args.install_systemd:
        return install_systemd_service()

    cfg = ReceiverConfig.from_env()
    if args.host:
        cfg.host = args.host
    if args.port is not None:
        cfg.port = args.port
    if args.no_auto_ingest:
        cfg.auto_ingest = False

    if not cfg.token:
        print("[ERROR] AIM_DELTA_TOKEN (or AIM_CONNECT_WEBHOOK_SECRET) must be set in .env or environment.", file=sys.stderr)
        return 2

    server = create_receiver_server(cfg)
    print(
        f"[RECEIVER] Listening on http://{cfg.host}:{cfg.port} "
        f"(inbox={cfg.inbox_dir}, allowed_devices={sorted(cfg.allowed_devices) or ['*']}, "
        f"prod_devices={sorted(cfg.prod_devices)}, max_mb={cfg.max_bundle_bytes // (1024 * 1024)})"
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[RECEIVER] Shutting down cleanly.")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
