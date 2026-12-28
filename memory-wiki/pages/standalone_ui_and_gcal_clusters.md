# Option B Composable Clusters, Bi-Directional Google Calendar & Standalone SaaS Web UI

> **Shipped:** 2026-12-28 (`#32`–`#42`, `f02e3b0` → `d63c18d`, `108/108` unit tests, `v1.4.0`)

## 1. Option B Per-Mailbox Isolation & Composable Clusters (`#34`, `64cf3b8`)
To prevent personal and business email timelines from irreversibly colliding while still supporting multi-mailbox "Brains & Calendars", `core/ingest_email.py` uses **Option B (Atomic Vaults + Composable Clusters)**:

1. **Atomic Per-Mailbox Vaults (Always Isolated):**
   * Every configured IMAP mailbox writes to `conversations/mailboxes/<account>/` (`daily_notes/`, `media/`, `.email_manifest.json`) alongside verbatim raw `.eml` archives in `conversations/email_archive/<account>/`.
2. **Opt-In Primary Merge & Named Clusters:**
   * `AIM_EMAIL_MERGE_ACCOUNTS` (CSV; empty by default) explicitly opts chosen accounts into also interleaving into `conversations/daily_notes/`, deduplicated globally by RFC-5322 `Message-ID` so forwarded mail never duplicates.
   * `AIM_EMAIL_CLUSTERS_JSON` (e.g. `{"business":["acct1","acct2"]}`) composes arbitrary mailbox subsets into `conversations/clusters/<cluster>/` (`daily_notes/`, `media/`, `.cluster_manifest.json`, `cluster.json`), each with per-cluster `Message-ID` deduplication.
   * `core/ingest_to_lancedb.py --namespace <ns>` isolates `session_id` (`"<ns>::<filename>"`) and `source_db` (`"<ns>"`) so multiple clusters and calendars coexist inside `talker_cartridge.lance` without filename collisions.
   * `core/sync_daemon.sh` automatically indexes each cluster under `cluster:<name>` in LanceDB and runs a dedicated `calendar_sync.py` ledger/feed under `conversations/clusters/<name>/calendar/`.
3. **Incremental Checkpointing & Local `.eml` Hydration:**
   * `--checkpoint-every 250` flushes Daily Notes and UID cursors atomically mid-folder so multi-decade mailboxes resume cleanly after interruptions.
   * `--hydrate-from-archive` replays existing `conversations/email_archive/<acct>/*.eml` files offline into isolated vaults, clusters, and UID cursors so subsequent live IMAP polls skip already-archived UIDs without re-downloading.

## 2. Multi-Account Bi-Directional Google Calendar (`#35`–`#39`, `e1b539d` → `f2eed88`)
* **Onboarding Wizard Module #2 (`core/wizards/gcal_wizard.py` → `python3 core/onboard.py gcal`):**
  * Uses the zero-dependency PKCE Browser-Popup OAuth engine (`core/wizards/oauth_flow.py`) with full read/write `https://www.googleapis.com/auth/calendar` scope, saving separate `0600` tokens (`google_gcal_<email>.json`) without clobbering IMAP tokens.
  * Supports multi-slot `.env` persistence (`AIM_GCAL_1_*` .. `AIM_GCAL_20_*`) via `EnvStore`, auto-lists known Google accounts from `.env` and `conversations/.oauth_tokens/`, sorts `[PRIMARY]` calendars first, and uses **numbered multi-choice pickers** for Isolation/Cluster routing (default `1 = Keep strictly isolated`) and IANA Timezone (`America/New_York`, etc., with `EST/CST/MST/PST` auto-normalization).
* **History Pull & Live Scheduling CLI (`core/gcal_client.py`):**
  * `sync`: Paginated full historical pull + incremental Google `syncToken` delta sync (with HTTP `410 Gone` automatic full-reset recovery) into lossless raw archives (`conversations/gcal_archive/<cal>/events.json`), isolated Daily Notes (`conversations/gcal/<cal>/daily_notes/`), optional cluster merge, and LanceDB (`namespace=gcal:<cal>`). Wired into `core/sync_daemon.sh`.
  * Live CRUD & Reminders: `calendars`, `list`, `create`, `update`, `delete` with human-friendly reminder specs (`--reminders "30m:popup,30m:email,5m:popup"`).
  * Unified `core/calendar_sync.py` `_get_gcal_access_token()` to refresh `AIM_GCAL_TOKEN_FILE` tokens natively via `oauth_flow.get_valid_access_token()`.

## 3. Standalone SaaS Emerald Matrix Web UI & `aim-plugin.json` v1 (`#40`–`#41`, `1994a74`, `1887f6a`)
* **Anti-Monolith Plugin Model (`aim-plugin.json`):** `aim-connect` acts as the thin **Agentic OS Shell / Host**, while `aim-calendar` runs standalone on `127.0.0.1:8766` and exposes `aim-plugin.json` (`contract: "aim-ecosystem-plugin"`, `v1.0`) declaring its standalone UI URL, health check, onboarding contract (`core/onboard.py`), and JSON endpoints.
* **Local Server (`core/web_ui.py`):** Zero-extra-dependency stdlib `ThreadingHTTPServer` bound strictly to `127.0.0.1:8766` (mirrors to Windows 11 localhost; CORS restricted to localhost origins) serving `/`, `/icon.svg`, `/favicon.svg`, `/api/health`, `/api/plugin`, `/api/overview`, `/api/sources`, `/api/timeline`, `/api/search` (LanceDB FTS + isolated vault scan), `/api/media/<source>/<file>` (path-traversal guarded), `/api/gcal/*` (live read/create/patch/delete), and `/api/onboard/*`.
* **SaaS Frontend (`core/web/index.html`):** Adopts `aim-connect`'s 4 official semantic themes (`emerald`, `oled`, `light`, `navy`, synced via `localStorage['aim-ui-theme']`), official neon fleet `icon.svg`/`favicon.svg`, AIM-Analyst (`aim-analyst`) `.ld-mask-glass` refractive frames, 40px architectural grid, Spotlight hover cards, 4px scrollbars, 1.85px geometric SVG icons, collapsible left sidebar with deterministic vault colors, Command Cockpit KPI view, Timeline + Month Navigator + MMS Lightbox, bi-directional Schedule/Reminders composer + Edit modal, Exocortex Search, and `Ctrl+K` Command Palette.

