# A.I.M. Calendar — Operator & User's Guide

> **Version:** `v1.5.0` · **Architecture:** Local-First Chronological Exocortex (Headless Primary + Scoped MCP Server + Optional Emerald Matrix Web UI & Mobile PWA)

Welcome to **A.I.M. Calendar** (Actual Intelligent Memory Calendar). This guide covers everything you need to install, connect, and run your personal or business Exocortex—whether you run it **100% headless in the background** via CLI/prompts/systemd or alongside the optional **Emerald Matrix Web UI**.

---

## 1. Philosophy: Headless-First Exocortex (UI Is Optional Polish)

A.I.M. Calendar is designed from the ground up as an **autonomous background engine**:

- **Zero-UI Operation:** Once configured via the CLI onboarding wizard (`python3 core/onboard.py`), the entire pipeline runs silently via `systemd` timers (`aim-receiver.service` + `aim-sync.timer`). Phone calls, SMS/RCS/MMS, emails, and Google Calendar events are continuously ingested, speaker-diarized, visually captioned, indexed into LanceDB, and synced without ever opening a browser.
- **Agent & Prompt Ready:** Because every stream is written to clean plain-text `YYYY-MM-DD.md` Daily Notes and embedded into `talker_cartridge.lance`, AI agents and CLI scripts can answer questions, cross-reference customer history, and post/edit calendar reminders directly from terminal prompts.
- **Optional Visual Layer:** Both the **Standalone Emerald Matrix Web UI** (`http://127.0.0.1:8766`) and the **Obsidian Calendar Vault** (`core/obsidian_vault.py`) are zero-lock-in visual layers built over the exact same files and wizard contracts. You can start or stop the UI anytime without affecting background ingestion.
- **Ecosystem Plugin Ready:** `aim-plugin.json` (`v1.0`) and `core/onboard.py --schema --json` expose the entire service so an agentic OS shell like `aim-connect` can mount A.I.M. Calendar as a plugin without duplicating code.

---

## 2. Quick Installation & Environment Setup

### System Prerequisites
- **Python 3.10+** (virtual environment at `.venv/` recommended)
- **Ollama** running locally on `127.0.0.1:11434` with `nomic-embed-text` (optional: `qwen3.5:4b` for local call classification and `qwen2.5vl:3b` for local MMS/image visual captioning)
- **Optional media/background tools:** `ffmpeg` (for `.amr` call audio decoding), `tmux` (for detached background diarization), `rclone` (only if using legacy Google Drive sync)

### Step-by-Step Setup
```bash
# 1. Clone and enter the repository
git clone https://github.com/BrianV1981/aim-calendar.git
cd aim-calendar

# 2. Create a Python virtual environment and install lightweight core dependencies
python3 -m venv .venv
.venv/bin/python3 -m pip install -r requirements.txt

# 2b. Optional: install local Whisper large-v3 + Pyannote 3.1 audio ML dependencies
.venv/bin/python3 -m pip install -r requirements-audio.txt

# 3. Pull the required local embedding model (Ollama)
ollama pull nomic-embed-text

# 4. Launch the interactive CLI Onboarding Dashboard (primary setup path)
.venv/bin/python3 core/onboard.py
```

### Configuration & Secrets (`.env`)
All runtime settings and credentials live in a local, gitignored `.env` file managed atomically (`chmod 0600`) by the onboarding wizards. OAuth 2.0 refresh tokens are stored locally in `conversations/.oauth_tokens/` (also gitignored, `0600`).

Optional environment override if linking into a wider `aim-memory` workspace:
```bash
export AIM_MEMORY_PATH="/path/to/aim-memory"
```

---

## 3. Connecting Data Sources (CLI & Web Onboarding Wizards)

You can configure every connection either from the terminal (**primary headless path**) via `python3 core/onboard.py` or visually inside the Web UI (**Control & Onboarding** tab). Both use the exact same `core/wizards/` contract.

### 3.1 Android Phone (Direct Delta Sync Wire Contract v1.1 & A.I.M. Recorder Schema v2.1)
Streams incremental SMS, unlocked RCS, raw binary MMS attachments, Call Logs, and TalkerACR / A.I.M. Recorder recordings (`.amr`, `.m4a`, `.ogg`, `.flac` + `.props/*.json` Schema v2.1 geotags, operator notes, `[MM:SS]` bookmarks, and inline bookmark photos) directly over Home LAN or Tailscale—eliminating multi-gigabyte Google Drive zips. Wire Contract v1.1 also exposes authenticated read-only `GET /api/v1/bundles` enumeration and streaming bundle downloads for handset restore verification.

