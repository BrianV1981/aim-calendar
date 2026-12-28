# A.I.M. Calendar — Engineering Handoff

> **Updated:** 2026-12-28T15:30:00-05:00
> **Updated by:** Agent (Session ID: 06f49540-753b-409b-bdec-32ec46f4d4f1)
> **Priority Mission:** Verify Completion of Safe Supervised `aim_diarize` (`~209` Golden Calls Remaining), Fix `core/gcal_client.py` (`+951` `syncToken` Collision, UTC Display & Double-Bullet) + Optional Email Blocklist, and Plan Scoped MCP Backend (Muse) / Shadow-Mode Briefing Runner for `offline-assistant` (`aim-vessel`)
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
| 06f49540 | **Host-Level OOM Shield (`#43`, `853982e`), A.I.M. Recorder Schema v2/v2.1 (`#44` `ecc019d`, `#46` `ca3b62b`), GitHub Actions CI (`#45`, `31b3d86`) & Live Audio A/B Validation:** Hardened `core/batch_diarize.py` + `core/sync_daemon.sh` with self-applied `oom_score_adj=900`, `/proc/meminfo` `MemAvailable` gate, `--max-files`/`--max-rss-mb` recycling (`exit 42`), and `--supervised` `systemd-run --user --scope` `MemoryMax`/`MemorySwapMax` caps (resumed diarization at `6000M`/`cpu-threads=2`/`max-files=15` — holding `~2.1–2.5 GiB` RSS, `11,979 / 12,188` done). Shipped `.m4a`/`.ogg`/`.flac` + Schema v2/v2.1 (`location` geotags, `notes`, sorted `[MM:SS]` `bookmarks[]`, and path-guarded `.props/media/*.jpg` inline bookmark photo embedding) + GitHub Actions CI (**`117/117` tests**, CI Run `52378651996` GREEN in 35s). Built live A/B Audio Studio (`http://127.0.0.1:8768/`, `aim_audio_compare`) validating 4 real `aim-recorder` v0.2.0 `.m4a` files from `dev-phone`, sent tuning feedback A-Mail (`20261228T183917234696Z_9c2411e7`) to `aim-recorder`, closed `aim-ecosystem#5` reply to `aim-joshua`, audited email bulk noise (`57.6%` promo; confirmed `brianv1981` NOT pulled), and pinpointed `GCal: +951` `syncToken` collision (`en.usa#holiday` `317 × 3`). | ✅ RESOLVED |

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

## 2. YOUR MISSION: VERIFY DIARIZATION CLOSURE, FIX GCAL SYNC POLISH & ADVANCE CONCIERGE / MCP
`aim-calendar` `main` (`ca3b62b`, **`v1.4.0+`**, **`117/117` tests**, GitHub Actions CI **GREEN**, **`0`** open issues) has `aim-sync.timer` & `aim-receiver.service` (`:8765`) both `active`, `aim_calendar_ui` live on `http://127.0.0.1:8766`, `aim_audio_compare` live on `http://127.0.0.1:8768`, and OOM-guarded `aim_diarize` actively finishing the last **`~209`** Golden calls (`11,979 / 12,188` done).

### Execution Queue (in order)
#### 1️⃣ Verify Completion of Safe Supervised `aim_diarize` Catch-Up (`~209` Calls Left)
**Problem:** `aim_diarize` (`tmux`, running `run_diarize_safe.sh` with `--supervised --cgroup-memory-max 6000M --cgroup-swap-max 512M --cpu-threads 2 --max-files 15 --max-rss-mb 4500 --min-available-mb 2000 --oom-score-adj 900`) is actively working through the final `~209` Golden calls (`11,979 / 12,188`) and will automatically chain `build_cartridge.py` → `ingest_sms.py` → `ingest_to_lancedb.py` → `calendar_sync.py --recent 7`.
**Fix:** Check `tmux has-session -t aim_diarize`, `conversations_diarized/` count (`12,188` target), and `diarize_safe.log` / `sync_daemon.log` to confirm all 5 steps finished cleanly. (Optionally shut down `aim_audio_compare` on `:8768` once Operator is done listening.)
**Key files:** `/path/to/aim-calendar/core/batch_diarize.py`, `/path/to/.gemini/antigravity-cli/brain/06f49540-753b-409b-bdec-32ec46f4d4f1/scratch/diarize_safe.log`, `/path/to/aim-calendar/sync_daemon.log`

