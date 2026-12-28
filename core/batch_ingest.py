import argparse
import json
import os
import sys
import traceback

_REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from core.batch_diarize import (
    DEFAULT_CHUNK_SECONDS,
    DEFAULT_CPU_THREADS,
    MIN_CHUNK_AUDIO_SECONDS,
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


def get_metadata(amr_filename, props_dir=PROPS_DIR):
    """Attempt to find and parse the TalkerACR .json props file."""
    base_name = os.path.splitext(amr_filename)[0]
    json_path = os.path.join(props_dir, f"{base_name}.json")

    metadata = {
        "duration": "unknown",
        "callee": "unknown",
        "platform": "unknown",
        "date": "unknown",
    }

    # Parse basic details from filename (e.g., facebook_20231230-172824_5_28.amr)
    parts = base_name.split("_")
    if len(parts) >= 2:
        metadata["platform"] = parts[0]
        metadata["date"] = parts[1]  # YYYYMMDD-HHMMSS

    if os.path.exists(json_path):
        try:
            with open(json_path, "r", encoding="utf-8") as f:
                props = json.load(f)
                if "duration" in props:
                    # duration is usually in ms
                    dur_ms = int(props["duration"])
                    metadata["duration"] = f"{dur_ms / 1000:.2f}s"
                if "callee" in props:
                    metadata["callee"] = props["callee"]
        except Exception as e:
            print(f"Warning: Could not parse metadata for {amr_filename}: {e}")

    return metadata


def format_obsidian_markdown(metadata, transcript):
    """Creates the Markdown string with YAML frontmatter for Obsidian."""
    md = "---\n"
    md += f"platform: {metadata.get('platform')}\n"
    md += f"date: {metadata.get('date')}\n"
    md += f"contact: \"{metadata.get('callee')}\"\n"
    md += f"duration: {metadata.get('duration')}\n"
    md += "tags: [phone-call, talker-acr]\n"
    md += "---\n\n"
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
    print(f"Found {total_files} AMR files to process.")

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
        description="OOM-safe batch draft transcription for TalkerACR .amr recordings."
    )
    parser.add_argument("--source-dir", default=SOURCE_DIR, help="Directory containing .amr files.")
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
