import argparse
import json
import os
import re
import sys
import traceback
from datetime import datetime, timezone

_REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from core.batch_diarize import (
    DEFAULT_CHUNK_SECONDS,
    DEFAULT_CPU_THREADS,
    MIN_CHUNK_AUDIO_SECONDS,
    SUPPORTED_AUDIO_EXTENSIONS,
    cleanup_stale_temp_wavs,
    compute_chunk_windows,
    extract_wav_chunk,
    get_audio_duration_seconds,
    get_wav_duration_seconds,
    release_memory,
    select_and_order_amr_files,
)

# Configuration
SOURCE_DIR = "TalkerACR/All"
PROPS_DIR = os.path.join(SOURCE_DIR, ".props")
OUTPUT_DIR = "conversations"
ERROR_LOG = "ingest_errors.log"


def setup_directories(output_dir=OUTPUT_DIR):
    if not os.path.exists(output_dir):
        os.makedirs(output_dir)


def format_bookmark_offset(offset_ms):
    """Formats a bookmark offset in milliseconds as MM:SS (or HH:MM:SS for >= 1 hour)."""
    try:
        total_sec = max(0, int(round(int(offset_ms) / 1000.0)))
    except (TypeError, ValueError):
        total_sec = 0
    hours, rem = divmod(total_sec, 3600)
    minutes, seconds = divmod(rem, 60)
    if hours > 0:
        return f"{hours:02d}:{minutes:02d}:{seconds:02d}"
    return f"{minutes:02d}:{seconds:02d}"


def _sanitize_attachment_rel(raw_attachment):
    """Validates a Schema v2.1 relative bookmark attachment path (rejects traversal/absolute paths)."""
    raw = str(raw_attachment or "").strip().replace("\\", "/")
    if not raw or raw.startswith("/") or ".." in raw.split("/"):
        return ""
    return raw


def format_location(raw_location):
    """
    Validates and formats a Schema v2.1 RecordingLocation dict:
    {"lat": 27.9506, "lon": -82.4572, "accuracy_m": 12.5, "label": "Tampa, FL"}.
    Returns None when absent or out of valid WGS84 bounds.
    """
    if not isinstance(raw_location, dict):
        return None
    try:
        lat = float(raw_location["lat"])
        lon = float(raw_location["lon"])
    except (KeyError, TypeError, ValueError):
        return None
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
        return None

    acc_raw = raw_location.get("accuracy_m")
    accuracy_m = None
    if acc_raw is not None:
        try:
            acc_val = float(acc_raw)
            if acc_val >= 0:
                accuracy_m = acc_val
        except (TypeError, ValueError):
            pass

    label = " ".join(str(raw_location.get("label") or "").split())
    coords = f"{lat:.4f}, {lon:.4f}"
    if accuracy_m is not None:
        coords_with_acc = f"{coords} ±{int(round(accuracy_m))}m"
    else:
        coords_with_acc = coords

    display = f"{label} ({coords_with_acc})" if label else coords_with_acc
    return {
        "lat": lat,
        "lon": lon,
        "accuracy_m": accuracy_m,
        "label": label,
        "coords": f"{lat:.6f},{lon:.6f}",
        "display": display,
    }


def normalize_bookmarks(raw_bookmarks):
    """Normalizes and chronologically sorts Schema v2 / v2.1 sidecar bookmarks."""
    cleaned = []
    if not isinstance(raw_bookmarks, list):
        return cleaned
    for item in raw_bookmarks:
        if not isinstance(item, dict):
            continue
        label = " ".join(str(item.get("label") or "").split())
        if not label:
            continue
        try:
            offset_ms = max(0, int(item.get("offset_ms", 0)))
        except (TypeError, ValueError):
            offset_ms = 0
        cleaned.append(
            {
                "offset_ms": offset_ms,
                "label": label,
                "created_at_iso": str(item.get("created_at_iso") or "").strip(),
                "attachment": _sanitize_attachment_rel(item.get("attachment")),
            }
        )
    cleaned.sort(key=lambda b: b["offset_ms"])
    return cleaned


