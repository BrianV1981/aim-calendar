# A.I.M. Modular Tool Registry

This document serves as the external registry for the mechanical tools available to the Operator and Agents via the `aim` (Antigravity) CLI.

## 1. GitOps & Lifecycle Tools
* **`aim bug <title>`**: Opens a GitHub issue to track a bug. Use `--context`, `--failure`, and `--intent` for headless agent submissions.
* **`aim fix <id>`**: Checks out a dedicated Git worktree branch (`fix/issue-<id>`) to surgically fix an issue without polluting the main directory.
* **`aim push <message>`**: Pushes your current isolated branch to the remote repository and generates a Pull Request.
* **`aim promote`**: Archives the current `main` branch, safely merges the active dev branch, and prunes the local workspace.
* **`aim prune-remote`**: Garbage collects stale `archive-fix/*` and `fix/issue-*` remote branches.

## 1b. GitHub Projects (Kanban board SoT)
Shared board for multi-agent orchestration. Requires `gh` with **project** scope (`gh auth refresh -s project,read:project`).

Config (env or `CONFIG.json` → `settings.github_projects`):
* `AIM_PROJECTS_OWNER` (default `@me`)
* `AIM_PROJECTS_NUMBER` (e.g. `5`)
* `AIM_PROJECTS_STATUS_FIELD` (default `Status`)
* `AIM_PROJECTS_REPO` (e.g. `BrianV1981/aim-calendar` — used to auto-add issues onto the board)

Commands:
* **`aim projects doctor`**: Validate gh auth/scopes and project config.
* **`aim projects list`**: List Projects for the owner.
* **`aim projects fields`**: Show Status field options (exact column names).
* **`aim projects board`**: Print kanban snapshot grouped by Status.
* **`aim projects board --status "In Progress"`**: Filter one column.
* **`aim projects board --json`**: Machine-readable for agents.
* **`aim projects in-progress <n>`** / **`ready`** / **`todo`** / **`blocked`** / **`done <n>`**: Move issue Status (aliases map to board options).
* **`aim projects set <n> "In Progress"`**: Set exact/alias Status.
* **`aim projects view <n>`**: Board row + `gh issue view`.

Agent protocol: read board → claim with `in-progress` → work via `aim fix` → `done` when PR ships.

## 2. Memory & Intelligence (Hybrid RAG)
* **`aim search "<query>"`**: Executes a LanceDB Hybrid Search (BM25 + Semantic) against the Engram DB and local markdown wikis.
* **`aim map`**: Prints a lightweight "Knowledge Map" of all currently loaded documentation titles.
* **`aim audit`**: Synthesizes a strategic overarching summary from the noise-reduced session history databases.

## 3. Operations & Sandboxing
* **`aim doctor`**: Validates the host environment, checking for correct Python versions and LanceDB dependencies.
* **`aim reincarnate`**: Triggers the Reincarnation Protocol to handoff context securely to a new agent session.
* **`aim delegate`**: Spawns parallel sub-agents (the RLM pattern) to execute multi-file analysis simultaneously.

## 4. Data Ingestion & Daemons
* **`core/sync_daemon.sh`**: Automates Google Drive communication synchronization (`rclone copy`) for TalkerACR audio and SMS backups (`sms_raw/`). Detects new files and incrementally triggers downstream ingestion pipelines (`core/ingest_sms.py`, `core/batch_diarize.py`).
  - Flag `--once`: Executes a single sync-and-trigger cycle (default, ideal for cron/systemd).
  - Flag `--loop [interval]`: Runs daemon continuously in a loop.
  - Flag `--dry-run`: Simulates rclone sync without mutating disk or running pipelines.
  - Flag `--install-systemd`: Installs and activates systemd user timer (`aim-sync.timer`) running every 15 minutes.
  - Flag `--install-cron`: Outputs the crontab configuration line.
  - Flag `--status`: Inspects active lockfile, systemd timer status, and recent log entries.
* **`core/ingest_to_lancedb.py`**: Ingests chronological Daily Notes (`conversations/daily_notes/YYYY-MM-DD.md`) into `talker_cartridge.lance` table `fragments` (`type: "daily_note"`).
  - Flags: `--limit <n>`, `--recent <n>`, `--file <path>`, `--dry-run`, `--force`, `--batch-size <n>`.
  - Temporal Sliding Window Chunker: Anchors each chunk with `[Date: YYYY-MM-DD]` and groups multi-line entries (calls, texts, rich media markdown references).
  - Idempotent Vector Injection: Queries existing `session_id`s in LanceDB before embedding to avoid redundant processing.
  - Full-Text & Vector Search: Generates 768-dim `nomic-embed-text` vectors, performs table optimization, and builds FTS index on `content`.

## 5. UI & Obsidian Vault Integration
* **`core/obsidian_vault.py`**: Initializes formal Obsidian Vault structures (`.obsidian/`) and ensures chronological Daily Notes contain YAML frontmatter tags for native Obsidian Calendar timeline rendering.
  - Flags: `--vault-dir <path>`, `--daily-notes-dir <path>`, `--media-dir <path>`, `--migrate-tags`, `--dry-run`, `--no-plugin`.
  - Installs Liam Cain's official Calendar community plugin (`manifest.json`, `data.json`, `main.js`) preconfigured with week starting on Sunday and 250 words per dot.
  - Configures `core-plugins.json`, `daily-notes.json`, and `app.json` (pointing attachments to `media/` and daily notes to `daily_notes/`).
  - Idempotently scans and migrates existing Daily Notes frontmatter with tags: `[daily-note, calendar, timeline, exocortex]`.


