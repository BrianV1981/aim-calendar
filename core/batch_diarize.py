import os
import re
import gc
import glob
import wave
import ctypes
import argparse
import traceback
import subprocess

# Configuration defaults
SOURCE_DIR = "TalkerACR/All"
PROPS_DIR = os.path.join(SOURCE_DIR, ".props")
OUTPUT_DIR = "conversations_diarized"
ORIGINAL_MD_DIR = "conversations"
ERROR_LOG = "diarize_errors.log"
MODEL_SIZE = "large-v3"
DEFAULT_CHUNK_SECONDS = 600  # 10-minute chunks keep Pyannote + Whisper RAM bounded
DEFAULT_CPU_THREADS = 4      # Caps PyTorch / CTranslate2 per-thread memory arenas
AMR_BYTES_PER_SEC_ESTIMATE = 1600.0
MIN_CHUNK_AUDIO_SECONDS = 0.1
MIN_DIARIZE_CHUNK_SECONDS = 1.0

# RFC 4867 speech payload byte lengths per 20ms frame (excluding 1-byte TOC header)
_AMR_NB_FRAME_PAYLOAD_BYTES = {
    0: 12, 1: 13, 2: 15, 3: 17, 4: 19, 5: 20, 6: 26, 7: 31, 8: 5, 15: 0,
}
_AMR_WB_FRAME_PAYLOAD_BYTES = {
    0: 17, 1: 23, 2: 32, 3: 36, 4: 40, 5: 46, 6: 50, 7: 58, 8: 60, 9: 5, 15: 0,
}


def resolve_hf_token():
    """Resolves HF_TOKEN from environment or cached Hugging Face token file."""
    token = os.environ.get("HF_TOKEN", "").strip()
    if token:
        return token
    cached = os.path.expanduser("~/.cache/huggingface/token")
    if os.path.isfile(cached):
        try:
            with open(cached, "r", encoding="utf-8") as f:
                token = f.read().strip()
                if token:
                    return token
        except OSError:
            pass
    return None


def release_memory():
    """Actively reclaims Python/PyTorch objects and returns freed glibc pages to the OS."""
    gc.collect()
    try:
        libc = ctypes.CDLL("libc.so.6")
        libc.malloc_trim(0)
    except Exception:
        pass


def setup_directories(output_dir=OUTPUT_DIR):
    if not os.path.exists(output_dir):
        os.makedirs(output_dir)


def cleanup_stale_temp_wavs(source_dir=SOURCE_DIR):
    """Removes orphaned temporary WAV files left behind by interrupted/OOM runs."""
    removed = 0
    if not os.path.isdir(source_dir):
        return 0
    for pattern in ("*_temp.wav", "*_temp_chunk_*.wav"):
        for wav_file in glob.glob(os.path.join(source_dir, pattern)):
            try:
                os.remove(wav_file)
                removed += 1
            except OSError:
                pass
    return removed


def get_amr_exact_duration_seconds(audio_path):
    """
    Computes exact duration of raw RFC 4867 AMR-NB / AMR-WB files by counting
    20ms frames. Avoids ffprobe's ~3.23% headerless AMR bitrate overestimate.
    Returns None if the file is not a valid raw AMR stream.
    """
    try:
        with open(audio_path, "rb") as f:
            data = f.read()
    except OSError:
        return None

    if data.startswith(b"#!AMR-WB\n"):
        pos = 9
        table = _AMR_WB_FRAME_PAYLOAD_BYTES
    elif data.startswith(b"#!AMR\n"):
        pos = 6
        table = _AMR_NB_FRAME_PAYLOAD_BYTES
    else:
        return None

    total_len = len(data)
    frames = 0
    while pos < total_len:
        ft = (data[pos] >> 3) & 0x0F
        payload = table.get(ft)
        if payload is None:
            return None
        next_pos = pos + 1 + payload
        if next_pos > total_len:
            break
        frames += 1
        pos = next_pos

    return frames * 0.02


def get_wav_duration_seconds(wav_path):
    """Returns actual decoded audio duration of a WAV file (0.0 if empty/unreadable)."""
    if not wav_path or not os.path.isfile(wav_path):
        return 0.0
    try:
        with wave.open(wav_path, "rb") as wf:
            framerate = wf.getframerate()
            if framerate <= 0:
                return 0.0
            return wf.getnframes() / float(framerate)
    except (wave.Error, EOFError, OSError):
        return 0.0


