# A.I.M. Calendar — Engineering Handoff

> **Updated:** 2026-12-28T08:19:00-05:00
> **Updated by:** Agent (Session ID: 06f49540-753b-409b-bdec-32ec46f4d4f1)
> **Priority Mission:** Resume & Complete Remaining `341` Golden Call Diarizations (`batch_diarize.py` → `build_cartridge.py` → `ingest_sms.py` → `ingest_to_lancedb.py`), Fix `gcal_client.py` UTC-to-Local Display / Double-Bullet / `syncToken` `+951` Re-Fetch, and Optionally Install `aim-calendar-ui.service` / Wire Scheduled `bwrap` Cron for `offline-assistant` (Now on `aim-vessel` v0.1.0)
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
| 06f49540 | **GCal LanceDB Indexing, Option B Email Backfill Closure, Public `aim-vessel` v0.1.0 Launch & `offline-assistant` Alignment:** Ran `core/gcal_client.py sync --index-lancedb` across all 3 accounts (`0` errors, live Ollama vector search verified); verified `aim_email_sync` completed cleanly at `06:48 EST` (`65,943` raw `.eml` archived, `20,965` `cluster:business` chunks indexed, `talker_cartridge.lance` = `231,288` fragments, `aim-sync.timer` auto-restarted and running 15-min cycles) and `aim_diarize` finished `classify_calls.py` (`12,188` Golden) + `+275` diarizations (`11,897` total; `341` Golden remaining after `07:33 EST` early exit). Audited `aim-analyst` + `aim-connect` (`300k`/`500k` Baton-Relay verified), scaffolded & published **[BrianV1981/aim-vessel](https://github.com/BrianV1981/aim-vessel)** (`v0.1.0`, `7f9c426`, `6/6` tests + `bwrap` smoke), linked it in `BrianV1981/aim-ecosystem` (`638cea4`), and dogfooded it on private offline `/path/to/offline-assistant/` (`067fcdb`: `VESSEL.md`, `profile.md`, `config/vessel.json`, `conversations.db`, `scripts/concierge_toolpack.py`, `3/3` tests + `bwrap` verified). | ✅ RESOLVED |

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

## 2. YOUR MISSION: FINISH REMAINING 341 GOLDEN DIARIZATIONS, POLISH GCAL SYNC & OPTIONAL UI/CONCIERGE AUTOMATION
`aim-calendar` `main` (`d63c18d`, **`v1.4.0`**) has **`108/108`** unit tests passing, **`0`** open issues, **`aim-sync.timer` & `aim-receiver.service` both `active`**, **`231,288`** LanceDB fragments (including `primary`, `cluster:business`, and all `6` populated `gcal:*` namespaces), `aim_calendar_ui` live on `http://127.0.0.1:8766`, public `BrianV1981/aim-vessel` (`v0.1.0`, `7f9c426`) published, and private offline `/path/to/offline-assistant/` (`067fcdb`) aligned onto `aim-vessel`.

### Execution Queue (in order)
#### 1️⃣ Resume & Complete Remaining `341` Golden Call Diarizations (`aim_diarize`)
**Problem:** `aim_diarize` completed `15,761 / 15,761` drafts (`batch_ingest.py`) and `15,761 / 15,761` call classifications (`classify_calls.py` → `12,188` `status: golden`) and diarized `+275` calls (`11,622` → `11,897`), then exited silently at `07:33:28 EST` (`[10650/15761]`, `phone_20261212-115205__17279460566.amr`) right as `aim-sync.service` ran concurrently. `341` Golden calls remain undiarized, and the trailing `build_cartridge.py` → `ingest_sms.py` → `ingest_to_lancedb.py` → `calendar_sync.py --recent 7` chain did not run yet.
**Fix:** Launch a detached `tmux` session `aim_diarize` running `core/batch_diarize.py` → `core/build_cartridge.py` → `core/ingest_sms.py` → `core/ingest_to_lancedb.py` → `core/calendar_sync.py --recent 7` (with `--chunk-seconds 600 --cpu-threads 4`, idempotent skip of the `11,897` already-diarized files). Consider pausing `aim-sync.timer` only if WSL2 RAM spikes near 15 GB.
**Key files:** `/path/to/aim-calendar/core/batch_diarize.py`, `/path/to/aim-calendar/core/build_cartridge.py`, `/path/to/aim-calendar/sync_daemon.log`

#### 2️⃣ Fix `core/gcal_client.py` UTC-to-Local Display, Cluster-Merge Double-Bullet & `+951` Re-Fetch
**Problem:** Three small polish issues observed in `core/gcal_client.py`:
1. `format_gcal_event_for_daily_note()` displays UTC `Z` `dateTime` strings without `.astimezone()` local conversion.
2. `append_to_daily_files` prepends `- ` when merging into clusters, which can double-bullet `- - **[`.
3. Every 15-min `aim-sync.timer` cycle currently reports `GCal: +951` events updated — inspect why one or more calendars are re-fetching instead of returning `0` delta via `syncToken` (likely shared calendar IDs across Slots 1–3 such as `en.usa#holiday` or `family*` overwriting each other's `syncToken` in the manifest).
**Fix:** With Operator approval, open a clean worktree (`./aim fix <issue>`), add TDD tests covering local timezone formatting, single-bullet cluster merge, and per-account/per-calendar `syncToken` persistence, and promote after verification.
**Key files:** `/path/to/aim-calendar/core/gcal_client.py`, `/path/to/aim-calendar/core/test_gcal_client.py`

#### 3️⃣ Optional `aim-calendar-ui.service`, `aim-connect` Mounting & Scheduled `offline-assistant` (`aim-vessel`) Cadence
**Problem:** `core/web_ui.py` (`v1.4.0`) supports `--install-systemd` (`aim-calendar-ui.service`) and is currently running in `tmux` (`aim_calendar_ui`). Private offline `/path/to/offline-assistant/` (`067fcdb`) now dogfoods `aim-vessel` v0.1.0 (`VESSEL.md`, `profile.md`, `conversations.db`, `scripts/concierge_toolpack.py`, verified in `bwrap`), ready for a periodic `bwrap` triage timer, interactive chat/SSE loop (next `aim-vessel` milestone), or dedicated assistant email address when Operator chooses.
**Fix:** With Operator confirmation, optionally run `.venv/bin/python3 core/web_ui.py --install-systemd`, wire a 30-min `bwrap` systemd timer for `offline-assistant`, build the optional SSE chat loop / LanceDB bridge in `BrianV1981/aim-vessel`, or mount `aim-calendar` in `aim-connect` via `aim-plugin.json`.
**Key files:** `/path/to/aim-calendar/core/web_ui.py`, `/path/to/aim-calendar/aim-plugin.json`, `/path/to/offline-assistant/scripts/concierge_toolpack.py`, `/path/to/aim-vessel/README.md`

---

## 3. DETAILED ANALYSIS / BREAKDOWN
Current verified data horizons & runtime state as of `2026-12-28 08:19 EST`:
1. **Live Services & `tmux` Sessions:**
   * `aim-receiver.service`: `active (running)`, `enabled`, PID `677`, bound to `0.0.0.0:8765`, LAN IP `192.168.4.20`.
   * `aim-sync.timer`: `active (waiting)` since `06:48:54 EST` (auto-restarted by `aim_email_sync` Step 4; completed 6 clean 15-min cycles through `08:05:28 EST`).
   * `aim_calendar_ui` (`tmux`): `active` (PID `392676`), serving **`v1.4.0`** SaaS Emerald Matrix UI at `http://127.0.0.1:8766` (`GET /api/health` → `{"status": "ok", "version": "1.4.0"}`).
   * `aim_email_sync` & `aim_gcal_index`: **COMPLETE** (sessions exited cleanly with `0` errors).
   * `aim_diarize`: **EXITED EARLY** at `07:33:28 EST` on `[10650/15761]` after finishing `100%` drafts + `100%` `classify_calls.py` + `+275` diarizations (`341` Golden calls remaining).
2. **Audio & Transcripts:** `TalkerACR/All/`: **`15,761`** `.amr` + `.props/*.json`; `conversations/`: **`15,761`** (`100%`) drafts (`12,188` `status: golden`); `conversations_diarized/`: **`11,897`** Golden transcripts (`341` remaining).
3. **Daily Notes, Email Vaults & Clusters (`11` Total Vaults in UI):**
   * `primary` (`conversations/daily_notes/`): **`2,253`** Daily Notes (`47,879` LanceDB chunks) + `11,521+` media files.
   * `cluster:business` (`conversations/clusters/business/daily_notes/`): **`2,297`** Daily Notes (`20,965` LanceDB chunks; `AIM_EMAIL_CLUSTERS_JSON='{"business":["team_work","ops_work"]}'`).
   * `mailbox:team_work`: **`1,811`** Daily Notes (**`25,396`** raw `.eml` archived); `mailbox:ops_work`: **`1,939`** Daily Notes (**`40,547`** raw `.eml` archived) — **`65,943` raw `.eml` total**.
   * Personal Gmail OAuth token (`conversations/.oauth_tokens/google_brianv1981_gmail.com.json`) is preserved on disk and kept OUT of `.env` email sync per Operator instruction.
4. **LanceDB (`talker_cartridge.lance`):** **`231,288`** total rows (`71,404` `daily_note` chunks: `47,879` primary, `20,965` `cluster:business`, `1,096` `gcal:ops_example.com`, `1,052` `gcal:external_cal_gmail.com`, `310` `Holidays`, `83` `team_work`, `17` `brianv1981`, `2` `Facebook`; live Ollama `nomic-embed-text:latest` vector search verified). Agent handbook DB (`joshua_os/memory_lance`): healthy (`./aim doctor` all `[OK]`, `99` fragments).
5. **Google Calendars (`3` Live OAuth Accounts, `7` Calendars — ALL Strictly Isolated-Only):** All `6` populated calendars indexed into LanceDB; `ops@example.com` (`1,448+` work jobs, full read/write), `external@example.com` (External Partner, preserved isolated), `team@work.example.com`, `owner@example.com`. Note: investigate why each 15-min cycle logs `GCal: +951` (likely shared calendar IDs across Slots 1–3 colliding in manifest `syncToken`).
6. **Public `aim-vessel` & Private Offline `offline-assistant`:**
   * **[BrianV1981/aim-vessel](https://github.com/BrianV1981/aim-vessel)** (`v0.1.0`, `7f9c426`, `/path/to/aim-vessel`): Public harness-agnostic autopilot runtime (`300k` warn / `500k` cliff Baton-Relay `conversations.db`, `VesselMemory`, Two-Tier `ToolRegistry` + `inbound_email` firewall, `6/6` tests + `bwrap` smoke passed), linked in `BrianV1981/aim-ecosystem` (`638cea4`).
   * **`/path/to/offline-assistant/`** (`067fcdb`, **ZERO GitHub remote + `pre-push` block**): Aligned onto `aim-vessel` v0.1.0 (`VESSEL.md`, `profile.md`, `config/vessel.json`, `conversations.db`, `scripts/concierge_toolpack.py`, `3/3` tests + live `bwrap` check passed).
7. **Delta Sync Vault (`conversations/delta_inbox/`):** `prod-primary/` (`10` ZIPs, `767 MB`, staging auto-cleaned); `dev-phone/` (`33` ZIPs, `1.3 GB` — **INTENTIONALLY PRESERVED**).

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
*   **Public Autopilot Vessel Framework (`aim-vessel` v0.1.0):** `/path/to/aim-vessel/` (`vessel/`, `templates/`, `docs/VESSEL_OS.md`, `docs/TOOLPACK_CONTRACT.md`, `scripts/launch_bwrap.sh`)
*   **Decoupled Private Offline Concierge Co-Agent (NO GitHub remote):** `/path/to/offline-assistant/` (`AGENTS.md`, `VESSEL.md`, `profile.md`, `config/vessel.json`, `config/persona.json`, `scripts/concierge_toolpack.py`, `scripts/auto_handoff_wiki.py`, `scripts/launch_bwrap.sh`)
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
1. **Immediate Closure:** Finish the remaining `341` Golden call diarizations (`batch_diarize.py` → `build_cartridge.py` → `ingest_sms.py` → `ingest_to_lancedb.py` → `calendar_sync.py`) and fix the `gcal_client.py` UTC display / double-bullet / `+951` `syncToken` re-fetch issues.
2. **Standalone UI Polish & `aim-calendar-ui.service`:** Gather Operator feedback on `http://127.0.0.1:8766`, optionally install `aim-calendar-ui.service` (`--install-systemd`), and add an interactive cluster editor in UI.
3. **`aim-vessel` + `offline-assistant` Evolution:** Add interactive HTTP/SSE chat loop & LanceDB RAG bridge to `aim-vessel`, dogfood live on private `offline-assistant` (plus optional 30-min `bwrap` triage timer & dedicated assistant email), and later converge `aim-analyst` onto an `aim-vessel` Domain Toolpack before deprecating `aim-analyst`.
4. **Ecosystem Hub Plug-In (`aim-connect`) & Multi-Person Clusters:** Mount `aim-calendar` into `aim-connect` via `aim-plugin.json` (`v1.4.0`), and optionally activate preserved `dev-phone` + `owner@example.com` into a dedicated `personal` cluster.

---

## 8. OPERATOR PREFERENCES
*   **SaaS-Tier Unified Design Language:** Match `aim-connect` (4 official themes + SVG assets + `Ctrl+K`) and `aim-analyst` / AIM-Analyst (`.ld-mask-glass`, Spotlight cards, geometric line icons); prefer **multi-choice prompts** during CLI/UI onboarding.
*   **Option B Atomic Isolation + Composable Clusters:** Always isolate raw vaults (`mailboxes/`, `gcal/`, `dev-phone`) by default so clusters can be composed/re-sliced without cross-contaminating personal and business timelines.
*   **Anti-Monolith Modular Ecosystem:** Keep A.I.M. repos decoupled (`aim-calendar` works standalone-first and plugs into `aim-connect` via `aim-plugin.json`).
*   **Uniform Local Audio Archive & Zero Phone Deletions:** Keep all call transcripts 100% local (`large-v3 + pyannote`); preserve `dev-phone` and never delete handset data.
*   **Explicit Promotion Consent:** Always confirm before promoting new code/doc branches or sending outbound A-Mail dispatches.

---

## 9. IMMEDIATE NEXT STEPS
1. Resume the remaining `341` Golden call diarizations in a detached `tmux` session (`aim_diarize`): `PYTHONPATH=/path/to/aim-calendar .venv/bin/python3 -u core/batch_diarize.py && .venv/bin/python3 -u core/build_cartridge.py && .venv/bin/python3 -u core/ingest_sms.py && .venv/bin/python3 -u core/ingest_to_lancedb.py && .venv/bin/python3 -u core/calendar_sync.py --recent 7`.
2. In a clean worktree (`./aim fix <issue>`), fix `core/gcal_client.py` UTC-to-local formatting, cluster-merge double-bullet (`- - **[`), and the `+951` per-cycle `syncToken` re-fetch (shared calendar IDs across Slots 1–3).
3. Ask the Operator whether to install `aim-calendar-ui.service` (`.venv/bin/python3 core/web_ui.py --install-systemd`), wire a 30-min `bwrap` triage timer + interactive SSE chat loop for `aim-vessel`/`offline-assistant`, or begin `aim-connect` plugin mounting via `aim-plugin.json`.
