import os
import re
import gc
import sys
import glob
import time
import wave
import ctypes
import shutil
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
DEFAULT_OOM_SCORE_ADJ = 900  # Ensures Linux kills only the diarizer if RAM runs dry
DEFAULT_MIN_AVAILABLE_MB = 2500.0  # Host MemAvailable floor before starting next file
DEFAULT_MAX_RSS_MB = 3600.0  # Worker RSS ceiling triggering clean C++ arena recycle
DEFAULT_SUPERVISED_MAX_FILES = 20  # Recycle worker every N files in --supervised mode
DEFAULT_MEM_WAIT_SECONDS = 15.0
DEFAULT_MEM_WAIT_MAX_RETRIES = 20
DEFAULT_CGROUP_MEMORY_MAX = "4500M"
DEFAULT_CGROUP_SWAP_MAX = "256M"
EXIT_CODE_RECYCLE = 42       # Planned recycle so OS reclaims PyTorch/CTranslate2 arenas
EXIT_CODE_LOW_MEMORY = 43    # Host MemAvailable stayed below floor after retries
AMR_BYTES_PER_SEC_ESTIMATE = 1600.0
MIN_CHUNK_AUDIO_SECONDS = 0.1
MIN_DIARIZE_CHUNK_SECONDS = 1.0
SUPPORTED_AUDIO_EXTENSIONS = (".amr", ".m4a", ".ogg", ".flac")


def is_supported_audio_file(filename):
    """Returns True for supported TalkerACR / A.I.M. Recorder audio extensions."""
    return str(filename or "").lower().endswith(SUPPORTED_AUDIO_EXTENSIONS)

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


def apply_oom_victim_priority(score=DEFAULT_OOM_SCORE_ADJ, proc_path="/proc/self/oom_score_adj"):
    """
    Raises this process's Linux OOM score (0..1000) so that if the host runs out
    of memory, the kernel sacrifices ONLY this worker rather than tmux or sibling agents.
    Unprivileged users may always increase their own oom_score_adj.
    """
    if score is None:
        return False
    clamped = max(0, min(1000, int(score)))
    try:
        with open(proc_path, "w", encoding="utf-8") as f:
            f.write(str(clamped))
        return True
    except OSError:
        return False


def get_available_memory_mb(meminfo_path="/proc/meminfo"):
    """Returns host MemAvailable in MiB from /proc/meminfo, or None if unavailable."""
    try:
        with open(meminfo_path, "r", encoding="utf-8") as f:
            for line in f:
                if line.startswith("MemAvailable:"):
                    parts = line.split()
                    if len(parts) >= 2:
                        return int(parts[1]) / 1024.0
    except (OSError, ValueError):
        return None
    return None


def get_process_rss_mb(status_path="/proc/self/status"):
    """Returns current process VmRSS in MiB from /proc/self/status, or None if unavailable."""
    try:
        with open(status_path, "r", encoding="utf-8") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    parts = line.split()
                    if len(parts) >= 2:
                        return int(parts[1]) / 1024.0
    except (OSError, ValueError):
        return None
    return None


def wait_for_available_memory(
    min_available_mb=DEFAULT_MIN_AVAILABLE_MB,
    *,
    wait_seconds=DEFAULT_MEM_WAIT_SECONDS,
    max_retries=DEFAULT_MEM_WAIT_MAX_RETRIES,
    avail_fn=get_available_memory_mb,
    sleep_fn=time.sleep,
):
    """
    Pre-flight RAM gate before starting a file. If host MemAvailable is below
    `min_available_mb`, trims memory and backs off cleanly instead of triggering OOM.
    Returns True when safe to proceed, or False if memory stays below the floor.
    """
    if not min_available_mb or min_available_mb <= 0:
        return True

    for attempt in range(max(0, int(max_retries)) + 1):
        avail = avail_fn()
        if avail is None or avail >= min_available_mb:
            return True
        release_memory()
        if attempt >= max_retries:
            print(
                f"[OOM-GUARD] Host MemAvailable ({avail:.0f} MiB) stayed below "
                f"--min-available-mb ({min_available_mb:.0f} MiB) after {max_retries} wait(s); pausing worker cleanly."
            )
            return False
        print(
            f"[OOM-GUARD] Low host RAM ({avail:.0f} MiB < {min_available_mb:.0f} MiB); "
            f"backing off {wait_seconds:.0f}s ({attempt + 1}/{max_retries})..."
        )
        sleep_fn(wait_seconds)
    return False


