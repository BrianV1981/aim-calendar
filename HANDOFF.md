# A.I.M. Calendar — Engineering Handoff

> **Updated:** 2026-12-27T20:06:00-05:00
> **Updated by:** Agent (Session ID: 9622a7ac-63b7-4cea-a21f-ef64b4d69ce1)
> **Priority Mission:** Monitor Live `prod-primary` Auto-Diarization (`701` New Calls) & LanceDB Indexing, Complete Live Email Onboarding via `python3 core/onboard.py email` (Browser OAuth), Promote Docs Issue `#31`, and Clean Up Superseded `workspace/issue-21`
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

---

## 1. PROJECT IDENTITY
A.I.M. Calendar (Actual Intelligent Memory Calendar) is an Enterprise Exocortex that unifies chronological phone call transcripts, SMS/RCS/MMS logs, emails, visual media descriptions, and structured calendar events into a searchable, multimodal vector database (LanceDB) and Obsidian/Google Calendar timeline.

### Your Knowledge Base
*   **Root Documentation:** `/path/to/aim-calendar/memory-wiki/index.md`
*   **Architecture (7 Phases + Zero-Touch Delta Sync):** `/path/to/aim-calendar/memory-wiki/pages/architecture.md`
*   **Modular Onboarding Wizard & JSON Plugin Contract v1:** `/path/to/aim-calendar/memory-wiki/pages/onboarding_wizard_contract.md`
*   **LanceDB Cartridge & Windows 11 Ollama Runbook:** `/path/to/aim-calendar/memory-wiki/pages/lancedb_cartridge.md`
*   **Storage Topology & Diff Sync Strategy:** `/path/to/aim-calendar/memory-wiki/pages/storage_topology_and_sync_strategy.md`
*   **MMS Visual Translation (`locomo-v2`):** `/path/to/aim-calendar/memory-wiki/pages/mms_multimodal_translation.md`
*   **Calendar Intelligence & Cloud Sync:** `/path/to/aim-calendar/memory-wiki/pages/calendar_intelligence_sync.md`
*   **Obsidian Integration:** `/path/to/aim-calendar/memory-wiki/pages/obsidian_calendar_integration.md`
*   **Joshua OS Rules:** `/path/to/aim-calendar/AGENTS.md` (MUST READ for GitOps workflow `./aim fix` / `./aim promote`)

---

## 2. YOUR MISSION: VERIFY LIVE `prod-primary` AUTO-DIARIZATION, ONBOARD EMAIL & FINISH DOCS/HOUSEKEEPING
`aim-calendar` `main` (`b74624c`) has **`84/84`** unit tests passing, `aim-receiver.service` (`:8765`) and `aim-sync.timer` (`--once --run-diarize`) are live, and wife's business Galaxy S23 (`prod-primary`) has completed its first live Delta Sync v1 catch-up (`+2,891` SMS/MMS/Calls through `2026-12-27.md` + `+701` new TalkerACR `.amr` recordings).

### Execution Queue (in order)
#### 1️⃣ Verify Live `aim-sync.service` Consumption & `aim_diarize` Progress (`701` New `prod-primary` Calls)
**Problem:** `.pending_pipeline.json` is armed (`sms_records: 2891`, `audio_files: 701`) for the `aim-sync.timer` tick (`20:07:20 EST`). Need empirical confirmation that `sync_daemon.sh` consumed the marker, ran `translate_media.py` → `ingest_to_lancedb.py` → `calendar_sync.py`, and spawned detached `tmux` session `aim_diarize` cleanly using `.venv/bin/python3` without OOM.
**Fix:** Check `sync_daemon.log`, `conversations/delta_inbox/.pending_pipeline.json`, `tmux ls`, and `conversations_diarized/` count to confirm zero-touch execution.
**Key files:** `/path/to/aim-calendar/sync_daemon.log`, `/path/to/aim-calendar/conversations/delta_inbox/.pending_pipeline.json`, `/path/to/aim-calendar/core/sync_daemon.sh`

#### 2️⃣ Connect Business Email(s) via New Browser-Popup OAuth Wizard (Issue #29)
**Problem:** Email pipeline (`core/ingest_email.py`) and onboarding wizard (`core/onboard.py email`) are live on `main` and auto-detect `~/.config/aim-google/credentials.json` (`google_oauth_client_ready: true`), but `0` mailboxes are configured in `.env` yet.
**Fix:** Operator runs `python3 core/onboard.py email` (Option `1` Gmail → Option `1` Browser OAuth popup) to authorize `ops@example.com` and/or `team@work.example.com` (with `AIM_EMAIL_ARCHIVE_RAW=1`), verify live `XOAUTH2` IMAP + dry-run preview, and confirm automatic ingestion on the next `aim-sync.timer` cycle.
**Key files:** `/path/to/aim-calendar/core/onboard.py`, `/path/to/aim-calendar/core/wizards/email_wizard.py`, `/path/to/aim-calendar/core/wizards/oauth_flow.py`

