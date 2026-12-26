# Memory Log

## [2026-09-02] ingest | Initial Pipeline Wiki Bootstrap
*   Bootstrapped the `memory-wiki` directory to comply with the `aim-memory-wiki` mandate.
*   Documented the completion of **Phase 1** (Audio Classification) and **Phase 2** (Diarization, Transcription, and RAG Vectorization).
*   Captured deep architectural learnings regarding LanceDB fragmentation and FTS indexing during massive batch insertions.
*   Created `index.md`, `pages/architecture.md`, and `pages/lancedb_cartridge.md`.

## [2026-09-03] ingest | Antigravity Audio Playback Capabilities
*   Discovered how the Antigravity UI parses media files on Windows 11 vs Android.
*   Documented that direct markdown links (Method 3) are the universal standard for UI audio playback.
*   Noted that HTML \<audio>\ tags are stripped and \.amr\ files require \fmpeg\ conversion to \.mp3\.
*   Created \pages/antigravity_ui_guidelines.md\ and updated \index.md\.

## [2026-09-03] ingest | A.I.M. Calendar Rebrand and 11GB Pipeline 
*   Officially rebranded the architecture from a proprietary TalkerACR script to the agnostic **A.I.M. Calendar** Enterprise Exocortex.
*   Processed an 11.2GB SMS Android backup. Implemented `xml.etree.ElementTree.iterparse` to stream the data, preventing OOM crashes, resulting in the successful extraction of 32,000+ texts and the generation of 2,031 Chronological Daily Notes.
*   Documented the Multimodal MMS Architecture linking the timeline to the `locomo-v2` Visual Translation Cache.
*   Updated `index.md`, `pages/architecture.md`, and created `pages/mms_multimodal_translation.md`.