#### 2️⃣ Fix `core/gcal_client.py` (`+951` `syncToken` Collision, UTC Display & Double-Bullet) + Schema v2 Local Time
**Problem:** Four small, crisp polish items identified empirically:
1. **Root cause of `GCal: +951` every 15 min:** `en.usa#holiday@group.v.calendar.google.com` (`317` events) is enabled on all 3 accounts, and `.gcal_manifest.json` keys `syncToken` only by `cal_id` (not `account::cal_id`), causing `410 Gone` resets (`317 × 3 = 951`) every cycle.
2. `format_gcal_event_for_daily_note()` displays UTC `Z` `dateTime` strings without `.astimezone()` local conversion.
3. `append_to_daily_files` prepends `- ` when merging GCal into clusters (can double-bullet `- - **[`).
4. In `core/batch_ingest.py`, prefer Schema v2 `started_at_iso` converted to local time over UTC filename timestamps (`165850` UTC vs `115855` EST).
**Fix:** With Operator approval, open a clean worktree (`./aim fix <issue>`), fix all 4 with TDD tests, verify CI green, and promote. Optionally tighten `core/ingest_email.py` blocklist (`alignable.com`, `meetup.com`, `nextdoor.com`) if Operator wants cleaner email notes.
**Key files:** `/path/to/aim-calendar/core/gcal_client.py`, `/path/to/aim-calendar/core/batch_ingest.py`, `/path/to/aim-calendar/core/ingest_email.py`

#### 3️⃣ Scoped MCP Backend (Muse) / Shadow-Mode Concierge Runner & Optional `aim-calendar-ui.service`
**Problem:** Operator is evaluating how Alex should interface with `offline-assistant` (`aim-vessel` v0.1.0) and `aim-calendar` — especially a hardened **Streamable HTTP MCP server (`:8767`, modeled on `~/aim-mcp`)** for **Muse** (read/draft/internal-reminder-only, hard-pinned to WORK vaults, zero Tier-2 external sends) paired with a **Shadow-Mode Morning Briefing runner** inside `bwrap`. Also optional: `core/web_ui.py --install-systemd` (`aim-calendar-ui.service`) and mounting `aim-calendar` into `aim-connect` via `aim-plugin.json`.
**Fix:** Confirm with Operator whether Muse calls MCP locally from device (Tailscale private mesh) or from Muse cloud (Cloudflare Tunnel + Bearer token), then build whichever combination Operator prioritizes.
**Key files:** `/path/to/aim-mcp/README.md`, `/path/to/offline-assistant/scripts/concierge_toolpack.py`, `/path/to/aim-vessel/README.md`, `/path/to/aim-calendar/core/web_ui.py`

---

## 3. DETAILED ANALYSIS / BREAKDOWN
Current verified data horizons & runtime state as of `2026-12-28 15:30 EST`:
1. **Live Services, CI & `tmux` Sessions:**
   * **GitHub Actions CI (`.github/workflows/ci.yml`):** **GREEN** on `main @ ca3b62b` (Run `52378651996`, `117/117` pytest + `bash -n core/sync_daemon.sh` in 35s), `0` open issues, `0` unread A-Mail.
   * `aim-receiver.service`: `active (running)` on `0.0.0.0:8765`, restarted on `ca3b62b` (`.amr`/`.m4a`/`.ogg`/`.flac` + `.props/media/*`).
   * `aim-sync.timer`: `active (waiting)`, running 15-min background cycles cleanly.
   * `aim_calendar_ui` (`tmux`): `active`, serving **`v1.4.0`** SaaS Emerald Matrix UI at `http://127.0.0.1:8766` (restarted on `ca3b62b`).
   * `aim_audio_compare` (`tmux`): `active`, serving A/B Audio & Diarization Studio at `http://127.0.0.1:8768` (`HTTP 200`, comparing `aim-recorder` v0.2.0 `.m4a` vs `loudnorm -18 LUFS` vs TalkerACR `.amr`).
   * `aim_diarize` (`tmux`): `active`, running OOM-guarded `--supervised` catch-up (`MemoryMax=6000M`, `MemorySwapMax=512M`, `cpu-threads=2`, `max-files=15`, `oom-score-adj=900`, steady `~2.1–2.5 GiB` RSS, `7.1 GiB` host RAM available).
