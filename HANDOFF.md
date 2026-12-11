# A.I.M. Calendar — Engineering Handoff

> **Updated:** 2026-12-11T18:33:00-05:00
> **Updated by:** Agent (Session ID: 37ea2104-72c1-4480-8c23-24d90175557f)
> **Priority Mission:** Execute Handset Incremental Diff Cutover (or Self-Hosted Delta Receiver), Refresh `aim-google` OAuth, and Clean Up Superseded Issue #21 Worktree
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

---

## 1. PROJECT IDENTITY
A.I.M. Calendar (Actual Intelligent Memory Calendar) is an Enterprise Exocortex that unifies chronological phone call transcripts, SMS/MMS logs, visual media descriptions, and structured calendar events into a searchable, multimodal vector database (LanceDB) and Obsidian/Google Calendar timeline.

### Your Knowledge Base
*   **Root Documentation:** `/home/kingb/aim-calendar/memory-wiki/index.md`
*   **Architecture (7 Phases + OOM/EOF-Safe Diarization):** `/home/kingb/aim-calendar/memory-wiki/pages/architecture.md`
*   **LanceDB Cartridge & Windows 11 Ollama Runbook:** `/home/kingb/aim-calendar/memory-wiki/pages/lancedb_cartridge.md`
*   **Storage Topology & Diff Sync Strategy:** `/home/kingb/aim-calendar/memory-wiki/pages/storage_topology_and_sync_strategy.md`
*   **MMS Visual Translation (`locomo-v2`):** `/home/kingb/aim-calendar/memory-wiki/pages/mms_multimodal_translation.md`
*   **Calendar Intelligence & Cloud Sync:** `/home/kingb/aim-calendar/memory-wiki/pages/calendar_intelligence_sync.md`
*   **Obsidian Integration:** `/home/kingb/aim-calendar/memory-wiki/pages/obsidian_calendar_integration.md`
*   **Joshua OS Rules:** `/home/kingb/aim-calendar/AGENTS.md` (MUST READ for GitOps workflow `aim fix` / `aim promote`)

---

## 2. YOUR MISSION: COMPLETE HANDSET INCREMENTAL DIFF CUTOVER & OAUTH / WORKTREE HYGIENE
All historical catch-up audio diarization (`11,622 / 11,622` Golden calls through `2026-11-10`) and LanceDB vectorization (`175,211` fragments across `11,333` audio sessions and `2,146 / 2,146` Daily Notes through `2026-12-05`) are **100% complete** with `51/51` unit tests passing. The remaining gap is closing the live handset-to-workspace delta loop so new post-`2026-11-13` SMS/MMS, post-`2026-11-10` TalkerACR audio, and post-`2026-12-05` call logs flow incrementally without multi-gigabyte full snapshots.

### Execution Queue (in order)
#### 1️⃣ Handset Cutover & Self-Hosted Delta Receiver
**Problem:** Post-`2026-11-13` SMS/MMS, post-`2026-11-10` TalkerACR audio, and post-`2026-12-05` call logs remain on the handset until handset sync switches to incremental diff mode (or `BrianV1981/Ad-Free-SMS-Backup-Restore#24` is built).
**Fix:** Assist Operator with either (a) switching `SMS Backup & Restore` to a **Rolling 7-Day Window** + reconnecting TalkerACR cloud upload, or (b) building the companion `core/ingest_receiver.py` Tailscale HTTP delta endpoint for `Ad-Free-SMS-Backup-Restore#24`.
**Key files:** `/home/kingb/aim-calendar/core/sync_daemon.sh`, `/home/kingb/aim-calendar/.env`, `/home/kingb/aim-calendar/memory-wiki/pages/storage_topology_and_sync_strategy.md`

#### 2️⃣ Refresh Expired `aim-google` OAuth Tokens (`invalid_grant`)
**Problem:** Live Calendar/Gmail queries via `~/go/bin/aim-google` currently fail with `oauth2: "invalid_grant"` across configured Google accounts.
**Fix:** When Operator wants live Google Calendar/Gmail queries or `core/calendar_sync.py` cloud upserts restored, prompt Operator to run interactive `AIM_GOOGLE_KEYRING_PASSWORD="<password>" ~/go/bin/aim-google auth add <account>` in WSL.
**Key files:** `/home/kingb/aim-calendar/core/calendar_sync.py`

