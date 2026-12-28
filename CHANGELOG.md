# Changelog

All notable changes to the **A.I.M. Calendar** (formerly TalkerACR Ingestion) project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.3.0] - 2026-12-27
### Added
- **Self-Hosted HTTP/Tailscale Delta Sync v1 Receiver (Issues #27, #28, #30 — `core/ingest_receiver.py`):** Added streaming `POST /api/v1/delta` and `GET /api/v1/health` receiver (port `8765`, `250 MB` HTTP `413` guard, constant-time Bearer + `Aim-Connect-Webhook-Secret` auth, `AIM_ALLOWED_DEVICES` + `AIM_PROD_DEVICES` isolation, streaming SHA-256 verification, zip-slip/symlink guards, atomic `fsync` + `os.replace`, idempotent receipt ledger, burst-write `_INGEST_LOCK`, automatic `prod-primary` staging cleanup, and flock-safe `.pending_pipeline.json` signaling).
- **Zero-Touch Delta → Diarization / LanceDB / Calendar Wiring (Issue #30 — `core/sync_daemon.sh`):** Updated `sync_daemon.sh` to prioritize `.venv/bin/python3`, consume `.pending_pipeline.json` from `prod-primary` Delta Sync pushes (triggering `translate_media.py` -> `ingest_to_lancedb.py` -> `calendar_sync.py` and detached `aim_diarize` `tmux` diarization on new TalkerACR `.amr` recordings), and install `aim-sync.service` with `--once --run-diarize`.
- **Harness-Agnostic IMAP Email Ingestion & `.eml` Vault Archiver (Issue #26 — `core/ingest_email.py`):** Added stdlib RFC-3501 IMAP-over-TLS poller + verbatim `--archive-raw` `.eml` archiver, bulk newsletter filtering with customer-lead allowlist, MD5 attachment extraction compatible with `translate_media.py`, `UIDVALIDITY` + `Message-ID` deduplication, SASL `XOAUTH2` support, and `sync_daemon.sh` integration.
- **Modular CLI Onboarding Wizard, JSON Plugin Contract v1 & Browser-Popup Google OAuth 2.0 (Issue #29 — `core/onboard.py`, `core/wizards/`, `docs/ONBOARDING_WIZARD_CONTRACT.md`):** Built a modular CLI-first onboarding framework (`EnvStore` with `0600` atomic `.env` updates, `WizardModule` registry, declarative `--schema`/`--status`/`--test`/`--apply` JSON contract for future unified ecosystem Hub UIs), Module #1 Email IMAP Wizard (Gmail/Workspace, Bluehost/cPanel, Outlook, iCloud, Fastmail, Custom IMAP), and stdlib Browser-Popup OAuth 2.0 (PKCE `S256` + loopback `127.0.0.1` callback + WSL2 Windows browser launch + automatic token refresh).
- **OOM-Safe & RFC-4867 Frame-Accurate Diarization Hardening (Issues #23, #24 — `core/batch_diarize.py`):** Added 10-minute audio chunking (`--chunk-seconds 600`), `gc.collect()` + `malloc_trim(0)`, 4-thread CPU arena cap, exact RFC-4867 AMR-NB/AMR-WB 20ms frame counting, and `wave` EOF guards to eliminate OOM crashes and empty trailing-chunk Pyannote errors.
- **Zero-OAuth Calendar iCal Feed Documentation (Issue #25 — `README.md`):** Documented `GCAL_SECRET_ICAL_URL` for non-expiring read-only calendar access.
- **Binary MMS Ingestion (`core/ingest_sms.py`):** Extended streaming XML ingestion to support Delta Sync v1 binary `<part file="media/..." ct="..." />` attachments with path-traversal protection alongside legacy Base64 payloads.

## [1.2.0] - 2026-10-14
### Added
- **Unified Hybrid LLM & Vision Provider Adapter (`core/llm_provider.py`):** Added unified `ollama` (`qwen2.5vl:3b` / `qwen3.5:4b`) and `gemini` (`gemini-2.5-flash`) provider switch (`AIM_LLM_PROVIDER=auto|ollama|gemini`) with automatic `.env` loading and offline fallback.
- **Multimodal Visual Translation Pipeline (Issue #13, `core/translate_media.py`):** Implemented the `locomo-v2` visual translation engine that scans `conversations/daily_notes/*.md` for MMS media links, generates OCR/visual descriptions via `core/llm_provider.py`, caches results in `conversations/media/.visual_translation_cache.json`, injects `> [Visual Context: ...]` blockquotes into Daily Notes, and triggers incremental LanceDB re-indexing of modified Daily Notes.
- **Calendar Intelligence & Google Calendar Sync Engine (Issue #14, `core/calendar_sync.py`):** Implemented dual-track calendar extraction separating Retrospective Daily Dossiers (`A.I.M. Activity Log`) from Prospective Appointments (`A.I.M. Appointments`), backed by canonical local state (`conversations/calendar/.calendar_state.json`), RFC-5545 `.ics` feeds (`aim_activity_log.ics`, `aim_appointments.ics`), deterministic `extendedProperties.private.aim_event_id` deduplication on Google Calendar API v3, and a privacy gate filtering out `GARBAGE` entries.

## [1.1.0] - 2026-10-14
### Added
- **Incremental XML Globbing & Manifest Ledger (`CAL-002`):** Upgraded `core/ingest_sms.py` with full CLI `argparse` flags (`--input-dir`, `--file`, `--force`, `--dry-run`, `--manifest`) and `.processed_xml_manifest.json` tracking so newly synced `calls-*.xml` and `sms-*.xml` files are ingested incrementally without re-parsing historical 11GB backups.
- **Automated Superseded Backup Pruning & Exclude Filter (`CAL-012`):** Added `prune_superseded_backups` to `core/ingest_sms.py` to automatically delete superseded cumulative `sms-*.xml`, `calls-*.xml`, unpacked `calls.xml`/`messages.xml`, and extracted `.zip` archives once recorded in `.processed_xml_manifest.json`, and updated `core/sync_daemon.sh` to pass `--exclude-from` generated from the manifest and `.zip.extracted` markers so pruned backups are never re-downloaded (~192GB disk reclaimed).
- **Audio Transcript Interleaving in Daily Notes (`CAL-005`):** Added `ingest_diarized_transcripts` to `core/ingest_sms.py` to chronologically link and interleave speaker-diarized call transcripts (`conversations_diarized/*.md`) directly into `conversations/daily_notes/YYYY-MM-DD.md`.
- **Full Audio Pipeline Chaining (`CAL-004`):** Wired `batch_ingest.py` -> `classify_calls.py` -> `batch_diarize.py` -> `build_cartridge.py` -> `ingest_sms.py` -> `ingest_to_lancedb.py` into `core/sync_daemon.sh` (`--run-diarize`).
- **MIT License & Dependency Manifest (`CAL-010`):** Added root `LICENSE` file and completed `requirements.txt`.

### Changed
- **Security & Git History Remediation (`CAL-001`):** Removed all hardcoded API keys (`OPENAI_API_KEY`, `HF_TOKEN`), scrubbed historical git commits across all refs, replaced the hardcoded personal Google Drive SMS path default with `gdrive:SMS_Backups` (moving host-specific overrides to untracked `.env`), and sanitized personal phone numbers/PII across scripts, tests, and documentation.
- **Systemd Single-Line Logging (`CAL-013`):** Updated `core/systemd/aim-sync.service` and `core/sync_daemon.sh` (`install_systemd` + inode deduplication in `log()`) so `sync_daemon.log` never records duplicate lines when triggered by systemd or cron.
- **Local-First Call Classification (`CAL-007`):** Switched `core/classify_calls.py` to use local Ollama (`qwen3.5:4b`) by default, preserving 100% local/air-gapped operation.
- **Git & Test Suite Hygiene (`CAL-003`, `CAL-006`, `CAL-009`, `CAL-011`):** Untracked `joshua_os/` from git index, guarded top-level execution in `core/test_fts.py` and `core/test_retrieval.py`, fixed `core/obsidian_vault.py --dry-run` side effects, and removed root clutter.

## [0.1.0-alpha] - 2026-09-03
### Added
- **Project Rebrand:** Officially transitioned architecture from proprietary TalkerACR ingestion script to the agnostic `A.I.M. Calendar` Exocortex ecosystem.
- **SMS Streaming Parser:** Implemented `core/ingest_sms.py` with `xml.etree.ElementTree.iterparse` to allow local environments to parse massive (10GB+) Android SMS/Call Log XML backups without OOM memory crashes.
- **Chronological Note Generation:** Pipeline now automatically groups unstructured texts and phone calls into Obsidian-compatible `YYYY-MM-DD.md` Daily Notes.
- **Background Sync Daemon (Issue #4):** Implemented `core/sync_daemon.sh` to automate rclone cloud synchronization from Google Drive into `TalkerACR/` and `conversations/sms_raw/` with systemd timer integration (`aim-sync.timer`) and downstream pipeline triggers.
- **Multimodal MMS Extraction Pipeline (Issue #1):** Refactored `core/ingest_sms.py` to stream and extract Base64 rich media payloads from `<mms>` tags into `conversations/media/` with MD5 hash deduplication, relative Markdown links (`![MMS Image](...)`), and multiline-preserving chronological sorting.
- **LanceDB Vector Injection for Daily Notes (Issue #2):** Implemented `core/ingest_to_lancedb.py` with sliding window temporal chunking, date anchoring (`[Date: YYYY-MM-DD]`), multiline bullet group preservation, idempotent session tracking against `talker_cartridge.lance` table `fragments` (`type: "daily_note"`), 768-dim `nomic-embed-text` embeddings, table optimization, and FTS indexing.
- **Obsidian Calendar UI & Vault Integration (Issue #3):** Implemented `core/obsidian_vault.py` to deploy formal Obsidian Vault configurations (`.obsidian/`), install Liam Cain's official Calendar community plugin preconfigured for Daily Notes timelines, and idempotently migrate frontmatter across 2,000+ Daily Notes with calendar tags (`daily-note`, `calendar`, `timeline`, `exocortex`).

### Changed
- Replaced the default Git branch from `master` to `main`.
- Cleaned up obsolete documentation (`TOOLS.md`).
- Integrated automated downstream LanceDB vector injection into `core/sync_daemon.sh`.
- Updated `core/ingest_sms.py` to automatically include Obsidian Calendar tags when generating new Daily Notes.

### Planned (Phase 5)
- Phase 5: Offline visual translation with locomo-v2 for OCR/captioning of extracted media.