#### 3️⃣ Promote Docs Issue `#31` (`v1.3.0` `README.md`, `CHANGELOG.md`, `VERSION`) & Housekeeping
**Problem:** `workspace/issue-31` (`fix/issue-31` @ `d52a877`) is committed and awaiting Operator promotion consent; earlier superseded worktree `workspace/issue-21` (`fix/issue-21`, Issue `#21`) still exists.
**Fix:** Upon Operator confirmation, promote `fix/issue-31` to `main` (close Issue `#31`), and optionally remove `workspace/issue-21` + close Issue `#21`.
**Key files:** `/path/to/aim-calendar/workspace/issue-31`, `/path/to/aim-calendar/workspace/issue-21`

---

## 3. DETAILED ANALYSIS / BREAKDOWN
Current verified data horizons & runtime state as of `2026-12-27 20:06 EST`:
1. **Live Services:**
   * `aim-receiver.service`: `active (running)`, `enabled`, bound to `0.0.0.0:8765`, `GET http://127.0.0.1:8765/api/v1/health` → `200 OK`, LAN IP `192.168.4.20`, Windows Hyper-V firewall TCP `8765` open.
   * `aim-sync.timer`: `active` (every 15m); `aim-sync.service` executes `/bin/bash /path/to/aim-calendar/core/sync_daemon.sh --once --run-diarize`.
