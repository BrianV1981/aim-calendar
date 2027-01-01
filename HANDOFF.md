# A.I.M. Calendar — Engineering Handoff

> **Updated:** 2027-01-01T15:05:00-05:00
> **Updated by:** Agent (Session ID: 18a892db-dbae-46a2-8947-efb4ab98a198)
> **Priority Mission:** Execute Overhaul Milestones 2–4 (`#63` Macro Studio & Settings Modal, `#64` Layer-2 3FA + WebAuthn behind Zero Trust, `#61` Dual-Channel GCal + `ntfy` Reminders) and Live-Test Browser-Hosted MCP Connectors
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

## 2. YOUR MISSION: SHIP OVERHAUL MILESTONES 2–4 (`#63`, `#64`, `#61`) & VALIDATE BROWSER MCP CONNECTORS
`aim-calendar` `main` (`c6b5756`, **Apache-2.0**, Release **`v1.5.0`**, **Pass 5 Certified Grade `A`**, **`156/156` tests**, GitHub Actions CI `53142802518` & Pages `53142801263` **GREEN**, **`3`** open roadmap issues: `#63`, `#64`, `#61`) is hardened and live across all local systemd services (`:8765` Delta Receiver, `:8766` Hardened Web UI/PWA, `:8767` Hardened 9-Tool MCP, dedicated production Cloudflare tunnel, and 15-min `aim-sync.timer`). Private deployment hostnames, persona config (`conversations/analyst/persona.json`), and operator profile paths (`AIM_ANALYST_PROFILE_PATH`) live strictly in untracked local `.env` and `conversations/analyst/`.

### Execution Queue (in order)
#### 1️⃣ Milestone 2 (`#63`): AI Office Manager Macro Studio & Settings Modal
**Problem:** Operator wants full mobile-friendly customization and zero-jargon macro/settings controls aligned with `aim-connect`'s Settings modal and Macro Studio UX.
**Fix:** With Operator go-ahead, spawn a feature worktree for `#63` and build:
1. **Settings Modal:** Themes (`emerald`/`oled`/`light`/`navy`), Operator bubble color & left/right alignment, chat font size, **Lightweight Mode**, **Parked Reading Mode** toggle, **TTS Voice Picker + Test Voice**, completion chime toggle, and `?` InfoBubbles with plain-English summaries.
2. **Macro Studio Modal:** Create/edit/reorder/delete custom macro pills (persisted per local workspace via `/api/analyst/macros`), optional voice trigger phrases, and mobile-friendly bottom-sheet/full-screen modal styling.
3. Add TDD tests, regenerate `docs/index.html`, bump `CACHE_NAME` in `core/web/sw.js`, and run Playwright `390×844` QA before asking for promotion consent.
**Key files:** `core/web/index.html`, `core/web_ui.py`, `core/analyst_engine.py`, `core/web/sw.js`

#### 2️⃣ Milestone 3 (`#64`): Layer-2 3FA + Optional WebAuthn Passkeys Stacked Behind Zero Trust
**Problem:** Defense-in-depth authentication: edge Zero Trust Access **plus** `aim-connect`-compatible 3FA (`Passphrase + Password + TOTP` + optional WebAuthn passkeys) inside `aim-calendar` (`:8766`) so even loopback/direct access requires sovereign 3FA when enabled.
**Fix:** Implement `core/auth_manager.py` (3FA, 90s TOTP replay cache, per-IP lockout, multi-user support, optional WebAuthn passkeys), wire opt-in via `.env` in `core/web_ui.py` (preserving zero-friction local OSS defaults and HMAC-signed `/api/reminders/action` bypass), and cover with full unit + Playwright auth tests. Also fold in the Pass 5 non-blocking LOW note (`CAL-014` partial): tighten the singular token check in `core/test_public_hygiene.py:55` and basename `token_file`/`credentials.json` paths in `GET /api/onboard/status`.
**Key files:** `core/web_ui.py`, `core/web/index.html`, `core/auth_manager.py`, `core/test_public_hygiene.py`

