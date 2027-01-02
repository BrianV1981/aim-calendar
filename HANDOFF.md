# A.I.M. Calendar — Engineering Handoff

> **Updated:** 2027-01-01T19:35:00-05:00
> **Updated by:** Agent (Session ID: a0b580d8-b1ae-47f7-963d-583baccdfbc2)
> **Priority Mission:** Promote Ready Milestone 4 (`#61` Dual-Channel Reminders in `workspace/issue-61`), Build `#70` Optional Local-First `aim-md`/Obsidian Calendar Provider, Live-Test Layer-2 3FA & `:8767/mcp` Browser Connectors, and Track `#69` Vessel Mode Cutover
> **Operator:** Brian Vasquez (`@BrianV1981`)

---

## 0. COMPLETED WORK (DO NOT REVISIT)
| Area | Work | Status |
|------|------|--------|
| Core Pipelines (`#1`–`#19`) | Built `core/sync_daemon.sh` (`aim-sync.timer`), streaming MMS Base64/binary extraction (`core/ingest_sms.py`), LanceDB Daily Notes vector injection (`core/ingest_to_lancedb.py`), turnkey Obsidian Calendar vault (`core/obsidian_vault.py`), `AIM_MEMORY_PATH` decoupling, incremental XML manifest + backup pruning (~192 GB reclaimed), diarized transcript interleaving, `core/llm_provider.py`, `core/translate_media.py` (`locomo-v2`), and `core/calendar_sync.py`. | ✅ RESOLVED |
| Audio Hardening & Catch-Up (`#20`–`#24`, `#33`, `#43`, `#44`, `#46`, `#56`) | Hardened `core/batch_ingest.py` + `core/batch_diarize.py` with 10-min chunking, `malloc_trim(0)`, 4-thread cap, RFC-4867 exact AMR frame duration + `wave` EOF guards, `oom_score_adj=900`, `MemAvailable`/RSS/cgroup `--supervised` caps, `.m4a`/`.ogg`/`.flac` + A.I.M. Recorder Schema v2.1 (geotags, notes, `[MM:SS]` bookmarks & inline photos), and resilient pipeline chaining; completed `12,216` Golden diarizations (`0` errors). | ✅ RESOLVED |
| Delta Sync v1.1, Option B Email & Bi-Directional GCal (`#25`–`#39`, `#49`–`#51`) | Shipped `core/ingest_receiver.py` (`:8765`, Wire Contract v1.1 `POST /api/v1/delta` + `GET /api/v1/bundles`), `core/ingest_email.py` (Option B per-mailbox isolation, `.eml` archiver, composable clusters, `XOAUTH2`), `core/onboard.py` + `core/wizards/` (JSON Plugin Contract v1, PKCE browser OAuth), and `core/gcal_client.py` (multi-account `syncToken` delta sync + 24h `#holiday` TTL cooldown → `GCal: +0` + live CRUD/reminders). | ✅ RESOLVED |
| Standalone SaaS Web UI, 1:1 Demo, Apache-2.0 & CI (`#40`–`#42`, `#45`, `#47`–`#48`, `#53`–`#54`) | Shipped stdlib `core/web_ui.py` (`:8766`), `aim-plugin.json`, `docs/USER_GUIDE.md` (CLI + Web), 4 `aim-connect` themes, single-source `core/build_demo_docs.py` + GitHub Pages 1:1 demo, Apache-2.0 + `NOTICE`, and `.github/workflows/ci.yml`. | ✅ RESOLVED |
| Inline Audio, 9-Tool Scoped MCP, AI Office Manager, Focus Queue & Mobile PWA (`#52`, `#55`, `#57`–`#60`, `#62`, `#65`–`#67`) | Shipped `GET /api/audio/<file>` (`206` byte-range + `.amr`→WAV transcode) & `/api/transcript/<file>`, zero-dep MCP `2025-03-26` server `core/mcp_server.py` (`:8767/mcp`, 9 scoped tools, fail-closed Bearer auth), direct zero-`tmux` SSE `core/analyst_engine.py` (`conversations.db` + FTS5 + `300k/500k` Baton-Relay + Two-Tier approvals), `core/reminder_engine.py` (zero-LLM SQLite WAL Focus Queue + HMAC-SHA256 lock-screen `ntfy` actions + 60s Watchdog), and Mobile-First PWA (`manifest.webmanifest`, `sw.js`, `visualViewport`, native scroll, Parked Reading Mode). | ✅ RESOLVED |
| Pass 4 Security Hardening, Dep Split, Docs Reconciliation & Pass 5 Grade `A` Certification (`#68`, `c6b5756`, `v1.5.0`) | Hardened `:8766` (`Host` allowlist, JSON `Content-Type` + `Origin`/`Sec-Fetch-Site` CSRF guards, server-side `.env`-only `AIM_ANALYST_PROFILE_PATH` LFI fix, redacted HTTP host paths), added `:8767/mcp` bounded CORS `do_OPTIONS` + per-IP failed-Bearer `429` throttling, stopped orphaned `:8768` scratch server, split `requirements.txt` (core) vs `requirements-audio.txt` (ML) tested directly in CI, untracked exoskeleton `aim` shim, added permanent `core/test_public_hygiene.py`, scrubbed tracked files/68 issues/full git history (`0` hits), pruned all 43 `archive-fix/*` branches, reconciled `README.md`/`docs/USER_GUIDE.md`/`CHANGELOG.md`/`aim-plugin.json`/`v1.5.0` release, and received Pass 5 `C+ → A` certification (`156/156` tests, CI `53142802518` & Pages `53142801263` GREEN). | ✅ RESOLVED |
| Zero-Redundancy Mobile UI Overhaul, Milestone 2 (`#63`) & Zero-Clipping Mobile Polish (`7deec31`, `1e79ca4`) | Eliminated duplicate top-left hamburger & stacked mobile subtab bars, moved `More` to far left of 5-tab mobile bottom nav (`[More \| Office AI \| Focus \| Timeline \| Schedule]`), added contextual topbar controls + bottom sheets (`572px` chat stream on `390×844`), shipped **Macro Studio** (`#macroStudioModal` with CRUD, pinning, ordering, voice trigger matching, JSON import/export) and **Settings Modal** (`#settingsModal` with `Appearance \| Voice \| Reading \| App`, `?` InfoBubbles, Lightweight Mode, TTS Voice Picker + Test Voice, Completion Chime, Install PWA), fixed all `94` right-edge clipping issues across 15/15 live screens at `360×780` (`minmax(0, 1fr)` + `min-width: 0`), and added `test_css_grid_blowout_clipping_guards` (`158/158` tests, `sw v7`, CI & Pages GREEN). | ✅ RESOLVED |
| Milestone 3 (`#64` Layer-2 3FA + WebAuthn), Pass 5 `CAL-014` Closeout & Ecosystem Roadmap (`118c594`, `#69`, `#70`) | Shipped `core/auth_manager.py` (stdlib `scrypt` multi-user Passphrase + Password + RFC 6238 TOTP, 90s TOTP replay cache, per-IP `429` lockout, signed `HttpOnly` cookies, optional `ES256`/`RS256` WebAuthn passkeys + `signCount` clone check, CLI `setup\|list\|verify\|revoke\|remove`), opt-in fail-closed routing in `core/web_ui.py` (`AIM_UI_AUTH_ENABLED=1\|auto`, loopback OSS default OFF, HMAC `/api/reminders/action` exempt), Lock Overlay & Settings → App passkey controls, recursive `_redact_status_paths()` + tightened `test_public_hygiene.py` (`CAL-014` closed; `162/162` tests, `sw v8`, Playwright `390×844` Auth E2E, CI & Pages GREEN), replied to `aim-joshua` Vessel Unification RFC, and filed `#69` & `#70`. | ✅ RESOLVED |