def should_recycle_worker(
    processed_count,
    *,
    max_files=0,
    max_rss_mb=DEFAULT_MAX_RSS_MB,
    rss_fn=get_process_rss_mb,
):
    """
    Decides whether the worker should exit cleanly (EXIT_CODE_RECYCLE) so a fresh
    process can continue without PyTorch/CTranslate2 C++ heap fragmentation creep.
    Returns (should_recycle: bool, reason: str).
    """
    if max_files and max_files > 0 and processed_count >= max_files:
        return True, f"processed {processed_count} files (--max-files {max_files})"
    if max_rss_mb and max_rss_mb > 0:
        rss = rss_fn()
        if rss is not None and rss >= max_rss_mb:
            return True, f"worker RSS {rss:.0f} MiB >= --max-rss-mb {max_rss_mb:.0f} MiB"
    return False, ""


def build_worker_command(
    args,
    *,
    python_executable=None,
    script_path=None,
    systemd_run_path=None,
    max_files_per_worker=DEFAULT_SUPERVISED_MAX_FILES,
):
    """Builds the isolated worker command used by --supervised mode."""
    py = python_executable or sys.executable
    script = script_path or os.path.abspath(__file__)
    worker_cmd = [
        py,
        "-u",
        script,
        "--source-dir",
        args.source_dir,
        "--output-dir",
        args.output_dir,
        "--original-md-dir",
        args.original_md_dir,
        "--chunk-seconds",
        str(args.chunk_seconds),
        "--cpu-threads",
        str(args.cpu_threads),
        "--max-mb",
        str(args.max_mb),
        "--min-available-mb",
        str(args.min_available_mb),
        "--max-rss-mb",
        str(args.max_rss_mb),
        "--max-files",
        str(args.max_files if args.max_files > 0 else max_files_per_worker),
        "--oom-score-adj",
        str(args.oom_score_adj),
        "--mem-wait-seconds",
        str(args.mem_wait_seconds),
        "--mem-wait-max-retries",
        str(args.mem_wait_max_retries),
    ]
    if args.no_sort_by_size:
        worker_cmd.append("--no-sort-by-size")
    if args.skip_file:
        worker_cmd += ["--skip-file", args.skip_file]

    cgroup_mem = (getattr(args, "cgroup_memory_max", "") or "").strip()
    cgroup_swap = (getattr(args, "cgroup_swap_max", "") or "").strip()
    sd_run = systemd_run_path if systemd_run_path is not None else shutil.which("systemd-run")
    if cgroup_mem and cgroup_mem.lower() != "none" and sd_run:
        prefix = [sd_run, "--user", "--scope", "-p", f"MemoryMax={cgroup_mem}"]
        if cgroup_swap and cgroup_swap.lower() != "none":
            prefix += ["-p", f"MemorySwapMax={cgroup_swap}"]
        prefix.append("--")
        return prefix + worker_cmd
    return worker_cmd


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
    """Lists supported audio files (.amr, .m4a, .ogg) in source_dir, optionally ordered smallest-first."""
    if not os.path.isdir(source_dir):
        return []
    audio_files = [f for f in os.listdir(source_dir) if is_supported_audio_file(f)]
    if sort_by_size:
        audio_files.sort(key=lambda f: (os.path.getsize(os.path.join(source_dir, f)), f))
    else:
        audio_files.sort()
    return audio_files