## [2026-09-04] ingest | Data Blindspots & Sync Daemon Necessity
*   Confirmed that LanceDB queries are strictly limited to the date of the last diarized batch (currently July 10, 2026).
*   Identified that new data (e.g., August 18th calls) cannot be retrieved by agents until Issue #4 (Background Sync Daemon) pulls the raw files locally, and Phase 2 (Diarization) processes them.
*   Verified that the 11GB XML backup explicitly contains non-image rich media (`video/mp4`, `audio/amr`, `application/pdf`, `text/vcard`), mathematically validating the necessity of the MMS Multimodal Pipeline (Issue #1).
*   Updated `pages/architecture.md` to explicitly state the boundaries of the RAG retrieval window based on sync status.

## [2026-09-10] ingest | Open Source / Community Migration Readiness
*   Prepared the repository for open source and community sharing by thoroughly decoupling environment-specific paths.
*   Replaced all hardcoded Python `sys.path.append(...)` host paths with a dynamic `AIM_MEMORY_PATH` environment variable across `core/build_cartridge.py`, `core/ingest_to_lancedb.py`, and `core/test_retrieval.py`.
*   Appended `joshua_os/` to `.gitignore` to prevent leaking private operational workflows.
*   Renamed the repository root on the local filesystem from `aim-talkeracr` to `aim-calendar` to properly match the upstream GitHub origin.
*   Updated documentation (`HANDOFF.md`) and Systemd definitions (`core/systemd/aim-sync.*`) to reflect the new `aim-calendar` directory structure.

## [2026-10-14] ingest | Audit Pass 1 Remediation (Issue #18: CAL-001 through CAL-011)
*   **Secret & PII Remediation (`CAL-001`):** Stripped hardcoded `OPENAI_API_KEY` and `HF_TOKEN` credentials from `core/classify_calls.py`, `core/batch_diarize.py`, `core/benchmark_diarization.py`, and `core/test_pyannote.py`, and sanitized personal phone numbers/names across docs and tests.
*   **Incremental XML Globbing & Manifest (`CAL-002`):** Upgraded `core/ingest_sms.py` with `argparse` CLI flags and `.processed_xml_manifest.json` tracking so newly synced `calls-*.xml` and `sms-*.xml` files are ingested incrementally without re-parsing the 11GB base backup.
*   **Git & Open-Source Hygiene (`CAL-003`, `CAL-010`, `CAL-011`):** Executed `git rm -r --cached joshua_os` to untrack 106 `joshua_os/` files, removed root clutter (`test_pyannote.py`, `wiki_issue.txt`), added MIT `LICENSE`, updated `requirements.txt`, and synchronized `CHANGELOG.md` with `VERSION` (`v1.1.0`).
*   **Pipeline Chaining, Transcript Interleaving & Local-First Classification (`CAL-004`, `CAL-005`, `CAL-007`):** Wired full audio pipeline chaining in `core/sync_daemon.sh`, implemented `ingest_diarized_transcripts` to interleave `conversations_diarized/*.md` into `conversations/daily_notes/YYYY-MM-DD.md`, and switched `core/classify_calls.py` to local Ollama by default.
*   **Test Discovery & Dry-Run Integrity (`CAL-006`, `CAL-009`):** Guarded top-level execution in `core/test_fts.py` and `core/test_retrieval.py`, converted `core/test_classifier.py` to fast offline unit tests, and fixed `core/obsidian_vault.py --dry-run` side effects.

## [2026-10-14] ingest | Audit Pass 2 Delta Remediation (Issue #19: CAL-001, CAL-012, CAL-013)
*   **Full Git History Scrub & Generic Remote Default (`CAL-001`):** Replaced the hardcoded personal Google Drive SMS path default with `gdrive:SMS_Backups` in `core/sync_daemon.sh` and `README.md`, added `.env` support for local host overrides, scrubbed historical commits across all refs, and pruned remote `archive-*` branches.
*   **Superseded XML/ZIP Pruning & Manifest Exclude Filter (`CAL-012`):** Implemented `prune_superseded_backups()` in `core/ingest_sms.py` and `--exclude-from` manifest filtering in `core/sync_daemon.sh`, reclaiming ~192 GB of redundant cumulative backups in `conversations/sms_raw/` without triggering rclone re-downloads.
*   **Systemd Log Deduplication (`CAL-013`):** Updated `core/systemd/aim-sync.service` and `install_systemd()` to use `StandardOutput=journal` / `StandardError=journal` and added inode deduplication in `log()` so `sync_daemon.log` never writes duplicate lines.

## [2026-10-14] ingest | Phase 2 Multimodal Visual Translation & Unified LLM Provider (Issue #13)
*   **Unified Provider Switch (`core/llm_provider.py`):** Implemented Guardrail #1 hybrid adapter supporting `AIM_LLM_PROVIDER=auto|ollama|gemini` (`gemini-2.5-flash` when `GEMINI_API_KEY` is configured, falling back to local `qwen2.5vl:3b` for vision and `qwen3.5:4b` for text).
*   **Multimodal MMS Translation (`core/translate_media.py`):** Built the `locomo-v2` worker scanning `conversations/daily_notes/*.md` for MMS media references, persisting captions in `.visual_translation_cache.json`, injecting `> [Visual Context: ...]` blockquotes, and updating `core/ingest_to_lancedb.py` (`.processed_lancedb_manifest.json`) to automatically re-embed Daily Notes modified by visual translations.

## [2026-10-14] ingest | Phase 2 Calendar Intelligence & Cloud Synchronization (Issue #14)
*   **Dual-Track Retrospective & Prospective Extraction (`core/calendar_sync.py`):** Implemented Guardrail #2 separating Retrospective Daily Dossiers (`A.I.M. Activity Log`) from Prospective Appointments (`A.I.M. Appointments`) anchored to each Daily Note's `YYYY-MM-DD` date.
*   **Canonical Local Ledger, `.ics` Exports & Deterministic Google Calendar Upsert:** Enforced Guardrail #3 & #4 by persisting canonical state in `conversations/calendar/.calendar_state.json`, exporting RFC-5545 `.ics` feeds (`aim_activity_log.ics` and `aim_appointments.ics`), tagging Google Calendar events with deterministic 24-hex `extendedProperties.private.aim_event_id` hashes, and stripping `GARBAGE` entries before LLM analysis.

## [2026-10-20] ingest | Wiki Alignment & v1.2.0 Handoff Reconciliation (Issue #20)
*   **Architecture Reconciliation (`pages/architecture.md`):** Upgraded the pipeline overview to the complete 7-Phase architecture, resolving stale roadmap claims on Phase 7 (`core/calendar_sync.py`) and documenting incremental manifest pruning (`CAL-002`/`CAL-012`) and `.processed_lancedb_manifest.json` mtime tracking.
*   **Dedicated Calendar Intelligence Page (`pages/calendar_intelligence_sync.md`):** Created a dedicated wiki reference covering the 4 architectural guardrails of `core/calendar_sync.py` (`A.I.M. Activity Log` vs. `A.I.M. Appointments`, deterministic 24-hex `aim_event_id`, `.calendar_state.json`, `.ics` exports, and Google Calendar API v3 upsert).
*   **Multimodal Translation Concrete Specs (`pages/mms_multimodal_translation.md`):** Updated `locomo-v2` documentation to reflect the shipped `core/llm_provider.py` (`AIM_LLM_PROVIDER=auto|ollama|gemini`) and `core/translate_media.py` (`.visual_translation_cache.json`) implementation.
*   **UI Guidelines & Handoff Sync (`pages/antigravity_ui_guidelines.md`, `index.md`, `HANDOFF.md`):** Fixed truncated markdown formatting in `antigravity_ui_guidelines.md`, linked `calendar_intelligence_sync.md` in `index.md`, and synchronized `HANDOFF.md` with completed `v1.2.0` milestones (Issues #13–#19).

## [2026-12-03] ingest | Storage Topology, Stream Desync Diagnosis & Incremental Diff Strategy
*   **3-Tier Storage Topology (`pages/storage_topology_and_sync_strategy.md`):** Formally separated Handset (live zero-deletion capture), Cloud Dropzone (transit queue), Active Workspace (`aim-calendar`), and Cold Backups (immutable physical/cloud dumps).
*   **Empirical Stream Constraints Documented:** Captured the Android 2,000-call rolling cap on `calls-*.xml` (~3.5 months), full-snapshot bloat in `sms-*.xml` (12+ GB causing upload stalls), and natural per-file incrementality of `TalkerACR` `.amr` recordings.
*   **Incremental Diff Strategy:** Documented the self-healing Rolling 7-Day Window strategy for `SMS Backup & Restore` (cutting daily uploads by >99.5% with zero phone deletions), the 5-point Stream Horizon Catch-Up Protocol, and the Monthly Call-Log Anchor cloud retention rule (1 `calls-*.xml` per month + latest `calls-*.xml` + latest `sms-*.xml`). Linked from `index.md`.

## [2026-12-05] ingest | OOM-Safe Diarization Hardening (Issue #23) & Self-Hosted Delta Sync Roadmap
*   **OOM-Safe Diarization (`core/batch_diarize.py`, `core/test_batch_diarize.py`, `aa0aa0d`):** Added 10-minute audio chunking (`--chunk-seconds 600`) with shifted timestamps, explicit `gc.collect()` + glibc `malloc_trim(0)`, 4-thread CPU arena capping (`--cpu-threads 4`), smallest-first ordering, stale temp-WAV cleanup, and cached `~/.cache/huggingface/token` resolution. Updated `pages/architecture.md` (Phase 2). All 47 unit tests passing.
*   **Production Isolation & Cross-Repo Delta Sync (`BrianV1981/Ad-Free-SMS-Backup-Restore#24`):** Isolated secondary custom SMS app folder via untracked `.env` (`GDRIVE_ADFREE_SMS_PATH="${GDRIVE_SMS_PATH}"`) and filed cross-repo Issue #24 specifying the direct Tailscale/LAN 4-stream delta shipper (SMS, binary MMS, Call Logs, and TalkerACR audio with two-phase SHA-256 server ACK).

## [2026-12-09] ingest | Issue #24 AMR Chunking Fix, Catch-Up Diarization Completion & Windows 11 Ollama Runbook
*   **Exact AMR Frame Duration & EOF WAV Guard (`core/batch_diarize.py`, Issue #24, `c2ae857`):** Fixed `torchcodec`/`pyannote` crashes on empty trailing chunks caused by `ffprobe` overestimating raw `.amr` duration by +3.23% (`12.4 kbps` vs actual `1600 B/s` incl. TOC headers). Added RFC 4867 AMR-NB/AMR-WB frame counting (`get_amr_exact_duration_seconds`) and `wave`-based chunk duration guards (`get_wav_duration_seconds`), expanding unit tests to `51/51` passing.
*   **Full Catch-Up Diarization & LanceDB Milestone (`pages/architecture.md`):** Reconciled Phase 1 & Phase 2 totals to `15,060` TalkerACR calls and **`11,622 / 11,622`** uniformly diarized Golden transcripts (`2023-08-21` → `2026-11-10`, `0` errors, `0` quarantined), with `talker_cartridge.lance` verified at **`175,211` fragments** (`11,333` audio sessions + `2,146 / 2,146` Daily Notes through `2026-12-05`).
*   **WSL2 Mirrored Windows 11 Ollama & Backfill Runbook (`pages/lancedb_cartridge.md`):** Documented the Windows 11 Ollama "Ghost Tray UI" diagnostic (`%LOCALAPPDATA%\Ollama\app.log` `connectex` refused while tray icon remains open), keeping WSL `ollama.service` disabled in mirrored mode, and running an idempotent `core/build_cartridge.py` backfill pass after any embedding outage (`163` calls rescued cleanly).

## [2026-12-11] ingest | Quiet-Caller Audio Recovery Diagnostic & Handoff Reconciliation
*   **Quiet-Caller Silero VAD Clipping Recovery (`pages/architecture.md`):** Documented in-memory `ffmpeg -af dynaudnorm=f=150:g=15` + `faster_whisper` (`vad_filter=False`) decoding to recover low-volume remote-caller speech segments (e.g., spelled-out street names and scope details) skipped by `vad_filter=True` on asymmetric-gain `.amr` phone recordings.
*   **Handoff & OAuth State Reconciliation (`HANDOFF.md`):** Reconciled `HANDOFF.md` with the completed `11,622 / 11,622` Golden diarization milestone (`c2ae857`, `600e448`), `175,211`-fragment `talker_cartridge.lance` horizon (`2,146` Daily Notes through `2026-12-05`), `51/51` unit test suite, and expired `aim-google` OAuth token refresh item (`oauth2: "invalid_grant"`).

## [2026-12-26] ingest | Delta Sync v1 Receiver (#27), IMAP Email Ingestion (#26), Zero-OAuth iCal (#25), CLI Import Fix (#28) & Live Deployment
*   **Delta Sync v1 HTTP/Tailscale Receiver (`core/ingest_receiver.py`, Issue #27, `e76cb99`):** Implemented the locked Delta Sync v1 receiver (`GET /api/v1/health`, streaming `POST /api/v1/delta`, 250 MB HTTP `413` guard, constant-time Bearer + `Aim-Connect-Webhook-Secret` auth, `AIM_ALLOWED_DEVICES` + `AIM_PROD_DEVICES` isolation, streaming SHA-256 verification, zip-slip/symlink rejection, atomic `fsync` + `os.replace`, idempotent receipt ledger) and extended `core/ingest_sms.py` to ingest binary MMS `<part file="media/..." ct="..." />` alongside legacy Base64 payloads. Coordinated locked contract via A-Mail with `aim-sms` and `aim-mobile-backup` (`Ad-Free-SMS-Backup-Restore#24`).
*   **Harness-Agnostic IMAP Email Ingestion & `.eml` Archiver (`core/ingest_email.py`, Issue #26, `48874bb`):** Built stdlib `imaplib` poller + verbatim `--archive-raw` `.eml` archiver (auto-discovering `INBOX` + `\Sent`, bulk newsletter filtering vs. website lead allowlist, MD5 attachment extraction matching `MEDIA_LINK_RE`, `UIDVALIDITY` + `Message-ID` deduplication) and wired it into `core/sync_daemon.sh`.
*   **Zero-OAuth iCal Docs & Direct CLI `sys.path` Fix (Issues #25 `8d992b2` & #28 `f6c2a54`):** Documented `GCAL_SECRET_ICAL_URL` read-only iCal feed option in `README.md`, fixed direct-script `core.*` import resolution without `PYTHONPATH` in `core/ingest_receiver.py` and `core/ingest_email.py`, and verified **`65/65`** unit tests passing on `main`.
*   **Live `aim-receiver.service` & Permanent `aim-google` OAuth Refresh:** Configured untracked `.env` (`AIM_RECEIVER_PORT=8765`, generated `AIM_DELTA_TOKEN`, `AIM_ALLOWED_DEVICES=dev-phone,prod-primary`, `AIM_PROD_DEVICES=prod-primary`), installed and verified live `aim-receiver.service` (`0.0.0.0:8765`, `/api/v1/health` OK), refreshed permanent `ops@example.com` OAuth in `aim-google` (`--services=calendar,gmail --readonly --force-consent --manual`), and opened `BrianV1981/aim-example#249` for decoupling `WP Mail SMTP` from paid `mailer@work.example.com`. Updated `pages/architecture.md` and `HANDOFF.md`.