def _parse_iso_to_compact_date(iso_str):
    raw = str(iso_str or "").strip()
    if not raw:
        return None
    try:
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        dt_obj = datetime.fromisoformat(raw)
        if dt_obj.tzinfo is not None:
            dt_obj = dt_obj.astimezone()
        return dt_obj.strftime("%Y%m%d-%H%M%S")
    except Exception:
        return None


def _parse_filename_defaults(base_name):
    """Extracts platform, date, optional voip_app, and fallback contact from canonical filenames."""
    info = {"platform": "unknown", "date": "unknown", "voip_app": "", "contact_token": ""}
    # VoIP pattern: voip_<app>_<YYYYMMDD-HHMMSS>_<contact>
    m_voip = re.match(r"^voip_([a-zA-Z0-9-]+)_(\d{8}-\d{6})(?:_(.*))?$", base_name)
    if m_voip:
        info["platform"] = "voip"
        info["voip_app"] = m_voip.group(1)
        info["date"] = m_voip.group(2)
        info["contact_token"] = (m_voip.group(3) or "").lstrip("_")
        return info

    # Standard pattern: <platform>_<YYYYMMDD-HHMMSS>_<contact>
    m_std = re.match(r"^([a-zA-Z0-9-]+)_(\d{8}-\d{6})(?:_(.*))?$", base_name)
    if m_std:
        info["platform"] = m_std.group(1)
        info["date"] = m_std.group(2)
        info["contact_token"] = (m_std.group(3) or "").lstrip("_")
        return info

    parts = base_name.split("_")
    if len(parts) >= 2:
        info["platform"] = parts[0]
        info["date"] = parts[1]
    return info


def get_metadata(amr_filename, props_dir=PROPS_DIR):
    """
    Finds and parses either A.I.M. Recorder Schema v2 `.props/<stem>.json` or
    legacy TalkerACR `.props/<stem>.json` sidecar metadata.
    """
    base_name = os.path.splitext(amr_filename)[0]
    json_path = os.path.join(props_dir, f"{base_name}.json")
    fn_info = _parse_filename_defaults(base_name)

    metadata = {
        "duration": "unknown",
        "callee": fn_info["contact_token"] or "unknown",
        "platform": fn_info["platform"],
        "date": fn_info["date"],
        "schema_version": "",
        "recorder": "talker-acr",
        "source_type": "memo" if fn_info["platform"] == "memo" else ("voip" if fn_info["platform"] == "voip" else "cellular"),
        "direction": "",
        "phone_number": "",
        "contact_name": "",
        "voip_app": fn_info["voip_app"],
        "codec": "",
        "location": None,
        "notes": "",
        "bookmarks": [],
    }

    if os.path.exists(json_path):
        try:
            with open(json_path, "r", encoding="utf-8") as f:
                props = json.load(f)

            if not isinstance(props, dict):
                return metadata

            # Duration (Schema v2 `duration_ms` or legacy TalkerACR `duration`)
            dur_raw = props.get("duration_ms") if props.get("duration_ms") is not None else props.get("duration")
            if dur_raw is not None:
                dur_ms = int(dur_raw)
                metadata["duration"] = f"{dur_ms / 1000:.2f}s"

            schema_ver = str(props.get("schema_version") or "").strip()
            if schema_ver:
                metadata["schema_version"] = schema_ver
            recorder = str(props.get("recorder") or "").strip()
            if recorder:
                metadata["recorder"] = recorder
            elif schema_ver.startswith("2"):
                metadata["recorder"] = "aim-recorder"

            src_type = str(props.get("source_type") or "").strip().lower()
            if src_type in ("cellular", "voip", "memo"):
                metadata["source_type"] = src_type
                if src_type == "memo":
                    metadata["platform"] = "memo"
                elif src_type == "voip" and metadata["platform"] in ("unknown", "phone"):
                    metadata["platform"] = "voip"

            direction = str(props.get("direction") or "").strip().lower()
            if not direction and isinstance(props.get("incoming"), bool):
                direction = "incoming" if props["incoming"] else "outgoing"
            metadata["direction"] = direction

            voip_app = str(props.get("voip_app") or "").strip()
            if voip_app:
                metadata["voip_app"] = voip_app

            codec = str(props.get("codec") or "").strip()
            if codec:
                metadata["codec"] = codec

            contact_name = str(props.get("contact_name") or props.get("name") or "").strip()
            phone_number = str(props.get("phone_number") or props.get("phone") or "").strip()
            legacy_callee = str(props.get("callee") or "").strip()
            metadata["contact_name"] = contact_name
            metadata["phone_number"] = phone_number

            if contact_name and phone_number and contact_name != phone_number:
                metadata["callee"] = f"{contact_name} ({phone_number})"
            elif contact_name:
                metadata["callee"] = contact_name
            elif phone_number:
                metadata["callee"] = phone_number
            elif legacy_callee:
                metadata["callee"] = legacy_callee

            if metadata["date"] in ("unknown", "") and props.get("started_at_iso"):
                parsed_date = _parse_iso_to_compact_date(props.get("started_at_iso"))
                if parsed_date:
                    metadata["date"] = parsed_date

            metadata["location"] = format_location(props.get("location"))
            metadata["notes"] = " ".join(str(props.get("notes") or "").split())
            metadata["bookmarks"] = normalize_bookmarks(props.get("bookmarks"))
        except Exception as e:
            print(f"Warning: Could not parse metadata for {amr_filename}: {e}")

    return metadata


