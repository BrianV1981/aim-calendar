# A.I.M. Calendar — Engineering Handoff

> **Updated:** 2026-12-28T04:05:00-05:00
> **Updated by:** Agent (Session ID: 36f873c3-5152-4eb2-abf3-bd582e71794a)
> **Priority Mission:** Verify Completion of Live `aim_diarize` & `aim_email_sync` Backfills (Confirm `aim-sync.timer` Re-Enabled), Index Google Calendar History into LanceDB, Optionally Enable `aim-calendar-ui.service`, and Wire Scheduled `bwrap` Cron / Dedicated Email for Private Offline Co-Agent `/path/to/offline-assistant`
> **Operator:** Brian Vasquez (`@BrianV1981`)

---

## 0. COMPLETED WORK (DO NOT REVISIT)
| Session | Work | Status |
|---------|------|--------|
| ab0e0351 | **Rebrand & OS Migration:** Replaced legacy `aim-agy_os` with `joshua_os`, analyzed 11GB XML MMS payloads (~22,000 Base64 attachments), and diagnosed LanceDB horizon boundaries. | ✅ RESOLVED |
| 46a36164 | **Core Pipelines (Issues #1–#11):** Built `core/sync_daemon.sh` (`aim-sync.timer`), streaming MMS Base64 extraction (`core/ingest_sms.py`), LanceDB Daily Notes vector injection (`core/ingest_to_lancedb.py`), turnkey Obsidian Calendar vault (`core/obsidian_vault.py`), and Open Source path decoupling (`AIM_MEMORY_PATH`). | ✅ RESOLVED |
| e6e0b99 | **Audit Remediation & Phase 2 Intelligence (Issues #13–#19):** Scrubbed secrets/PII across git history, added incremental XML manifest & backup pruning (~192 GB reclaimed), wired diarized transcript interleaving, built `core/llm_provider.py` + `core/translate_media.py` (`locomo-v2`) + `core/calendar_sync.py` (Retrospective Dossiers + Prospective Appointments + `.ics` + GCal upsert). | ✅ RESOLVED |
| 37ea2104 | **OOM/EOF Diarization Hardening & Catch-Up (`#20`, `#23`, `#24`):** Hardened `core/batch_diarize.py` with 10-min chunking, `malloc_trim(0)`, 4-thread cap, and RFC-4867 exact AMR frame duration + `wave` EOF guards; completed `11,622 / 11,622` Golden diarizations (`0` errors) and backfilled `talker_cartridge.lance` (`175,211` fragments). Reclaimed `225.84 GiB` on Drive. | ✅ RESOLVED |
| 37ea2104 | **Delta Sync v1 Receiver, IMAP Email & Zero-OAuth iCal (`#25`–`#28`, `f6c2a54`):** Shipped `core/ingest_receiver.py` (port `8765`, `aim-receiver.service`), `core/ingest_email.py` + `.eml` archiver, `GCAL_SECRET_ICAL_URL` docs, and CLI `sys.path` fixes; permanently refreshed `ops@example.com` in `aim-google` and filed `BrianV1981/aim-example#249`. | ✅ RESOLVED |
| 9622a7ac | **Modular CLI Onboarding Wizard, JSON Plugin Contract v1 & Browser-Popup Google OAuth 2.0 (`#29`, `3187170`, `659cdbe`):** Built `core/onboard.py`, `core/wizards/` (`base.py`, `env_store.py`, `email_wizard.py`, `oauth_flow.py`), `docs/ONBOARDING_WIZARD_CONTRACT.md`, and native SASL `XOAUTH2` support in `core/ingest_email.py`. Auto-discovers `~/.config/aim-google/credentials.json` and launches native Windows 11 browser via PowerShell `Start-Process`. Promoted to `main` (`82/82` tests). | ✅ RESOLVED |
| 9622a7ac | **Zero-Touch Delta → Diarization / LanceDB / Calendar Wiring (`#30`, `b74624c`) & Live `prod-primary` Cutover:** Stress-tested all `33` real `dev-phone` bundles in `/tmp` sandbox (`0` errors, `13,319` XML records, `1,408` media links / `0` broken, `10/10` `.amr`+`.props`, `delta=0` re-ingest idempotency). Added `_INGEST_LOCK`, flock-safe `.pending_pipeline.json`, `prod-primary` staging auto-cleanup, `.venv/bin/python3` resolution in `core/sync_daemon.sh`, and `--once --run-diarize` in `aim-sync.service`. Verified **`84/84`** tests on `main`, restarted live services, and received wife's live `prod-primary` catch-up (`10` ZIPs, `767 MB`, `+2,891` SMS/MMS/Call records through `2026-12-27.md`, `+246` media, `+701` TalkerACR `.amr` + `.props`). | ✅ RESOLVED |
| 36f873c3 | **Pipeline Hardening, Docs & Housekeeping (`#21`, `#31`–`#33`, `f02e3b0` → `ce194de`):** Fixed `ModuleNotFoundError: No module named 'core'` in `translate_media.py`, `calendar_sync.py`, and `sync_daemon.sh` (`PYTHONPATH` + `-u`); rebased & promoted `v1.3.0` docs + Emerald Matrix showcase (`#31`) and removed superseded `workspace/issue-21` (`#21`); ported OOM-safe 10-min ffmpeg chunking + `malloc_trim(0)` + `cpu_threads=4` + smallest-first ordering to `core/batch_ingest.py` (`#33`), finishing `15,761 / 15,761` (`100%`) drafts with `0` OOMs across four 4–6h calls and rolling into `classify_calls.py` → `batch_diarize.py`. | ✅ RESOLVED |
| 36f873c3 | **Option B Per-Mailbox Isolation, Composable Clusters & `.eml` Hydration (`#34`, `64cf3b8`):** Upgraded `core/ingest_email.py` with atomic per-mailbox vaults (`conversations/mailboxes/<acct>/`), opt-in primary merge (`AIM_EMAIL_MERGE_ACCOUNTS`), composable named clusters (`AIM_EMAIL_CLUSTERS_JSON` → `conversations/clusters/<cluster>/`), 250-msg checkpointing, and `--hydrate-from-archive`; added `--namespace` to `core/ingest_to_lancedb.py` and automatic cluster indexing/calendar sync to `core/sync_daemon.sh`. Connected 2 business OAuth mailboxes (`team_work` & `ops_work` → `business` cluster; personal Gmail token preserved/isolated) and hydrated/archived `46,453+` raw `.eml` files. | ✅ RESOLVED |
| 36f873c3 | **Multi-Account Bi-Directional Google Calendar (`#35`–`#39`, `e1b539d` → `f2eed88`):** Built `core/gcal_client.py` (paginated history + `syncToken` delta sync + `410` reset + live CRUD & popup/email reminders) and Module #2 `core/wizards/gcal_wizard.py` (`python3 core/onboard.py gcal`) with multi-slot `AIM_GCAL_N_*`, known-account picker, primary-first sorting, multi-choice isolation/cluster & IANA timezone pickers (`EST/CST/PST` normalization), and `sync_daemon.sh`/`calendar_sync.py` wiring. Connected 3 isolated Google Calendar accounts (`7` calendars, `3,053` active events, incl. `1,448` work jobs) and verified live write + email/popup reminders. | ✅ RESOLVED |
| 36f873c3 | **Standalone SaaS Emerald Matrix Web UI & `aim-plugin.json` v1 (`#40`–`#41`, `1994a74`, `1887f6a`):** Built zero-dependency stdlib server `core/web_ui.py` (`127.0.0.1:8766`, live in `tmux` session `aim_calendar_ui`), `aim-plugin.json` v1 manifest (ready for `aim-connect` host mounting), and SaaS-tier `core/web/index.html` adopting `aim-connect`'s 4 official semantic themes (`emerald`/`oled`/`light`/`navy`), official SVG `icon.svg`/`favicon.svg`, AIM-Analyst `.ld-mask-glass` refractive frames, Spotlight KPI cards, `Ctrl+K` Command Palette, Timeline/Month Navigator/Lightbox, and live Google Calendar scheduler/editor. Verified **`106/106`** unit tests on `main`, `0` open issues. | ✅ RESOLVED |
| 36f873c3 | **v1.4.0 Canonical User's Guide, Interactive Web Onboarding Wizard & Offline Co-Agent Bootstrap (`#42`, `d63c18d`):** Authored `docs/USER_GUIDE.md` wired identically into `core/onboard.py` (`--guide`, `--guide-section`, `--guide --json`, menu `g`) and `core/web_ui.py` (`GET /api/docs/user-guide` + in-app **User's Guide** tab); added `POST /api/onboard/<module>/test|apply` (shared `core/wizards/` contract with `set_routing`, `oauth_browser`, `sync_history`), interactive Web UI **Onboarding & Control** tab, optional `core/web_ui.py --install-systemd`, and updated `README.md`/`CHANGELOG.md`/`VERSION`/`aim-plugin.json` (`108/108` tests on `main`, `:8766` UI restarted on `v1.4.0`). Bootstrapped decoupled private offline co-agent `/path/to/offline-assistant/` (`5cca816`, zero remote + `pre-push` block, `bwrap` sandbox verified blocking host `.env`, working two-tier Auto-Handoff → Auto-Wiki consolidator). | ✅ RESOLVED |

---

## 1. PROJECT IDENTITY
A.I.M. Calendar (Actual Intelligent Memory Calendar) is an Enterprise Exocortex that unifies chronological phone call transcripts, SMS/RCS/MMS logs, emails, visual media descriptions, and structured calendar events into a searchable, multimodal vector database (LanceDB) and Obsidian/Google Calendar timeline.

### Your Knowledge Base
*   **Root Documentation:** `/path/to/aim-calendar/memory-wiki/index.md`
*   **Architecture (7 Phases + Zero-Touch Delta Sync):** `/path/to/aim-calendar/memory-wiki/pages/architecture.md`
*   **Modular Onboarding Wizard & JSON Plugin Contract v1:** `/path/to/aim-calendar/memory-wiki/pages/onboarding_wizard_contract.md`
*   **Option B Composable Clusters, Bi-Directional Google Calendar & Standalone SaaS UI:** `/path/to/aim-calendar/memory-wiki/pages/standalone_ui_and_gcal_clusters.md`
*   **LanceDB Cartridge & Windows 11 Ollama Runbook:** `/path/to/aim-calendar/memory-wiki/pages/lancedb_cartridge.md`
*   **Storage Topology & Diff Sync Strategy:** `/path/to/aim-calendar/memory-wiki/pages/storage_topology_and_sync_strategy.md`
*   **MMS Visual Translation (`locomo-v2`):** `/path/to/aim-calendar/memory-wiki/pages/mms_multimodal_translation.md`
*   **Calendar Intelligence & Cloud Sync:** `/path/to/aim-calendar/memory-wiki/pages/calendar_intelligence_sync.md`
*   **Obsidian Integration:** `/path/to/aim-calendar/memory-wiki/pages/obsidian_calendar_integration.md`
*   **Joshua OS Rules:** `/path/to/aim-calendar/AGENTS.md` (MUST READ for GitOps workflow `./aim fix` / `./aim promote`)

---

## 2. YOUR MISSION: CLOSE OUT LIVE BACKFILLS, INDEX GCAL HISTORY & WIRE SANDBOXED CO-AGENT CADENCE
`aim-calendar` `main` (`d63c18d`, **`v1.4.0`**) has **`108/108`** unit tests passing, **`0`** open issues, three live background `tmux` sessions (`aim_diarize`, `aim_email_sync`, `aim_calendar_ui` on `http://127.0.0.1:8766`), and a freshly bootstrapped private offline co-agent at `/path/to/offline-assistant/` (`5cca816`).

### Execution Queue (in order)
#### 1️⃣ Verify `aim_diarize` & `aim_email_sync` Completion + Confirm `aim-sync.timer` Re-Enabled
**Problem:** Two initial catch-up backfills were still in progress at handoff (`03:09 EST`):
- `aim_diarize` finished `15,761 / 15,761` (`100%`) audio drafts and is running `core/classify_calls.py` → `batch_diarize.py` → `build_cartridge.py` → `ingest_sms.py` → `ingest_to_lancedb.py` → `calendar_sync.py --recent 7`.
- `aim_email_sync` finished hydrating `team_work` (`25,395` `.eml`) and is pulling `ops_work` (`21,058` `.eml`) with 250-msg checkpointing; `aim-sync.timer` was paused during this initial backfill and is scripted to restart automatically at Step 4 of the backfill runner.
**Fix:** Check `tmux ls`, `sync_daemon.log`, `conversations_diarized/` count, `systemctl --user is-active aim-sync.timer`, and LanceDB/cluster counts. If `aim_email_sync` finished cleanly and `aim-sync.timer` is still `inactive`, start `aim-sync.timer`.
**Key files:** `/path/to/aim-calendar/sync_daemon.log`, `/path/to/aim-calendar/core/sync_daemon.sh`, `/path/to/aim-calendar/core/batch_diarize.py`

#### 2️⃣ Index Synced Google Calendar Vaults into LanceDB & Polish UTC Display
**Problem:** All `3` Google Calendar accounts (`7` calendars, `3,053` active events, including `1,448` work jobs on `ops@example.com`) are archived in `conversations/gcal_archive/` and rendered into isolated `conversations/gcal/<cal>/daily_notes/`, but have not yet been indexed into `talker_cartridge.lance` (`namespace=gcal:<cal>`). Also, `core/gcal_client.py` `format_gcal_event_for_daily_note()` displays UTC `Z` `dateTime` strings without `.astimezone()` local conversion, and `append_to_daily_files` prepends `- ` if someone opts into cluster merge (which can double-bullet `- - **[`).
**Fix:** Run `/path/to/aim-calendar/.venv/bin/python3 core/gcal_client.py sync --index-lancedb` (or index `conversations/gcal/ops_example.com/daily_notes/` under `--namespace gcal:ops_example.com`) and, with Operator approval, fix UTC-to-local display & double-bullet formatting in a clean worktree.
**Key files:** `/path/to/aim-calendar/core/gcal_client.py`, `/path/to/aim-calendar/core/ingest_to_lancedb.py`

#### 3️⃣ Optional `aim-calendar-ui.service`, `aim-connect` Mounting & Co-Agent Scheduled Cadence
**Problem:** `core/web_ui.py` (`v1.4.0`, `d63c18d`) now supports `--install-systemd` (`aim-calendar-ui.service`) and is live in `tmux` (`aim_calendar_ui`). The private offline concierge co-agent at `/path/to/offline-assistant/` is verified inside `bwrap` (`scripts/launch_bwrap.sh`), ready for a periodic systemd timer / dedicated assistant email address when Operator chooses.
**Fix:** With Operator confirmation, optionally run `.venv/bin/python3 core/web_ui.py --install-systemd`, wire a 30-min `bwrap` triage/auto-handoff timer + dedicated assistant email for `offline-assistant`, and mount `aim-calendar` in `aim-connect` via `aim-plugin.json`.
**Key files:** `/path/to/aim-calendar/core/web_ui.py`, `/path/to/aim-calendar/aim-plugin.json`, `/path/to/offline-assistant/AGENTS.md`

---

## 3. DETAILED ANALYSIS / BREAKDOWN
Current verified data horizons & runtime state as of `2026-12-28 04:05 EST`:
1. **Live Services & `tmux` Sessions:**
   * `aim-receiver.service`: `active (running)`, `enabled`, bound to `0.0.0.0:8765`, LAN IP `192.168.4.20`.
   * `aim-sync.timer`: intentionally `inactive` while `aim_email_sync` finishes initial Option B backfill (auto-restarted by `run_email_option_b.sh` upon completion).
   * `aim_calendar_ui` (`tmux`): `active` (PID `392676`), serving **`v1.4.0`** SaaS Emerald Matrix UI + User's Guide + Interactive Onboarding Wizard at `http://127.0.0.1:8766` (`GET /`, `/api/health`, `/api/docs/user-guide` all `200 OK`).
   * `aim_diarize` (`tmux`): `active`, finished `15,761 / 15,761` (`100%`) drafts with `0` OOMs; currently running `core/classify_calls.py` (PID `273255`) → `batch_diarize.py` → `build_cartridge.py` → `ingest_sms.py` → `ingest_to_lancedb.py` → `calendar_sync.py`.
   * `aim_email_sync` (`tmux`): `active`, running `core/ingest_email.py --checkpoint-every 250` (PID `206209`; **`53,844`** raw `.eml` files archived so far across business vaults).
2. **Audio & Transcripts:** `TalkerACR/All/`: **`15,761`** `.amr` + `.props/*.json`; `conversations/`: **`15,761`** (`100%`) drafts; `conversations_diarized/`: `11,622` historical Golden + `701` new `prod-primary` calls currently moving through `classify_calls.py` → `batch_diarize.py`.
3. **Daily Notes, Email Vaults & Clusters (`11` Total Vaults in UI):**
   * `primary` (`conversations/daily_notes/`): **`2,245`** Daily Notes + **`11,521`** media files.
   * `cluster:business` (`conversations/clusters/business/daily_notes/`): **`2,259`** Daily Notes (`AIM_EMAIL_CLUSTERS_JSON='{"business":["team_work","ops_work"]}'`).
   * `mailbox:team_work`: **`1,811`** Daily Notes (`25,395` raw `.eml` archived); `mailbox:ops_work`: **`1,230`** Daily Notes (`21,058` raw `.eml` archived and still climbing).
   * Personal Gmail OAuth token (`conversations/.oauth_tokens/google_brianv1981_gmail.com.json`) is preserved on disk and kept OUT of `.env` email sync per Operator instruction.
4. **Google Calendars (`3` Live OAuth Accounts, `7` Calendars, `3,053` Active Events — ALL Strictly Isolated-Only):**
   * **Slot 1 (`team@work.example.com`, `America/New_York`):** `team@work.example.com` (`83` events) + `Holidays in United States` (`317` events).
   * **Slot 2 (`ops@example.com`, `America/New_York` — Active Work Schedule):** `ops@example.com` (**`1,448` active jobs**, `2020-10-14` → `2030-05-04`, full read/write + live reminder posting verified!) + `Appointments on Facebook...` (`2` events) + `Family` (`0`).
   * **Slot 3 (`owner@example.com`, `America/New_York`):** `owner@example.com` (`17` events) + `external@example.com` (`1,186` events — External Partner, intentionally kept isolated per Operator).
5. **Delta Sync Vault (`conversations/delta_inbox/`):** `prod-primary/` (`10` ZIPs, `767 MB`, staging auto-cleaned); `dev-phone/` (`33` ZIPs, `1.3 GB` — **INTENTIONALLY PRESERVED**).

---

## 4. IMPLEMENTATION STRATEGY
1. **Maintain GitOps Integrity:** Application code/tracked docs MUST use `./aim fix <issue>` and `./aim promote` (`AGENTS.md` §8); `memory-wiki/` and `HANDOFF.md` push directly to `origin/main` (`AGENTS.md` §9).
2. **Preserve Test Suite Health:** Always run `/path/to/aim-calendar/.venv/bin/python3 -u -m unittest discover -s core -p "test_*.py"` (**`108/108`** currently passing) before promoting any branch.
3. **Keep Ecosystem Modular (`aim-connect` = Host Shell, `aim-calendar` = Sovereign Plugin):** Continue evolving `core/web_ui.py` + `aim-plugin.json` standalone-first while staying 100% aligned with `aim-connect`'s 4-theme tokens (`aim-ui-theme`) and onboarding contract (`core/onboard.py --schema --json`).
4. **A-Mail Cross-OS Protocol (`AGENTS.md` §8c):** Always omit `--wake` when messaging Windows 11 `agy-desktop-sidecar` agents (`aim-mobile-backup`, `aim-sms`) and require `--operator-approved` for new outbound dispatches.

---

## 5. THE CRITICAL TRAPS & WARNINGS
> **⚠️ EPISTEMIC / OPERATIONAL WARNINGS**
*   **NEVER Delete `dev-phone` Bundles OR `external@example.com` (External Partner) Calendar:** Operator explicitly instructed to **preserve** both `conversations/delta_inbox/dev-phone/` (`33` bundles) AND External Partner's isolated read-only calendar (`external@example.com` on Slot 3).
*   **Keep `owner@example.com` Out of Business Email Merge:** Personal email stays excluded from `AIM_IMAP_*` / `business` cluster until Operator asks for a dedicated `"personal"` cluster; its OAuth token (`google_brianv1981_gmail.com.json`) is preserved on disk.
*   **WSL2 15 GB RAM Ceiling:** Never run `core/batch_ingest.py` or `core/batch_diarize.py` without `--chunk-seconds 600 --cpu-threads 4` (defaults since `aa0aa0d` / `ce194de`; multi-hour 4–6h `.amr` recordings will OOM-kill otherwise).
*   **`aim-sync.timer` Auto-Restart Check:** `aim-sync.timer` was paused during `aim_email_sync`'s initial 46k-email Option B backfill; confirm it is `active` once `aim_email_sync` finishes.
*   **Localhost-Only UI Binding:** Keep `core/web_ui.py` bound to `127.0.0.1:8766` (never `0.0.0.0` without authentication) because it serves private calls, texts, emails, and live Google Calendar write endpoints.
*   **`aim-projects` Default Repo Trap:** Bare `./aim projects` defaults to `BrianV1981/aim-joshua`; always pass `--repo BrianV1981/aim-calendar` with `gh`.
*   **PII & Secret Hygiene (`CAL-001`):** Never commit `AIM_DELTA_TOKEN`, IMAP passwords, OAuth token JSONs (`conversations/.oauth_tokens/`), or private customer phone numbers/names to tracked files.
*   **Windows 11 Ollama Mirrored Mode:** Keep WSL `ollama.service` disabled (`127.0.0.1:11434` mirrors Windows 11 Ollama); check `%LOCALAPPDATA%\Ollama\app.log` if embeddings hit `Connection refused`.
*   **Root Unstaged Exoskeleton Shim:** Local root `.gitignore` and `aim` carry unstaged `joshua_os` shim diffs (plus untracked `diarize_errors.log.pre_issue24`) — never use `git add .`; stash `.gitignore aim` before running `./aim promote` and pop afterward.

---

## 6. KEY PATHS
*   **Standalone SaaS Web UI, User's Guide & Plugin Manifest:** `/path/to/aim-calendar/core/web_ui.py`, `/path/to/aim-calendar/core/web/index.html`, `/path/to/aim-calendar/docs/USER_GUIDE.md`, `/path/to/aim-calendar/aim-plugin.json`
*   **Decoupled Private Offline Concierge Co-Agent (NO GitHub remote):** `/path/to/offline-assistant/` (`AGENTS.md`, `config/persona.json`, `scripts/auto_handoff_wiki.py`, `scripts/launch_bwrap.sh`)
*   **Bi-Directional Google Calendar Engine & Wizard:** `/path/to/aim-calendar/core/gcal_client.py`, `/path/to/aim-calendar/core/wizards/gcal_wizard.py`, `/path/to/aim-calendar/conversations/gcal/`
*   **Modular Onboarding CLI & Wizards:** `/path/to/aim-calendar/core/onboard.py`, `/path/to/aim-calendar/core/wizards/` (`base.py`, `env_store.py`, `email_wizard.py`, `gcal_wizard.py`, `oauth_flow.py`), `/path/to/aim-calendar/docs/ONBOARDING_WIZARD_CONTRACT.md`
*   **Option B IMAP Email & Cluster Vaults:** `/path/to/aim-calendar/core/ingest_email.py`, `/path/to/aim-calendar/conversations/mailboxes/`, `/path/to/aim-calendar/conversations/clusters/`, `/path/to/aim-calendar/conversations/.oauth_tokens/`
*   **Delta Sync v1 Receiver & Service:** `/path/to/aim-calendar/core/ingest_receiver.py`, `/path/to/.config/systemd/user/aim-receiver.service`
*   **Daemon/Cron Entrypoint:** `/path/to/aim-calendar/core/sync_daemon.sh`, `/path/to/.config/systemd/user/aim-sync.service`
*   **OOM-Safe Audio Pipeline:** `/path/to/aim-calendar/core/batch_ingest.py`, `/path/to/aim-calendar/core/classify_calls.py`, `/path/to/aim-calendar/core/batch_diarize.py`
*   **XML, Media Translation & Calendar Intelligence:** `/path/to/aim-calendar/core/ingest_sms.py`, `/path/to/aim-calendar/core/llm_provider.py`, `/path/to/aim-calendar/core/translate_media.py`, `/path/to/aim-calendar/core/calendar_sync.py`
*   **Vectorization (LanceDB):** `/path/to/aim-calendar/core/build_cartridge.py`, `/path/to/aim-calendar/core/ingest_to_lancedb.py`
*   **Local Secrets/Overrides (Untracked):** `/path/to/aim-calendar/.env`

---

## 7. THE FULL PICTURE / WHAT COMES AFTER
1. **Immediate Closure:** Confirm `aim_diarize` (`701` new calls) and `aim_email_sync` (`46k+` emails) complete cleanly, verify `aim-sync.timer` is back `active`, and index `gcal:ops_example.com` (`1,448` work jobs) into LanceDB.
2. **Standalone UI Polish & `aim-ui.service`:** Gather Operator feedback on `http://127.0.0.1:8766`, add optional systemd unit `aim-ui.service`, and refine calendar/cluster views (e.g., interactive cluster editor in UI, UTC→local display fix in `gcal_client.py`).
3. **Ecosystem Hub Plug-In (`aim-connect`):** Mount `aim-calendar` into `aim-connect`'s Agentic OS Shell via `aim-plugin.json` (`contract: "aim-ecosystem-plugin"`, `v1.0`) + `core/onboard.py --schema --json`.
4. **Multi-Person Personal + Team Clusters:** Activate Operator's preserved `dev-phone` + `owner@example.com` into a dedicated `personal` cluster (`conversations/clusters/personal/`) alongside `business` and an optional unified team scheduling view.

---

## 8. OPERATOR PREFERENCES
*   **SaaS-Tier Unified Design Language:** Match `aim-connect` (4 official themes + SVG assets + `Ctrl+K`) and `aim-analyst` / AIM-Analyst (`.ld-mask-glass`, Spotlight cards, geometric line icons); prefer **multi-choice prompts** during CLI/UI onboarding.
*   **Option B Atomic Isolation + Composable Clusters:** Always isolate raw vaults (`mailboxes/`, `gcal/`, `dev-phone`) by default so clusters can be composed/re-sliced without cross-contaminating personal and business timelines.
*   **Anti-Monolith Modular Ecosystem:** Keep A.I.M. repos decoupled (`aim-calendar` works standalone-first and plugs into `aim-connect` via `aim-plugin.json`).
*   **Uniform Local Audio Archive & Zero Phone Deletions:** Keep all call transcripts 100% local (`large-v3 + pyannote`); preserve `dev-phone` and never delete handset data.
*   **Explicit Promotion Consent:** Always confirm before promoting new code/doc branches or sending outbound A-Mail dispatches.

---

## 9. IMMEDIATE NEXT STEPS
1. Check `tmux ls`, `sync_daemon.log`, `conversations_diarized/` count, and `systemctl --user is-active aim-sync.timer` to verify `aim_diarize` and `aim_email_sync` completed cleanly and `aim-sync.timer` is active.
2. Run `/path/to/aim-calendar/.venv/bin/python3 core/gcal_client.py sync --index-lancedb` to index all synced Google Calendar vaults (`1,448` work jobs + others) into LanceDB.
3. Ask the Operator whether to install `aim-calendar-ui.service` (`.venv/bin/python3 core/web_ui.py --install-systemd`), activate scheduled `bwrap` triage + a dedicated email address for `/path/to/offline-assistant/`, or begin `aim-connect` plugin mounting via `aim-plugin.json`.
