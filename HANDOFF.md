# A.I.M. Calendar — Engineering Handoff

> **Updated:** 2026-12-26T08:15:00-05:00
> **Updated by:** Agent (Session ID: 37ea2104-72c1-4480-8c23-24d90175557f)
> **Priority Mission:** Complete Live Android `dev-phone` → `aim-receiver.service` (`:8765`) Smoke Push with `aim-mobile-backup`, Configure Production IMAP Email Credentials in `.env`, and Clean Up Superseded `workspace/issue-21`
> **Operator:** Brian Vasquez (`@BrianV1981`)

---

## 0. COMPLETED WORK (DO NOT REVISIT)
| Session | Work | Status |
|---------|------|--------|
| ab0e0351 | **Rebrand & OS Migration:** Completely demolished legacy `aim-agy_os`, installed the new `joshua_os`, and successfully forced a clean git tree push to `main` without the 158MB `venv` bloat. | ✅ RESOLVED |
| ab0e0351 | **11GB Payload Discovery:** Ran detached background analytics on the 11GB XML file, proving it contains ~22,000 embedded Base64 payloads (PDFs, vCards, MP4s, AMRs, JPEGs). Validates Issue #1 logic. | ✅ RESOLVED |
| ab0e0351 | **Data Boundary Diagnosis:** Investigated LanceDB blindspots. Proved that LanceDB cannot answer queries about August/September because the `talker_cartridge.lance` vector DB only contains audio processed up to July 10, 2026. The new audio doesn't even exist on the local drive yet. | ✅ RESOLVED |
| 46a36164 | **Issue #4 (Background Sync Daemon):** Implemented `core/sync_daemon.sh` with rclone syncing for audio and SMS, auto-unzipping, flock lock safety, systemd user service/timer (`aim-sync.timer` running every 15m), and comprehensive 8-test suite in `core/test_sync_daemon.py`. Promoted to `main`. | ✅ RESOLVED |
| 46a36164 | **Issue #1 (MMS Base64 Extraction):** Refactored `core/ingest_sms.py` to stream-parse `<mms>` tags, extract Base64 rich media payloads (images, video, audio, PDFs) into `conversations/media/` with MD5 hash deduplication, embed relative Markdown links, and preserve multiline entries in chronological sorting. Tested with 6 unit tests in `core/test_ingest_sms.py`. Promoted to `main`. | ✅ RESOLVED |
| 46a36164 | **Issue #2 (LanceDB Daily Notes Vector Injection):** Implemented `core/ingest_to_lancedb.py` with sliding window temporal chunking, date anchoring (`[Date: YYYY-MM-DD]`), multiline bullet group preservation, idempotent session tracking against `talker_cartridge.lance` table `fragments` (`type: "daily_note"`), 768-dim `nomic-embed-text` embeddings, table optimization, and FTS indexing. Tested with 3 unit tests in `core/test_ingest_to_lancedb.py`. Promoted to `main`. | ✅ RESOLVED |
| 46a36164 | **Issue #3 (Obsidian Calendar UI & Vault Integration):** Implemented `core/obsidian_vault.py` with turnkey `.obsidian/` vault generation, Liam Cain's official Calendar community plugin preconfigured, and standardized YAML frontmatter across 2,031 Daily Notes with tags (`daily-note`, `calendar`, `timeline`, `exocortex`). Tested with 6 unit tests in `core/test_obsidian_vault.py`. Promoted to `main`. | ✅ RESOLVED |
| 46a36164 | **Issues #5 & #7 (Memory Wiki Architecture Updates):** Formalized architecture and operational runbooks in `memory-wiki/pages/architecture.md` and `memory-wiki/pages/obsidian_calendar_integration.md`. Promoted to `main`. | ✅ RESOLVED |
| 46a36164 | **Open Source Migration (Issues #8–#11):** Stripped hardcoded user-specific paths, replaced with dynamic `AIM_MEMORY_PATH` variables, ignored `joshua_os`, and unified local directory as `aim-calendar`. Wiki fully updated. | ✅ RESOLVED |
| e6e0b99 | **Audit Pass 1 & 2 Remediation (Issues #15–#19 / CAL-001–CAL-013):** Rewrote `README.md`/`AGENTS.md`, scrubbed secrets/PII across git history, implemented incremental XML manifest tracking (`.processed_xml_manifest.json`) and superseded backup pruning (~192 GB reclaimed locally), wired diarized call transcript interleaving into Daily Notes, and deduplicated systemd logging. | ✅ RESOLVED |
| e6e0b99 | **Phase 2 Multimodal Visual Translation & Calendar Sync (Issues #13–#14):** Implemented `core/llm_provider.py` (`AIM_LLM_PROVIDER=auto|ollama|gemini`), `core/translate_media.py` (`locomo-v2` cache + `> [Visual Context: ...]` injection), and `core/calendar_sync.py` (dual-track Retrospective Dossiers & Prospective Appointments, `.ics` feeds, and deterministic Google Calendar API v3 upsert). | ✅ RESOLVED |
| 37ea2104 | **Issue #20 (`42e7e53`) & Wiki Topology (`4310dc7`, `b166fb4`):** Reconciled 7-phase `architecture.md`, created `calendar_intelligence_sync.md` and `storage_topology_and_sync_strategy.md` (3-tier Cold Backup vs. Cloud Dropzone vs. Active Workspace, Android 2,000-call rolling cap, Rolling 7-Day SMS diff strategy, Monthly Call-Log Anchor policy). | ✅ RESOLVED |
| 37ea2104 | **Cloud Dropzone Cleanup & Secondary App Isolation:** Reclaimed `225.84 GiB` of verified superseded cumulative SMS/call backups from remote Drive (keeping latest SMS + monthly call-log anchors), restored secondary custom app backup folder intact from Drive Trash, and isolated it from live ingestion via untracked `.env` (`GDRIVE_ADFREE_SMS_PATH="${GDRIVE_SMS_PATH}"`). | ✅ RESOLVED |
| 37ea2104 | **Catch-Up Audio Import & Issue #23 OOM Safeguards (`aa0aa0d`):** Imported `1,521` non-overlapping `.amr` + `.props` calls (`2026-07-11` → `2026-11-10`, total `15,060`), completed Stages 1–2 (`15,060` drafted, `+1,154` Golden), hardened `core/batch_diarize.py` with 10-min audio chunking, `gc.collect()` + `malloc_trim(0)`, 4-thread cap, and smallest-first ordering (`47/47` tests passing), launched OOM-safe `aim_diarize` `tmux` watchdog, and filed cross-repo `BrianV1981/Ad-Free-SMS-Backup-Restore#24`. | ✅ RESOLVED |
| 37ea2104 | **Issue #24 AMR Frame Duration Fix (`c2ae857`) & 100% Catch-Up Diarization Completion (`600e448`):** Implemented exact RFC 4867 AMR-NB/AMR-WB 20ms frame counting and `wave` EOF guards in `core/batch_diarize.py` (`51/51` unit tests passing), completed all `11,622 / 11,622` Golden call diarizations (`0` errors, `0` quarantined), backfilled `talker_cartridge.lance` to `175,211` fragments (`11,333` audio sessions + `2,146 / 2,146` Daily Notes through `2026-12-05`), and documented quiet-caller `dynaudnorm` + `vad_filter=False` audio recovery. | ✅ RESOLVED |
| 37ea2104 | **Permanent `aim-google` OAuth Refresh & Cross-Repo SMTP Decoupling Ticket:** Re-authenticated `ops@example.com` permanently in `~/.config/aim-google/bin/aim-google` (`--services=calendar,gmail --readonly --force-consent --manual`) and opened private ticket `BrianV1981/aim-example#249` (pre-phase to `#238`) for decoupling `WP Mail SMTP` from paid `mailer@work.example.com` Workspace seat using Bluehost SMTP. | ✅ RESOLVED |
| 37ea2104 | **Issues #25, #26, #27, #28 Promoted to `origin/main` (`f6c2a54`) & Live Receiver Deployed:** Shipped Delta Sync v1 HTTP/Tailscale receiver (`core/ingest_receiver.py`, binary MMS in `core/ingest_sms.py`, `e76cb99`), harness-agnostic IMAP email ingestion & `.eml` archiver (`core/ingest_email.py` wired into `core/sync_daemon.sh`, `48874bb`), Zero-OAuth `.ics` Calendar read docs (`README.md`, `8d992b2`), and direct CLI `sys.path` import fix (`f6c2a54`). Verified **`65/65`** unit tests passing on `main`, locked Delta Sync v1 contract via A-Mail with `aim-sms` & `aim-mobile-backup`, configured untracked `.env`, and deployed live `aim-receiver.service` (`active`, `0.0.0.0:8765`, `/api/v1/health` OK). | ✅ RESOLVED |

---

## 1. PROJECT IDENTITY
A.I.M. Calendar (Actual Intelligent Memory Calendar) is an Enterprise Exocortex that unifies chronological phone call transcripts, SMS/MMS logs, visual media descriptions, and structured calendar events into a searchable, multimodal vector database (LanceDB) and Obsidian/Google Calendar timeline.

### Your Knowledge Base
*   **Root Documentation:** `/path/to/aim-calendar/memory-wiki/index.md`
*   **Architecture (7 Phases + OOM/EOF-Safe Diarization):** `/path/to/aim-calendar/memory-wiki/pages/architecture.md`
*   **LanceDB Cartridge & Windows 11 Ollama Runbook:** `/path/to/aim-calendar/memory-wiki/pages/lancedb_cartridge.md`
*   **Storage Topology & Diff Sync Strategy:** `/path/to/aim-calendar/memory-wiki/pages/storage_topology_and_sync_strategy.md`
*   **MMS Visual Translation (`locomo-v2`):** `/path/to/aim-calendar/memory-wiki/pages/mms_multimodal_translation.md`
*   **Calendar Intelligence & Cloud Sync:** `/path/to/aim-calendar/memory-wiki/pages/calendar_intelligence_sync.md`
*   **Obsidian Integration:** `/path/to/aim-calendar/memory-wiki/pages/obsidian_calendar_integration.md`
*   **Joshua OS Rules:** `/path/to/aim-calendar/AGENTS.md` (MUST READ for GitOps workflow `aim fix` / `aim promote`)

---

## 2. YOUR MISSION: LIVE `dev-phone` DELTA SYNC SMOKE TEST, IMAP EMAIL ACTIVATION & HOUSEKEEPING
`aim-calendar` `main` (`f6c2a54`) has **`65/65`** unit tests passing, `aim-sync.timer` is `active`, and the self-hosted Delta Sync v1 receiver (`aim-receiver.service`) is **live on port `8765`** (`{"status": "ok", "service": "aim-calendar-receiver", "version": "1.0"}`). The next milestone is closing the end-to-end live pipeline across Android Delta Sync and IMAP email so post-`2026-12-02` SMS/MMS, post-`2026-11-10` TalkerACR audio, and business emails flow automatically into Daily Notes and LanceDB.

### Execution Queue (in order)
#### 1️⃣ End-to-End `dev-phone` Smoke Push with `aim-mobile-backup` (Port `8765`)
**Problem:** `aim-receiver.service` is live on `0.0.0.0:8765` with `AIM_ALLOWED_DEVICES="dev-phone,prod-primary"` and `AIM_PROD_DEVICES="prod-primary"`, but the first real Android test bundle from `aim-mobile-backup` (`Ad-Free-SMS-Backup-Restore#24`) has not yet been pushed over LAN/Tailscale.
**Fix:** With Operator approval (`--operator-approved`), notify `aim-mobile-backup` via A-Mail (omit `--wake` — Windows 11 `agy-desktop-sidecar`) that port `8765` is live, verify Windows Firewall allows inbound TCP `8765` if testing from phone over LAN (`192.168.4.20:8765`) or Tailscale, and verify the first `dev-phone` ZIP lands in `conversations/delta_inbox/dev-phone/` and extracts strictly into `conversations/delta_staging/dev-phone/` without touching production Daily Notes or `TalkerACR/All/`.
**Key files:** `/path/to/aim-calendar/core/ingest_receiver.py`, `/path/to/aim-calendar/.env`, `/path/to/.config/systemd/user/aim-receiver.service`

#### 2️⃣ Activate Production IMAP Email Ingestion & `.eml` Vault Archiving (Issue #26)
**Problem:** `core/ingest_email.py` is shipped and wired into `core/sync_daemon.sh`, but no `EMAIL_IMAP_*` credentials are configured in untracked `.env` yet, so business emails (`ops@example.com` and paid Workspace accounts pending migration like `team@work.example.com`) are not yet being ingested into Daily Notes or archived verbatim to `.eml`.
**Fix:** When Operator supplies Gmail App Passwords / Bluehost IMAP credentials, add `EMAIL_IMAP_*` / `EMAIL_ARCHIVE_RAW=1` to untracked `.env`, run a `--dry-run` / initial `--archive-raw` pass of `/path/to/aim-calendar/.venv/bin/python3 core/ingest_email.py`, and verify chronological interleaving + LanceDB re-indexing.
**Key files:** `/path/to/aim-calendar/core/ingest_email.py`, `/path/to/aim-calendar/core/sync_daemon.sh`, `/path/to/aim-calendar/.env`

#### 3️⃣ Clean Up Superseded Worktree `workspace/issue-21` & Close Issue #21
**Problem:** Earlier handoff worktree `/path/to/aim-calendar/workspace/issue-21` (`fix/issue-21`, open Issue #21) was never promoted and is superseded by direct-to-`main` handoff updates (`AGENTS.md` §9).
**Fix:** With Operator confirmation, remove `workspace/issue-21` (`git worktree remove workspace/issue-21 && git branch -D fix/issue-21`) and close Issue #21 (`gh issue close 21 --repo BrianV1981/aim-calendar`).
**Key files:** `/path/to/aim-calendar/workspace/issue-21`

---

## 3. DETAILED ANALYSIS / BREAKDOWN
Current verified data horizons & runtime state as of `2026-12-26 08:15 EST`:
1. **Live Services:**
   * `aim-receiver.service`: `active (running)`, `enabled`, bound to `0.0.0.0:8765` (`14.0M` RAM), `GET http://127.0.0.1:8765/api/v1/health` → `200 {"status": "ok", "service": "aim-calendar-receiver", "version": "1.0"}`, LAN IP `192.168.4.20`.
   * `aim-sync.timer`: `active` (runs `core/sync_daemon.sh` every 15m).
2. **TalkerACR Audio (`TalkerACR/All/`):** `15,060` `.amr` + `15,060` `.props/*.json` (`2023-08-21` → `2026-11-10`; zero overlap between original `13,539` and imported `1,521`).
3. **Draft & Diarized Transcripts (`conversations/`, `conversations_diarized/`):** `15,060 / 15,060` drafted (`11,622` Golden, `3,349` Garbage, `89` empty/unclassified); `11,622 / 11,622` Golden diarized (`100%`, uniform `model: large-v3 + pyannote`, `0` errors, `0` quarantined).
4. **SMS / MMS / Call Logs (`conversations/daily_notes/` & `conversations/media/`):** `2,166` Daily Notes (`2020-10-05.md` → `2026-12-25.md`); `7,730` unique MD5 media files; Call Logs synced through `2026-12-25`; SMS/MMS last synced `2026-12-02` (`sms-20261202045641.xml`).
5. **LanceDB (`talker_cartridge.lance`) & OAuth:** Vector DB + FTS active; `ops@example.com` permanently re-authorized in `~/.config/aim-google/bin/aim-google` (`calendar,gmail`, readonly).

---

## 4. IMPLEMENTATION STRATEGY
1. **Maintain GitOps Integrity:** Application code changes MUST strictly adhere to `./aim fix <issue>` and `./aim promote` (`AGENTS.md` §8), while `memory-wiki/` and `HANDOFF.md` push directly to `origin/main` (`AGENTS.md` §9).
2. **Preserve Test Suite Health:** Always run `/path/to/aim-calendar/.venv/bin/python3 -u -m unittest discover -s core -p "test_*.py"` (`65/65` currently passing) before promoting any branch.
3. **Respect Python Venv Separation:** Audio ML scripts (`batch_ingest.py`, `batch_diarize.py`, `build_cartridge.py`) and `aim-receiver.service` MUST run under `/path/to/aim-calendar/.venv/bin/python3` (which has `faster_whisper`, `pyannote`, `lancedb`, `yaml`).
4. **A-Mail Cross-OS Protocol (`AGENTS.md` §8c):** Both `aim-sms` and `aim-mobile-backup` run on Windows 11 (`driver=agy-desktop-sidecar`) — ALWAYS omit `--wake` when messaging them from WSL2, and require `--operator-approved` before initiating new outbound dispatches.

---

## 5. THE CRITICAL TRAPS & WARNINGS
> **⚠️ EPISTEMIC / OPERATIONAL WARNINGS**
*   **WSL2 15 GB RAM Ceiling:** Never run `core/batch_diarize.py` without `--chunk-seconds 600 --cpu-threads 4` (defaults since `aa0aa0d`). Unchunked 35–127 min calls spike Pyannote + Whisper `large-v3` past 6+ GB and trigger Linux `global_oom` alongside Docker/Chrome.
*   **Production Device Isolation on Port `8765`:** `.env` sets `AIM_ALLOWED_DEVICES="dev-phone,prod-primary"` and `AIM_PROD_DEVICES="prod-primary"`. Never add test devices to `AIM_PROD_DEVICES` — only `prod-primary` writes into `conversations/daily_notes/`, `conversations/media/`, and `TalkerACR/All/`.
*   **Windows Firewall for Inbound LAN/Tailscale TCP `8765`:** WSL2 mirrors `127.0.0.1` and LAN ports with Windows 11, but inbound connections from an Android phone to `192.168.4.20:8765` or Tailscale IP `:8765` may require a Windows Defender Firewall inbound allow rule for TCP `8765`.
*   **`aim-projects` Default Repo Trap:** Bare `./aim projects` defaults to `BrianV1981/aim-joshua` (not `aim-calendar`); always verify repo/project target before mutating board state.
*   **Android 2,000-Call Rolling Cap & Secondary App Isolation:** `calls-*.xml` retains ~3.5 months on-device (never prune monthly anchor `calls-*.xml` on Drive); `.env` keeps `GDRIVE_ADFREE_SMS_PATH="${GDRIVE_SMS_PATH}"`.
*   **PII & Secret Hygiene (`CAL-001`):** Never commit `AIM_DELTA_TOKEN`, IMAP passwords, API keys, personal phone numbers, or customer names to tracked files; keep secrets strictly in untracked `.env` (view token locally via `grep AIM_DELTA_TOKEN .env`).
*   **Quiet-Caller Silero VAD Clipping:** On `.amr` phone calls with quiet remote-caller audio, `vad_filter=True` can clip remote speech. Recover full remote speech in memory via `ffmpeg -af dynaudnorm=f=150:g=15 -ar 16000 -ac 1 -f s16le -` piped to `faster_whisper` (`vad_filter=False`).
*   **Windows 11 Ollama Mirrored Mode:** WSL2 shares `127.0.0.1:11434` with Windows 11 Ollama; keep WSL `ollama.service` disabled and check `%LOCALAPPDATA%\Ollama\app.log` if embeddings hit `Connection refused` ("Ghost Tray UI").
*   **Root Unstaged Exoskeleton Shim:** Local root `.gitignore` and `aim` carry unstaged `joshua_os` shim diffs (plus untracked `diarize_errors.log.pre_issue24`) — never use `git add .`; stash `.gitignore aim` before running `./aim promote` and pop afterward.

---

## 6. KEY PATHS
*   **Delta Sync v1 Receiver & Service:** `/path/to/aim-calendar/core/ingest_receiver.py`, `/path/to/aim-calendar/core/test_ingest_receiver.py`, `/path/to/.config/systemd/user/aim-receiver.service`
*   **IMAP Email Ingestion & `.eml` Archiver:** `/path/to/aim-calendar/core/ingest_email.py`, `/path/to/aim-calendar/core/test_ingest_email.py`
*   **Daemon/Cron Entrypoint:** `/path/to/aim-calendar/core/sync_daemon.sh` (`aim-sync.timer` every 15m)
*   **OOM-Safe Diarizer & Tests:** `/path/to/aim-calendar/core/batch_diarize.py`, `/path/to/aim-calendar/core/test_batch_diarize.py`
*   **XML & Transcript Ingestion:** `/path/to/aim-calendar/core/ingest_sms.py`
*   **Hybrid LLM/Vision Provider & Translator:** `/path/to/aim-calendar/core/llm_provider.py`, `/path/to/aim-calendar/core/translate_media.py`
*   **Vectorization (LanceDB):** `/path/to/aim-calendar/core/build_cartridge.py`, `/path/to/aim-calendar/core/ingest_to_lancedb.py`
*   **Calendar Intelligence & GCal Sync:** `/path/to/aim-calendar/core/calendar_sync.py`
*   **Local Secrets/Overrides (Untracked):** `/path/to/aim-calendar/.env`
*   **Data Vault & Cartridge:** `/path/to/aim-calendar/conversations/`, `/path/to/aim-calendar/conversations_diarized/`, `/path/to/aim-calendar/talker_cartridge.lance`

---

## 7. THE FULL PICTURE / WHAT COMES AFTER
1. **Immediate (End-to-End Delta Sync Smoke Test):** Validate live Android `dev-phone` push from `aim-mobile-backup` (`Ad-Free-SMS-Backup-Restore#24`) to `aim-receiver.service` (`:8765`), then promote `prod-primary` once verified to replace clunky Google Drive XML snapshots for SMS, binary MMS, Calls, and TalkerACR audio.
2. **Short-Term (Email Ingestion & Workspace Seat Retirement):** Configure `EMAIL_IMAP_*` in `.env` to ingest `ops@example.com` and archive `team@work.example.com` verbatim (`--archive-raw` `.eml`) before retiring paid Google Workspace seats (alongside `BrianV1981/aim-example#249` / `#238` for `mailer@work.example.com`).
3. **Housekeeping:** Remove superseded `workspace/issue-21` and close Issue #21 upon Operator confirmation; optionally fix two `ResourceWarning: unclosed file` lines in `core/test_ingest_email.py` (`L407`, `L477`) in a future PR.

---

## 8. OPERATOR PREFERENCES
*   **Uniform Local Audio Archive:** Operator prefers keeping all call transcripts 100% local (`large-v3 + pyannote`) rather than mixing cloud ASR APIs.
*   **Harness-Agnostic Pipelines:** Avoid locking email/calendar/SMS ingestion into vendor- or harness-specific features (prefer standard IMAP, `.ics`, HTTP/Tailscale ZIP contracts).
*   **Zero Phone Deletions & Strict Production Isolation:** Handset retains full multi-year customer history; dev phone tests must stay isolated from production Daily Notes and `TalkerACR/All/`.
*   **Zero-UI Agentic Execution & Strict GitOps:** Explicit Operator consent required before promoting code branches to `main` or sending new outbound A-Mail dispatches; never silently mutate production/backup data.

---

## 9. IMMEDIATE NEXT STEPS
1. Verify baseline repo, services, and test health: `git status --short && systemctl --user is-active aim-receiver.service aim-sync.timer && curl -sS http://127.0.0.1:8765/api/v1/health && /path/to/aim-calendar/.venv/bin/python3 -u -m unittest discover -s core -p "test_*.py"` (`65/65` expected OK).
2. Check A-Mail inbox at turn boundary (`aim-mail --mailbox-dir "/mnt/c/Users/operator/.aim/mailbox" check aim-calendar`) for any `aim-mobile-backup` or `aim-sms` updates.
3. Ask Operator whether to (a) ping `aim-mobile-backup` via A-Mail to run the first `dev-phone` smoke push against port `8765`, (b) configure `EMAIL_IMAP_*` in `.env` for live email ingestion / `.eml` archiving, or (c) remove superseded `workspace/issue-21` and close Issue #21.
