# A.I.M. Calendar
> **Actual Intelligent Memory Calendar**

An Enterprise Chronological Exocortex and Multimodal RAG Pipeline.

**A.I.M. Calendar** is a zero-touch, background-syncing intelligence layer that automatically weaves disparate data streams—SMS messages, call logs, phone call audio transcripts, and visual MMS data—into a perfect chronological timeline (Daily Notes).

Designed as a historical calendar of all communications, it acts as a personal exocortex. Click a date, and instantly view the exact timeline of your digital life, or utilize the native RAG system to perform semantic and lexical searches across years of timeline data.

---

## 🚀 Features (The Exocortex)

1. **Streaming Android SMS & Call Ingestion:** Uses a custom `iterparse` engine capable of chewing through massive 10GB+ Android XML backups locally without OOM crashing.
2. **Audio Transcription & Diarization:** Automatically ingests `.amr` call recordings from Talker ACR, transcribes them via Whisper, separates speakers via Pyannote, and maps the audio context into the timeline.
3. **Visual Translation Cache (MMS):** Extracts Base64 MMS payloads (images, videos, vCards, documents) and maps them natively into Markdown. 
4. **Chronological Daily Notes:** Outputs beautiful, generic Markdown (`YYYY-MM-DD.md`) files where texts, call durations, rich media, and transcripts are interleaved in exact chronological order.
5. **Background Sync Daemon:** Natively syncs data from Google Drive without manual intervention via `core/sync_daemon.sh` and Systemd timers.
6. **Obsidian Vault UI:** Generates a turnkey Obsidian vault with the official Calendar plugin preconfigured to beautifully visualize your timeline.
7. **LanceDB Vector RAG:** Injects the chronological timeline into `talker_cartridge.lance`, allowing agents and users to execute semantic queries across calls, texts, and emails simultaneously.
8. **Harness-Agnostic IMAP Email Ingestion & Vault Archiver:** Polls standard IMAP mailboxes (`core/ingest_email.py`) using App Passwords or domain credentials, archives raw `.eml` copies for zero-loss mailbox migrations, strips newsletter noise, and weaves correspondence and attachments directly into Daily Notes.

---

## 📱 Phone Configuration (Android)

To enable the zero-touch pipeline, configure your Android device to backup to Google Drive:

### 1. Audio Call Recording (Talker ACR)
1. Install **Talker ACR** on your Android device.
2. Open Settings -> **Cloud** -> Link your **Google Drive** account.
3. Talker ACR will automatically upload new `.amr` recordings to `gdrive:TalkerACR/All` after every call.
4. *Note: Restrict this to Wi-Fi if you have limited mobile data.*

### 2. SMS & Call Logs (SMS Backup & Restore)
1. Install **SMS Backup & Restore** on your Android device.
2. Go to **Settings -> Advanced Options** and turn ON **Archive (Zip) Backup**. *(Critical: This shrinks the 11GB backup file to under 1GB).*
3. Set up a **Daily Schedule** (e.g., 3:00 AM) to upload to **Google Drive** (`gdrive:SMS_Backups`, or configure `GDRIVE_SMS_PATH` in `.env`).
4. Set **"Delete older backups"** to retain only the last 2-3 backups to prevent Google Drive bloat.
5. (Optional but recommended): Turn on **Incremental Backup** in Backup Settings to only upload new messages.

---

## 🛠️ Architecture & Pipeline

The backend engine resides in `/core/` and executes the pipeline iteratively:

*   **Phase 1: Background Cloud Sync** (`core/sync_daemon.sh`) - *Pulls new data from Google Drive.*
*   **Phase 2: Audio Pipeline** (`batch_diarize.py`) - *Pyannote & Whisper diarization.*
*   **Phase 3: Text & Log Pipeline** (`core/ingest_sms.py`) - *MMS extraction and Markdown linking.*
*   **Phase 4: Exocortex Timeline** (`core/obsidian_vault.py`) - *Chronological Daily Note generation.*
*   **Phase 5: LanceDB Vector Injection** (`core/ingest_to_lancedb.py`) - *Markdown RAG pipeline.*