---

## 1. PROJECT IDENTITY
A.I.M. Calendar (Actual Intelligent Memory Calendar) is an open-source (Apache-2.0) local-first Chronological Exocortex unifying phone call transcripts, SMS/RCS/MMS logs, isolated email vaults, visual media descriptions, and multi-account Google Calendars into a searchable multimodal vector database (LanceDB), Obsidian/Web UI timeline, Mobile PWA AI Office Manager, and Scoped MCP server.

### Your Knowledge Base
*   **Root Documentation:** `memory-wiki/index.md`
*   **Architecture (7 Phases + Zero-Touch Delta Sync):** `memory-wiki/pages/architecture.md`
*   **Modular Onboarding Wizard & JSON Plugin Contract v1:** `memory-wiki/pages/onboarding_wizard_contract.md`
*   **Option B Composable Clusters, Bi-Directional Google Calendar & Standalone SaaS UI:** `memory-wiki/pages/standalone_ui_and_gcal_clusters.md`
*   **LanceDB Cartridge & Ollama Runbook:** `memory-wiki/pages/lancedb_cartridge.md`
*   **Storage Topology & Diff Sync Strategy:** `memory-wiki/pages/storage_topology_and_sync_strategy.md`
*   **MMS Visual Translation (`locomo-v2`):** `memory-wiki/pages/mms_multimodal_translation.md`
*   **Calendar Intelligence & Cloud Sync:** `memory-wiki/pages/calendar_intelligence_sync.md`
*   **Obsidian Integration:** `memory-wiki/pages/obsidian_calendar_integration.md`
*   **Joshua OS Rules:** `AGENTS.md` (MUST READ for GitOps workflow `./aim fix` / `./aim promote`)

