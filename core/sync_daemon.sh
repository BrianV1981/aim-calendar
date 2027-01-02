#!/usr/bin/env bash
# ==============================================================================
# A.I.M. Calendar — Background Sync Daemon (Issue #4)
# Automates rclone synchronization from Google Drive into TalkerACR/ (audio)
# and conversations/sms_raw/ (texts), detecting new files and triggering
# incremental ingestion pipelines.
# ==============================================================================

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
export PYTHONPATH="${REPO_ROOT}${PYTHONPATH:+:${PYTHONPATH}}"

# ------------------------------------------------------------------------------
# 1. Environment & Default Configuration
# ------------------------------------------------------------------------------
# Load optional local .env overrides (untracked)
if [ -f "${REPO_ROOT}/.env" ]; then
    # shellcheck disable=SC1091
    source "${REPO_ROOT}/.env"
else
    GIT_COMMON_ENV="$(git -C "$REPO_ROOT" rev-parse --git-common-dir 2>/dev/null || true)"
    if [ -n "$GIT_COMMON_ENV" ] && [ -f "$(dirname "$GIT_COMMON_ENV")/.env" ]; then
        # shellcheck disable=SC1090
        source "$(dirname "$GIT_COMMON_ENV")/.env"
    fi
fi

GDRIVE_REMOTE="${GDRIVE_REMOTE:-gdrive:}"
GDRIVE_AUDIO_PATH="${GDRIVE_AUDIO_PATH:-${GDRIVE_REMOTE}TalkerACR/All}"
GDRIVE_SMS_PATH="${GDRIVE_SMS_PATH:-${GDRIVE_REMOTE}SMS_Backups}"
GDRIVE_ADFREE_SMS_PATH="${GDRIVE_ADFREE_SMS_PATH:-${GDRIVE_REMOTE}Ad-Free SMS Backups}"

LOCAL_AUDIO_DIR="${LOCAL_AUDIO_DIR:-${REPO_ROOT}/TalkerACR/All}"
LOCAL_SMS_DIR="${LOCAL_SMS_DIR:-${REPO_ROOT}/conversations/sms_raw}"
LOCAL_MEDIA_DIR="${LOCAL_MEDIA_DIR:-${REPO_ROOT}/conversations/media}"
LOCAL_DELTA_INBOX_DIR="${AIM_DELTA_INBOX_DIR:-${REPO_ROOT}/conversations/delta_inbox}"
LOG_FILE="${LOG_FILE:-${REPO_ROOT}/sync_daemon.log}"
LOCK_FILE="${LOCK_FILE:-/tmp/aim_sync_daemon.lock}"

USE_LOCAL_MOCK="${USE_LOCAL_MOCK:-0}"
OVERRIDE_SMS_INGEST_SCRIPT="${OVERRIDE_SMS_INGEST_SCRIPT:-}"
OVERRIDE_EMAIL_INGEST_SCRIPT="${OVERRIDE_EMAIL_INGEST_SCRIPT:-}"
OVERRIDE_DELTA_PIPELINE_SCRIPT="${OVERRIDE_DELTA_PIPELINE_SCRIPT:-}"

# Python Engine Detection (prioritize project .venv for ML/LanceDB, supporting worktrees)
PYTHON_BIN=""
GIT_COMMON="$(git -C "$REPO_ROOT" rev-parse --git-common-dir 2>/dev/null || true)"
MAIN_ROOT=""
if [ -n "$GIT_COMMON" ]; then
    MAIN_ROOT="$(dirname "$GIT_COMMON")"
fi
for cand in \
    "${REPO_ROOT}/.venv/bin/python3" \
    "${MAIN_ROOT:+${MAIN_ROOT}/.venv/bin/python3}" \
    "${REPO_ROOT}/joshua_os/venv/bin/python3" \
    "${MAIN_ROOT:+${MAIN_ROOT}/joshua_os/venv/bin/python3}"; do
    if [ -n "$cand" ] && [ -x "$cand" ]; then
        PYTHON_BIN="$cand"
        break
    fi
done
if [ -z "$PYTHON_BIN" ]; then
    PYTHON_BIN="$(which python3 || echo "python3")"
fi

# Operational Modes
MODE="once"
DRY_RUN=0
RUN_PIPELINE=1
FORCE_PIPELINE=0
RUN_DIARIZE=0
LOOP_INTERVAL=300