def format_obsidian_markdown(metadata, transcript):
    """Creates the Markdown string with YAML frontmatter (TalkerACR + Schema v2) for Obsidian."""
    source_type = (metadata.get("source_type") or "cellular").lower()
    recorder = (metadata.get("recorder") or "talker-acr").lower()

    if source_type == "memo":
        tags = ["voice-memo", recorder]
    elif source_type == "voip":
        tags = ["voip-call", recorder]
    else:
        tags = ["phone-call", recorder]

    callee_escaped = str(metadata.get("callee") or "unknown").replace('"', "'")
    md = "---\n"
    md += f"platform: {metadata.get('platform')}\n"
    md += f"date: {metadata.get('date')}\n"
    md += f"contact: \"{callee_escaped}\"\n"
    md += f"duration: {metadata.get('duration')}\n"
    if metadata.get("schema_version") or recorder == "aim-recorder" or source_type in ("memo", "voip"):
        md += f"source_type: {source_type}\n"
        md += f"recorder: {recorder}\n"
        if metadata.get("direction"):
            md += f"direction: {metadata.get('direction')}\n"
        if metadata.get("voip_app"):
            md += f"voip_app: {metadata.get('voip_app')}\n"
        if metadata.get("codec"):
            md += f"codec: {metadata.get('codec')}\n"
    loc = metadata.get("location")
    if isinstance(loc, dict) and loc.get("display"):
        loc_escaped = str(loc["display"]).replace('"', "'")
        md += f"location: \"{loc_escaped}\"\n"
        if loc.get("coords"):
            md += f"location_coords: \"{loc['coords']}\"\n"
    md += f"tags: [{', '.join(tags)}]\n"
    md += "---\n\n"

    notes = (metadata.get("notes") or "").strip()
    if notes:
        md += f"## Notes\n\n{notes}\n\n"

    bookmarks = metadata.get("bookmarks") or []
    if bookmarks:
        md += "## Bookmarks\n\n"
        for bm in bookmarks:
            ts = format_bookmark_offset(bm.get("offset_ms", 0))
            att = (bm.get("attachment") or "").strip()
            att_suffix = f" (attachment: {att})" if att else ""
            md += f"- [{ts}] {bm.get('label', '')}{att_suffix}\n"
        md += "\n"

    md += "# Transcript\n\n"
    md += transcript
    return md