---

## 2. YOUR MISSION: PROMOTE `#61`, SHIP `#70` LOCAL-FIRST `aim-md` CALENDAR, LIVE-TEST 3FA/MCP & TRACK `#69`
`aim-calendar` `main` (`118c594`, **Apache-2.0**, Release **`v1.5.0`**, **Pass 5 Certified Grade `A`** + `CAL-014` closed, **`162/162` tests**, GitHub Actions CI `5321591...` & Pages **GREEN**, **`3`** open roadmap issues: `#61`, `#69`, `#70`) is hardened and live across all local systemd services (`:8765` Delta Receiver, `:8766` Hardened Web UI/PWA `aim-calendar-shell-v8`, `:8767` Hardened 9-Tool MCP, dedicated production Cloudflare tunnel, and 15-min `aim-sync.timer`). **Milestone 4 (`#61`) is already built, tested (`164/164` tests), and committed in isolated worktree `workspace/issue-61` (`fix/issue-61` @ `17f498b`) awaiting Operator promotion consent.**

### Execution Queue (in order)
#### 1️⃣ Promote Milestone 4 (`#61`): Dual-Channel Focus Queue Reminders (Google Calendar + `ntfy`) + Live Test 3FA & `ntfy`
**Problem:** Phase 1 of the approved dual-channel/local-calendar plan (`#61`) is finished and committed on branch `fix/issue-61` (`17f498b`, `164/164` tests passing, `docs/index.html` regenerated & `--check` green, `sw.js` bumped to `aim-calendar-shell-v9`), waiting for Operator's promotion go-ahead before merging into `main` and restarting `:8766`. Operator also wants to live-test Layer-2 3FA (`#64`) and optionally wire `AIM_NTFY_TOPIC_URL` in untracked `.env`.
**Fix:**
1. Obtain Operator promotion consent, fast-forward merge `fix/issue-61` (`17f498b`) into `main`, push `origin/main` (do NOT push `archive-fix/*` branches), remove `workspace/issue-61` & local `fix/issue-61` branch, close `#61`, and restart `aim-calendar-ui.service` (wait `sleep 5` before probing `:8766`).
2. Guide Operator through live-testing **Layer-2 3FA + WebAuthn (`#64`)** (`.venv/bin/python3 core/auth_manager.py setup --username <user>` + `AIM_UI_AUTH_ENABLED=auto` or `1` in untracked `.env`) and optionally configuring `AIM_NTFY_TOPIC_URL` to verify live lock-screen `ntfy` + GCal dual-channel reminders.
**Key files:** `workspace/issue-61` (`fix/issue-61`), `core/reminder_engine.py`, `core/analyst_engine.py`, `core/web_ui.py`, `core/web/index.html`, `core/auth_manager.py`