## 4. Pipeline Hardening (`#32`–`#33`, `f02e3b0`, `ce194de`)
* **Import & Daemon Hardening (`#32`):** Bootstrapped `_REPO_ROOT` `sys.path` in `core/translate_media.py` and `core/calendar_sync.py`; exported `PYTHONPATH` and added unbuffered `-u` flags to `core/sync_daemon.sh`.
* **OOM-Safe Draft Transcription (`#33`):** Updated `core/batch_ingest.py` to reuse `core/batch_diarize.py`'s 10-minute ffmpeg WAV chunking, RFC-4867 AMR duration + WAV EOF guards, `release_memory()` (`gc.collect()` + `malloc_trim(0)`), smallest-first ordering, and `cpu_threads=4` cap — eliminating exit-137 OOM kills on 4–6 hour `.amr` recordings.

## 5. Canonical User's Guide, Interactive Web Wizard & Decoupled Offline Co-Agent Boundary (`#42`, `d63c18d`, `v1.4.0`)
* **Single-Source-of-Truth User's Guide (`docs/USER_GUIDE.md`):** Emphasizes `aim-calendar`'s **headless-first** background architecture (UI is optional polish) and wires the exact same structured guide into:
  * **CLI Dashboard (`core/onboard.py`):** `--guide`, `--guide-section <num|keyword>`, `--guide --json`, and interactive menu option `g`.
  * **Web UI (`core/web_ui.py` + `core/web/index.html`):** `GET /api/docs/user-guide` + interactive **User's Guide** tab with sticky TOC and copyable bash blocks.
* **Interactive Web Onboarding Wizard (CLI Preserved as Primary):** Added `POST /api/onboard/<module>/test` and `POST /api/onboard/<module>/apply` backed directly by `core/wizards/` (`EmailWizard` `action="set_routing"` for Option B clusters/isolation; `GCalWizard` `action="oauth_browser"` + `action="sync_history"`), plus optional `core/web_ui.py --install-systemd` (`aim-calendar-ui.service`) and `aim-plugin.json` `v1.4.0`.
* **Decoupled Private Offline Executive Assistant Architecture (`/path/to/offline-assistant/`):** To preserve `aim-calendar`'s open-source PII hygiene while enabling an autonomous scheduling/triage concierge, business SOPs and client memory live in a **100% offline local git repository** (no remote + `pre-push` hook block) wrapped in `bubblewrap` (`bwrap`). It consumes `aim-calendar` read-only over loopback (`127.0.0.1:8766`, scoped strictly to business sources) and implements a **two-tier autonomous memory loop** (`scripts/auto_handoff_wiki.py`: Short-Term Auto-Handoff `HANDOFF.md` → automatic Long-Term `memory-wiki/` consolidation + offline local git commit).

## 6. J.O.S.H.U.A. Vessel (`aim-vessel`) Alignment & Full Backfill Horizons (`2026-12-28`, `06f49540`)
* **Unified Autopilot Runtime (`BrianV1981/aim-vessel` `v0.1.0`, `7f9c426`):** Distilled the proven Option 1A seat pattern from `aim-analyst` + `aim-connect/backend/routes_joshua_analyst.py` into a dedicated public, harness-agnostic autopilot ("training-wheels") repo linked in `BrianV1981/aim-ecosystem` (`638cea4`):
  * **Standard Seat Contract:** `AGENTS.md`, `VESSEL.md`, `profile.md`, `HANDOFF.md`, `config/vessel.json`, `conversations.db` (single-stream `GEN 1..N` Baton-Relay: `300,000` graceful warn / `500,000` hard cliff + SQLite FTS5), `memory-wiki/`, `exports/`, and optional `aim-joshua` LanceDB RAG.
  * **Pluggable Toolpacks & Guardrails (`vessel/toolpacks.py`):** `ToolRegistry` enforces Two-Tier Autonomy (`tier1_autonomous` vs. `tier2_approval`) and an `inbound_email` prompt-injection firewall.
* **Dogfooding on Private `offline-assistant` (`067fcdb`):** Upgraded `/path/to/offline-assistant/` onto the exact `aim-vessel` contract (`VESSEL.md`, `profile.md`, `config/vessel.json`, `conversations.db`, and `scripts/concierge_toolpack.py` mounting `AimCalendarConciergeToolpack` over `:8766` inside read-only `/opt/aim-vessel` `bwrap` isolation; `3/3` tests passing).
* **Verified Backfill Closure (`2026-12-28 08:15 EST`):** `talker_cartridge.lance` reached **`231,288`** total fragments (`71,404` `daily_note` chunks across `primary`, `cluster:business`, and all `6` populated `gcal:*` namespaces); `aim_email_sync` archived **`65,943`** raw `.eml` files and automatically re-enabled `aim-sync.timer`; `conversations_diarized/` reached **`11,897`** (`341` Golden calls remaining after `aim_diarize` exited early at `07:33 EST`).