def get_audio_duration_seconds(audio_path):
    """Measures exact AMR frame duration first, falling back to ffprobe and size estimate."""
    amr_dur = get_amr_exact_duration_seconds(audio_path)
    if amr_dur is not None:
        return amr_dur

    try:
        res = subprocess.run(
            [
                "ffprobe",
                "-v", "error",
                "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1",
                audio_path,
            ],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        if res.returncode == 0 and res.stdout.strip():
            val = float(res.stdout.strip())
            if val > 0:
                return val
    except Exception:
        pass

    try:
        return os.path.getsize(audio_path) / AMR_BYTES_PER_SEC_ESTIMATE
    except OSError:
        return 0.0


def compute_chunk_windows(duration_sec, chunk_seconds=DEFAULT_CHUNK_SECONDS):
    """
    Splits a long recording into sequential (start_sec, length_sec) windows.
    Returns [(0.0, None)] when chunking is disabled or the file fits in one chunk.
    """
    if not chunk_seconds or chunk_seconds <= 0 or duration_sec <= chunk_seconds:
        return [(0.0, None)]

    windows = []
    start = 0.0
    while start < duration_sec:
        length = min(float(chunk_seconds), duration_sec - start)
        if length <= 0.05:
            break
        windows.append((start, length))
        start += float(chunk_seconds)
    return windows or [(0.0, None)]


def select_and_order_amr_files(source_dir=SOURCE_DIR, sort_by_size=True):
    """Lists .amr files in source_dir, optionally ordered smallest-first."""
    if not os.path.isdir(source_dir):
        return []
    amr_files = [f for f in os.listdir(source_dir) if f.endswith(".amr")]
    if sort_by_size:
        amr_files.sort(key=lambda f: (os.path.getsize(os.path.join(source_dir, f)), f))
    else:
        amr_files.sort()
    return amr_files


def get_speaker_for_segment(segment, diarization):
    segment_start = segment.start
    segment_end = segment.end
    speaker_overlaps = {}

    try:
        annotation = diarization.speaker_diarization
    except AttributeError:
        annotation = diarization

    for turn, _, speaker in annotation.itertracks(yield_label=True):
        overlap_start = max(segment_start, turn.start)
        overlap_end = min(segment_end, turn.end)
        overlap_duration = overlap_end - overlap_start
        if overlap_duration > 0:
            speaker_overlaps[speaker] = speaker_overlaps.get(speaker, 0.0) + overlap_duration

    if not speaker_overlaps:
        return "Unknown"
    return max(speaker_overlaps, key=speaker_overlaps.get)


def format_diarized_markdown(existing_content, transcript_text):
    """Injects the diarized transcript and model metadata into existing Markdown frontmatter."""
    if existing_content:
        parts = existing_content.split("# Transcript")
        if len(parts) == 2:
            frontmatter = parts[0]
            if "model:" not in frontmatter:
                frontmatter = frontmatter.replace("---\n\n", "model: large-v3 + pyannote\n---\n\n")
            else:
                frontmatter = re.sub(r"model:.*", "model: large-v3 + pyannote", frontmatter)
            return frontmatter + "# Transcript\n\n" + transcript_text
        return existing_content + "\n\n# Transcript\n\n" + transcript_text
    return f"---\nmodel: large-v3 + pyannote\n---\n\n# Transcript\n\n{transcript_text}"


def extract_wav_chunk(amr_path, wav_path, start_sec=0.0, length_sec=None):
    """Extracts a 16kHz mono WAV (full file or bounded time window) via ffmpeg."""
    cmd = ["ffmpeg", "-y"]
    if start_sec > 0:
        cmd += ["-ss", f"{start_sec:.3f}"]
    cmd += ["-i", amr_path]
    if length_sec is not None:
        cmd += ["-t", f"{length_sec:.3f}"]
    cmd += ["-ar", "16000", "-ac", "1", wav_path, "-loglevel", "quiet"]
    subprocess.run(cmd, check=True)


def diarize_and_transcribe_file(
    amr_path,
    wav_prefix,
    pipeline,
    whisper_model,
    chunk_seconds=DEFAULT_CHUNK_SECONDS,
    extract_fn=extract_wav_chunk,
    duration_fn=get_audio_duration_seconds,
    wav_duration_fn=get_wav_duration_seconds,
):
    """
    Memory-bounded diarization & transcription. Long recordings are processed in
    sequential chunks of `chunk_seconds`, shifting timestamps by chunk offset and
    reclaiming memory between chunks so peak RSS stays bounded even on 2-hour calls.
    Empty or sub-minimum trailing WAV chunks are skipped cleanly to prevent
    torchcodec/pyannote crashes at EOF.
    """
    duration_sec = duration_fn(amr_path)
    windows = compute_chunk_windows(duration_sec, chunk_seconds=chunk_seconds)
    transcript_lines = []

    if len(windows) > 1:
        print(f"  -> Long call (~{duration_sec / 60:.1f} min): processing in {len(windows)} OOM-safe chunks of {chunk_seconds}s")

    for chunk_idx, (start_sec, length_sec) in enumerate(windows):
        chunk_wav = f"{wav_prefix}_temp_chunk_{chunk_idx}.wav"
        try:
            extract_fn(amr_path, chunk_wav, start_sec=start_sec, length_sec=length_sec)
            actual_chunk_sec = wav_duration_fn(chunk_wav)
            if actual_chunk_sec <= 0.0:
                print(f"  -> Chunk {chunk_idx + 1}/{len(windows)} is empty (0 frames at EOF); stopping chunk loop.")
                break
            if actual_chunk_sec < MIN_CHUNK_AUDIO_SECONDS:
                print(f"  -> Chunk {chunk_idx + 1}/{len(windows)} too short ({actual_chunk_sec:.2f}s); skipping.")
                if chunk_idx > 0:
                    break
                continue

            diarization = None
            if actual_chunk_sec >= MIN_DIARIZE_CHUNK_SECONDS:
                diarization = pipeline(chunk_wav)

            segments, _ = whisper_model.transcribe(
                chunk_wav,
                beam_size=5,
                vad_filter=True,
                vad_parameters=dict(min_silence_duration_ms=500),
            )
            for segment in segments:
                speaker = get_speaker_for_segment(segment, diarization) if diarization is not None else "Unknown"
                abs_start = start_sec + segment.start
                abs_end = start_sec + segment.end
                text = segment.text.strip()
                if text:
                    transcript_lines.append(f"[{speaker}] [{abs_start:.2f}s -> {abs_end:.2f}s] {text}\n")
            del diarization
            del segments
        finally:
            if os.path.exists(chunk_wav):
                try:
                    os.remove(chunk_wav)
                except OSError:
                    pass
            release_memory()

    return "".join(transcript_lines)


def log_error(filename, error_msg, error_log=ERROR_LOG):
    with open(error_log, "a", encoding="utf-8") as f:
        f.write(f"[{filename}] ERROR: {error_msg}\n")


def load_skip_list(skip_file):
    if not skip_file or not os.path.isfile(skip_file):
        return set()
    try:
        with open(skip_file, "r", encoding="utf-8") as f:
            return {line.strip() for line in f if line.strip() and not line.startswith("#")}
    except OSError:
        return set()


def process_all_files(
    source_dir=SOURCE_DIR,
    output_dir=OUTPUT_DIR,
    original_md_dir=ORIGINAL_MD_DIR,
    chunk_seconds=DEFAULT_CHUNK_SECONDS,
    cpu_threads=DEFAULT_CPU_THREADS,
    max_mb=0.0,
    sort_by_size=True,
    skip_file=None,
):
    hf_token = resolve_hf_token()
    if not hf_token:
        raise RuntimeError("HF_TOKEN environment variable (or ~/.cache/huggingface/token) is required for Pyannote diarization.")

    # Apply thread caps before PyTorch/CTranslate2 allocate per-thread memory arenas
    if cpu_threads and cpu_threads > 0:
        os.environ.setdefault("OMP_NUM_THREADS", str(cpu_threads))
        os.environ.setdefault("MKL_NUM_THREADS", str(cpu_threads))
        try:
            import torch
            torch.set_num_threads(cpu_threads)
            torch.set_num_interop_threads(1)
        except Exception:
            pass

    from faster_whisper import WhisperModel
    from pyannote.audio import Pipeline

    setup_directories(output_dir)
    stale_removed = cleanup_stale_temp_wavs(source_dir)
    if stale_removed:
        print(f"Cleaned up {stale_removed} stale temporary WAV file(s).")

    skip_set = load_skip_list(skip_file)
    if skip_set:
        print(f"Loaded {len(skip_set)} quarantined filename(s) from skip list.")

    print(f"Loading {MODEL_SIZE} Whisper model (cpu_threads={cpu_threads}, chunk_seconds={chunk_seconds})...")
    whisper_model = WhisperModel(MODEL_SIZE, device="cpu", compute_type="int8", cpu_threads=cpu_threads)

    print("Loading Pyannote Speaker Diarization model...")
    try:
        pipeline = Pipeline.from_pretrained(
            "pyannote/speaker-diarization-3.1",
            token=hf_token,
        )
    except Exception as e:
        print(f"Failed to load Pyannote: {e}")
        return

    amr_files = select_and_order_amr_files(source_dir, sort_by_size=sort_by_size)
    total_files = len(amr_files)
    print(f"Found {total_files} AMR files to process (sort_by_size={sort_by_size}).")

    processed_count = 0
    skipped_count = 0
    error_count = 0

    for index, amr_file in enumerate(amr_files, 1):
        base_name = os.path.splitext(amr_file)[0]
        final_md_path = os.path.join(output_dir, f"{base_name}.md")
        original_md_path = os.path.join(original_md_dir, f"{base_name}.md")
        tmp_md_path = os.path.join(output_dir, f"{base_name}.md.tmp")
        amr_path = os.path.join(source_dir, amr_file)
        wav_prefix = os.path.join(source_dir, base_name)

        if os.path.exists(final_md_path):
            skipped_count += 1
            continue

        if amr_file in skip_set:
            print(f"[{index}/{total_files}] Skipping {amr_file} - quarantined in skip list.")
            skipped_count += 1
            continue

        existing_content = ""
        is_golden = False
        if os.path.exists(original_md_path):
            with open(original_md_path, "r", encoding="utf-8") as f:
                existing_content = f.read()
            if "status: golden" in existing_content:
                is_golden = True

        if not is_golden:
            skipped_count += 1
            continue

        if max_mb and max_mb > 0:
            size_mb = os.path.getsize(amr_path) / (1024 * 1024)
            if size_mb > max_mb:
                print(f"[{index}/{total_files}] Deferring {amr_file} ({size_mb:.2f} MB > --max-mb {max_mb}).")
                skipped_count += 1
                continue

        size_kb = os.path.getsize(amr_path) / 1024.0
        print(f"[{index}/{total_files}] Diarizing and Transcribing {amr_file} ({size_kb:.1f} KB)...")

        try:
            transcript_text = diarize_and_transcribe_file(
                amr_path=amr_path,
                wav_prefix=wav_prefix,
                pipeline=pipeline,
                whisper_model=whisper_model,
                chunk_seconds=chunk_seconds,
            )
            markdown_content = format_diarized_markdown(existing_content, transcript_text)

            with open(tmp_md_path, "w", encoding="utf-8") as f:
                f.write(markdown_content)

            os.replace(tmp_md_path, final_md_path)
            processed_count += 1
            print(f"  -> Saved to {final_md_path}")

        except Exception as e:
            error_msg = traceback.format_exc()
            print(f"  -> FAILED: {str(e)}")
            log_error(amr_file, error_msg)
            error_count += 1
        finally:
            if os.path.exists(tmp_md_path):
                try:
                    os.remove(tmp_md_path)
                except OSError:
                    pass
            release_memory()

    print("\n=== BATCH PROCESSING COMPLETE ===")
    print(f"Total processed newly: {processed_count}")
    print(f"Skipped (already done / non-golden): {skipped_count}")
    print(f"Errors (see {ERROR_LOG}): {error_count}")


def parse_args():
    parser = argparse.ArgumentParser(description="OOM-safe batch speaker diarization and Whisper large-v3 transcription.")
    parser.add_argument("--source-dir", default=SOURCE_DIR, help="Directory containing TalkerACR .amr files.")
    parser.add_argument("--output-dir", default=OUTPUT_DIR, help="Directory for diarized Markdown output.")
    parser.add_argument("--original-md-dir", default=ORIGINAL_MD_DIR, help="Directory containing classified draft Markdown files.")
    parser.add_argument("--chunk-seconds", type=int, default=DEFAULT_CHUNK_SECONDS, help="Split calls longer than N seconds into OOM-safe chunks (0 disables).")
    parser.add_argument("--cpu-threads", type=int, default=DEFAULT_CPU_THREADS, help="CPU thread cap for Whisper/PyTorch memory safety.")
    parser.add_argument("--max-mb", type=float, default=0.0, help="Optional max AMR file size in MB (0 = process all with chunking).")
    parser.add_argument("--no-sort-by-size", action="store_true", help="Disable smallest-first ordering.")
    parser.add_argument("--skip-file", default=None, help="Optional file listing quarantined AMR filenames to skip.")
    return parser.parse_args()


if __name__ == "__main__":
    args = parse_args()
    process_all_files(
        source_dir=args.source_dir,
        output_dir=args.output_dir,
        original_md_dir=args.original_md_dir,
        chunk_seconds=args.chunk_seconds,
        cpu_threads=args.cpu_threads,
        max_mb=args.max_mb,
        sort_by_size=not args.no_sort_by_size,
        skip_file=args.skip_file,
    )