#### 2️⃣ Phase 2 (`#70`): Optional Local-First `aim-md` / Obsidian Calendar Provider (Hybrid or Zero-Google Mode)
**Problem:** `aim-calendar` currently exports Obsidian-compatible Daily Notes (`conversations/daily_notes/`) and schedules/plans exclusively around Google Calendar. Operator wants Google Calendar to be an **optional** cloud backend so local `aim-md` / Obsidian Markdown vaults can operate in **Local-First Only (Zero-Google)**, **Cloud-Only**, or **Hybrid** mode.
**Fix:** Spawn an isolated worktree for `#70` and execute Phase 2 of the approved architecture:
1. Build `core/local_calendar_provider.py` (bi-directional Markdown calendar/event parser & writer supporting YAML frontmatter events, structured `- [ ] YYYY-MM-DD HH:MM ...` / `#event` tasks, optional local `.ics` import/export, and atomic file updates inside configurable `AIM_LOCAL_CALENDAR_VAULTS` paths).
2. Add Option B isolated vault ingestion into `conversations/local_calendars/<vault>/` + LanceDB (`local_cal:<vault>` namespace) wired into `core/sync_daemon.sh`.
3. Update `core/mcp_server.py`, `core/analyst_engine.py`, and `core/web_ui.py` so Schedule, Focus Queue (`local_vault` 3rd channel via `channels_json` already prepared in `#61`), and Office Manager calendar tools work seamlessly with zero Google credentials or merged cleanly alongside Google Calendar in Hybrid mode.
4. Add Onboarding Wizard module `core/wizards/local_vault_wizard.py` (JSON Plugin Contract v1), full TDD tests (`core/test_local_calendar_provider.py`), Playwright `390×844` QA, `docs/index.html` regen, and `sw.js` bump.
**Key files:** `core/local_calendar_provider.py`, `core/wizards/local_vault_wizard.py`, `core/mcp_server.py`, `core/analyst_engine.py`, `core/web_ui.py`, `core/web/index.html`, `core/sync_daemon.sh`

#### 3️⃣ Live-Test Browser-Hosted MCP Connectors (`:8767/mcp`) & Optional Messaging Capture
**Problem:** `:8767/mcp` serves bounded CORS `do_OPTIONS` (`204`) + per-IP failed-Bearer `429` throttling over `9` scoped tools. Validate live connection from browser-hosted MCP clients (checking `journalctl --user -u aim-calendar-mcp.service -f` and `AIM_MCP_ALLOWED_ORIGINS` if custom connector origins are needed).
**Key files:** `core/mcp_server.py`, `core/test_mcp_server.py`

#### 4️⃣ Track Companion Issue `#69`: Vessel Mode Seat Cutover & Backup Alignment
**Problem:** Coordinated via A-Mail with `aim-joshua` (`BrianV1981/aim-joshua#208` & `#211`). Once `aim-joshua` `v1.11.0` lands (`joshua_os/` upgraded `v1.1.3` → `v1.10.0+`), execute Phase 3 `--mode vessel` cutover for private offline seats and align `rclone crypt` backup verification.
**Key files:** GitHub Issue `#69`, untracked `joshua_os/` (never commit to `aim-calendar`)

---

## 3. RUNTIME & ARCHITECTURE SNAPSHOT
1. **Services & Endpoints (Localhost-Bound + Isolated Edge Tunnel):**
   * `aim-receiver.service` (`0.0.0.0:8765`, Wire Contract v1.1, fail-closed `AIM_DELTA_TOKEN`).
   * `aim-calendar-ui.service` (`127.0.0.1:8766`, hardened `Host` allowlist + JSON CSRF/Origin guards + server-side `.env` `AIM_ANALYST_PROFILE_PATH` + opt-in Layer-2 3FA/WebAuthn via `core/auth_manager.py` + 60s `ReminderWatchdog` + `aim-calendar-shell-v8` Mobile PWA).
   * `aim-calendar-mcp.service` (`127.0.0.1:8767/mcp`, MCP `2025-03-26`, 9 scoped tools, fail-closed `AIM_MCP_TOKEN`, bounded `OPTIONS` CORS, per-IP failed-auth `429` throttling).
   * `aim-sync.timer` (15-min background ingestion/sync cycles; `GCal: +0` via 24h `#holiday` TTL).
   * Dedicated production Cloudflare tunnel systemd unit configured strictly in untracked local host directories (`~/.cloudflared-*`, never tracked in git).
   * **Active Isolated Worktree (DO NOT delete before promotion):** `workspace/issue-61` on branch `fix/issue-61` (`17f498b`, `164/164` tests passing, `sw v9`), ready to promote into `main` on Operator consent.
