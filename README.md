# A.I.M. Calendar

[![MIT License](https://img.shields.io/badge/License-MIT-00FFA3.svg?style=flat-square&labelColor=050505)](LICENSE)
[![Version](https://img.shields.io/badge/Release-v1.3.0-00FFA3.svg?style=flat-square&labelColor=050505)](CHANGELOG.md)
[![Try Interactive Demo](https://img.shields.io/badge/LIVE_DEMO-Interactive_Browser_Preview-00FFA3?style=for-the-badge&logo=googlechrome&logoColor=050505&labelColor=050505)](https://brianv1981.github.io/aim-calendar/)

> **Actual Intelligent Memory Calendar** — An Enterprise Chronological Exocortex and Multimodal RAG Pipeline.

**A.I.M. Calendar** is a zero-touch, self-hosted intelligence layer that automatically weaves disparate communication streams—SMS/RCS messages, binary MMS media, phone call logs, speaker-diarized call audio transcripts, and business emails—into a unified chronological timeline (Obsidian Daily Notes), a searchable multimodal vector database (LanceDB), and structured calendar feeds (`.ics` / Google Calendar).

<p align="center">
  <a href="https://brianv1981.github.io/aim-calendar/">
    <img src="docs/screenshots/emerald-matrix-showcase.png" alt="Try the interactive A.I.M. Calendar Exocortex browser preview" width="880" />
  </a>
  <br />
  <sub><a href="https://brianv1981.github.io/aim-calendar/"><strong>Click to try the interactive browser preview</strong></a> — explore the Exocortex Calendar Timeline, LanceDB Hybrid RAG search, Modular Onboarding Wizard (Browser OAuth), and Dual-Track Calendar Sync with zero install (100% synthetic sample data).</sub>
</p>

---

## 🖼️ Visual Walkthrough

<table>
  <tr>
    <td width="50%" align="center">
      <a href="https://brianv1981.github.io/aim-calendar/"><img src="docs/screenshots/lancedb-rag-search.png" alt="LanceDB Hybrid Semantic + Lexical RAG Search" /></a>
      <br /><sub><strong>LanceDB Hybrid RAG</strong> — semantic + lexical search across calls, SMS/RCS, MMS visual captions, and emails</sub>
    </td>
    <td width="50%" align="center">
      <a href="https://brianv1981.github.io/aim-calendar/"><img src="docs/screenshots/onboarding-wizard-oauth.png" alt="Modular CLI Onboarding Wizard & Direct Delta Sync v1" /></a>
      <br /><sub><strong>Modular Onboarding Wizard &amp; Delta Sync v1</strong> — 1-click Google Browser OAuth (XOAUTH2), JSON Contract v1.0, and live `:8765` ingest</sub>
    </td>
  </tr>
  <tr>
    <td colspan="2" align="center">
      <a href="https://brianv1981.github.io/aim-calendar/"><img src="docs/screenshots/calendar-intelligence.png" alt="Dual-Track Retrospective Dossiers & Prospective Appointments" width="760" /></a>
      <br /><sub><strong>Dual-Track Calendar Intelligence</strong> — Retrospective Daily Dossiers (<code>A.I.M. Activity Log</code>) + Prospective Appointments (<code>A.I.M. Appointments</code>)</sub>
    </td>
  </tr>
</table>

---

## 🚀 Features (The Exocortex)

1. **Direct HTTP/Tailscale Delta Sync v1 Receiver (`core/ingest_receiver.py`):** Accepts streaming incremental ZIP bundles directly from Android ([aim-mobile-backup](https://github.com/BrianV1981/aim-mobile-backup)) over Home LAN or Tailscale with SHA-256 verification, zip-slip/symlink guards, burst-safe locking, strict dev/prod device isolation (`AIM_ALLOWED_DEVICES` / `AIM_PROD_DEVICES`), automatic staging cleanup, and zero-touch downstream pipeline signaling.
2. **Streaming Android SMS, RCS & Binary/Base64 MMS Ingestion (`core/ingest_sms.py`):** Uses a custom `iterparse` engine to process both lightweight Delta Sync ZIPs (raw binary `media/` attachments) and legacy 10GB+ Base64 XML backups without OOM crashes, deduplicating attachments by MD5 into `conversations/media/`.
3. **OOM-Safe Audio Transcription & Speaker Diarization (`core/batch_diarize.py`):** Automatically ingests `.amr` + `.props/*.json` call recordings from Talker ACR, classifies real calls vs. spam/voicemails locally via Ollama, and diarizes long recordings in 10-minute RFC-4867 frame-accurate chunks using Whisper `large-v3` + Pyannote 3.1.
4. **Harness-Agnostic IMAP Email Ingestion & `.eml` Vault Archiver (`core/ingest_email.py`):** Polls standard RFC-3501 IMAP-over-TLS mailboxes via **1-click Browser OAuth 2.0 (`XOAUTH2`)** or App Passwords / domain credentials (Gmail, Google Workspace, Bluehost/cPanel, Outlook, iCloud, Fastmail, Custom IMAP), archives verbatim `.eml` backups (`AIM_EMAIL_ARCHIVE_RAW=1`), strips newsletter noise while keeping customer leads, and weaves correspondence and attachments directly into Daily Notes.
5. **Modular CLI Onboarding Wizard & JSON Plugin Contract v1 (`core/onboard.py`):** Interactive terminal wizard + standardized headless JSON contract (`--schema`, `--status`, `--test`, `--apply` over `stdin`) so `aim-calendar` works standalone while plugging cleanly into a future unified A.I.M. Hub UI (zero UI sprawl, zero monolith).
6. **Multimodal Visual Translation (`core/translate_media.py`, `core/llm_provider.py`):** Runs `locomo-v2` OCR/captioning over MMS and email image attachments via local Ollama (`qwen2.5vl:3b`) or Gemini (`AIM_LLM_PROVIDER=auto|ollama|gemini`), caching results and injecting `> [Visual Context: ...]` blockquotes into Daily Notes.
7. **Zero-Touch Background Daemon & Auto-Diarization (`core/sync_daemon.sh`):** Systemd user timer (`aim-sync.timer`, every 15m) that automatically consumes `prod-primary` Delta Sync events, polls IMAP email and optional Google Drive `rclone` backups, runs visual translation, LanceDB indexing, Calendar sync, and launches detached `tmux` diarization (`aim_diarize`) whenever new `.amr` recordings arrive.
8. **Obsidian Calendar UI & LanceDB Vector RAG (`core/obsidian_vault.py`, `core/ingest_to_lancedb.py`):** Generates a turnkey Obsidian vault with Liam Cain's Calendar plugin preconfigured and embeds all chronological Daily Notes and diarized call transcripts into `talker_cartridge.lance` with hybrid semantic + FTS search.
9. **Dual-Track Calendar Intelligence (`core/calendar_sync.py`):** Separates Retrospective Daily Dossiers (`A.I.M. Activity Log`) from Prospective Appointments (`A.I.M. Appointments`), exporting local `.ics` feeds and optionally syncing idempotently to Google Calendar API v3 (plus zero-OAuth `.ics` read support).

---

## 🛠️ 7-Phase Architecture & Pipeline

1. **Direct Delta Sync / Cloud & IMAP Sync** (`core/ingest_receiver.py`, `core/ingest_email.py`, `core/sync_daemon.sh`) — *Receives incremental Android ZIP bundles over LAN/Tailscale, polls IMAP mailboxes, and optionally syncs legacy Google Drive backups.*
2. **Audio Classification & OOM-Safe Diarization** (`core/batch_ingest.py`, `core/classify_calls.py`, `core/batch_diarize.py`, `core/build_cartridge.py`) — *Detached `tmux` pipeline (`aim_diarize`) for Whisper + Pyannote speaker diarization and audio vectorization.*
3. **Exocortex Lifelog Interleaving** (`core/ingest_sms.py`, `core/translate_media.py`) — *Weaves SMS/RCS, binary/Base64 MMS, call logs, emails, visual context captions, and diarized call transcripts into chronological `YYYY-MM-DD.md` Daily Notes.*
4. **LanceDB Vector Injection** (`core/ingest_to_lancedb.py`) — *Incremental mtime-tracked sliding-window embeddings + FTS index in `talker_cartridge.lance`.*
5. **Obsidian Calendar Vault** (`core/obsidian_vault.py`) — *Turnkey `.obsidian/` Calendar plugin and frontmatter tagging.*
6. **Calendar Intelligence & Sync** (`core/calendar_sync.py`) — *Retrospective Dossiers + Prospective Appointments (`.ics` + Google Calendar API v3).*
7. **Modular Onboarding & Ecosystem Plugin Contract** (`core/onboard.py`, `core/wizards/`) — *Guided setup and declarative JSON schema for unified A.I.M. Hub integration.*

---

## 💻 Installation & Quickstart

### Prerequisites
1. **Python 3.10+** (recommended project virtual environment at `.venv/` for ML/LanceDB packages)
2. **Ollama** (running locally with `nomic-embed-text`, plus optional `qwen3.5:4b` / `qwen2.5vl:3b`)
3. **Optional:** `tmux` (for detached background diarization), `ffmpeg` (for `.amr` decoding), and `rclone` (only if using legacy Google Drive sync)

### Setup
```bash
# 1. Clone the repository
git clone https://github.com/BrianV1981/aim-calendar.git
cd aim-calendar

# 2. Create a virtual environment and install dependencies
python3 -m venv .venv
.venv/bin/python3 -m pip install -r requirements.txt

# 3. Environment Variables (Optional)
# If using the broader aim-memory architecture, define its path:
export AIM_MEMORY_PATH="/path/to/aim-memory"
```

---

## 📱 Phone Configuration (Android)

### Option 1 (Recommended): Direct Delta Sync v1 via `aim-mobile-backup`
Eliminates multi-gigabyte Google Drive snapshots and streams incremental SMS, unlocked RCS, raw binary MMS attachments, Call Logs, and TalkerACR `.amr` + `.props/*.json` recordings straight over Home LAN or Tailscale.

1. Configure local untracked `.env` on your `aim-calendar` host:
   ```bash
   AIM_RECEIVER_HOST="0.0.0.0"
   AIM_RECEIVER_PORT="8765"
   AIM_DELTA_TOKEN="replace-with-strong-random-secret"
   AIM_ALLOWED_DEVICES="dev-phone,prod-primary"
   AIM_PROD_DEVICES="prod-primary"
   AIM_MAX_BUNDLE_MB="250"
   ```
2. Start or install the receiver service:
   ```bash
   .venv/bin/python3 core/ingest_receiver.py --install-systemd
   curl -sS http://127.0.0.1:8765/api/v1/health
   ```
3. In **[aim-mobile-backup](https://github.com/BrianV1981/aim-mobile-backup)** on Android:
   - Point **AIM HTTP Destination** to `http://<your-lan-or-tailscale-ip>:8765`
   - Set **Device ID** (`prod-primary` for production ingestion, or `dev-phone` for isolated staging tests) and your `AIM_DELTA_TOKEN`
   - Enable SMS/MMS, Call Logs, and TalkerACR folder sync; set cutoffs if migrating from an existing archive.

### Option 2 (Legacy Fallback): Google Drive via `rclone`
1. Install **Talker ACR** and link Cloud sync to `gdrive:TalkerACR/All`.
2. Install **SMS Backup & Restore**, enable **Archive (Zip) Backup** and a rolling **7-Day Incremental Schedule** uploading to `gdrive:SMS_Backups` (or override `GDRIVE_SMS_PATH` in `.env`).

---

## ✉️ Email Onboarding (Modular CLI Wizard & Browser OAuth)

Use the built-in CLI onboarding wizard to connect Gmail/Google Workspace (**1-click Browser OAuth 2.0 popup** via IMAP `XOAUTH2`, or 16-char App Password), Bluehost/cPanel, Outlook, iCloud, Fastmail, or custom IMAP mailboxes without hand-editing `.env`:

```bash
# Interactive onboarding dashboard (live status across avenues)
python3 core/onboard.py

# Jump directly into the Email IMAP wizard (Gmail Browser OAuth popup is Option 1)
python3 core/onboard.py email

# Machine-readable A.I.M. Onboarding Wizard Contract v1 (for unified ecosystem hubs)
python3 core/onboard.py --schema --json
python3 core/onboard.py --status --json
```

See [docs/ONBOARDING_WIZARD_CONTRACT.md](docs/ONBOARDING_WIZARD_CONTRACT.md) for the full plugin contract specification.

Manual verification or historical raw `.eml` backfill:
```bash
.venv/bin/python3 core/ingest_email.py --test-connection
.venv/bin/python3 core/ingest_email.py --archive-raw
```

---

## 📅 Zero-OAuth Alternative for Calendar Reads
If you prefer read-only Google Calendar queries without OAuth refresh tokens, add your calendar's static private `.ics` feed to untracked `.env`:

1. Open **Google Calendar** → **Settings** → select your calendar → **Integrate calendar** → copy **Secret address in iCal format**.
2. Add to untracked `.env` (never commit secret URLs):
   ```bash
   GCAL_SECRET_ICAL_URL="https://calendar.google.com/calendar/ical/<calendar-id>/private-<secret-token>/basic.ics"
   ```

---

## ⚙️ Running the Zero-Touch Pipeline (`systemd`)

```bash
# Install and start the 15-minute background sync daemon (auto-enables --run-diarize
# and automatically consumes prod-primary Delta Sync events + IMAP email)
./core/sync_daemon.sh --install-systemd

# Run a single sync + pipeline cycle immediately
./core/sync_daemon.sh --once --run-diarize

# Check daemon & timer status
./core/sync_daemon.sh --status

# Run full unit test suite (84 tests)
.venv/bin/python3 -u -m unittest discover -s core -p "test_*.py"
```

---

## 📜 License & Privacy

**100% Local. Private. Open Source (MIT).**
A.I.M. Calendar runs on your own hardware. Raw calls, SMS/MMS, emails, and OAuth tokens stay strictly on local storage (`conversations/`, `.env`, `conversations/.oauth_tokens/` — all gitignored).

*Built for the Joshua OS Ecosystem.*