# ------------------------------------------------------------------------------
# 2. Logging & Locking Functions
# ------------------------------------------------------------------------------
log() {
    local msg="[$(date '+%Y-%m-%d %H:%M:%S')] $*"
    echo "$msg" >&2
    mkdir -p "$(dirname "$LOG_FILE")"
    # Prevent duplicate lines when stderr is already redirected to LOG_FILE (e.g. cron/systemd)
    if [ ! -e "$LOG_FILE" ] || [ ! /dev/stderr -ef "$LOG_FILE" ]; then
        echo "$msg" >> "$LOG_FILE"
    fi
}

acquire_lock() {
    if [ -f "$LOCK_FILE" ]; then
        local old_pid
        old_pid="$(cat "$LOCK_FILE" 2>/dev/null || true)"
        if [ -n "$old_pid" ] && kill -0 "$old_pid" 2>/dev/null; then
            log "[WARN] Sync daemon is already running (PID: $old_pid). Exiting cleanly."
            exit 0
        else
            log "[INFO] Stale lockfile detected (PID: $old_pid). Cleaning up."
            rm -f "$LOCK_FILE"
        fi
    fi
    echo "$$" > "$LOCK_FILE"
    trap cleanup EXIT INT TERM
}

cleanup() {
    rm -f "$LOCK_FILE"
}

# ------------------------------------------------------------------------------
# 3. Core Sync Procedures
# ------------------------------------------------------------------------------
count_files() {
    local dir="$1"
    if [ -d "$dir" ]; then
        find "$dir" -maxdepth 1 -type f -not -name ".*" -not -name "*.extracted" | wc -l
    else
        echo 0
    fi
}