---

## 📜 License & Privacy

**100% Local. Air-Gapped. Private.**
A.I.M. Calendar operates strictly on your local hardware. None of your private SMS messages, phone recordings, or images are ever sent to a cloud API.

*Built for the Joshua OS Ecosystem.*

## 💻 Installation & Quickstart

### Prerequisites
1. **Python 3.10+**
2. **rclone** (Installed and authenticated via `rclone config` as a remote named `gdrive:`)
3. **Ollama** (Running locally with the `nomic-embed-text` model installed)

### Setup
```bash
# 1. Clone the repository
git clone https://github.com/BrianV1981/aim-calendar.git
cd aim-calendar

# 2. Install Python dependencies
pip install -r requirements.txt

# 3. Environment Variables (Optional)
# If using the broader aim-memory architecture, define its path:
export AIM_MEMORY_PATH="/path/to/aim-memory"
```

### Self-Hosted Tailscale / LAN Delta Sync Receiver (`core/ingest_receiver.py`)
Receive incremental ZIP bundles directly from Android (`aim-mobile-backup`) over Home Wi-Fi or Tailscale with two-phase SHA-256 receipts and strict dev/prod device isolation:

```bash
# Add to local untracked .env:
AIM_RECEIVER_PORT="8765"
AIM_DELTA_TOKEN="replace-with-strong-random-secret"
AIM_ALLOWED_DEVICES="dev-phone,prod-primary"
AIM_PROD_DEVICES="prod-primary"
AIM_MAX_BUNDLE_MB="250"

# Run manually or install as a systemd user service:
python3 core/ingest_receiver.py
python3 core/ingest_receiver.py --install-systemd
```

### Harness-Agnostic IMAP Email Ingestion (Modular Onboarding Wizard)
Use the built-in CLI onboarding wizard to connect Gmail/Google Workspace (**1-click Browser OAuth popup** via IMAP `XOAUTH2`, or 16-char App Password), Bluehost/cPanel, Outlook, iCloud, Fastmail, or custom IMAP mailboxes without hand-editing `.env` (supports live TLS IMAP verification before saving, atomic `0600` `.env` & token writes, verbatim `.eml` archival, and safe dry-run previews):

```bash
# Interactive onboarding hub (shows live status across avenues)
python3 core/onboard.py

# Jump directly into the Email IMAP wizard
python3 core/onboard.py email

# Machine-readable A.I.M. Onboarding Wizard Contract v1 (for unified ecosystem hubs)
python3 core/onboard.py --schema --json
python3 core/onboard.py --status --json
```

See [docs/ONBOARDING_WIZARD_CONTRACT.md](docs/ONBOARDING_WIZARD_CONTRACT.md) for the full plugin contract spec.

You can also run manual IMAP verification or historical backfills directly via `core/ingest_email.py`:
```bash
python3 core/ingest_email.py --test-connection
python3 core/ingest_email.py --archive-raw
```

### Zero-OAuth Alternative for Calendar Reads
If you never want Google Calendar read queries tied to OAuth refresh tokens at all, you can configure Google Calendar's static private iCal feed in `.env`:

1. Open **Google Calendar** on the web -> **Settings** -> select your target calendar under *Settings for my calendars*.
2. Scroll to **Integrate calendar** and copy the **Secret address in iCal format** (`.ics` URL).
3. Add it to your local untracked `.env` file (never commit secret feed URLs):
   ```bash
   GCAL_SECRET_ICAL_URL="https://calendar.google.com/calendar/ical/<calendar-id>/private-<secret-token>/basic.ics"
   ```
This provides instant, read-only schedule access (`curl` / Python `icalendar` / agent queries) with **zero OAuth**, **zero token refreshes**, and **no expiration** (unless manually reset in Google Calendar Settings).

### Running the System
The system is designed to run automatically in the background using `systemd`.

```bash
# Install and start the background sync daemon (runs every 15 minutes)
./core/sync_daemon.sh --install-systemd

# Or run a single manual synchronization cycle immediately:
./core/sync_daemon.sh --once

# Check the status of the daemon
./core/sync_daemon.sh --status
```
