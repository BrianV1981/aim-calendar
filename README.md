# A.I.M. Calendar

[![Apache-2.0 License](https://img.shields.io/badge/License-Apache_2.0-00FFA3.svg?style=flat-square&labelColor=050505)](LICENSE)
[![CI](https://github.com/BrianV1981/aim-calendar/actions/workflows/ci.yml/badge.svg)](https://github.com/BrianV1981/aim-calendar/actions/workflows/ci.yml)
[![Version](https://img.shields.io/badge/Release-v1.4.0-00FFA3.svg?style=flat-square&labelColor=050505)](CHANGELOG.md)
[![User Guide](https://img.shields.io/badge/DOCS-Operator_%26_User's_Guide-00B8FF?style=flat-square&labelColor=050505)](docs/USER_GUIDE.md)
[![Try Interactive Demo](https://img.shields.io/badge/LIVE_DEMO-1%3A1_Interactive_Web_UI-00FFA3?style=for-the-badge&logo=googlechrome&logoColor=050505&labelColor=050505)](https://brianv1981.github.io/aim-calendar/?view=timeline)

> **Actual Intelligent Memory Calendar** — A Local-First Chronological Exocortex, Headless Background Pipeline, and Optional Emerald Matrix Dashboard.

**A.I.M. Calendar** is a zero-touch, self-hosted intelligence layer that automatically weaves disparate communication streams—SMS/RCS messages, binary MMS media, phone call logs, speaker-diarized call audio transcripts, isolated email vaults & composable clusters, and multi-account bi-directional Google Calendars—into chronological Obsidian Daily Notes, a searchable multimodal LanceDB vector database, and live calendar scheduling.

> **Headless-First Design:** The entire system runs 100% autonomously in the background via `systemd`, CLI onboarding (`core/onboard.py`), LanceDB RAG, email/calendar sync, and LLM prompts. The standalone **Emerald Matrix Web UI** (`http://127.0.0.1:8766`) and Obsidian Vault are optional visual polish built over the exact same contracts (and mount cleanly inside `aim-connect` via `aim-plugin.json`). See the complete **[Operator & User's Guide](docs/USER_GUIDE.md)** (also built into both the CLI dashboard and Web UI).

<p align="center">
  <a href="https://brianv1981.github.io/aim-calendar/?view=timeline">
    <img src="docs/screenshots/emerald-matrix-showcase.png" alt="A.I.M. Calendar 1-to-1 Emerald Matrix Timeline &amp; Vaults Web UI" width="900" />
  </a>
  <br />
  <sub><a href="https://brianv1981.github.io/aim-calendar/?view=timeline"><strong>Launch 1-to-1 Interactive Web UI Preview</strong></a> (generated directly from <code>core/web/index.html</code> with synthetic data) · <a href="docs/USER_GUIDE.md"><strong>Read the Operator &amp; User's Guide</strong></a></sub>
</p>

---

## 🖼️ Visual Walkthrough (1-to-1 With Live `:8766` Web UI)

<table>
  <tr>
    <td width="50%" align="center">
      <a href="https://brianv1981.github.io/aim-calendar/?view=cockpit"><img src="docs/screenshots/command-cockpit.png" alt="Command Cockpit KPIs, Live Schedule &amp; Activity Stream" /></a>
      <br /><sub><strong>Command Cockpit</strong> — refractive glass KPIs, upcoming Google Calendar jobs, latest activity stream &amp; 4 <code>aim-connect</code> themes</sub>
    </td>
    <td width="50%" align="center">
      <a href="https://brianv1981.github.io/aim-calendar/?view=search&amp;q=tile+roof+quote+gate+code"><img src="docs/screenshots/lancedb-rag-search.png" alt="Exocortex Hybrid Search Across LanceDB &amp; Isolated Vaults" /></a>
      <br /><sub><strong>Exocortex Search</strong> — LanceDB hybrid search across diarized calls, SMS/RCS, MMS vision captions, emails &amp; isolated vaults</sub>
    </td>
  </tr>
  <tr>
    <td width="50%" align="center">
      <a href="https://brianv1981.github.io/aim-calendar/?view=control"><img src="docs/screenshots/onboarding-wizard-oauth.png" alt="Interactive Onboarding Wizard &amp; Control Center" /></a>
      <br /><sub><strong>Onboarding &amp; Control</strong> — shared CLI/Web JSON Contract v1.0 for 1-click Gmail/GCal OAuth, Option B clusters &amp; <code>aim-plugin.json</code></sub>
    </td>
    <td width="50%" align="center">
      <a href="https://brianv1981.github.io/aim-calendar/?view=schedule"><img src="docs/screenshots/calendar-intelligence.png" alt="Bi-Directional Google Calendar Scheduler &amp; Notices" /></a>
      <br /><sub><strong>Schedule &amp; Notices</strong> — live multi-account Google Calendar CRUD with multi-choice popup &amp; email reminders</sub>
    </td>
  </tr>
</table>

---

## 🚀 Core Capabilities

1. **Direct HTTP/Tailscale Delta Sync v1 Receiver (`core/ingest_receiver.py`):** Accepts streaming incremental ZIP bundles directly from Android ([aim-mobile-backup](https://github.com/BrianV1981/aim-mobile-backup)) over Home LAN or Tailscale with SHA-256 verification, zip-slip/symlink guards, burst-safe locking, strict dev/prod device isolation (`AIM_ALLOWED_DEVICES` / `AIM_PROD_DEVICES`), automatic staging cleanup, and zero-touch downstream pipeline signaling.
2. **Streaming Android SMS, RCS & Binary/Base64 MMS Ingestion (`core/ingest_sms.py`):** Custom `iterparse` engine handling both Delta Sync raw binary `media/` attachments and legacy 10GB+ Base64 XML backups without OOM crashes, deduplicating attachments by MD5 into `conversations/media/`.
3. **OOM-Safe Audio Transcription & Speaker Diarization (`core/batch_ingest.py`, `core/batch_diarize.py`):** Automatically ingests `.amr` + `.props/*.json` call recordings from Talker ACR, classifies real calls vs. spam/voicemails locally via Ollama, and processes multi-hour recordings in 10-minute RFC-4867 frame-accurate chunks (`malloc_trim(0)`, 4-thread cap) using Whisper `large-v3` + Pyannote 3.1.
4. **Isolated Email Vaults, Zero-Loss `.eml` Archiver & Composable Clusters (`core/ingest_email.py`):** Polls RFC-3501 IMAP-over-TLS mailboxes via **1-click Browser OAuth 2.0 (`XOAUTH2`)** or App Passwords / domain credentials (Gmail, Google Workspace, Bluehost/cPanel, Outlook, iCloud, Fastmail, Custom IMAP). Every mailbox stays strictly isolated by default (`conversations/mailboxes/<acct>/`), archives verbatim `.eml` backups (`AIM_EMAIL_ARCHIVE_RAW=1`), supports opt-in primary merge (`AIM_EMAIL_MERGE_ACCOUNTS`), and composes multi-account brains via `AIM_EMAIL_CLUSTERS_JSON` (`conversations/clusters/<cluster>/`, offline `--hydrate-from-archive`, and LanceDB `--namespace`).
5. **Multi-Account Bi-Directional Google Calendar & Reminders (`core/gcal_client.py`):** Connects multiple Google accounts (`AIM_GCAL_N_*`) via Browser OAuth (`calendar` read/write scope), pulls full historical + future schedules into isolated vaults (`conversations/gcal/<cal>/`) with incremental `syncToken` delta sync (`410` auto-recovery), and enables live `list` / `create` / `update` / `delete` with custom popup + email reminders from CLI, AI agents, or the Web UI.
6. **Modular Onboarding Wizard & Built-In User's Guide (`core/onboard.py`, `core/wizards/`, `docs/USER_GUIDE.md`):** Primary headless CLI dashboard + standardized JSON Plugin Contract v1 (`--schema`, `--status`, `--test`, `--apply`, `--guide`) shared identically by the optional Web UI and future `aim-connect` host.
7. **Multimodal Visual Translation (`core/translate_media.py`, `core/llm_provider.py`):** Runs `locomo-v2` OCR/captioning over MMS and email image attachments via local Ollama (`qwen2.5vl:3b`) or Gemini (`AIM_LLM_PROVIDER=auto|ollama|gemini`), injecting `> [Visual Context: ...]` into Daily Notes.
8. **Optional Standalone Emerald Matrix Web UI & `aim-connect` Plugin (`core/web_ui.py`, `aim-plugin.json`):** Zero-extra-dependency local dashboard (`127.0.0.1:8766`) with Command Cockpit KPIs, Timeline & Isolated Vault Switcher, Live Google Calendar Scheduler & Notices, Exocortex Search, Interactive Onboarding Wizard, Built-In User's Guide, `Ctrl+K` Command Palette, and all 4 official `aim-connect` themes (`Mint`, `OLED`, `Light`, `Navy`).
9. **Obsidian Calendar Vault & LanceDB Vector RAG (`core/obsidian_vault.py`, `core/ingest_to_lancedb.py`):** Turnkey Obsidian vault with Liam Cain's Calendar plugin plus incremental mtime-tracked sliding-window embeddings and FTS search in `talker_cartridge.lance`.

---

## 💻 Installation & Quickstart

### 1. Prerequisites
- **Python 3.10+** (project virtual environment at `.venv/` recommended)
- **Ollama** running locally on `127.0.0.1:11434` with `nomic-embed-text` (plus optional `qwen3.5:4b` for call classification and `qwen2.5vl:3b` for local visual captioning)
- **Optional tools:** `ffmpeg` (for `.amr` audio decoding), `tmux` (for detached background diarization), `rclone` (only for legacy Google Drive sync)

### 2. Clone & Install Dependencies
```bash
git clone https://github.com/BrianV1981/aim-calendar.git
cd aim-calendar

python3 -m venv .venv
.venv/bin/python3 -m pip install -r requirements.txt

# Pull required local embedding model
ollama pull nomic-embed-text

# Optional: link into a broader aim-memory directory
export AIM_MEMORY_PATH="/path/to/aim-memory"
```

### 3. Run the Headless Onboarding Dashboard & User's Guide (Primary Path)
```bash
# Interactive CLI dashboard: status, Email & Google Calendar wizards, and built-in User's Guide
.venv/bin/python3 core/onboard.py

# Jump directly to a wizard or browse the User's Guide in your terminal
.venv/bin/python3 core/onboard.py email
.venv/bin/python3 core/onboard.py gcal
.venv/bin/python3 core/onboard.py --guide

# Headless JSON plugin contract (for agents & aim-connect integration)
.venv/bin/python3 core/onboard.py --schema --json
.venv/bin/python3 core/onboard.py --status --json
.venv/bin/python3 core/onboard.py --guide --json
```

---

## 📱 Phone Configuration (Android)

### Option 1 (Recommended): Direct Delta Sync v1 via `aim-mobile-backup`
Streams incremental SMS, unlocked RCS, raw binary MMS attachments, Call Logs, and TalkerACR `.amr` + `.props/*.json` recordings straight over Home LAN or Tailscale.

1. Add receiver config to local untracked `.env`:
   ```bash
   AIM_RECEIVER_HOST="0.0.0.0"
   AIM_RECEIVER_PORT="8765"
   AIM_DELTA_TOKEN="replace-with-strong-random-secret"
   AIM_ALLOWED_DEVICES="dev-phone,prod-primary"
   AIM_PROD_DEVICES="prod-primary"
   AIM_MAX_BUNDLE_MB="250"
   ```
2. Install and verify the receiver service:
   ```bash
   .venv/bin/python3 core/ingest_receiver.py --install-systemd
   curl -sS http://127.0.0.1:8765/api/v1/health
   ```
3. In **[aim-mobile-backup](https://github.com/BrianV1981/aim-mobile-backup)** on Android, point **AIM HTTP Destination** to `http://<your-lan-or-tailscale-ip>:8765`, set **Device ID** (`prod-primary` for live ingestion or `dev-phone` for isolated staging), and enter your `AIM_DELTA_TOKEN`.

### Option 2 (Legacy Fallback): Google Drive via `rclone`
Link **Talker ACR** to `gdrive:TalkerACR/All` and **SMS Backup & Restore** (rolling 7-Day Zip archive) to `gdrive:SMS_Backups` (override via `GDRIVE_SMS_PATH` in `.env`).

---

## ✉️ Email Vaults, Composable Clusters & 📅 Google Calendar

### Email Isolation & Clusters (Option B)
Every connected IMAP mailbox writes to its own strictly isolated vault (`conversations/mailboxes/<acct>/`) and optionally archives verbatim `.eml` backups (`AIM_EMAIL_ARCHIVE_RAW="1"`). Opt into merging specific business accounts or building named multi-mailbox clusters in `.env` (or visually in the Web UI):
```bash
AIM_EMAIL_ARCHIVE_RAW="1"
AIM_EMAIL_MERGE_ACCOUNTS="work_primary,work_legacy"
AIM_EMAIL_CLUSTERS_JSON='{"business":["work_primary","work_legacy"]}'
```
Re-materialize notes/clusters offline from archived `.eml` files anytime:
```bash
.venv/bin/python3 core/ingest_email.py --hydrate-from-archive
```

### Live Bi-Directional Google Calendar (CLI & Agents)
```bash
# List upcoming events
.venv/bin/python3 core/gcal_client.py --account you@example.com list --days 14

# Schedule an event with custom popup + email alerts
.venv/bin/python3 core/gcal_client.py --account you@example.com create \
  --title "Follow-up call" \
  --start "2026-12-29T09:00" \
  --duration 30 \
  --reminders "30m:popup,30m:email,5m:popup"

# Pull incremental delta sync into isolated local vaults
.venv/bin/python3 core/gcal_client.py sync
```
> **Zero-OAuth Read-Only Alternative:** If you prefer read-only Google Calendar access without OAuth, set `GCAL_SECRET_ICAL_URL` in `.env` using your calendar's **Secret address in iCal format**.

---

## ⚙️ Background Daemons (`systemd`) & Optional Web UI

### Headless Background Pipeline (No UI Required)
```bash
# Install and start the 15-minute background sync daemon (Delta Sync + IMAP + GCal +
# visual captions + LanceDB + Calendar sync + detached tmux diarization)
./core/sync_daemon.sh --install-systemd

# Run a single full cycle immediately or check status
./core/sync_daemon.sh --once --run-diarize
./core/sync_daemon.sh --status
```

### Optional Standalone Emerald Matrix Web UI (`127.0.0.1:8766`)
```bash
# Start on demand (add --open-browser to launch automatically)
.venv/bin/python3 core/web_ui.py --port 8766

# Or install as an optional persistent user systemd service
.venv/bin/python3 core/web_ui.py --install-systemd
```

### Verification & Test Suite
```bash
.venv/bin/python3 -u -m unittest discover -s core -p "test_*.py"
```

---

## 📚 Documentation & Contracts
- **[Operator & User's Guide](docs/USER_GUIDE.md)** — Full setup, headless operations, isolation/clusters, CLI commands, Web UI, and troubleshooting
- **[Onboarding Wizard JSON Plugin Contract v1](docs/ONBOARDING_WIZARD_CONTRACT.md)** — Declarative `--schema` / `--status` / `--test` / `--apply` specification
- **[Ecosystem Plugin Manifest](aim-plugin.json)** — Plug-and-play host descriptor for `aim-connect`
- **[Changelog](CHANGELOG.md)** — Full release history

---

## 📜 License & Privacy

**100% Local. Private. Open Source (Apache-2.0).**
Licensed under the [Apache License, Version 2.0](LICENSE) (see [NOTICE](NOTICE) for trademark and attribution terms). A.I.M. Calendar runs on your own hardware. Raw calls, SMS/MMS, emails, `.eml` backups, LanceDB indexes, `.env`, and OAuth tokens (`conversations/.oauth_tokens/`) stay strictly on local storage and are excluded via `.gitignore`.

---

<!-- AIM_COFFEE_START -->
## ☕ Built by One Person — Not a SaaS

> **Own your stack. Don’t rent a seat.**

I’m a solo developer — no corporate budget, no VC runway, no product team. I build and ship the **A.I.M. Ecosystem** in the open so more of us can own our stack instead of renting every layer until the terms change.

| Principle | What It Means Here |
| :--- | :--- |
| **Own your stack. Don’t rent a seat.** | Local, open-source infrastructure beats another meter, seat fee, or feature gate. |
| **Ask, don’t thrash.** | Agents should consult the Operator, their tools, and shared memory instead of blindly thrashing a repo until something sticks. |

**Why this stays open source:**

- **Paywall fatigue & rug-pulls are real.** Too many of us have built a daily workflow only to watch the good parts get metered, gated, or deprecated because someone else’s roadmap shifted. When a tool you rely on stops being *yours*, you rebuild — locally and portably.
- **“Just $X/seat/month” adds up fast.** Multiply that across every CLI, model host, browser, and dashboard, and independence dies by a thousand subscriptions.
- **Hope, not hype.** Share the wrenches. Keep the soul of the stack on your own machine.

**Apache-2.0** means you can self-host, audit, fork, and walk away with the code — with clear patent and brand boundaries (see [LICENSE](LICENSE) and [NOTICE](NOTICE)). If these tools save you time or seat fees, a coffee is optional gratitude — never required access:

<p align="center">
  <a href="https://buymeacoffee.com/brianv1981" target="_blank" rel="noopener noreferrer">
    <img src="https://cdn.buymeacoffee.com/buttons/v2/default-yellow.png" alt="Buy Me A Coffee" height="44" />
  </a>
  &nbsp;&nbsp;
  <a href="https://github.com/BrianV1981/aim-connect" target="_blank" rel="noopener noreferrer">
    <img src="https://img.shields.io/badge/FLAGSHIP_COCKPIT-AIM--Connect-00FFA3?style=for-the-badge&logo=github&logoColor=050505&labelColor=050505" alt="AIM-Connect on GitHub" height="44" />
  </a>
</p>
<p align="center">
  <sub>Explore the flagship browser/mobile AI fleet cockpit: <a href="https://github.com/BrianV1981/aim-connect"><strong>AIM-Connect</strong></a> · <a href="https://brianv1981.github.io/aim-connect/"><strong>Live Interactive Demo</strong></a> · <a href="https://github.com/BrianV1981/aim-ecosystem"><strong>Full A.I.M. Ecosystem</strong></a></sub>
</p>
<!-- AIM_COFFEE_END -->