build_rclone_exclude() {
    local local_dest="$1"
    local exclude_file="$local_dest/.rclone_exclude.txt"
    local manifest_file="$local_dest/.processed_xml_manifest.json"
    : > "$exclude_file"

    if [ -f "$manifest_file" ]; then
        "$PYTHON_BIN" -c '
import json, sys
try:
    with open(sys.argv[1], "r", encoding="utf-8") as f:
        data = json.load(f)
    for k in sorted(data.get("xml_files", {}).keys()):
        print(k)
except Exception:
    pass
' "$manifest_file" >> "$exclude_file" 2>/dev/null || true
    fi

    for marker in "$local_dest"/*.zip.extracted; do
        if [ -f "$marker" ]; then
            local zip_base
            zip_base="$(basename "${marker%.extracted}")"
            echo "$zip_base" >> "$exclude_file"
        fi
    done

    echo "$exclude_file"
}

sync_source() {
    local remote="$1"
    local local_dest="$2"
    local label="$3"

    mkdir -p "$local_dest"
    local exclude_file
    exclude_file="$(build_rclone_exclude "$local_dest")"

    local count_before
    count_before="$(count_files "$local_dest")"

    log "[SYNC] Starting sync for $label..."
    log "       Source: $remote"
    log "       Dest:   $local_dest"

    if [ "$USE_LOCAL_MOCK" = "1" ]; then
        if [ "$DRY_RUN" = "1" ]; then
            log "[DRY-RUN] Would copy files from $remote to $local_dest"
            echo 0
            return 0
        fi
        if [ -d "$remote" ]; then
            for src_file in "$remote"/*; do
                if [ -f "$src_file" ]; then
                    local base_f
                    base_f="$(basename "$src_file")"
                    if ! grep -Fxq "$base_f" "$exclude_file" 2>/dev/null; then
                        cp -n "$src_file" "$local_dest"/ 2>/dev/null || true
                    fi
                fi
            done
        fi
    else
        local rclone_args=("--update" "--transfers=4")
        if [ -s "$exclude_file" ]; then
            rclone_args+=("--exclude-from" "$exclude_file")
        fi
        if [ "$DRY_RUN" = "1" ]; then
            rclone_args+=("--dry-run")
        fi

        # Test if remote directory exists / is accessible
        if ! rclone lsf "$remote" --max-depth 1 >/dev/null 2>&1; then
            if [ "$label" = "Audio/TalkerACR" ]; then
                log "[INFO] Remote audio path $remote not found on Google Drive (created automatically when Talker ACR uploads new recordings, or override via GDRIVE_AUDIO_PATH). Skipping."
            else
                log "[WARN] Remote path $remote unreachable or does not exist. Skipping."
            fi
            echo 0
            return 0
        fi

        log "[RCLONE] Executing rclone copy $remote -> $local_dest"
        rclone copy "$remote" "$local_dest" "${rclone_args[@]}" >> "$LOG_FILE" 2>&1 || {
            log "[ERROR] rclone copy failed for $label"
            echo 0
            return 1
        }

        if [ "$DRY_RUN" = "1" ]; then
            log "[DRY-RUN] Simulation finished for $label."
            echo 0
            return 0
        fi
    fi

    # Unpack any new zip archives in SMS folder (e.g. from Ad-Free SMS backups)
    if ( [ "$label" = "SMS/Texts" ] || [ "$label" = "Ad-Free SMS Backups" ] ) && [ "$DRY_RUN" = "0" ]; then
        for zip_file in "$local_dest"/*.zip; do
            if [ -f "$zip_file" ]; then
                local marker="${zip_file}.extracted"
                if [ ! -f "$marker" ]; then
                    log "[UNZIP] Extracting new archive: $(basename "$zip_file")"
                    unzip -q -o -d "$local_dest" "$zip_file" >> "$LOG_FILE" 2>&1 || true
                    touch "$marker"
                fi
            fi
        done
    fi

    local count_after
    count_after="$(count_files "$local_dest")"
    local diff=$(( count_after - count_before ))
    if [ "$diff" -lt 0 ]; then diff=0; fi

    log "[SYNC] $label sync finished. New files acquired: $diff (Total: $count_after)"
    echo "$diff"
}

# ------------------------------------------------------------------------------
# 4. Pipeline Trigger Hook
# ------------------------------------------------------------------------------
sync_emails() {
    if [ "$RUN_PIPELINE" = "0" ]; then
        echo 0
        return 0
    fi
    if [ "$DRY_RUN" = "1" ]; then
        log "[DRY-RUN] Email IMAP sync skipped in dry-run mode."
        echo 0
        return 0
    fi

    if [ -n "$OVERRIDE_EMAIL_INGEST_SCRIPT" ] && [ -f "$OVERRIDE_EMAIL_INGEST_SCRIPT" ]; then
        log "[EMAIL] Running override email ingest script: $OVERRIDE_EMAIL_INGEST_SCRIPT"
        local out
        out="$("$PYTHON_BIN" "$OVERRIDE_EMAIL_INGEST_SCRIPT" 2>> "$LOG_FILE" || echo '{"ingested": 0}')"
        local count
        count="$("$PYTHON_BIN" -c 'import json,sys; print(int(json.loads(sys.argv[1]).get("ingested",0)))' "$out" 2>/dev/null || echo 0)"
        log "[EMAIL] Override email sync finished. New emails ingested: $count"
        echo "$count"
        return 0
    fi

    if [ "$USE_LOCAL_MOCK" = "1" ]; then
        echo 0
        return 0
    fi

    if [ -z "${AIM_IMAP_HOST:-}" ] && [ -z "${AIM_IMAP_1_HOST:-}" ] && [ -z "${AIM_EMAIL_ACCOUNTS_JSON:-}" ]; then
        echo 0
        return 0
    fi

    if [ ! -f "${REPO_ROOT}/core/ingest_email.py" ]; then
        log "[WARN] core/ingest_email.py not found. Skipping email sync."
        echo 0
        return 0
    fi

    log "[EMAIL] Starting IMAP email ingestion (core/ingest_email.py)..."
    local email_json
    email_json="$(cd "$REPO_ROOT" && "$PYTHON_BIN" "core/ingest_email.py" --json-summary 2>> "$LOG_FILE" | tail -n 1 || echo '{"ingested": 0}')"
    local ingested
    ingested="$("$PYTHON_BIN" -c 'import json,sys; print(int(json.loads(sys.argv[1]).get("ingested",0)))' "$email_json" 2>/dev/null || echo 0)"
    log "[EMAIL] IMAP email sync finished. New emails ingested: $ingested"
    echo "$ingested"
}

sync_gcal() {
    if [ "$DRY_RUN" = "1" ] || [ "$USE_LOCAL_MOCK" = "1" ]; then
        echo 0
        return 0
    fi

    if [ -z "${AIM_GCAL_TOKEN_FILE:-}" ] && [ -z "${AIM_GCAL_1_TOKEN_FILE:-}" ] && [ -z "${AIM_GOOGLE_ACCESS_TOKEN:-}" ]; then
        echo 0
        return 0
    fi

    if [ ! -f "${REPO_ROOT}/core/gcal_client.py" ]; then
        echo 0
        return 0
    fi

    log "[GCAL] Starting incremental Google Calendar sync (core/gcal_client.py sync)..."
    local gcal_json
    gcal_json="$(cd "$REPO_ROOT" && "$PYTHON_BIN" "core/gcal_client.py" sync --index-lancedb --json 2>> "$LOG_FILE" | tail -n 1 || echo '{"events_fetched": 0}')"
    local fetched
    fetched="$("$PYTHON_BIN" -c 'import json,sys; print(int(json.loads(sys.argv[1]).get("events_fetched",0)))' "$gcal_json" 2>/dev/null || echo 0)"
    log "[GCAL] Google Calendar sync finished. Events updated: $fetched"
    echo "$fetched"
}

sync_local_vaults() {
    if [ "$DRY_RUN" = "1" ] || [ "$USE_LOCAL_MOCK" = "1" ]; then
        echo 0
        return 0
    fi

    if [ -z "${AIM_LOCAL_VAULT_PATHS:-}" ] && [ -z "${AIM_LOCAL_CALENDAR_VAULTS:-}" ] && [ -z "${AIM_LOCAL_VAULT_1_PATH:-}" ]; then
        echo 0
        return 0
    fi

    if [ ! -f "${REPO_ROOT}/core/local_calendar_provider.py" ]; then
        echo 0
        return 0
    fi

    log "[LOCAL-VAULT] Starting local aim-md / Obsidian vault sync (core/local_calendar_provider.py sync)..."
    local lv_json
    lv_json="$(cd "$REPO_ROOT" && "$PYTHON_BIN" "core/local_calendar_provider.py" sync --index-lancedb --json 2>> "$LOG_FILE" | tail -n 1 || echo '{"events_synced": 0}')"
    local synced
    synced="$("$PYTHON_BIN" -c 'import json,sys; print(int(json.loads(sys.argv[1]).get("events_synced",0)))' "$lv_json" 2>/dev/null || echo 0)"
    log "[LOCAL-VAULT] Local vault sync finished. Events synced: $synced"
    echo "$synced"
}

consume_delta_pending() {
    local marker_file="${LOCAL_DELTA_INBOX_DIR}/.pending_pipeline.json"
    local lock_file="${LOCAL_DELTA_INBOX_DIR}/.pending_pipeline.lock"

    if [ ! -f "$marker_file" ]; then
        echo "0 0"
        return 0
    fi

    local clear_flag="1"
    if [ "$DRY_RUN" = "1" ] || [ "$RUN_PIPELINE" = "0" ]; then
        clear_flag="0"
    fi

    local counts
    counts="$("$PYTHON_BIN" -c '
import fcntl, json, os, sys
marker, lock_p, clear_s = sys.argv[1], sys.argv[2], sys.argv[3]
os.makedirs(os.path.dirname(marker), exist_ok=True)
with open(lock_p, "a+", encoding="utf-8") as lf:
    fcntl.flock(lf.fileno(), fcntl.LOCK_EX)
    try:
        sms_c, audio_c = 0, 0
        if os.path.isfile(marker):
            with open(marker, "r", encoding="utf-8") as mf:
                data = json.load(mf)
            sms_c = int(data.get("sms_records") or 0)
            audio_c = int(data.get("audio_files") or 0)
            if clear_s == "1" and (sms_c > 0 or audio_c > 0):
                data["sms_records"] = 0
                data["audio_files"] = 0
                data["bundles"] = 0
                tmp = marker + ".tmp"
                with open(tmp, "w", encoding="utf-8") as tf:
                    json.dump(data, tf, indent=2, sort_keys=True)
                    tf.flush()
                    os.fsync(tf.fileno())
                os.replace(tmp, marker)
        print(f"{sms_c} {audio_c}")
    finally:
        fcntl.flock(lf.fileno(), fcntl.LOCK_UN)
' "$marker_file" "$lock_file" "$clear_flag" 2>> "$LOG_FILE" || echo "0 0")"

    echo "$counts"
}

build_audio_pipeline_cmd() {
    local repo_root="$1"
    local py_bin="$2"
    local log_file="$3"
    cat <<EOF
cd '${repo_root}' && export PYTHONPATH='${repo_root}' && '${py_bin}' -u core/batch_ingest.py >> '${log_file}' 2>&1 && '${py_bin}' -u core/classify_calls.py >> '${log_file}' 2>&1 && { '${py_bin}' -u core/batch_diarize.py --supervised >> '${log_file}' 2>&1; diarize_rc=\$?; if [ "\$diarize_rc" -ne 0 ]; then echo "[\$(date '+%Y-%m-%d %H:%M:%S')] [WARN] batch_diarize.py exited with status \${diarize_rc}; continuing downstream refresh for completed transcripts..." >> '${log_file}'; fi; '${py_bin}' -u core/build_cartridge.py >> '${log_file}' 2>&1 || echo "[\$(date '+%Y-%m-%d %H:%M:%S')] [WARN] build_cartridge.py exited non-zero." >> '${log_file}'; '${py_bin}' -u core/ingest_sms.py >> '${log_file}' 2>&1 || echo "[\$(date '+%Y-%m-%d %H:%M:%S')] [WARN] ingest_sms.py exited non-zero." >> '${log_file}'; '${py_bin}' -u core/ingest_to_lancedb.py >> '${log_file}' 2>&1 || echo "[\$(date '+%Y-%m-%d %H:%M:%S')] [WARN] ingest_to_lancedb.py exited non-zero." >> '${log_file}'; }
EOF
}

trigger_downstream_pipelines() {
    local new_sms_count="$1"
    local new_audio_count="$2"
    local new_email_count="${3:-0}"
    local delta_sms_count="${4:-0}"
    local delta_audio_count="${5:-0}"

    if [ "$RUN_PIPELINE" = "0" ]; then
        log "[PIPELINE] Pipeline execution disabled (--no-pipeline)."
        return 0
    fi

    if [ "$DRY_RUN" = "1" ]; then
        log "[DRY-RUN] Pipeline execution skipped in dry-run mode."
        return 0
    fi

    # 1. SMS / Call Ingestion Trigger (Google Drive XMLs)
    if [ "$new_sms_count" -gt 0 ] || [ "$FORCE_PIPELINE" = "1" ]; then
        log "[PIPELINE] Triggering SMS/Call ingestion pipeline..."
        if [ -n "$OVERRIDE_SMS_INGEST_SCRIPT" ] && [ -f "$OVERRIDE_SMS_INGEST_SCRIPT" ]; then
            log "[PIPELINE] Running override script: $OVERRIDE_SMS_INGEST_SCRIPT"
            "$PYTHON_BIN" "$OVERRIDE_SMS_INGEST_SCRIPT" >> "$LOG_FILE" 2>&1 || {
                log "[ERROR] Override SMS ingest script failed."
            }
        elif [ -f "${REPO_ROOT}/core/ingest_sms.py" ]; then
            log "[PIPELINE] Running core/ingest_sms.py..."
            (cd "$REPO_ROOT" && "$PYTHON_BIN" "core/ingest_sms.py" >> "$LOG_FILE" 2>&1) || {
                log "[WARN] core/ingest_sms.py finished with warnings/errors (see $LOG_FILE)."
            }
        else
            log "[WARN] core/ingest_sms.py not found. Skipping SMS pipeline."
        fi
    fi

    # 1b. Shared Multimodal Translation, LanceDB Vectorization & Calendar Intelligence
    if [ -n "$OVERRIDE_DELTA_PIPELINE_SCRIPT" ] && [ -f "$OVERRIDE_DELTA_PIPELINE_SCRIPT" ]; then
        if [ "$delta_sms_count" -gt 0 ] || [ "$delta_audio_count" -gt 0 ]; then
            log "[PIPELINE] Running override delta pipeline script: $OVERRIDE_DELTA_PIPELINE_SCRIPT"
            "$PYTHON_BIN" "$OVERRIDE_DELTA_PIPELINE_SCRIPT" "$delta_sms_count" "$delta_audio_count" >> "$LOG_FILE" 2>&1 || {
                log "[ERROR] Override delta pipeline script failed."
            }
        fi
    elif ( [ -z "$OVERRIDE_SMS_INGEST_SCRIPT" ] ) && ( [ "$new_sms_count" -gt 0 ] || [ "$delta_sms_count" -gt 0 ] || [ "$new_email_count" -gt 0 ] || [ "$FORCE_PIPELINE" = "1" ] ); then
        if [ -f "${REPO_ROOT}/core/translate_media.py" ]; then
            log "[PIPELINE] Running core/translate_media.py (locomo-v2 visual translation)..."
            (cd "$REPO_ROOT" && "$PYTHON_BIN" "core/translate_media.py" --recent 7 --limit "${AIM_MEDIA_TRANSLATE_LIMIT:-20}" >> "$LOG_FILE" 2>&1) || {
                log "[WARN] core/translate_media.py finished with warnings/errors (see $LOG_FILE)."
            }
        fi
        if [ -f "${REPO_ROOT}/core/ingest_to_lancedb.py" ]; then
            log "[PIPELINE] Running core/ingest_to_lancedb.py (LanceDB vector injection)..."
            (cd "$REPO_ROOT" && "$PYTHON_BIN" "core/ingest_to_lancedb.py" >> "$LOG_FILE" 2>&1) || {
                log "[WARN] core/ingest_to_lancedb.py finished with warnings/errors (see $LOG_FILE)."
            }
        fi
        if [ -f "${REPO_ROOT}/core/calendar_sync.py" ]; then
            log "[PIPELINE] Running core/calendar_sync.py (Dossiers, Appointments & Calendar Sync)..."
            (cd "$REPO_ROOT" && "$PYTHON_BIN" "core/calendar_sync.py" --recent 3 >> "$LOG_FILE" 2>&1) || {
                log "[WARN] core/calendar_sync.py finished with warnings/errors (see $LOG_FILE)."
            }
        fi
        # 1c. Composable Named Clusters (each cluster gets its own LanceDB namespace + Calendar)
        if [ -d "${REPO_ROOT}/conversations/clusters" ]; then
            for cluster_dir in "${REPO_ROOT}/conversations/clusters"/*; do
                [ -d "${cluster_dir}/daily_notes" ] || continue
                local cluster_name
                cluster_name="$(basename "$cluster_dir")"
                if [ -f "${REPO_ROOT}/core/ingest_to_lancedb.py" ]; then
                    log "[PIPELINE] Indexing cluster '${cluster_name}' into LanceDB (namespace cluster:${cluster_name})..."
                    (cd "$REPO_ROOT" && "$PYTHON_BIN" "core/ingest_to_lancedb.py" \
                        --input-dir "${cluster_dir}/daily_notes" \
                        --namespace "cluster:${cluster_name}" >> "$LOG_FILE" 2>&1) || {
                        log "[WARN] LanceDB indexing for cluster '${cluster_name}' finished with warnings/errors."
                    }
                fi
                if [ -f "${REPO_ROOT}/core/calendar_sync.py" ]; then
                    log "[PIPELINE] Running calendar_sync.py for cluster '${cluster_name}'..."
                    (cd "$REPO_ROOT" && "$PYTHON_BIN" "core/calendar_sync.py" \
                        --notes-dir "${cluster_dir}/daily_notes" \
                        --calendar-dir "${cluster_dir}/calendar" \
                        --state-file "${cluster_dir}/calendar/.calendar_state.json" \
                        --recent 3 >> "$LOG_FILE" 2>&1) || {
                        log "[WARN] calendar_sync.py for cluster '${cluster_name}' finished with warnings/errors."
                    }
                fi
            done
        fi
    fi

    # 2. Full Audio Ingestion, Classification, Diarization & Cartridge Pipeline Trigger
    local total_new_audio=$(( new_audio_count + delta_audio_count ))
    if [ "$total_new_audio" -gt 0 ] || [ "$FORCE_PIPELINE" = "1" ]; then
        if [ "$RUN_DIARIZE" = "1" ] && [ -f "${REPO_ROOT}/core/batch_diarize.py" ]; then
            log "[PIPELINE] New audio files detected (+${total_new_audio}). Launching full detached audio pipeline session 'aim_diarize' via tmux..."
            if command -v tmux >/dev/null 2>&1; then
                if tmux has-session -t aim_diarize 2>/dev/null; then
                    log "[INFO] Tmux session 'aim_diarize' is already running. Not launching a duplicate."
                else
                    local audio_cmd
                    audio_cmd="$(build_audio_pipeline_cmd "$REPO_ROOT" "$PYTHON_BIN" "$LOG_FILE")"
                    tmux new-session -d -s aim_diarize "$audio_cmd"
                    log "[SUCCESS] Tmux session 'aim_diarize' (batch_ingest -> classify_calls -> batch_diarize -> build_cartridge -> ingest_sms -> ingest_to_lancedb) spawned in detached background."
                fi
            else
                log "[WARN] Tmux not installed; cannot launch detached audio diarization safely."
            fi
        else
            log "[PIPELINE] New audio files acquired (+${total_new_audio}). (Run with --run-diarize to auto-spawn full audio pipeline)."
        fi
    fi
}

run_cycle() {
    log "=================================================================="
    log "A.I.M. Background Sync Cycle Started"
    log "=================================================================="

    local new_sms=0
    local new_audio=0

    # Sync primary SMS XML source
    local sms_diff1
    sms_diff1="$(sync_source "$GDRIVE_SMS_PATH" "$LOCAL_SMS_DIR" "SMS/Texts" | tail -n 1)"
    new_sms=$(( new_sms + sms_diff1 ))

    # Sync secondary Ad-Free SMS source (if configured and distinct)
    if [ "$GDRIVE_ADFREE_SMS_PATH" != "$GDRIVE_SMS_PATH" ]; then
        local sms_diff2
        sms_diff2="$(sync_source "$GDRIVE_ADFREE_SMS_PATH" "$LOCAL_SMS_DIR" "Ad-Free SMS Backups" | tail -n 1)"
        new_sms=$(( new_sms + sms_diff2 ))
    fi

    # Sync Audio source
    local audio_diff
    audio_diff="$(sync_source "$GDRIVE_AUDIO_PATH" "$LOCAL_AUDIO_DIR" "Audio/TalkerACR" | tail -n 1)"
    new_audio=$(( new_audio + audio_diff ))

    # Consume locally received HTTP/Tailscale Delta Sync v1 prod bundles (if any)
    local delta_sms=0
    local delta_audio=0
    local delta_pair
    delta_pair="$(consume_delta_pending | tail -n 1)"
    read -r delta_sms delta_audio <<< "${delta_pair:-0 0}"
    if [ "${delta_sms:-0}" -gt 0 ] || [ "${delta_audio:-0}" -gt 0 ]; then
        log "[DELTA] Consumed pending prod delta sync activity: +${delta_sms} XML records, +${delta_audio} TalkerACR audio files."
    fi

    # Sync Email IMAP sources (if configured in .env)
    local new_emails=0
    local email_diff
    email_diff="$(sync_emails | tail -n 1)"
    new_emails=$(( new_emails + email_diff ))

    # Sync Google Calendar sources (if configured in .env)
    local new_gcal=0
    local gcal_diff
    gcal_diff="$(sync_gcal | tail -n 1)"
    new_gcal=$(( new_gcal + gcal_diff ))

    # Sync Local aim-md / Obsidian Calendar Vaults (if configured in .env, Issue #70)
    local new_local_vault=0
    local local_vault_diff
    local_vault_diff="$(sync_local_vaults | tail -n 1)"
    new_local_vault=$(( new_local_vault + local_vault_diff ))

    # Trigger downstream pipelines if new data was detected
    trigger_downstream_pipelines "$new_sms" "$new_audio" "$(( new_emails + new_gcal ))" "${delta_sms:-0}" "${delta_audio:-0}"

    log "[CYCLE COMPLETE] Sync summary: SMS files: +$new_sms | Audio files: +$new_audio | Delta: +${delta_sms:-0} recs / +${delta_audio:-0} audio | Emails: +$new_emails | GCal: +$new_gcal | LocalVault: +$new_local_vault"
}

# ------------------------------------------------------------------------------
# 5. Service Installation & Helper Commands
# ------------------------------------------------------------------------------
install_systemd() {
    echo "=== Installing A.I.M. Systemd User Service and Timer ==="
    local target_root="$REPO_ROOT"
    local git_common
    git_common="$(git -C "$REPO_ROOT" rev-parse --git-common-dir 2>/dev/null || true)"
    if [ -n "$git_common" ]; then
        target_root="$(cd "$(dirname "$git_common")" && pwd)"
    fi

    local user_systemd_dir="$HOME/.config/systemd/user"
    mkdir -p "$user_systemd_dir"

    local service_dest="$user_systemd_dir/aim-sync.service"
    local timer_dest="$user_systemd_dir/aim-sync.timer"

    cat <<EOF > "$service_dest"
[Unit]
Description=A.I.M. Calendar Background Sync Service
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
WorkingDirectory=$target_root
ExecStart=/bin/bash $target_root/core/sync_daemon.sh --once --run-diarize
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=default.target
EOF

    cat <<EOF > "$timer_dest"
[Unit]
Description=A.I.M. Calendar Periodic Background Sync Timer
ConditionPathExists=$target_root/core/sync_daemon.sh

[Timer]
OnBootSec=2min
OnUnitActiveSec=15min
AccuracySec=1min
Persistent=true

[Install]
WantedBy=timers.target
EOF

    echo "[*] Units created at:"
    echo "    $service_dest"
    echo "    $timer_dest"

    if command -v systemctl >/dev/null 2>&1; then
        echo "[*] Reloading systemd user daemon..."
        systemctl --user daemon-reload
        echo "[*] Enabling and starting aim-sync.timer..."
        systemctl --user enable --now aim-sync.timer
        echo "[SUCCESS] aim-sync.timer is active!"
        systemctl --user status aim-sync.timer --no-pager || true
    else
        echo "[WARN] systemctl command not found. Units installed but not enabled."
    fi
}

install_cron() {
    echo "=== A.I.M. Sync Daemon Crontab Configuration ==="
    local target_root="$REPO_ROOT"
    local git_common
    git_common="$(git -C "$REPO_ROOT" rev-parse --git-common-dir 2>/dev/null || true)"
    if [ -n "$git_common" ]; then
        target_root="$(cd "$(dirname "$git_common")" && pwd)"
    fi

    local cron_line="*/15 * * * * /bin/bash $target_root/core/sync_daemon.sh --once >> $target_root/sync_daemon.log 2>&1"
    echo ""
    echo "To run every 15 minutes via cron, add the following line to 'crontab -e':"
    echo ""
    echo "$cron_line"
    echo ""
}

