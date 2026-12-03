# Storage Topology & Incremental Diff Sync Strategy

## Overview
A.I.M. Calendar relies on a strict separation between **Cold Archival Storage**, a **Cloud Transit Dropzone**, and the **Active Local Workspace**. Understanding how each Android data stream behaves under a **"Zero Phone Deletion"** constraint prevents multi-gigabyte upload stalls, cloud bloat, and cross-stream date desynchronization.

---

## 1. The 3-Tier Storage Topology

1. **Tier 1 — Handset (Live Capture, Zero-Deletion Policy):**
   * The phone retains 100% of historical SMS/MMS conversations as live day-to-day reference memory.
   * Automated background backup apps **must be configured for incremental diffs** rather than full multi-year snapshots.
2. **Tier 2 — Cloud Dropzone (`gdrive:` Transit Queue — NOT an Archive):**
   * Configured via untracked `.env` variables (`GDRIVE_SMS_PATH`, `GDRIVE_AUDIO_PATH`).
   * Serves strictly as a staging inbox between the handset and `core/sync_daemon.sh`.
   * Because `rclone copy` is non-destructive, full-snapshot backups left in the dropzone accumulate hundreds of gigabytes of redundant copies unless the handset app uses rolling/overwrite mode or a remote-prune pass deletes already-ingested backups.
3. **Tier 3 — Local Active Workspace (`aim-calendar/`) vs. Immutable Cold Backup:**
   * **Active Workspace (`aim-calendar/`):** Holds the single canonical, deduplicated timeline (`TalkerACR/All/`, `conversations_diarized/`, `conversations/media/`, `conversations/daily_notes/`, and `talker_cartridge.lance/`).
   * **Cold Backup Volume (External Drive + Cloud Clone):** Stores immutable point-in-time raw phone dumps (e.g., the initial 3-year historical baseline dump and periodic physical snapshots). Cold backups are **read-only archival sources**, never active processing workspaces.

---

## 2. How Each Android Data Stream Behaves (Diff vs. Full Snapshot)

Because the handset never deletes messages, each of the three data streams requires a different incremental sync mechanism:

| Data Stream | File Structure | Natural Behavior | Recommended Diff Strategy |
|---|---|---|---|
| **Call Audio (`TalkerACR`)** | Standalone `.amr` + `.props/*.json` per call (`~100–400 KB`) | **Naturally incremental** (timestamped filenames `platform_YYYYMMDD-HHMMSS_contact.amr`) | Upload-only sync of new files to `GDRIVE_AUDIO_PATH` (via Talker ACR cloud sync or Android FolderSync). Never re-uploads historical calls. |
| **Call Logs (`calls-*.xml`)** | Single XML (`~600 KB`) | **Android OS hard rolling cap (2,000 calls ≈ 3.5 months)** | Upload daily. Because old calls automatically roll off the handset at 2,000 entries, regular ingestion ensures zero history is lost; local Daily Notes preserve full history permanently. |
| **SMS & MMS (`sms-*.xml`)** | Single XML containing Base64 media (`10–12+ GB` if full history) | **Full snapshot by default** — stalls uploads and causes multi-week desyncs | Switch `SMS Backup & Restore` to a **Rolling 7-Day Window** (with MMS enabled, `~15–50 MB/day`) OR **Daily Text-Only** (MMS disabled, `~15–25 MB/day`) with *"Delete older backups"* / overwrite enabled. |

### Why a "Rolling 7-Day Window" Beats "Only Since Last Backup" for SMS/MMS
* **Self-Healing:** If the handset misses 2–3 days of Wi-Fi uploads, the next 7-day rolling export automatically captures all missed texts and customer MMS photos without gaps.
* **Zero Duplicates Locally:** `core/ingest_sms.py` deduplicates overlapping Daily Note blocks (`log["content"] not in existing_content`) and deduplicates MMS attachments via MD5 payload hashing in `conversations/media/`.
* **99.5%+ Smaller Uploads:** Drops daily uploads from `~12 GB` down to `~15–50 MB`, eliminating handset storage pressure and stalled uploads without deleting a single message from the phone.

---

## 3. Baseline Epoch & Catch-Up Protocol

When an initial multi-year historical dump ("Epoch 0") has already been ingested and newer streams drift out of sync across different dates:

1. **Audit Stream Horizons Before Moving Files:** Compare date boundaries across five points:
   * Local `TalkerACR/All/` (`.amr` date range)
   * Cold backup dump folders (verify overlap = 0 via filename + SHA-256 manifest before importing)
   * Local `conversations_diarized/` (diarized transcript horizon)
   * Local `conversations/sms_raw/.processed_xml_manifest.json` (latest `sms-*.xml` and `calls-*.xml`)
   * Local `conversations/daily_notes/.processed_lancedb_manifest.json` (vector DB horizon)
2. **Import Unprocessed Audio Batches:** Copy strictly non-overlapping `.amr` + `.props/*.json` files from the cold backup into `TalkerACR/All/`, then run the detached audio pipeline (`classify_calls.py` → `batch_diarize.py` → `build_cartridge.py` → `ingest_sms.py` → `ingest_to_lancedb.py`).
3. **Prune Superseded Cloud Snapshots (Monthly Call-Log Anchor Policy):**
   * Once verified in `.processed_xml_manifest.json`, delete all superseded full-history `sms-*.xml` snapshots and obsolete test backup folders in the Cloud Dropzone, keeping **only the single newest `sms-*.xml`**.
   * For `calls-*.xml` (subject to Android's 2,000-call / ~3.5-month rolling cap), retain **1 anchor `calls-*.xml` per calendar month plus the latest `calls-*.xml`**, ensuring 100% continuous overlapping raw call-log coverage at minimal storage (~0.6 MB/month) while eliminating daily clutter.
4. **Cut Over Handset to Diff Mode:** Enable rolling 7-day SMS/MMS diffs and incremental Talker ACR cloud upload so all streams advance in lockstep going forward.