2. **Audio & Transcripts:** `TalkerACR/All/`: `15,780` recordings; `conversations/`: `12,188` `status: golden`; `conversations_diarized/`: **`11,979`** Golden transcripts (`~209` remaining). `dev-phone` received `4` real `aim-recorder` v0.2.0 `.m4a` + Schema v2 `.props` files (`delta_dev-phone_20261228T174857Z.zip`); Operator validated voice memos `#1` clarity and `-18 LUFS`-normalized cellular calls beating TalkerACR (`369` vs `327` words Call #1).
3. **Daily Notes, Email Vaults & Clusters (`11` Total Vaults in UI):**
   * `primary` (`conversations/daily_notes/`): `2,253+` Daily Notes (`47,879` LanceDB chunks) + `11,521+` media files.
   * `cluster:business` (`conversations/clusters/business/daily_notes/`): `2,297` Daily Notes (`20,965` LanceDB chunks; `23,233` ingested email entries out of `65,943` raw `.eml` — `57.6%` raw promo noise, `65%` already filtered out; minor `Alignable`/`Meetup`/`Nextdoor` leaks remain if Operator wants to tighten).
   * `mailbox:team_work`: `1,811` Daily Notes (`25,396` raw `.eml`); `mailbox:ops_work`: `1,939` Daily Notes (`40,547` raw `.eml`). `owner@example.com` confirmed **NOT** synced.
4. **LanceDB (`talker_cartridge.lance`):** **`231,288`** total rows (`71,404` `daily_note` chunks across `primary`, `cluster:business`, and all `6` populated `gcal:*` namespaces; live Ollama `nomic-embed-text:latest` vector search verified). Agent handbook DB (`joshua_os/memory_lance`): `131+` fragments, `./aim doctor` all `[OK]`.
5. **Google Calendars (`3` Live OAuth Accounts, `7` Calendars — ALL Strictly Isolated-Only):** All `6` populated calendars indexed into LanceDB; `ops@example.com` (`1,448+` work jobs, full read/write), `external@example.com` (External Partner, preserved isolated), `team@work.example.com`, `owner@example.com`. Confirmed `GCal: +951` per-cycle re-fetch = `en.usa#holiday` (`317` events × `3` slots colliding on `cal_id` in `.gcal_manifest.json`).
6. **Public `aim-vessel` & Private Offline `offline-assistant`:**
   * **[BrianV1981/aim-vessel](https://github.com/BrianV1981/aim-vessel)** (`v0.1.0`, `7f9c426`, `/path/to/aim-vessel`): Public harness-agnostic autopilot runtime (`300k`/`500k` Baton-Relay `conversations.db`, `VesselMemory`, Two-Tier `ToolRegistry` + `inbound_email` firewall, `6/6` tests + `bwrap` smoke), linked in `BrianV1981/aim-ecosystem` (`638cea4`).
   * **`/path/to/offline-assistant/`** (`067fcdb`, **ZERO GitHub remote + `pre-push` block**): Aligned onto `aim-vessel` v0.1.0 (`3/3` tests + live `bwrap` check passed).
7. **Delta Sync Vault (`conversations/delta_inbox/`):** `prod-primary/` (`22+` ZIPs, staging auto-cleaned); `dev-phone/` (`36` ZIPs, `1.3 GB` — **INTENTIONALLY PRESERVED**).

---

## 4. IMPLEMENTATION STRATEGY
1. **Maintain GitOps Integrity:** Application code/tracked docs MUST use `./aim fix <issue>` and `./aim promote` (`AGENTS.md` §8); `memory-wiki/` and `HANDOFF.md` push directly to `origin/main` (`AGENTS.md` §9).
2. **Preserve Test Suite & CI Health:** Always run `/path/to/aim-calendar/.venv/bin/python3 -u -m unittest discover -s core -p "test_*.py"` (**`117/117`** currently passing) before promoting any branch, and verify `.github/workflows/ci.yml` passes green on `main` (`TZ=America/New_York`).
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
1. Check `tmux has-session -t aim_diarize`, `conversations_diarized/` count (`12,188` target), and `/path/to/.gemini/antigravity-cli/brain/06f49540-753b-409b-bdec-32ec46f4d4f1/scratch/diarize_safe.log` to confirm the OOM-guarded diarization catch-up + cartridge/LanceDB refresh finished cleanly.
2. With Operator approval, open a clean worktree (`./aim fix <issue>`) to fix `core/gcal_client.py` (`account::cal_id` `syncToken` key fixing `+951` re-fetch, UTC→local display, double-bullet cluster merge) + `core/batch_ingest.py` Schema v2 local-time preference from `started_at_iso`.
3. Ask the Operator which next build track to prioritize: (a) scoped MCP server (`:8767`, modeled on `~/aim-mcp`) for Alex's **Muse** client + Shadow-Mode Morning Briefing runner on `offline-assistant`, (b) tightening `core/ingest_email.py` bulk noise blocklist (`Alignable`/`Meetup`/`Nextdoor`), or (c) installing `aim-calendar-ui.service` (`--install-systemd`) / mounting `aim-calendar` into `aim-connect`.