#### 3️⃣ Milestone 4 (`#61`): Dual-Channel Focus Queue Reminders (Google Calendar + `ntfy`) & Live `ntfy` Wire-Up
**Problem:** `core/reminder_engine.py` currently delivers only to `ntfy`, while Operator wants per-reminder selection of **Google Calendar**, **`ntfy`**, or **Both** (storing linked `gcal_event_id` so `Done`/`Snooze` stays synchronized across channels).
**Fix:** Add `channels` (`["gcal"]`, `["ntfy"]`, `["gcal", "ntfy"]`) + `gcal_event_id` column to `core/reminder_engine.py` (`reminders.db`), wire `core/gcal_client.py` upsert/update/delete on create/snooze/done, add channel selector checkboxes in the `+ Remind` modal & `create_focus_reminder` tool, then configure `AIM_NTFY_TOPIC_URL` in untracked `.env` and live-test lock-screen actions.
**Key files:** `core/reminder_engine.py`, `core/gcal_client.py`, `core/analyst_engine.py`, `core/web/index.html`

#### 4️⃣ Live-Test Browser-Hosted MCP Connectors (`:8767/mcp`) & Optional Messaging Capture
**Problem:** `:8767/mcp` now serves bounded CORS `do_OPTIONS` (`204`) + per-IP failed-Bearer `429` throttling over `9` scoped tools. Validate live connection from browser-hosted MCP clients (checking `journalctl --user -u aim-calendar-mcp.service -f` and `AIM_MCP_ALLOWED_ORIGINS` if custom connector origins are needed).
**Key files:** `core/mcp_server.py`, `core/test_mcp_server.py`

---

## 3. RUNTIME & ARCHITECTURE SNAPSHOT
1. **Services & Endpoints (Localhost-Bound + Isolated Edge Tunnel):**
   * `aim-receiver.service` (`0.0.0.0:8765`, Wire Contract v1.1, fail-closed `AIM_DELTA_TOKEN`).
   * `aim-calendar-ui.service` (`127.0.0.1:8766`, hardened `Host` allowlist + JSON CSRF/Origin guards + server-side `.env` `AIM_ANALYST_PROFILE_PATH` + 60s `ReminderWatchdog` + `aim-calendar-shell-v5` Mobile PWA).
   * `aim-calendar-mcp.service` (`127.0.0.1:8767/mcp`, MCP `2025-03-26`, 9 scoped tools, fail-closed `AIM_MCP_TOKEN`, bounded `OPTIONS` CORS, per-IP failed-auth `429` throttling).
   * `aim-sync.timer` (15-min background ingestion/sync cycles; `GCal: +0` via 24h `#holiday` TTL).
   * Dedicated production Cloudflare tunnel systemd unit configured strictly in untracked local host directories (`~/.cloudflared-*`, never tracked in git).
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
*   **Mobile Scroll & CSS Cascade Guards (`#66`, `#67`):** NEVER add `overflow-x: hidden` or `overscroll-behavior-y: none` to `html` or `body` (use `overflow-x: clip` on `.app-shell` / `.main-col` only). Keep ALL mobile `@media` rules at the very end of `<style>` in `core/web/index.html` (enforced by `core/test_mobile_ui.py`).
*   **Preserve Operator Data Holds:** NEVER delete `conversations/delta_inbox/dev-phone/` bundles or read-only isolated calendar slots, and never merge personal email accounts into business clusters unless explicitly instructed.
*   **WSL2 15 GB RAM Ceiling:** Never run `core/batch_ingest.py` or `core/batch_diarize.py` without `--chunk-seconds 600 --cpu-threads 4` (or `--supervised` MemoryMax caps).
*   **`docs/index.html` Single-Source Rule & `sw.js` Cache Bust:** Never hand-edit `docs/index.html`. Edit `core/web/index.html`, bump `CACHE_NAME` in `core/web/sw.js`, and run `python3 core/build_demo_docs.py`.
*   **Localhost-Only Bindings & Fail-Closed Auth:** Keep `:8766` and `:8767` bound to `127.0.0.1` with `AIM_MCP_TOKEN` required; after `systemctl --user restart aim-calendar-ui.service`, wait `sleep 4` before probing `:8766`.
*   **`aim-projects` Default Repo Trap:** Always pass `--repo BrianV1981/aim-calendar` with `gh`.
*   **Windows 11 Ollama Mirrored Mode:** Keep WSL `ollama.service` disabled (`127.0.0.1:11434` mirrors Windows 11 Ollama).

---