2. **Hybrid Storage Architecture:**
   * **LanceDB (`talker_cartridge.lance`):** Multimodal long-term vector + FTS memory (`239k+` rows across audio transcripts, primary Daily Notes, clusters, and isolated calendars).
   * **SQLite WAL (`conversations/analyst/`):** `conversations.db` (Office Manager threads, `turn_id`s, Tier-2 approvals, `300k/500k` Baton-Relay, FTS5) and `reminders.db` (Focus Queue escalation state machine).
   * **Option B Isolated Vaults:** Per-mailbox vaults (`conversations/mailboxes/<acct>/`), composable clusters (`conversations/clusters/<cluster>/`), isolated Google Calendar vaults (`conversations/gcal/<cal>/`), and preserved `conversations/delta_inbox/dev-phone/` staging bundles.
3. **Locked 4-Box Ecosystem Taxonomy:**
   * `aim-joshua`: Developer OS (GitOps, worktrees, Kanban).
   * `aim-calendar`: Sovereign Exocortex + unified `:8766` UI/PWA + canonical `:8767` Scoped MCP.
   * `aim-md`: Sovereign Obsidian replacement.
   * `aim-vessel`: Standalone harness-agnostic autopilot agent framework.

---

## 4. IMPLEMENTATION STRATEGY
1. **GitOps Integrity & Single-Branch Public Hygiene:** Keep `origin/main` as the sole public branch (do NOT push stale `archive-fix/*` branches to the public remote); develop application code in isolated local worktrees and merge cleanly into `main`.
2. **Strict Public-Repo Hygiene (`core/test_public_hygiene.py`):** `BrianV1981/aim-calendar` is **PUBLIC**. NEVER write real personal/third-party names or emails, host `/home/<user>` paths, live tunnel hostnames/UUIDs, or private commercial brand names into any tracked file (`HANDOFF.md`, `memory-wiki/**`, `core/**`, `docs/**`, or GitHub Issues). Keep private operational notes strictly in untracked local `.env` / `conversations/analyst/` or private offline agent workspaces.
3. **Preserve Test Suite, Mobile Playwright QA & CI Health:** Always run `.venv/bin/python3 -u -m unittest discover -s core -p "test_*.py"`, `node --check` on extracted `<script>`, `.venv/bin/python3 core/build_demo_docs.py --check`, and real Playwright `390×844` mobile scroll/overflow QA before promoting UI changes. Regenerate `docs/index.html` (`python3 core/build_demo_docs.py`) and bump `CACHE_NAME` in `core/web/sw.js` whenever editing `core/web/index.html`.
4. **A-Mail Cross-OS Protocol (`AGENTS.md` §8c):** Always omit `--wake` when messaging Windows 11 `agy-desktop-sidecar` targets and require `--operator-approved` for new outbound dispatches.

---