select_and_order_audio_files = select_and_order_amr_files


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
    min_available_mb=DEFAULT_MIN_AVAILABLE_MB,
    max_rss_mb=DEFAULT_MAX_RSS_MB,
    max_files=0,
    oom_score_adj=DEFAULT_OOM_SCORE_ADJ,
    mem_wait_seconds=DEFAULT_MEM_WAIT_SECONDS,
    mem_wait_max_retries=DEFAULT_MEM_WAIT_MAX_RETRIES,
):
    if apply_oom_victim_priority(oom_score_adj):
        print(f"[OOM-GUARD] Set /proc/self/oom_score_adj={oom_score_adj} (host fleet protected).")

    if not wait_for_available_memory(
        min_available_mb,
        wait_seconds=mem_wait_seconds,
        max_retries=mem_wait_max_retries,
    ):
        return EXIT_CODE_LOW_MEMORY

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
        return 1

    amr_files = select_and_order_amr_files(source_dir, sort_by_size=sort_by_size)
    total_files = len(amr_files)
    print(f"Found {total_files} audio files (.amr/.m4a/.ogg/.flac) to process (sort_by_size={sort_by_size}).")

    processed_count = 0
    skipped_count = 0
    error_count = 0
    exit_code = 0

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

        if not wait_for_available_memory(
            min_available_mb,
            wait_seconds=mem_wait_seconds,
            max_retries=mem_wait_max_retries,
        ):
            exit_code = EXIT_CODE_LOW_MEMORY
            break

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
            rss_now = get_process_rss_mb()
            rss_tag = f" (RSS {rss_now:.0f} MiB)" if rss_now is not None else ""
            print(f"  -> Saved to {final_md_path}{rss_tag}")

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

        recycle, reason = should_recycle_worker(
            processed_count,
            max_files=max_files,
            max_rss_mb=max_rss_mb,
        )
        if recycle:
            print(f"[OOM-GUARD] Recycling worker cleanly ({reason}) so Linux reclaims C++ memory arenas.")
            exit_code = EXIT_CODE_RECYCLE
            break

    print("\n=== BATCH PROCESSING COMPLETE ===" if exit_code == 0 else "\n=== BATCH WORKER PAUSED / RECYCLING ===")
    print(f"Total processed newly: {processed_count}")
    print(f"Skipped (already done / non-golden): {skipped_count}")
    print(f"Errors (see {ERROR_LOG}): {error_count}")
    return exit_code