## 6. KEY PATHS (RELATIVE TO REPO ROOT)
*   **Web UI, Mobile PWA, Demo Builder, User's Guide & Plugin Manifest:** `core/web_ui.py`, `core/web/index.html`, `core/web/manifest.webmanifest`, `core/web/sw.js`, `core/test_mobile_ui.py`, `core/test_public_hygiene.py`, `core/build_demo_docs.py`, `docs/index.html`, `docs/USER_GUIDE.md`, `aim-plugin.json`
*   **AI Office Manager SSE Engine & Focus Queue Watchdog:** `core/analyst_engine.py`, `core/test_analyst_engine.py`, `core/reminder_engine.py`, `core/test_reminder_engine.py`, `conversations/analyst/` (untracked `conversations.db`, `reminders.db`, `persona.json`)
*   **Scoped Streamable HTTP MCP Server (`9` Tools):** `core/mcp_server.py`, `core/test_mcp_server.py`
*   **Bi-Directional Google Calendar, Email & Onboarding Wizards:** `core/gcal_client.py`, `core/ingest_email.py`, `core/onboard.py`, `core/wizards/`, `docs/ONBOARDING_WIZARD_CONTRACT.md`
*   **Delta Sync Receiver & Background Sync Daemon:** `core/ingest_receiver.py`, `core/sync_daemon.sh`, `core/batch_ingest.py`, `core/classify_calls.py`, `core/batch_diarize.py`, `core/ingest_sms.py`, `core/translate_media.py`, `core/calendar_sync.py`, `core/build_cartridge.py`, `core/ingest_to_lancedb.py`
*   **Dependency Manifests & CI:** `requirements.txt`, `requirements-audio.txt`, `.github/workflows/ci.yml`
*   **Local Secrets/Overrides (Untracked, `0600`):** `.env`

---

## 7. THE FULL PICTURE / WHAT COMES AFTER
1. **Complete Overhaul Milestones 2–4 on the Hardened Web UI / Mobile PWA (`:8766`):**
   * Milestone 1 (**DONE** — `#62`, `#66`, `#67`): Mobile-First App Shell, `visualViewport` keyboard engine, native scroll, edge-to-edge Office Manager chat.
   * Milestone 2 (**`#63`**): Macro Studio & Settings Modal (plain-English summaries, `?` InfoBubbles, Lightweight Mode, TTS voice picker, completion chime).
   * Milestone 3 (**`#64`**): Layer-2 3FA + optional WebAuthn passkeys stacked behind Zero Trust (+ fold in Pass 5 non-blocking LOW `token_file` basename & singular hygiene token check).
   * Milestone 4 (**`#61`**): Dual-Channel Reminder Delivery (Google Calendar + `ntfy` per reminder, live `AIM_NTFY_TOPIC_URL` lock-screen alerts).
2. **Optional Thin Native Mobile Shell (Stage 2):** PWA (`aim-calendar-shell-v5`) works cross-platform today; if field alerts need louder native alarms, wrap the same UI in a thin native WebView + `AlarmManager`/`ntfy` shell with zero duplicate backend/UI.
3. **Browser-Hosted MCP Connectors (`:8767/mcp`) & Messaging Capture:** Live-test browser-hosted MCP clients against the newly CORS-enabled (`OPTIONS` `204`) `:8767/mcp` endpoint and optionally add isolated social/messaging ingestion (`conversations/messenger/`) + `locomo-v2` captioning.
4. **Ecosystem Plug-In & Optional Vault Enhancements:** Mount `aim-calendar` into `aim-connect` via `aim-plugin.json` (`v1.5.0`), graduate offline assistant runtime utilities into public `aim-vessel v0.2.0`, and optionally activate preserved `dev-phone` bundles into a dedicated personal cluster.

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
1. Verify runtime health (`systemctl --user is-active aim-calendar-ui.service aim-calendar-mcp.service aim-receiver.service aim-sync.timer`), clean `git status -sb` on `main`, and `amail check aim-calendar`.
2. Confirm with Operator how the mobile PWA (`aim-calendar-shell-v5`) feels on phone and obtain go-ahead to start **Milestone 2 (`#63`: Macro Studio & Settings Modal)** in an isolated local worktree (merging cleanly into `main` without pushing `archive-fix/*` branches to public `origin`), followed in sequence by **Milestone 3 (`#64`: Layer-2 3FA + WebAuthn)** and **Milestone 4 (`#61`: Dual-Channel GCal + `ntfy` Reminders)**.