## 5. CRITICAL TRAPS & WARNINGS
> **⚠️ EPISTEMIC / OPERATIONAL WARNINGS**
*   **NEVER Mix Isolated Cloudflare Tunnel Homes:** Keep unrelated Cloudflare tunnel directories strictly isolated (never touch default `~/.cloudflared/` when managing calendar tunnels) and never proxy MX/SPF/DKIM DNS records.
*   **Mobile Scroll, CSS Cascade & Grid Blowout Guards (`#66`, `#67`, `1e79ca4`):** NEVER add `overflow-x: hidden` or `overscroll-behavior-y: none` to `html` or `body` (use `overflow-x: clip` on `.app-shell` / `.main-col` only). Keep ALL mobile `@media` rules at the very end of `<style>` in `core/web/index.html`, and ALWAYS use `minmax(0, 1fr)` with `min-width: 0; overflow-wrap: anywhere` on split CSS Grids (enforced by `core/test_mobile_ui.py`).
*   **Preserve Operator Data Holds:** NEVER delete `conversations/delta_inbox/dev-phone/` bundles or read-only isolated calendar slots, and never merge personal email accounts into business clusters unless explicitly instructed.
*   **WSL2 15 GB RAM Ceiling:** Never run `core/batch_ingest.py` or `core/batch_diarize.py` without `--chunk-seconds 600 --cpu-threads 4` (or `--supervised` MemoryMax caps).
*   **`docs/index.html` Single-Source Rule & `sw.js` Cache Bust:** Never hand-edit `docs/index.html`. Edit `core/web/index.html`, bump `CACHE_NAME` in `core/web/sw.js`, and run `python3 core/build_demo_docs.py`.
*   **Localhost-Only Bindings & Fail-Closed Auth:** Keep `:8766` and `:8767` bound to `127.0.0.1` with `AIM_MCP_TOKEN` required; after `systemctl --user restart aim-calendar-ui.service`, wait `sleep 5` before probing `:8766`.
*   **`aim-projects` Default Repo Trap:** Always pass `--repo BrianV1981/aim-calendar` with `gh`.
*   **Windows 11 Ollama Mirrored Mode:** Keep WSL `ollama.service` disabled (`127.0.0.1:11434` mirrors Windows 11 Ollama).

---

## 6. KEY PATHS (RELATIVE TO REPO ROOT)
*   **Web UI, Layer-2 Auth, Mobile PWA, Demo Builder, User's Guide & Plugin Manifest:** `core/web_ui.py`, `core/auth_manager.py`, `core/test_auth_manager.py`, `core/web/index.html`, `core/web/manifest.webmanifest`, `core/web/sw.js`, `core/test_mobile_ui.py`, `core/test_public_hygiene.py`, `core/build_demo_docs.py`, `docs/index.html`, `docs/USER_GUIDE.md`, `aim-plugin.json`
*   **AI Office Manager SSE Engine & Focus Queue Watchdog:** `core/analyst_engine.py`, `core/test_analyst_engine.py`, `core/reminder_engine.py`, `core/test_reminder_engine.py`, `conversations/analyst/` (untracked `conversations.db`, `reminders.db`, `persona.json`, `auth.json`)
*   **Scoped Streamable HTTP MCP Server (`9` Tools):** `core/mcp_server.py`, `core/test_mcp_server.py`
*   **Bi-Directional Google Calendar, Email & Onboarding Wizards:** `core/gcal_client.py`, `core/ingest_email.py`, `core/onboard.py`, `core/wizards/`, `docs/ONBOARDING_WIZARD_CONTRACT.md`
*   **Delta Sync Receiver & Background Sync Daemon:** `core/ingest_receiver.py`, `core/sync_daemon.sh`, `core/batch_ingest.py`, `core/classify_calls.py`, `core/batch_diarize.py`, `core/ingest_sms.py`, `core/translate_media.py`, `core/calendar_sync.py`, `core/build_cartridge.py`, `core/ingest_to_lancedb.py`
*   **Dependency Manifests & CI:** `requirements.txt`, `requirements-audio.txt`, `.github/workflows/ci.yml`
*   **Local Secrets/Overrides (Untracked, `0600`):** `.env`

---

## 7. THE FULL PICTURE / WHAT COMES AFTER
1. **Complete Overhaul Milestone 4 & Local-First Calendar Independence on the Hardened Web UI / Mobile PWA (`:8766`):**
   * Milestone 1 (**DONE** — `#62`, `#66`, `#67`): Mobile-First App Shell, `visualViewport` keyboard engine, native scroll, edge-to-edge Office Manager chat.
   * Milestone 2 (**DONE** — `#63`, `7deec31`, `1e79ca4`): Zero-redundancy navigation, Macro Studio & Settings Modal, zero-clipping `360×780` polish.
   * Milestone 3 (**DONE** — `#64`, `118c594`): Layer-2 3FA + optional WebAuthn passkeys stacked behind Zero Trust (+ Pass 5 `CAL-014` closeout).
   * Milestone 4 (**READY TO PROMOTE** — `#61` in `workspace/issue-61` @ `17f498b`): Dual-Channel Reminder Delivery (Google Calendar + `ntfy` per reminder, `channels_json` ready for `local_vault`).
   * Local-First Calendar Provider (**NEXT** — `#70`): Optional `aim-md` / Obsidian Markdown calendar backend enabling Zero-Google, Cloud-Only, or Hybrid planning.
