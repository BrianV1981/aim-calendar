# A.I.M. Onboarding Wizard Plugin Contract (`v1.0`)

> **Goal:** Eliminate both **UI sprawl** (a dozen throwaway localhost web apps across repos) and **monolithic onboarding** (one tightly coupled setup app that hardcodes every tool's internals).

Each A.I.M. repository owns its own lightweight, **CLI-first** modular wizard (`core/onboard.py` + `core/wizards/`) while exposing one tiny, standardized **JSON plugin contract**. Any unified A.I.M. ecosystem Hub UI (such as `aim-connect` or an A.I.M. Control Center) can dynamically discover registered tools, render onboarding screens from `--schema --json`, and pipe user input over `stdin` back into each tool's `--test` and `--apply` commands.

---

## 1. Architecture Overview

```text
+---------------------------------------------------------------+
| Optional Unified A.I.M. Hub UI (e.g. aim-connect, future)     |
|  - Discovers local A.I.M. tools                               |
|  - Calls `--schema --json` & `--status --json`                |
|  - Renders presets/fields dynamically                         |
|  - Pipes secrets via stdin JSON to `--test` and `--apply`     |
+------------------------------+--------------------------------+
                               | stdin/stdout JSON (no secrets in argv)
         +---------------------+---------------------+
         v                                           v
+-----------------------+                   +-----------------------+
| aim-calendar          |                   | Other A.I.M. Tool     |
| core/onboard.py       |                   | core/onboard.py       |
|  ├── email (Module 1) |                   |  └── <module>         |
|  ├── mobile (planned) |                   +-----------------------+
|  └── calendar (plan.) |
+-----------+-----------+
            | atomic 0600 write
            v
        local .env
```

---

## 2. Standard CLI & JSON Protocol (`v1.0`)

Every compliant A.I.M. tool exposes four headless JSON commands alongside its interactive CLI:

| Command | Transport | Purpose |
|---|---|---|
| `python3 core/onboard.py --schema --json` | `stdout` JSON | Declares tool metadata, protocol commands, and all wizard modules (presets, actions, fields, live status). |
| `python3 core/onboard.py --status --json` | `stdout` JSON | Returns non-secret live status for all registered modules and read-only avenues. |
| `python3 core/onboard.py <module> --test --json` | `stdin` JSON → `stdout` JSON | Runs live validation/connectivity checks without mutating `.env`. Exit `0` = pass, `1` = failed check, `2` = bad input/module. |
| `python3 core/onboard.py <module> --apply --json` | `stdin` JSON → `stdout` JSON | Applies a configuration mutation (`add`, `update`, `remove`, etc.) atomically to `.env` (`chmod 0600`). |

### Security Invariants
1. **No Secrets in `argv`:** Passwords, tokens, and API keys MUST be passed via `stdin` JSON (headless) or `getpass` (interactive), never as CLI flags.
2. **No Secrets in `stdout`:** `--schema`, `--status`, `--test`, and `--apply` MUST NEVER echo plaintext secrets (only boolean `has_password` and masked tails like `••••••••mnop`).
3. **Owner-Only Atomic Storage:** `.env` updates use temp-file write + `fchmod(0600)` + `fsync` + `os.replace`, preserving existing comments and unrelated keys.

---

## 3. Module #1: `email` (IMAP & Raw `.eml` Vault)

Implemented in `core/wizards/email_wizard.py` and consumed natively by `core/ingest_email.py` and `core/sync_daemon.sh`.

### Built-In Provider Presets
- `gmail` — Gmail / Google Workspace (`imap.gmail.com:993`, **1-click Browser OAuth 2.0 PKCE + IMAP `XOAUTH2`** OR 16-char Google App Password with space stripping)
- `bluehost` — Bluehost / cPanel Domain Mail (auto-infers `mail.<domain>:993` from email address)
- `outlook` — Outlook / Microsoft 365 (`outlook.office365.com:993`)
- `icloud` — iCloud Mail (`imap.mail.me.com:993`, strips spaces)
- `fastmail` — Fastmail (`imap.fastmail.com:993`, strips spaces)
- `custom` — Any RFC-3501 IMAP-over-TLS server

### Browser-Popup OAuth 2.0 (`XOAUTH2`) Architecture
- Auto-discovers Google Desktop OAuth credentials from `.env` (`AIM_GOOGLE_CLIENT_ID`), `AIM_GOOGLE_OAUTH_CREDENTIALS_FILE`, `./credentials.json`, `~/.config/aim-calendar/credentials.json`, or `~/.config/aim-google/credentials.json`.
- Launches the native OS browser (WSL2 → Windows 11 PowerShell `Start-Process`, plus macOS/Linux/Windows fallback), captures the `http://127.0.0.1:<port>/callback` redirect with PKCE `S256` and CSRF `state` validation, stores per-account tokens atomically (`chmod 0600`) under gitignored `conversations/.oauth_tokens/`, and transparently refreshes expired tokens during `core/ingest_email.py` IMAP `XOAUTH2` syncs.

### Supported `--apply` Actions (`stdin` JSON)
- `oauth_browser`: `{"action": "oauth_browser", "user": "optional-login-hint@gmail.com", "archive_raw": true, "verify": true}`
- `add`: `{"action": "add", "preset": "gmail", "name": "work_primary", "user": "...", "password": "...", "archive_raw": true, "verify": true}`
- `update`: `{"action": "update", "slot": 1, "name": "...", "folders": ["INBOX", "[Gmail]/Sent Mail"]}` (preserves existing password/token when omitted)
- `remove`: `{"action": "remove", "slot": 1}`
- `set_archive_raw`: `{"action": "set_archive_raw", "archive_raw": true}`
- `dry_run`: `{"action": "dry_run", "max_messages": 10}`

---

## 4. Adding Future Modules to `aim-calendar`

1. Subclass `WizardModule` (`core/wizards/base.py`) in `core/wizards/<module>_wizard.py` (e.g., `mobile_wizard.py`, `calendar_wizard.py`, `llm_wizard.py`, `obsidian_wizard.py`).
2. Implement `status()`, `schema()`, `test()`, `apply()`, and `run_interactive()`.
3. Call `register_wizard(MyWizard())` in `core/wizards/__init__.py`.
4. Both the interactive hub (`core/onboard.py`) and `--schema --json` / `--status --json` expose the new module automatically.
