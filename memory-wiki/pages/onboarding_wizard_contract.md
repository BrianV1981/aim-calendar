# Modular Onboarding Wizard & JSON Plugin Contract v1

> **Shipped:** Issue #29 (`3187170`, `659cdbe`, 2026-12-27)
> **Code:** `core/onboard.py`, `core/wizards/base.py`, `core/wizards/env_store.py`, `core/wizards/email_wizard.py`, `core/wizards/oauth_flow.py`, `docs/ONBOARDING_WIZARD_CONTRACT.md`

## Architectural Purpose (Zero UI Sprawl, Zero Monolith)
Rather than building separate throwaway web UIs across every A.I.M. repository—or creating one giant monolithic setup app that hardcodes every tool's internals—each A.I.M. tool owns its own lightweight, **CLI-first** modular wizard (`core/onboard.py`) while speaking one standardized **JSON Plugin Contract (`v1.0`)**:

*   `python3 core/onboard.py --schema --json` — declares tool metadata, protocol commands, presets, field definitions (`secret: true` for credentials), actions, and live non-secret status.
*   `python3 core/onboard.py --status --json` — returns live status across registered wizard modules and read-only avenues.
*   `python3 core/onboard.py <module> --test --json` (payload via `stdin`) — runs live verification without mutating `.env`.
*   `python3 core/onboard.py <module> --apply --json` (payload via `stdin`) — applies configuration mutations atomically (`chmod 0600`) without echoing plaintext secrets.

Any future unified A.I.M. Control Center / Hub UI (such as `aim-connect`) can dynamically discover registered tools, render onboarding screens from `--schema --json`, and pipe user submissions over `stdin` back into each tool's CLI.

## Module #1: Email IMAP & Browser-Popup OAuth 2.0 (`email`)
1.  **Atomic `.env` Store (`core/wizards/env_store.py`):** Preserves existing comments and unrelated keys, enforces POSIX `0600` permissions via temp-file `fchmod` + `fsync` + `os.replace`, masks secrets in display views, and manages indexed `AIM_IMAP_<N>_*` (`1..20`) plus legacy single `AIM_IMAP_*` slots.
2.  **1-Click Browser-Popup Google OAuth 2.0 (`core/wizards/oauth_flow.py`):**
    *   Zero external pip dependencies (pure Python stdlib).
    *   Auto-discovers Google Desktop OAuth credentials (`.env` `AIM_GOOGLE_CLIENT_ID`, `AIM_GOOGLE_OAUTH_CREDENTIALS_FILE`, `./credentials.json`, `~/.config/aim-calendar/credentials.json`, `~/.config/aim-google/credentials.json`).
    *   Launches native Windows 11 browser directly from WSL2 via PowerShell `Start-Process` (avoiding `cmd.exe` `&` escaping bugs), with `webbrowser.open` fallback on Linux/macOS/Windows.
    *   Captures callback on ephemeral `http://127.0.0.1:<port>/callback` with RFC 7636 PKCE (`S256`) and CSRF `state` verification, requests `https://mail.google.com/` + `userinfo.email` with `access_type=offline&prompt=consent`, stores per-account tokens atomically (`chmod 0600`) inside gitignored `conversations/.oauth_tokens/`, and transparently refreshes expired access tokens during `core/ingest_email.py` SASL `XOAUTH2` polling.
3.  **Multi-Provider Presets & Fallback:** Supports Gmail/Google Workspace (Browser OAuth or 16-char App Password with automatic space stripping), Bluehost/cPanel (auto-infers `mail.<domain>:993`), Outlook/Microsoft 365, iCloud, Fastmail, and Custom RFC-3501 IMAP-over-TLS servers, plus live folder probing, verbatim `.eml` vault toggle (`AIM_EMAIL_ARCHIVE_RAW=1`), and safe `--dry-run` preview.

## Planned Future Modules & Roadmap
*   **Planned Modules:** `mobile` (Delta Sync v1 token/URL/QR export), `calendar` (`.ics` / Google Calendar OAuth), `llm` (Ollama / Gemini probe), `obsidian` (vault setup).
*   **Multi-Person / Unified Team Calendar (Future Tangent):** Operator plans to later extend the `device_id`-isolated architecture (`dev-phone` preserved intact for Operator's personal S23) so multiple individuals/phones can maintain isolated personal calendars while opting into a shared unified team calendar for cross-team LLM scheduling.
