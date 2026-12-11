# Pipeline Architecture

The primary goal of this repository is to process raw communications data (Phone Calls, Text Messages) and cleanly map them into the `aim-memory` RAG 5.21 schema for the Joshua OS.

## The 7-Phase Ingestion & Synchronization Pipeline

### Phase 1: Classification (Complete)
**Objective:** Prevent wasted compute by separating real conversations from noise.
**Process:** Raw `.amr` audio files from Talker ACR (`15,060` total through `2026-11-10`, including the `1,521` catch-up import from `2026-07-11` → `2026-11-10`) are classified via `core/classify_calls.py` using local Ollama (`qwen3.5:4b` by default) to analyze length and conversational context. 
**Result:** `3,349` files were identified as "Garbage" (spam/voicemails) and skipped, `139` were empty/unclassified, and `11,622` Golden real conversations were queued for full diarization.

### Phase 2: Diarization & Cartridge Building (Complete — OOM & EOF-Hardened)
**Objective:** Transcribe the audio and build an isolated LanceDB vector database without exhausting RAM or crashing on headerless AMR boundaries on multi-hour recordings.
**Process:**
1.  **OOM-Safe & EOF-Safe Diarization/Transcription (`core/batch_diarize.py`, Issues #23 & #24):** Runs all Golden audio files through an idempotent `tmux` watchdog executing Pyannote 3.1 (Speaker Separation) and Whisper `large-v3` (int8 CPU Transcription). Long recordings (>10 min) are automatically split into sequential 10-minute 16kHz WAV chunks (`--chunk-seconds 600`) with shifted timestamps, per-chunk `gc.collect()` + glibc `malloc_trim(0)` reclamation, CPU thread capping (`--cpu-threads 4`), smallest-first ordering, and automatic cleanup of orphaned `*_temp*.wav` files.
    *   **Exact RFC 4867 AMR Duration & Empty-EOF Guard (Issue #24, `c2ae857`):** Because `ffprobe` overestimates headerless raw `.amr` duration by ~3.23% (`12.4 kbps` / `1550 B/s` vs actual `1600 B/s` incl. 1-byte TOC headers), naive chunking scheduled trailing windows past actual EOF, writing 78-byte empty WAV headers that crashed `torchcodec`/`pyannote` (`No audio frames were decoded`). `get_amr_exact_duration_seconds()` now counts exact 20ms AMR-NB/AMR-WB frames before falling back to `ffprobe`, and `get_wav_duration_seconds()` validates each extracted chunk WAV via `wave`—breaking cleanly on 0-frame EOF chunks and bypassing Pyannote (keeping Whisper transcription as `[Unknown]`) on sub-second tail slices (`< 1.0s`). Verified with `9` unit tests in `core/test_batch_diarize.py` (`51/51` total suite passing).
    *   **Catch-Up Completion (`2026-12-09`):** All `11,622 / 11,622` Golden calls (`2023-08-21` → `2026-11-10`, up through 127-min multi-chunk calls) completed uniformly on local `large-v3 + pyannote` with `0` errors and `0` quarantined files, keeping peak RSS bounded around `~2.5–3.8 GiB` on 15 GB WSL2 hosts.
    *   **Quiet-Caller VAD Clipping Recovery (`dynaudnorm` + `vad_filter=False`):** On asymmetric-gain phone `.amr` recordings where the remote caller channel is much quieter than the handset mic, `faster_whisper` with Silero VAD (`vad_filter=True`) can skip low-volume remote utterances (such as spelled-out addresses or scope details). When full remote-channel fidelity is required on a specific call, pipe the raw `.amr` in memory through `ffmpeg -af dynaudnorm=f=150:g=15 -ar 16000 -ac 1 -f s16le -` into `faster_whisper` with `vad_filter=False` to recover clipped speech without writing temporary files.
2.  **RAG Chunking:** Parsed the Markdown files, identified individual speaker turns, and merged them into a `[Turn N-1] + [Turn N] + [Turn N+1]` contextual sliding window.
3.  **Vectorization:** Vectorized via Windows 11 Ollama (`nomic-embed-text` over WSL2 mirrored `127.0.0.1:11434`) into `talker_cartridge.lance` (`175,211` total fragments across `11,333` audio sessions and `2,146 / 2,146` Daily Notes through `2026-12-05`). *(See [LanceDB Cartridge Generation](lancedb_cartridge.md) for fragmentation prevention, Windows 11 Ollama diagnostics, and outage backfill runbooks).*

### Phase 3: The Exocortex Lifelog (SMS, MMS & Call Ingestion) (Complete)
**Objective:** Parse Android XML backups (SMS, MMS & Call Logs) and stitch them together with the Phase 2 Audio Transcripts into chronological timelines.
**Process:** The system utilizes a streaming `iterparse` engine (`core/ingest_sms.py`) to process massive (10GB+) XML files without OOM crashes, tracking already-ingested backups via `.processed_xml_manifest.json` and automatically pruning superseded cumulative XML/ZIP archives (`prune_superseded_backups()`). It parses texts, calls, and decodes Base64 rich media attachments (images, videos, documents, audio) from `<mms>` tags into `conversations/media/` with MD5 payload deduplication. Next, `core/translate_media.py` (`locomo-v2`) generates OCR/visual descriptions via `core/llm_provider.py`, caches them in `.visual_translation_cache.json`, and injects `> [Visual Context: ...]` blockquotes beneath media links. Finally, `ingest_diarized_transcripts` interleaves speaker-diarized call transcripts (`conversations_diarized/*.md`) in exact chronological order into single `YYYY-MM-DD.md` generic Markdown Daily Notes in `conversations/daily_notes/`.

### Phase 4: LanceDB Vector Injection (Markdown RAG) (Complete)
**Objective:** Inject the completely unified Daily Notes into the RAG vector database.
**Process:** The system utilizes `core/ingest_to_lancedb.py` to parse chronological Daily Notes (`YYYY-MM-DD.md`), apply sliding-window chunking anchored with `[Date: YYYY-MM-DD]`, preserve multi-line entry blocks (including `> [Visual Context: ...]` translations), and generate 768-dim `nomic-embed-text` embeddings. File mtime and byte size are tracked in `.processed_lancedb_manifest.json` so Daily Notes updated with new communications or visual translations are automatically re-indexed in `talker_cartridge.lance` (`type: "daily_note"`), followed by table optimization and FTS indexing.

### Phase 5: Background Sync Daemon (Complete)
**Objective:** Eliminate manual sync steps by continuously synchronizing cloud backups to the local filesystem.
**Process:** The background sync daemon (`core/sync_daemon.sh`) orchestrates `rclone` synchronization from Google Drive into `TalkerACR/` and `conversations/sms_raw/` using manifest-driven `--exclude-from` filters so pruned cumulative backups are never re-downloaded. It features flock-based lock safety, single-line journal/inode log deduplication, auto-unzipping of new archive backups, user-level systemd timer integration (`aim-sync.timer`, running every 15 minutes), and automatic incremental downstream pipeline chaining (`ingest_sms.py` -> `translate_media.py` -> `ingest_to_lancedb.py` -> `calendar_sync.py`, plus full audio diarization chaining when `--run-diarize` is enabled).

### Phase 6: Obsidian Calendar UI & Vault Integration (Complete)
**Objective:** Provide a frictionless, beautiful graphical timeline for browsing communications logs.
**Process:** The vault integration engine (`core/obsidian_vault.py`) provisions a complete Obsidian Vault structure (`.obsidian/`), installs and activates Liam Cain's official Calendar community plugin preconfigured for daily notes (weeks starting on Sunday, 250 words per dot), configures native Markdown links and attachment folder mapping to `conversations/media/`, and standardizes YAML frontmatter across 2,000+ Daily Notes with tags (`daily-note`, `calendar`, `timeline`, `exocortex`).

---

## Temporal Data Boundaries & Sync Necessity

Agents relying on LanceDB (`talker_cartridge.lance`) for RAG retrieval must understand the **temporal horizon** of the dataset.

*   **The Horizon Limit:** A LanceDB query will only return results up to the date of the last successful sync and ingestion run. If a user asks about a conversation that occurred *after* the last sync date, the system is fundamentally blind to it.
*   **The Sync Daemon (Issue #4):** Resolved via `core/sync_daemon.sh` and `aim-sync.timer`. The daemon automatically pulls new raw audio and SMS files from Google Drive into local storage and triggers the ingestion pipeline without manual intervention.
*   **Continuous Integration:** With automatic background synchronization active, incremental calls, texts, and visual translations are converted to Daily Notes and vectorized into LanceDB, keeping the agent's memory aligned with real time.

### Phase 7: Calendar Intelligence & Cloud Synchronization (Complete)
**Objective:** Synthesize Daily Notes into structured retrospective dossiers and prospective appointments, exporting them to local `.ics` feeds and Google Calendar API v3.
**Process:** Implemented in `core/calendar_sync.py` (Issue #14). The engine filters out `GARBAGE` entries, routes clean Daily Notes through `core/llm_provider.py`, and separates outputs into two tracks: **Retrospective Daily Dossiers** (`A.I.M. Activity Log`) and **Prospective Appointments** (`A.I.M. Appointments`). State is persisted in `conversations/calendar/.calendar_state.json`, exported to RFC-5545 `.ics` files (`aim_activity_log.ics`, `aim_appointments.ics`), and idempotently upserted to Google Calendar using deterministic 24-hex `extendedProperties.private.aim_event_id` hashes. *(See [Calendar Intelligence & Cloud Synchronization](calendar_intelligence_sync.md) for full details).*