def log_error(filename, error_msg, error_log=ERROR_LOG):
    with open(error_log, "a", encoding="utf-8") as f:
        f.write(f"[{filename}] ERROR: {error_msg}\n")


def transcribe_audio_file(
    amr_path,
    wav_prefix,
    whisper_model,
    chunk_seconds=DEFAULT_CHUNK_SECONDS,
    extract_fn=extract_wav_chunk,
    duration_fn=get_audio_duration_seconds,
    wav_duration_fn=get_wav_duration_seconds,
):
    """
    OOM-safe transcription for short and multi-hour TalkerACR recordings.
    Short calls (<= chunk_seconds) transcribe directly with zero ffmpeg overhead.
    Long calls (> chunk_seconds) are split into sequential 16kHz mono WAV chunks,
    transcribed with offset timestamps, and cleaned up with gc + malloc_trim(0)
    between chunks so peak RSS stays bounded on WSL2.
    """
    duration_sec = duration_fn(amr_path)
    windows = compute_chunk_windows(duration_sec, chunk_seconds=chunk_seconds)

    if len(windows) == 1:
        try:
            segments, _ = whisper_model.transcribe(amr_path, beam_size=5)
            lines = [f"[{seg.start:.2f}s -> {seg.end:.2f}s] {seg.text}\n" for seg in segments]
            del segments
            return "".join(lines)
        finally:
            release_memory()

    print(
        f"  -> Long call (~{duration_sec / 60:.1f} min): "
        f"processing in {len(windows)} OOM-safe chunks of {chunk_seconds}s"
    )
    transcript_lines = []

    for chunk_idx, (start_sec, length_sec) in enumerate(windows):
        chunk_wav = f"{wav_prefix}_temp_chunk_{chunk_idx}.wav"
        try:
            extract_fn(amr_path, chunk_wav, start_sec=start_sec, length_sec=length_sec)
            actual_chunk_sec = wav_duration_fn(chunk_wav)
            if actual_chunk_sec <= 0.0:
                print(
                    f"  -> Chunk {chunk_idx + 1}/{len(windows)} is empty "
                    "(0 frames at EOF); stopping chunk loop."
                )
                break
            if actual_chunk_sec < MIN_CHUNK_AUDIO_SECONDS:
                print(
                    f"  -> Chunk {chunk_idx + 1}/{len(windows)} too short "
                    f"({actual_chunk_sec:.2f}s); skipping."
                )
                if chunk_idx > 0:
                    break
                continue

            segments, _ = whisper_model.transcribe(chunk_wav, beam_size=5)
            for seg in segments:
                abs_start = start_sec + seg.start
                abs_end = start_sec + seg.end
                transcript_lines.append(f"[{abs_start:.2f}s -> {abs_end:.2f}s] {seg.text}\n")
            del segments
        finally:
            if os.path.exists(chunk_wav):
                try:
                    os.remove(chunk_wav)
                except OSError:
                    pass
            release_memory()

    return "".join(transcript_lines)