show_status() {
    echo "=== A.I.M. Sync Daemon Status ==="
    if [ -f "$LOCK_FILE" ]; then
        local pid
        pid="$(cat "$LOCK_FILE" 2>/dev/null || echo "unknown")"
        if kill -0 "$pid" 2>/dev/null; then
            echo "Status: RUNNING (PID: $pid)"
        else
            echo "Status: STALE LOCK (PID: $pid not running)"
        fi
    else
        echo "Status: IDLE (No active sync process running)"
    fi

    if command -v systemctl >/dev/null 2>&1; then
        echo ""
        echo "--- Systemd Timer Status ---"
        systemctl --user status aim-sync.timer --no-pager 2>/dev/null || echo "Timer not installed or not running."
    fi

    if [ -f "$LOG_FILE" ]; then
        echo ""
        echo "--- Recent Log Entries ($LOG_FILE) ---"
        tail -n 15 "$LOG_FILE"
    fi
}

show_help() {
    cat <<EOF
Usage: core/sync_daemon.sh [OPTIONS]

A.I.M. Calendar Background Sync Daemon. Synchronizes Google Drive communication
records (Audio and SMS) to the local repository and triggers incremental ingestion.

Options:
  --once               Run a single sync cycle and exit (Default, ideal for cron/systemd).
  --loop [SECONDS]     Run continuously in a loop, sleeping SECONDS between cycles (default 300s).
  --dry-run            Simulate rclone sync without making local changes or running pipelines.
  --no-pipeline        Perform rclone sync only; do not trigger downstream ingestion scripts.
  --force-pipeline     Trigger downstream ingestion even if no new files were acquired.
  --run-diarize        Automatically launch detached Pyannote/Whisper diarization if audio is synced.
  --install-systemd    Install and activate the systemd user service and timer (aim-sync.timer).
  --install-cron       Show the recommended crontab entry for scheduled execution.
  --status             Show daemon lock status, systemd timer status, and recent logs.
  -h, --help           Show this help documentation.

Environment Variables:
  GDRIVE_REMOTE            rclone remote prefix (default: gdrive:)
  GDRIVE_AUDIO_PATH        Remote audio path (default: gdrive:TalkerACR/All)
  GDRIVE_SMS_PATH          Remote SMS path (default: gdrive:SMS_Backups)
  GDRIVE_ADFREE_SMS_PATH   Secondary SMS path (default: gdrive:Ad-Free SMS Backups)
  LOCAL_AUDIO_DIR          Destination for audio (default: TalkerACR/All)
  LOCAL_SMS_DIR            Destination for texts (default: conversations/sms_raw)
  LOG_FILE                 Path to log file (default: sync_daemon.log)
  LOCK_FILE                Path to lockfile (default: /tmp/aim_sync_daemon.lock)

EOF
}