2. **TalkerACR Audio (`TalkerACR/All/`):** **`15,761`** `.amr` + **`15,761`** `.props/*.json` (`15,060` historical through `2026-11-10` + **`701`** newly synced `prod-primary` calls through `2026-12-27`, exact 1:1 parity).
3. **Draft & Diarized Transcripts (`conversations/`, `conversations_diarized/`):** `15,060` historical drafted / `11,622 / 11,622` historical Golden diarized (`100%`, uniform `large-v3 + pyannote`); `701` new `prod-primary` recordings queued for automated `aim_diarize`.
4. **SMS / MMS / Call Logs (`conversations/daily_notes/` & `conversations/media/`):** **`2,168`** Daily Notes (`2020-10-05.md` → **`2026-12-27.md`**); **`7,976`** unique MD5 media files (`+246` from `prod-primary`).
5. **Delta Sync Vault (`conversations/delta_inbox/`):**
   * `prod-primary/`: `10` verified ZIPs (`767 MB`), `delta_staging/prod-primary/` auto-cleaned (`0` bloat).
   * `dev-phone/`: `33` verified ZIPs (`1.3 GB`, including `10` `.amr` + `.props` calls) — **INTENTIONALLY PRESERVED** per Operator instruction (Brian's personal S23 archive for future personal calendar track).
6. **Onboarding & OAuth:** `core/onboard.py` (`v1.0` JSON contract) live on `main`; `~/.config/aim-google/credentials.json` auto-detected (`google_oauth_client_ready: true`).

---

## 4. IMPLEMENTATION STRATEGY
1. **Maintain GitOps Integrity:** Application code/tracked docs MUST use `./aim fix <issue>` and `./aim promote` (`AGENTS.md` §8); `memory-wiki/` and `HANDOFF.md` push directly to `origin/main` (`AGENTS.md` §9).
2. **Preserve Test Suite Health:** Always run `/path/to/aim-calendar/.venv/bin/python3 -u -m unittest discover -s core -p "test_*.py"` (`84/84` currently passing) before promoting any branch.
3. **Keep `aim-mobile-backup` Decoupled on Windows 11:** Operator confirmed `BrianV1981/aim-mobile-backup` (`v0.5.2`, `7dbac25`) stays in its own Windows 11 repo/agent; wireless ADB deployment is also callable directly from WSL2 via `/mnt/c/Users/operator/AppData/Local/Android/Sdk/platform-tools/adb.exe` if ever needed.
4. **A-Mail Cross-OS Protocol (`AGENTS.md` §8c):** Always omit `--wake` when messaging Windows 11 `agy-desktop-sidecar` agents (`aim-mobile-backup`, `aim-sms`) and require `--operator-approved` for new outbound dispatches.

---

## 5. THE CRITICAL TRAPS & WARNINGS
> **⚠️ EPISTEMIC / OPERATIONAL WARNINGS**
*   **NEVER Delete `dev-phone` Bundles:** Operator explicitly instructed to **preserve** `conversations/delta_inbox/dev-phone/` (`33` bundles) — that is Brian's personal Galaxy S23 archive for a future personal/multi-user calendar track.
*   **WSL2 15 GB RAM Ceiling:** Never run `core/batch_diarize.py` without `--chunk-seconds 600 --cpu-threads 4` (defaults since `aa0aa0d`).
*   **Production Device Isolation on Port `8765`:** `.env` sets `AIM_ALLOWED_DEVICES="dev-phone,prod-primary"` and `AIM_PROD_DEVICES="prod-primary"`. Never add `dev-phone` to `AIM_PROD_DEVICES` until multi-user/namespace separation is designed.
*   **`aim-projects` Default Repo Trap:** Bare `./aim projects` defaults to `BrianV1981/aim-joshua`; always pass `--repo BrianV1981/aim-calendar` with `gh`.
*   **PII & Secret Hygiene (`CAL-001`):** Never commit `AIM_DELTA_TOKEN`, IMAP passwords, OAuth token JSONs (`conversations/.oauth_tokens/`), or personal phone numbers/names to tracked files.
*   **Windows 11 Ollama Mirrored Mode:** Keep WSL `ollama.service` disabled (`127.0.0.1:11434` mirrors Windows 11 Ollama); check `%LOCALAPPDATA%\Ollama\app.log` if embeddings hit `Connection refused`.
*   **Root Unstaged Exoskeleton Shim:** Local root `.gitignore` and `aim` carry unstaged `joshua_os` shim diffs (plus untracked `diarize_errors.log.pre_issue24`) — never use `git add .`; stash `.gitignore aim` before running `./aim promote` and pop afterward.

---

## 6. KEY PATHS
*   **Modular Onboarding CLI & Wizards:** `/path/to/aim-calendar/core/onboard.py`, `/path/to/aim-calendar/core/wizards/` (`base.py`, `env_store.py`, `email_wizard.py`, `oauth_flow.py`), `/path/to/aim-calendar/docs/ONBOARDING_WIZARD_CONTRACT.md`
*   **Delta Sync v1 Receiver & Service:** `/path/to/aim-calendar/core/ingest_receiver.py`, `/path/to/.config/systemd/user/aim-receiver.service`
*   **IMAP Email Ingestion & `.eml` Archiver:** `/path/to/aim-calendar/core/ingest_email.py`, `/path/to/aim-calendar/conversations/.oauth_tokens/`
*   **Daemon/Cron Entrypoint:** `/path/to/aim-calendar/core/sync_daemon.sh`, `/path/to/.config/systemd/user/aim-sync.service`
*   **OOM-Safe Diarizer & Tests:** `/path/to/aim-calendar/core/batch_diarize.py`, `/path/to/aim-calendar/core/test_batch_diarize.py`
*   **XML & Transcript Ingestion:** `/path/to/aim-calendar/core/ingest_sms.py`
*   **Hybrid LLM/Vision Provider & Calendar Sync:** `/path/to/aim-calendar/core/llm_provider.py`, `/path/to/aim-calendar/core/translate_media.py`, `/path/to/aim-calendar/core/calendar_sync.py`
*   **Vectorization (LanceDB):** `/path/to/aim-calendar/core/build_cartridge.py`, `/path/to/aim-calendar/core/ingest_to_lancedb.py`
*   **Local Secrets/Overrides (Untracked):** `/path/to/aim-calendar/.env`

---

## 7. THE FULL PICTURE / WHAT COMES AFTER
1. **Immediate (Business Calendar Live Closure):** Confirm `prod-primary`'s `701` new calls finish `aim_diarize` cleanly and connect business email(s) via `python3 core/onboard.py email` (Browser OAuth popup + `AIM_EMAIL_ARCHIVE_RAW=1` for Workspace seat archival).
2. **Next Feature Track (Parked Multi-Person / Team Unified Calendar Architecture):** Once the single business calendar is 100% humming, design per-person/per-phone calendar namespaces (e.g., separating Brian's preserved `dev-phone` personal calendar from the business calendar) with an optional shared unified team calendar view where an LLM can coordinate schedules across multiple team members.
3. **Ecosystem Hub Plug-In:** Connect `core/onboard.py --schema --json` into a single unified A.I.M. Control Center (e.g., `aim-connect`) using the v1.0 JSON plugin contract.

---

## 8. OPERATOR PREFERENCES
*   **Uniform Local Audio Archive:** Keep all call transcripts 100% local (`large-v3 + pyannote`).
*   **Anti-Monolith Modular Ecosystem:** Keep A.I.M. repos decoupled (`aim-mobile-backup` stays on Windows 11); integrate via lightweight JSON contracts (`core/onboard.py --schema --json`) rather than monolithic UIs.
*   **Zero Phone Deletions & Preserve `dev-phone`:** Keep Brian's `dev-phone` archive intact and never mutate/delete handset data.
*   **Explicit Promotion Consent:** Always ask before running `./aim promote` on code/doc branches or sending new outbound A-Mail dispatches.

---

## 9. IMMEDIATE NEXT STEPS
1. Check `sync_daemon.log`, `conversations/delta_inbox/.pending_pipeline.json`, and `tmux ls` to verify `aim-sync.service` consumed the `prod-primary` marker (`+2,891` recs / `+701` audio) and launched `aim_diarize`.
2. Promote `workspace/issue-31` (`fix/issue-31` @ `d52a877`, `v1.3.0` `README.md` / `CHANGELOG.md` / `VERSION`) once Operator approves.
3. Guide Operator through `python3 core/onboard.py email` to authorize business email via the Windows browser OAuth popup.