def process_all_files(
    source_dir=SOURCE_DIR,
    output_dir=OUTPUT_DIR,
    chunk_seconds=DEFAULT_CHUNK_SECONDS,
    cpu_threads=None,
    sort_by_size=True,
    error_log=ERROR_LOG,
):
    setup_directories(output_dir)
    props_dir = os.path.join(source_dir, ".props")

    if cpu_threads is None:
        cpu_threads = int(os.environ.get("AIM_WHISPER_CPU_THREADS", str(DEFAULT_CPU_THREADS)))

    if cpu_threads and cpu_threads > 0:
        os.environ.setdefault("OMP_NUM_THREADS", str(cpu_threads))
        os.environ.setdefault("MKL_NUM_THREADS", str(cpu_threads))

    cleaned = cleanup_stale_temp_wavs(source_dir)
    if cleaned:
        print(f"Cleaned up {cleaned} orphaned temp WAV file(s).")

    from faster_whisper import WhisperModel

    print(f"Loading Whisper Model (base, int8, cpu_threads={cpu_threads}, chunk_seconds={chunk_seconds})...")
    model = WhisperModel("base", device="cpu", compute_type="int8", cpu_threads=cpu_threads)

    amr_files = select_and_order_amr_files(source_dir, sort_by_size=sort_by_size)
    total_files = len(amr_files)
    print(f"Found {total_files} audio files (.amr/.m4a/.ogg/.flac) to process.")

    processed_count = 0
    skipped_count = 0
    error_count = 0

    for index, amr_file in enumerate(amr_files, 1):
        base_name = os.path.splitext(amr_file)[0]
        final_md_path = os.path.join(output_dir, f"{base_name}.md")
        tmp_md_path = os.path.join(output_dir, f"{base_name}.md.tmp")

        # 1. CRASH PROOF CHECK: Skip if already fully processed
        if os.path.exists(final_md_path):
            print(f"[{index}/{total_files}] Skipping {amr_file} - already processed.")
            skipped_count += 1
            continue

        print(f"[{index}/{total_files}] Transcribing {amr_file}...")

        try:
            # 2. Extract Metadata
            metadata = get_metadata(amr_file, props_dir=props_dir)

            # 3. Transcribe (OOM-safe chunked for long calls)
            amr_path = os.path.join(source_dir, amr_file)
            wav_prefix = os.path.join(source_dir, base_name)
            transcript_text = transcribe_audio_file(
                amr_path=amr_path,
                wav_prefix=wav_prefix,
                whisper_model=model,
                chunk_seconds=chunk_seconds,
            )

            # 4. Format Markdown
            markdown_content = format_obsidian_markdown(metadata, transcript_text)

            # 5. ATOMIC WRITE: Write to a .tmp file first
            with open(tmp_md_path, "w", encoding="utf-8") as f:
                f.write(markdown_content)

            # Rename .tmp to final .md file (atomic on most filesystems)
            os.replace(tmp_md_path, final_md_path)

            processed_count += 1
            print(f"  -> Saved to {final_md_path}")

        except Exception as e:
            error_msg = traceback.format_exc()
            print(f"  -> FAILED: {str(e)}")
            log_error(amr_file, error_msg, error_log=error_log)
            error_count += 1

            # Cleanup tmp file if it was created during a crash
            if os.path.exists(tmp_md_path):
                try:
                    os.remove(tmp_md_path)
                except OSError:
                    pass

    print("\n=== BATCH PROCESSING COMPLETE ===")
    print(f"Total processed newly: {processed_count}")
    print(f"Skipped (already done): {skipped_count}")
    print(f"Errors (see {error_log}): {error_count}")


def build_arg_parser():
    parser = argparse.ArgumentParser(
        description="OOM-safe batch draft transcription for TalkerACR & A.I.M. Recorder (.amr/.m4a/.ogg/.flac) recordings."
    )
    parser.add_argument("--source-dir", default=SOURCE_DIR, help="Directory containing audio files (.amr, .m4a, .ogg, .flac).")
    parser.add_argument("--output-dir", default=OUTPUT_DIR, help="Directory for output draft .md transcripts.")
    parser.add_argument(
        "--chunk-seconds",
        type=int,
        default=DEFAULT_CHUNK_SECONDS,
        help="Chunk duration in seconds for long calls (default: 600; 0 disables chunking).",
    )
    parser.add_argument(
        "--cpu-threads",
        type=int,
        default=None,
        help=f"CTranslate2/Whisper CPU thread cap (default: AIM_WHISPER_CPU_THREADS or {DEFAULT_CPU_THREADS}).",
    )
    parser.add_argument(
        "--no-sort-by-size",
        action="store_true",
        help="Disable smallest-first ordering (default processes smallest calls first).",
    )
    return parser


if __name__ == "__main__":
    args = build_arg_parser().parse_args()
    process_all_files(
        source_dir=args.source_dir,
        output_dir=args.output_dir,
        chunk_seconds=args.chunk_seconds,
        cpu_threads=args.cpu_threads,
        sort_by_size=not args.no_sort_by_size,
    )