def run_supervised(args, *, run_fn=subprocess.run, sleep_fn=time.sleep, max_consecutive_failures=5):
    """
    Lightweight supervisor loop (~20 MiB RSS) that launches fresh OOM-capped worker
    subprocesses until all Golden calls are diarized cleanly.
    """
    cmd = build_worker_command(args)
    print(f"[SUPERVISOR] Starting OOM-guarded diarization loop: {' '.join(cmd)}")
    cycle = 0
    consecutive_failures = 0

    while True:
        cycle += 1
        print(f"\n[SUPERVISOR] --- Worker Cycle #{cycle} ---")
        res = run_fn(cmd, check=False)
        rc = int(res.returncode)

        if rc == 0:
            print(f"[SUPERVISOR] All pending Golden calls complete after {cycle} worker cycle(s).")
            return 0
        if rc == EXIT_CODE_RECYCLE:
            consecutive_failures = 0
            print("[SUPERVISOR] Planned worker recycle complete; cooling down 2s before next batch...")
            sleep_fn(2.0)
            continue
        if rc == EXIT_CODE_LOW_MEMORY:
            consecutive_failures += 1
            if consecutive_failures >= max_consecutive_failures:
                print(f"[SUPERVISOR] Host RAM remained tight across {consecutive_failures} consecutive cycles; exiting cleanly.")
                return EXIT_CODE_LOW_MEMORY
            print(f"[SUPERVISOR] Worker paused for low host RAM; waiting 30s before retry ({consecutive_failures}/{max_consecutive_failures})...")
            sleep_fn(30.0)
            continue

        consecutive_failures += 1
        print(f"[SUPERVISOR] Worker exited unexpectedly with status {rc} ({consecutive_failures}/{max_consecutive_failures}).")
        if consecutive_failures >= max_consecutive_failures:
            print("[SUPERVISOR] Aborting after repeated worker failures.")
            return rc
        sleep_fn(15.0)


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="OOM-safe batch speaker diarization and Whisper large-v3 transcription.")
    parser.add_argument("--source-dir", default=SOURCE_DIR, help="Directory containing TalkerACR / A.I.M. Recorder audio files (.amr, .m4a, .ogg, .flac).")
    parser.add_argument("--output-dir", default=OUTPUT_DIR, help="Directory for diarized Markdown output.")
    parser.add_argument("--original-md-dir", default=ORIGINAL_MD_DIR, help="Directory containing classified draft Markdown files.")
    parser.add_argument("--chunk-seconds", type=int, default=DEFAULT_CHUNK_SECONDS, help="Split calls longer than N seconds into OOM-safe chunks (0 disables).")
    parser.add_argument("--cpu-threads", type=int, default=DEFAULT_CPU_THREADS, help="CPU thread cap for Whisper/PyTorch memory safety.")
    parser.add_argument("--max-mb", type=float, default=0.0, help="Optional max AMR file size in MB (0 = process all with chunking).")
    parser.add_argument("--no-sort-by-size", action="store_true", help="Disable smallest-first ordering.")
    parser.add_argument("--skip-file", default=None, help="Optional file listing quarantined AMR filenames to skip.")
    parser.add_argument("--min-available-mb", type=float, default=DEFAULT_MIN_AVAILABLE_MB, help="Pause/back off if host MemAvailable falls below this MiB floor (0 disables).")
    parser.add_argument("--max-rss-mb", type=float, default=DEFAULT_MAX_RSS_MB, help="Recycle worker cleanly once VmRSS reaches this MiB ceiling (0 disables).")
    parser.add_argument("--max-files", type=int, default=0, help="Max newly diarized files per worker process before clean recycle (0 = unlimited; supervised defaults to 20).")
    parser.add_argument("--oom-score-adj", type=int, default=DEFAULT_OOM_SCORE_ADJ, help="Linux /proc/self/oom_score_adj value (0..1000) so OOM kills only this worker.")
    parser.add_argument("--mem-wait-seconds", type=float, default=DEFAULT_MEM_WAIT_SECONDS, help="Seconds to wait per low-RAM backoff check.")
    parser.add_argument("--mem-wait-max-retries", type=int, default=DEFAULT_MEM_WAIT_MAX_RETRIES, help="Max low-RAM backoff retries before exiting with code 43.")
    parser.add_argument("--supervised", action="store_true", help="Run inside a lightweight supervisor loop that recycles workers cleanly and applies systemd-run cgroup caps.")
    parser.add_argument("--cgroup-memory-max", default=DEFAULT_CGROUP_MEMORY_MAX, help="systemd-run MemoryMax cap for supervised workers (e.g. '4500M', or 'none' to disable).")
    parser.add_argument("--cgroup-swap-max", default=DEFAULT_CGROUP_SWAP_MAX, help="systemd-run MemorySwapMax cap for supervised workers (e.g. '256M', or 'none' to disable).")
    return parser.parse_args(argv)


if __name__ == "__main__":
    args = parse_args()
    if args.supervised:
        raise SystemExit(run_supervised(args))
    rc = process_all_files(
        source_dir=args.source_dir,
        output_dir=args.output_dir,
        original_md_dir=args.original_md_dir,
        chunk_seconds=args.chunk_seconds,
        cpu_threads=args.cpu_threads,
        max_mb=args.max_mb,
        sort_by_size=not args.no_sort_by_size,
        skip_file=args.skip_file,
        min_available_mb=args.min_available_mb,
        max_rss_mb=args.max_rss_mb,
        max_files=args.max_files,
        oom_score_adj=args.oom_score_adj,
        mem_wait_seconds=args.mem_wait_seconds,
        mem_wait_max_retries=args.mem_wait_max_retries,
    )
    raise SystemExit(rc)
