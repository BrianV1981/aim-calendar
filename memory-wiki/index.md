# Project Wiki Index

Welcome to the **A.I.M. Calendar** Knowledge Base. This repository manages the lifecycle of processing, diarizing, transcribing, visually translating, and semantically indexing thousands of personal phone calls, SMS/MMS logs, and calendar events into a zero-touch, chronological Enterprise Exocortex timeline.

## Core Concepts
*   [Pipeline Architecture](pages/architecture.md) - The 7-phase strategy for audio classification, diarization, SMS/MMS streaming ingestion, LanceDB RAG, background cloud sync, Obsidian UI, and calendar synchronization.
*   [Multimodal MMS Translation Pipeline](pages/mms_multimodal_translation.md) - Hybrid/offline `locomo-v2` vision translation (`core/llm_provider.py` + `core/translate_media.py`), `.visual_translation_cache.json`, and `> [Visual Context: ...]` injection.
*   [Calendar Intelligence & Cloud Synchronization](pages/calendar_intelligence_sync.md) - Dual-track Retrospective Daily Dossiers (`A.I.M. Activity Log`) and Prospective Appointments (`A.I.M. Appointments`), `.ics` export, and deterministic Google Calendar API v3 upsert (`core/calendar_sync.py`).
*   [Obsidian Calendar UI & Vault Integration](pages/obsidian_calendar_integration.md) - Turnkey vault architecture, Calendar community plugin preconfiguration, and daily notes frontmatter tag standards.
*   [Modular Onboarding Wizard & JSON Plugin Contract v1](pages/onboarding_wizard_contract.md) - CLI-first modular wizard (`core/onboard.py`), declarative JSON plugin contract for unified A.I.M. Hub UIs, atomic `0600` `.env` store, Email IMAP presets, and browser-popup Google OAuth 2.0 (PKCE + SASL `XOAUTH2`).
*   [Option B Composable Clusters, Bi-Directional Google Calendar & Standalone Web UI](pages/standalone_ui_and_gcal_clusters.md) - Atomic per-mailbox vaults, composable clusters, LanceDB namespaces, multi-account Google Calendar `syncToken` history + CRUD/reminders CLI, 9-tool Scoped MCP (`:8767`), inline call audio/transcript player, and the unified SaaS Web UI / Mobile PWA / AI Office Manager & Focus Queue (`core/web_ui.py`, `core/analyst_engine.py`, `core/reminder_engine.py`, `aim-plugin.json`).
*   [Antigravity UI & Media Guidelines](pages/antigravity_ui_guidelines.md) - Rules for sharing and rendering playable audio files in the Windows 11/Android UI.

## Data Processing Runbooks
*   [Storage Topology & Incremental Diff Sync Strategy](pages/storage_topology_and_sync_strategy.md) - Codifies the 3-tier Cold Backup vs. Cloud Dropzone vs. Active Workspace split, Android's 2,000-call rolling cap, and the 7-day rolling diff strategy for zero-deletion handsets.
*   [LanceDB Cartridge Generation](pages/lancedb_cartridge.md) - Explains how audio transcripts and Daily Notes are chunked, embedded, and compacted without disk bloat, plus WSL2 mirrored Windows 11 Ollama diagnostics and outage backfill runbooks.
*   [Community & Open Source Migration](pages/community_migration.md) - Guidelines on environment variables (`AIM_MEMORY_PATH`, `.env`), backup pruning, and repository decoupling for external collaborators.
