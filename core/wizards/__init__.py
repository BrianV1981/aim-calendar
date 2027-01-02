#!/usr/bin/env python3
"""
A.I.M. Calendar — Modular Onboarding Wizard Registry (Issue #29)

Add future onboarding avenues (e.g., `mobile`, `calendar`, `llm`, `obsidian`) by
creating a `WizardModule` subclass under `core/wizards/` and registering it here.
"""

from typing import Dict, List, Optional

from core.wizards.base import WizardModule
from core.wizards.email_wizard import EmailWizard
from core.wizards.gcal_wizard import GCalWizard
from core.wizards.local_vault_wizard import LocalVaultWizard

_REGISTRY: Dict[str, WizardModule] = {}


def register_wizard(module: WizardModule) -> None:
    if not module.id:
        raise ValueError("WizardModule must define a non-empty `id`.")
    _REGISTRY[module.id] = module


def list_wizards() -> List[WizardModule]:
    return list(_REGISTRY.values())


def get_wizard(module_id: str) -> Optional[WizardModule]:
    return _REGISTRY.get(module_id.strip().lower())


# Built-in Module #1: Harness-Agnostic Email (IMAP & Raw .eml Vault)
register_wizard(EmailWizard())
# Built-in Module #2: Bi-Directional Google Calendar (History Sync + Scheduling)
register_wizard(GCalWizard())
# Built-in Module #3: Optional Local-First aim-md / Obsidian Calendar Provider (#70)
register_wizard(LocalVaultWizard())