# ------------------------------------------------------------------------------
# 6. Command Line Argument Parser
# ------------------------------------------------------------------------------
while [ $# -gt 0 ]; do
    case "$1" in
        --once)
            MODE="once"
            shift
            ;;
        --loop)
            MODE="loop"
            if [ $# -gt 1 ] && [[ "$2" =~ ^[0-9]+$ ]]; then
                LOOP_INTERVAL="$2"
                shift 2
            else
                shift
            fi
            ;;
        --dry-run)
            DRY_RUN=1
            shift
            ;;
        --no-pipeline)
            RUN_PIPELINE=0
            shift
            ;;
        --force-pipeline)
            FORCE_PIPELINE=1
            shift
            ;;
        --run-diarize)
            RUN_DIARIZE=1
            shift
            ;;
        --install-systemd)
            install_systemd
            exit 0
            ;;
        --install-cron)
            install_cron
            exit 0
            ;;
        --status)
            show_status
            exit 0
            ;;
        -h|--help)
            show_help
            exit 0
            ;;
        *)
            echo "Unknown argument: $1"
            show_help
            exit 1
            ;;
    esac
done

# ------------------------------------------------------------------------------
# 7. Main Execution Flow
# ------------------------------------------------------------------------------
acquire_lock

if [ "$MODE" = "once" ]; then
    run_cycle
elif [ "$MODE" = "loop" ]; then
    log "[DAEMON] Entering continuous loop mode (Interval: ${LOOP_INTERVAL}s). Press Ctrl+C to stop."
    while true; do
        run_cycle
        log "[DAEMON] Sleeping for ${LOOP_INTERVAL}s until next sync cycle..."
        sleep "$LOOP_INTERVAL"
    done
fi