#### 3️⃣ Clean Up Superseded Worktree `workspace/issue-21` & Close Issue #21
**Problem:** Earlier handoff worktree `/home/kingb/aim-calendar/workspace/issue-21` (`fix/issue-21`, open Issue #21) was never promoted and is superseded by direct-to-`main` handoff updates (`AGENTS.md` §9).
**Fix:** With Operator confirmation, remove `workspace/issue-21` (`git worktree remove workspace/issue-21 && git branch -D fix/issue-21`) and close Issue #21 (`gh issue close 21`).
**Key files:** `/home/kingb/aim-calendar/workspace/issue-21`

---

## 3. DETAILED ANALYSIS / BREAKDOWN
Current verified data horizons as of `2026-12-11 18:33 EST`:
1. **TalkerACR Audio (`TalkerACR/All/`):** `15,060` `.amr` + `15,060` `.props/*.json` (`2023-08-21` → `2026-11-10`; zero overlap between original `13,539` and imported `1,521`).
2. **Draft & Classified Transcripts (`conversations/`):** `15,060 / 15,060` drafted (`11,622` Golden, `3,349` Garbage, `89` empty/unclassified).
3. **Diarized Transcripts (`conversations_diarized/`):** `11,622 / 11,622` complete (`100%`, uniform `model: large-v3 + pyannote`, `0` errors, `0` quarantined).
4. **SMS / MMS / Call Logs (`conversations/daily_notes/` & `conversations/media/`):** `2,146` Daily Notes (`2020-10-05.md` → `2026-12-05.md`); SMS/MMS synced through `2026-11-13` (`86,490` msgs, `7,594` unique MD5 media files); Call Logs synced through `2026-12-05` (subject to Android's 2,000-call rolling cap).
5. **LanceDB (`talker_cartridge.lance`):** `175,211` total vectorized fragments (`11,333` audio sessions + `2,146 / 2,146` Daily Notes through `2026-12-05`) with FTS index active.

---

## 4. IMPLEMENTATION STRATEGY
1. **Maintain GitOps Integrity:** Application code changes MUST strictly adhere to `./aim fix <issue>` and `./aim promote` (`AGENTS.md` §8), while `memory-wiki/` and `HANDOFF.md` push directly to `origin/main` (`AGENTS.md` §9).
2. **Preserve Test Suite Health:** Always run `python3 -m unittest discover -s core -p "test_*.py"` (`51/51` currently passing) before promoting any branch.
3. **Respect Python Venv Separation:** Audio ML scripts (`batch_ingest.py`, `batch_diarize.py`, `build_cartridge.py`) MUST run under `/home/kingb/aim-calendar/.venv/bin/python3` (which has `faster_whisper`, `pyannote`, `lancedb`, `yaml`); `joshua_os/venv` does not include Whisper/Pyannote.

---

## 5. THE CRITICAL TRAPS & WARNINGS
> **⚠️ EPISTEMIC / OPERATIONAL WARNINGS**
*   **WSL2 15 GB RAM Ceiling:** Never run `core/batch_diarize.py` without `--chunk-seconds 600 --cpu-threads 4` (now defaults in `aa0aa0d`). Unchunked 35–127 min calls spike Pyannote + Whisper `large-v3` past 6+ GB and trigger Linux `global_oom` alongside Docker/Chrome.
*   **Android 2,000-Call Rolling Cap:** `calls-*.xml` only retains ~3.5 months of history on-device; never prune monthly anchor `calls-*.xml` files on Drive (keep 1/month + latest).
*   **Secondary App Isolation:** `.env` sets `GDRIVE_ADFREE_SMS_PATH="${GDRIVE_SMS_PATH}"` so custom app development backups never contaminate production Daily Notes or LanceDB.
*   **PII & Secret Hygiene (`CAL-001`):** Never commit API keys, personal phone numbers, customer names, or private Google Drive folder names to tracked files; keep host overrides strictly in untracked `.env`.
*   **Quiet-Caller Silero VAD Clipping:** On `.amr` phone calls with quiet remote-caller audio, `vad_filter=True` can clip remote speech (e.g., spelled addresses). Recover full remote speech on demand in memory via `ffmpeg -af dynaudnorm=f=150:g=15 -ar 16000 -ac 1 -f s16le -` piped to `faster_whisper` (`vad_filter=False`).
*   **Windows 11 Ollama Mirrored Mode:** WSL2 shares `127.0.0.1:11434` with Windows 11 Ollama; keep WSL `ollama.service` disabled and check `%LOCALAPPDATA%\Ollama\app.log` if embeddings hit `Connection refused` ("Ghost Tray UI").
*   **Root Unstaged Exoskeleton Shim:** Local root `.gitignore` and `aim` carry unstaged `joshua_os` shim diffs (plus untracked `diarize_errors.log.pre_issue24`) — never use `git add .`; stash `.gitignore aim` before running `./aim promote` and pop afterward.

---

## 6. KEY PATHS
*   **Daemon/Cron Entrypoint:** `/home/kingb/aim-calendar/core/sync_daemon.sh` (`aim-sync.timer` every 15m)
*   **OOM-Safe Diarizer & Tests:** `/home/kingb/aim-calendar/core/batch_diarize.py`, `/home/kingb/aim-calendar/core/test_batch_diarize.py`
*   **XML & Transcript Ingestion:** `/home/kingb/aim-calendar/core/ingest_sms.py`
*   **Hybrid LLM/Vision Provider & Translator:** `/home/kingb/aim-calendar/core/llm_provider.py`, `/home/kingb/aim-calendar/core/translate_media.py`
*   **Vectorization (LanceDB):** `/home/kingb/aim-calendar/core/build_cartridge.py`, `/home/kingb/aim-calendar/core/ingest_to_lancedb.py`
*   **Calendar Intelligence & GCal Sync:** `/home/kingb/aim-calendar/core/calendar_sync.py`
*   **Live Catch-Up Log & Runner:** `/home/kingb/aim-calendar/batch_2026-12-03.log`, `/home/kingb/.gemini/antigravity-cli/brain/37ea2104-72c1-4480-8c23-24d90175557f/scratch/run_audio_catchup.sh`
*   **Data Vault & Cartridge:** `/home/kingb/aim-calendar/conversations/`, `/home/kingb/aim-calendar/conversations_diarized/`, `/home/kingb/aim-calendar/talker_cartridge.lance`

---

## 7. THE FULL PICTURE / WHAT COMES AFTER
1. **Immediate (Handset Cutover):** Switch `SMS Backup & Restore` to Rolling 7-Day Window + reconnect TalkerACR upload so daily diffs stay tiny (`<50 MB`) with zero phone deletions, bringing post-`2026-11-13` SMS/MMS and post-`2026-11-10` call audio current.
2. **Short-Term (OAuth & Housekeeping):** Re-authenticate expired `aim-google` OAuth tokens (`invalid_grant`) and clean up superseded `workspace/issue-21` / Issue #21 with Operator confirmation.
3. **Long-Term (Self-Hosted Delta Sync):** Build `BrianV1981/Ad-Free-SMS-Backup-Restore#24` (Kotlin `WorkManager` 4-stream Tailscale delta shipper) + companion `core/ingest_receiver.py` HTTP receiver in `aim-calendar`, removing Google Drive from the loop entirely and adding an optional mobile "Ask A.I.M." search UI.

---

## 8. OPERATOR PREFERENCES
*   **Uniform Local Audio Archive:** Operator prefers keeping all call transcripts 100% local (`large-v3 + pyannote`) rather than mixing cloud ASR APIs.
*   **Zero Phone Deletions:** Handset retains full multi-year customer message/photo history; all sync engineering must be incremental/diff-based.
*   **Zero-UI Agentic Execution & Strict GitOps:** Explicit Operator consent required before promoting code branches to `main`; never silently mutate production/backup data.

---

## 9. IMMEDIATE NEXT STEPS
1. Verify baseline repository & test health: `git status --short && python3 -m unittest discover -s core -p "test_*.py"` (`51/51` expected OK).
2. Check current ingested horizons before answering RAG lifelog queries: `ls -1 /home/kingb/aim-calendar/conversations/daily_notes/*.md | tail -n 5` and `ls -1 /home/kingb/aim-calendar/TalkerACR/All/*.amr | sort | tail -n 5`.
3. Ask Operator whether to proceed with (a) handset Rolling 7-Day diff cutover, (b) `core/ingest_receiver.py` for `BrianV1981/Ad-Free-SMS-Backup-Restore#24`, or (c) `workspace/issue-21` + `aim-google` OAuth cleanup.