1. Add receiver settings to `.env`:
   ```bash
   AIM_RECEIVER_HOST="0.0.0.0"
   AIM_RECEIVER_PORT="8765"
   AIM_DELTA_TOKEN="replace-with-strong-random-secret"
   AIM_ALLOWED_DEVICES="dev-phone,prod-primary"
   AIM_PROD_DEVICES="prod-primary"
   AIM_MAX_BUNDLE_MB="250"
   ```
   - `AIM_ALLOWED_DEVICES` controls which handsets can upload ZIP bundles to `conversations/delta_inbox/<device>/`.
   - `AIM_PROD_DEVICES` controls which devices automatically merge into your live production Daily Notes and trigger auto-diarization. Keep staging/personal test phones out of `AIM_PROD_DEVICES` to guarantee strict isolation.
2. Install and start the receiver service:
   ```bash
   .venv/bin/python3 core/ingest_receiver.py --install-systemd
   curl -sS http://127.0.0.1:8765/api/v1/health
   ```
3. Point **[aim-mobile-backup](https://github.com/BrianV1981/aim-mobile-backup)** on Android to `http://<your-lan-or-tailscale-ip>:8765` with your Device ID and `AIM_DELTA_TOKEN`.

### 3.2 Email Mailboxes & Option B Composable Clusters
Run the Email IMAP Wizard:
```bash
.venv/bin/python3 core/onboard.py email
```
- **Supported Providers:** Gmail / Google Workspace (**1-click Browser OAuth 2.0 `XOAUTH2`** or 16-char App Password), Bluehost / cPanel, Outlook / Office 365, iCloud, Fastmail, and Custom IMAP-over-TLS.
- **Zero-Loss `.eml` Vault:** Enable `AIM_EMAIL_ARCHIVE_RAW="1"` to archive verbatim `.eml` backups under `conversations/mailboxes/<account>/raw_eml/` (ideal before downgrading or retiring paid email seats).
- **Option B Isolation & Composable Clusters:**
  - Every mailbox writes first into its own strictly isolated vault: `conversations/mailboxes/<account>/daily_notes/`.
  - Personal mailboxes stay completely separate unless explicitly opted in via `AIM_EMAIL_MERGE_ACCOUNTS`.
  - Combine multiple related mailboxes into a shared named brain/cluster with `AIM_EMAIL_CLUSTERS_JSON` (for example, `'{"business":["work_primary","work_legacy"]}'` → `conversations/clusters/business/daily_notes/`), automatically indexed into its own LanceDB namespace (`cluster:business`).
- **Offline Re-Hydration:** If you change cluster mappings later, re-materialize notes instantaneously from your local `.eml` archive without re-downloading over IMAP:
  ```bash
  .venv/bin/python3 core/ingest_email.py --hydrate-from-archive
  ```

### 3.3 Multi-Account Bi-Directional Google Calendar
Run the Google Calendar Wizard:
```bash
.venv/bin/python3 core/onboard.py gcal
```
- **Multi-Account Support:** Connect multiple Google accounts (`AIM_GCAL_1_*`, `AIM_GCAL_2_*`, …) via 1-click Browser OAuth (`https://www.googleapis.com/auth/calendar`). The wizard auto-discovers known Google accounts from `.env` and saved OAuth tokens.
- **Strict Isolation by Default:** Each calendar syncs its full historical + future schedule into its own isolated vault (`conversations/gcal/<calendar_slug>/daily_notes/`) with raw JSON archives in `conversations/gcal_archive/`. Multi-choice prompts let you choose **Keep strictly isolated** (recommended) or opt into merging into a named cluster.
- **Incremental `syncToken` Sync:** After the initial full history pull, subsequent syncs only fetch changed events and automatically recover from HTTP `410 Gone` token expirations.
- **Zero-OAuth Read-Only Alternative:** If you only need read-only access without OAuth, set `GCAL_SECRET_ICAL_URL` in `.env` using Google Calendar's private `.ics` address.

---

## 4. Daily Operations: Background Automation & CLI Power Commands

### 4.1 Zero-Touch `systemd` Daemons
```bash
# Install the 15-minute sync daemon (consumes Delta Sync, polls IMAP + GCal,
# translates MMS images, updates LanceDB, and launches detached tmux diarization)
./core/sync_daemon.sh --install-systemd

# Run one full cycle on demand
./core/sync_daemon.sh --once --run-diarize

# Check sync daemon & timer status
./core/sync_daemon.sh --status

# (Optional) Install the Emerald Matrix Web UI (:8766) & Scoped MCP Server (:8767/mcp)
.venv/bin/python3 core/web_ui.py --install-systemd
.venv/bin/python3 core/mcp_server.py --install-systemd
```

### 4.4 Hardened Scoped Streamable HTTP MCP Server (`:8767/mcp`)
Connect external MCP `2025-03-26` clients (Claude Code, Cursor, Antigravity, browser-hosted connectors) directly to your scoped Exocortex with fail-closed Bearer auth (`AIM_MCP_TOKEN`), vault/calendar allowlists/denylists, bounded `OPTIONS` CORS preflights, and per-IP failed-auth `429` throttling:
```bash
# Required in untracked .env:
AIM_MCP_TOKEN="replace-with-strong-random-secret"
AIM_MCP_ALLOWED_SOURCES="primary,cluster:business"
AIM_MCP_ALLOWED_CALENDARS="ops@example.com"
AIM_MCP_FORBIDDEN_CALENDARS="personal@example.com"

# Verify live health & tool count (9 scoped tools)
curl -sS http://127.0.0.1:8767/health
```
Available MCP tools: `get_exocortex_overview`, `list_vaults`, `get_daily_timeline`, `search_exocortex`, `list_calendar_events`, `create_internal_reminder` (Tier-1 internal-only), `draft_message` (local Markdown only), `get_recent_business_signals`, and Tier-2 approval-gated `update_calendar_event` (`operator_approved=true` + allowlisted `approved_by`, `send_updates="none"`).

### 4.2 Live Scheduling, Editing & Reminders from the CLI
You (or an AI agent) can read, create, update, delete, and attach custom popup/email alerts directly on any connected Google Calendar without opening a browser:

```bash
# List upcoming events over the next 14 days
.venv/bin/python3 core/gcal_client.py --account you@example.com list --days 14

# Create a live event with custom popup + email reminders
.venv/bin/python3 core/gcal_client.py --account you@example.com create \
  --title "Follow up with customer" \
  --start "2026-12-29T09:00" \
  --duration 30 \
  --location "123 Main St" \
  --description "Confirm arrival window and scope." \
  --reminders "30m:popup,30m:email,5m:popup"

# Update reminders or time on an existing event
.venv/bin/python3 core/gcal_client.py --account you@example.com update "<EVENT_ID>" \
  --reminders "15m:popup,30m:email"

# Delete an event
.venv/bin/python3 core/gcal_client.py --account you@example.com delete "<EVENT_ID>" --confirm

# Pull incremental Google Calendar delta updates into local vaults
.venv/bin/python3 core/gcal_client.py sync
```

### 4.3 Searching Memory & Obsidian Vault
- **LanceDB Indexing (with Namespaces):**
  ```bash
  .venv/bin/python3 core/ingest_to_lancedb.py
  .venv/bin/python3 core/ingest_to_lancedb.py --daily-notes-dir conversations/clusters/business/daily_notes --namespace cluster:business
  ```
- **Obsidian Calendar Vault:** Run `.venv/bin/python3 core/obsidian_vault.py` once to configure `.obsidian/` and Liam Cain's Calendar plugin, then open `conversations/` as a vault in Obsidian.
- **CLI Guide Anytime:** Run `.venv/bin/python3 core/onboard.py --guide` (or pick `g` inside `core/onboard.py`) to browse this User's Guide right in the terminal.

---

## 5. Optional Emerald Matrix Web UI, Mobile PWA, AI Office Manager & Focus Queue

Whenever you want a visual cockpit or mobile PWA over your Exocortex, start the zero-dependency local Web UI (binds strictly to `127.0.0.1:8766` with `Host` header allowlisting and JSON CSRF/Origin guards):

```bash
.venv/bin/python3 core/web_ui.py --port 8766
# Or open your browser automatically:
.venv/bin/python3 core/web_ui.py --port 8766 --open-browser
```

### Dashboard Views & Features
1. **Command Cockpit:** Live KPI cards (Google Calendar events, audio diarization progress bar, daily timeline/media totals, isolated vaults & email counts), upcoming work jobs, and latest activity stream.
2. **AI Office Manager & Native Focus Queue (`core/analyst_engine.py`, `core/reminder_engine.py`):** Direct zero-`tmux` SSE tool-calling assistant (`Ollama` / `DeepSeek` / `Gemini`) wired to `:8767/mcp` with SQLite WAL `conversations.db` + FTS5, `300k/500k` Baton-Relay rollovers, persistent `turn_id` mobile reconnect, inline Two-Tier `[Approve]` cards, customizable Macro Pills & `/` slash commands, Neural TTS (`edge-tts` + Web Speech fallback), and a zero-LLM 60s SQLite Focus Queue watchdog (`reminders.db`) with HMAC-SHA256 lock-screen `ntfy` action buttons (`AIM_NTFY_TOPIC_URL`). Customize persona locally via `conversations/analyst/persona.json` and optional server-side `.env` `AIM_ANALYST_PROFILE_PATH`.
3. **Timeline, Vaults & Inline Call Audio:** Month calendar navigator, instant vault/cluster switcher (Primary, Composable Clusters, Isolated Mailboxes, Isolated Google Calendars), type chips (`Calls`, `SMS/MMS`, `Email`, `Calendar`), inline HTTP `206` call audio streaming (`/api/audio/<file>`, including on-the-fly `.amr`→WAV transcoding), Full Transcript modal (`/api/transcript/<file>`), and click-to-zoom MMS media lightbox.
4. **Schedule & Notices:** Live bi-directional Google Calendar composer, multi-choice alert pills (`5m/15m/30m/2h popup`, `30m/1d email`), 1-click `+Email` alert button, inline Edit modal, and Delete.
5. **Exocortex Search:** Fast LanceDB FTS + isolated vault search with 1-click jump straight to the matching vault and date.
6. **Control & Onboarding:** Live status across all modules plus an **Interactive Onboarding Wizard** (Browser OAuth, IMAP/App Password, raw `.eml` archive toggle, cluster routing, Google Calendar sync/test, and `aim-plugin.json` contract inspector) backed by the exact same CLI wizard engine.
7. **Mobile PWA & Power UX:** Installable PWA (`manifest.webmanifest`, `sw.js`) with `visualViewport` keyboard ergonomics, 5-tab mobile bottom nav, Parked Reading Mode, `Ctrl+K` (`Cmd+K`) Command Palette, and all 4 official `aim-connect` themes (`Mint`, `OLED`, `Light`, `Navy`).

---

## 6. Privacy, Security & Troubleshooting

- **100% Local Sovereignty:** Raw audio, SMS/MMS, emails, `.eml` backups, LanceDB vectors, `.env`, and `conversations/.oauth_tokens/` remain strictly on your machine and are excluded by `.gitignore`.
- **OOM-Shielded Audio Pipeline (WSL2 / 15 GB RAM):** Both `core/batch_ingest.py` and `core/batch_diarize.py` enforce 10-minute ffmpeg WAV chunking (`--chunk-seconds 600`), 4-thread CPU caps (`--cpu-threads 4`), RFC-4867 exact AMR frame-duration checks, `malloc_trim(0)`, self-applied `oom_score_adj=900`, `/proc/meminfo` `MemAvailable` gating, `--supervised` `systemd-run --user --scope` memory caps, and resilient downstream pipeline chaining so 4–6 hour calls never trigger Linux OOM kills.
- **Hardened Local HTTP Surface (`:8765`, `:8766`, `:8767`):** `:8766` enforces `Host` header allowlisting (`127.0.0.1`, `localhost`, `[::1]`, plus configured `AIM_PUBLIC_BASE_URL`), requires `Content-Type: application/json` + same-origin `Origin`/`Sec-Fetch-Site` on state-mutating routes (exempting HMAC-signed `/api/reminders/action`), locks `AIM_ANALYST_PROFILE_PATH` strictly to server-side `.env`, and redacts host paths from HTTP responses. `:8767/mcp` enforces fail-closed Bearer auth, bounded `OPTIONS` CORS, and per-IP failed-auth `429` throttling.
- **WSL2 + Windows 11 Ollama:** Keep WSL `ollama.service` disabled when running Ollama natively on Windows 11 (`127.0.0.1:11434` mirrors automatically). If embeddings report `Connection refused`, confirm Ollama is running in the Windows system tray.
- **Verify Installation Health:**
  ```bash
  # Check onboarding status across all modules
  .venv/bin/python3 core/onboard.py --status

  # Check HTTP Delta Sync receiver, Web UI & Scoped MCP health
  curl -sS http://127.0.0.1:8765/api/v1/health
  curl -sS http://127.0.0.1:8766/api/health
  curl -sS http://127.0.0.1:8767/health

  # Run the complete unit test suite
  .venv/bin/python3 -u -m unittest discover -s core -p "test_*.py"
  ```
