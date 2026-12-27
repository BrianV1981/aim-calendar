#!/usr/bin/env python3
"""
A.I.M. Onboarding Wizard Plugin Contract v1 (Issue #29)

Defines the base `WizardModule` interface and declarative JSON schema envelope so
each A.I.M. tool owns its own lightweight, CLI-first onboarding modules while any
future unified A.I.M. ecosystem Hub UI (e.g., `aim-connect`) can dynamically discover,
render, test, and apply modules with zero cross-repo code coupling.
"""

from abc import ABC, abstractmethod
from typing import Dict, List, Optional

from core.wizards.env_store import EnvStore

WIZARD_CONTRACT_NAME = "aim-onboarding-wizard"
WIZARD_CONTRACT_VERSION = "1.0"


class WizardModule(ABC):
    """Base contract for pluggable A.I.M. onboarding wizard modules."""

    id: str = ""
    title: str = ""
    description: str = ""
    category: str = "general"

    @abstractmethod
    def status(self, env_store: EnvStore) -> Dict[str, object]:
        """Returns non-secret live status (`configured`, `state`, `summary`, `details`)."""

    @abstractmethod
    def schema(self, env_store: EnvStore) -> Dict[str, object]:
        """Returns declarative UI/CLI schema (presets, actions, fields, and live status)."""

    @abstractmethod
    def test(self, payload: Dict[str, object], env_store: EnvStore) -> Dict[str, object]:
        """Validates configuration / connectivity live without mutating `.env`."""

    @abstractmethod
    def apply(self, payload: Dict[str, object], env_store: EnvStore) -> Dict[str, object]:
        """Applies a configuration action atomically to `.env` and returns non-secret result."""

    @abstractmethod
    def run_interactive(
        self,
        env_store: EnvStore,
        *,
        input_fn=None,
        getpass_fn=None,
        output_fn=None,
    ) -> int:
        """Runs the interactive terminal onboarding flow for this module."""


def build_tool_schema(
    *,
    tool_id: str,
    tool_name: str,
    entrypoint: str,
    modules: List[WizardModule],
    env_store: EnvStore,
    module_filter: Optional[str] = None,
) -> Dict[str, object]:
    """Builds the standardized A.I.M. Onboarding Wizard Contract v1 JSON envelope."""
    selected = [m for m in modules if not module_filter or m.id == module_filter]
    return {
        "contract": WIZARD_CONTRACT_NAME,
        "contract_version": WIZARD_CONTRACT_VERSION,
        "tool": {
            "id": tool_id,
            "name": tool_name,
            "entrypoint": entrypoint,
            "protocol": {
                "schema_cmd": f"python3 {entrypoint} --schema --json",
                "status_cmd": f"python3 {entrypoint} --status --json",
                "test_cmd": f"python3 {entrypoint} <module_id> --test --json",
                "apply_cmd": f"python3 {entrypoint} <module_id> --apply --json",
                "payload_transport": "stdin_json",
                "secrets_policy": "never_in_argv_never_in_stdout",
            },
        },
        "modules": [m.schema(env_store) for m in selected],
    }