2. **Optional Thin Native Mobile Shell (Stage 2):** PWA (`aim-calendar-shell-v8` → `v9` after `#61` promotion) works cross-platform today; if field alerts need louder native alarms, wrap the same UI in a thin native WebView + `AlarmManager`/`ntfy` shell with zero duplicate backend/UI.
3. **Browser-Hosted MCP Connectors (`:8767/mcp`) & Messaging Capture:** Live-test browser-hosted MCP clients against the newly CORS-enabled (`OPTIONS` `204`) `:8767/mcp` endpoint and optionally add isolated social/messaging ingestion (`conversations/messenger/`) + `locomo-v2` captioning.
4. **Ecosystem Plug-In, Vessel Mode (`#69`) & Optional Vault Enhancements:** Track `#69` (`--mode vessel` cutover once `aim-joshua` `v1.11.0` lands), mount `aim-calendar` into `aim-connect` via `aim-plugin.json`, and optionally activate preserved `dev-phone` bundles into a dedicated personal cluster.

---

## 8. OPERATOR PREFERENCES
*   **SaaS-Tier Unified Design Language & Mobile-First QA:** Match `aim-connect` (4 official themes, 3FA, mobile viewport ergonomics, Settings modal) and A.I.M. Analyst (`.ld-mask-glass`, Macro Studio, plain-English `?` InfoBubbles, Parked Reading Mode); always QA mobile UI changes with real Playwright `390×844` scroll/overflow verification before promotion.
*   **Strict Business & Public-Repo Isolation:** Keep production business infrastructure isolated on its own Cloudflare account/tunnel separate from personal projects, and keep this public Apache-2.0 repository 100% synthetic/generic (zero private brand names, real emails/names, tunnel hostnames, or host paths).
*   **Defense-in-Depth Auth:** Stack edge Zero Trust Access with sovereign Layer-2 3FA (`#64`) inside `aim-calendar`.
*   **Option B Atomic Isolation + Composable Clusters:** Keep raw vaults (`mailboxes/`, `gcal/`, `dev-phone`) strictly isolated by default so clusters can be composed without cross-contaminating timelines.
*   **Anti-Monolith Modular Ecosystem & Zero Phone Deletions:** Keep `aim-calendar` standalone-first + pluggable into `aim-connect`, keep all call transcripts 100% local (`large-v3 + pyannote`), preserve `dev-phone`, and never delete handset data.
*   **Explicit Promotion Consent:** Always confirm before promoting new application code branches or sending new outbound A-Mail dispatches (`memory-wiki/` and `HANDOFF.md` push directly to `origin/main` per `AGENTS.md` §9).

---

## 9. IMMEDIATE NEXT STEPS
1. Verify runtime health (`systemctl --user is-active aim-calendar-ui.service aim-calendar-mcp.service aim-receiver.service aim-sync.timer`), clean `git status -sb` on `main`, `git worktree list` (confirming `workspace/issue-61` @ `17f498b`), and `amail check aim-calendar`.
2. Ask Operator for promotion consent to merge `fix/issue-61` (`17f498b`, `164/164` tests) into `main`, close `#61`, clean up `workspace/issue-61`, and restart `aim-calendar-ui.service` (`aim-calendar-shell-v9`), plus confirm whether Operator wants to enroll/live-test Layer-2 3FA (`#64`) and `AIM_NTFY_TOPIC_URL` now or jump directly into **Phase 2 (`#70`: Optional Local-First `aim-md` / Obsidian Calendar Provider)**.
