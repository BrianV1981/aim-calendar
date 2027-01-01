#!/usr/bin/env python3
"""
Public Repository Hygiene Gate (Issue #68).

Ensures tracked files in this public Apache-2.0 repository stay 100% free of:
  - Local developer host paths (/home/<user>, C:\\Users\\<user>)
  - Private commercial brand names, private personal/third-party emails & names
  - Live tunnel hostnames / Cloudflare account or tunnel UUIDs
  - Raw API keys / secret prefixes
  - Tracked exoskeleton shims (`aim`, `joshua_os/`)

All forbidden pattern tokens are constructed dynamically so this test file itself
contains zero literal private strings.
"""

import os
import re
import subprocess
import unittest

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def _join(*parts: str) -> str:
    return "".join(parts)


def _git_tracked_files(repo_root: str) -> list[str]:
    out = subprocess.check_output(
        ["git", "-C", repo_root, "ls-files"],
        stderr=subprocess.DEVNULL,
    ).decode("utf-8", errors="ignore")
    return [line.strip() for line in out.splitlines() if line.strip()]


class TestPublicRepoHygiene(unittest.TestCase):
    def test_exoskeleton_and_private_dirs_are_untracked(self):
        tracked = set(_git_tracked_files(REPO_ROOT))
        self.assertNotIn("aim", tracked, "Local exoskeleton wrapper 'aim' must remain untracked.")
        self.assertNotIn("aim.ps1", tracked, "Local exoskeleton wrapper 'aim.ps1' must remain untracked.")
        self.assertNotIn("aim.cmd", tracked, "Local exoskeleton wrapper 'aim.cmd' must remain untracked.")
        self.assertNotIn(".env", tracked, "Local .env file must never be tracked.")
        joshua_tracked = [p for p in tracked if p.startswith("joshua_os/")]
        self.assertEqual(joshua_tracked, [], f"joshua_os/ files must remain untracked: {joshua_tracked[:5]}")

    def test_zero_private_brands_pii_host_paths_or_secrets_in_tracked_files(self):
        forbidden_tokens = [
            # Local host paths
            _join("/ho", "me/", "kin", "gb"),
            _join("C:\\Us", "ers\\", "kin", "gb"),
            # Private brands & internal vertical names
            _join("tb", "soft", "wash"),
            _join("Tampa ", "Bay ", "Soft ", "Wash"),
            _join("Lead", "Deeds"),
            _join("aim", "-ld"),
            _join("skor", "bane"),
            _join("aim-", "concierge"),
            _join("aim-", "tb", "sw"),
            _join("tb", "sw-", "aida"),
            _join("tb", "sw-", "exocortex"),
            _join("cloudflared-", "tb", "sw"),
            _join("cloudflared-", "cal-", "mcp"),
            # Personal / family / third-party PII & private tunnel UUIDs
            _join("jess", "lakins"),
            _join("hondo", "0421"),
            _join("Steve ", "Bruno"),
            _join("Ayri", "anna"),
            _join("fran", "ciscan"),
            _join("brianv", "1981", "@gmail"),
            _join("cal-", "mcp.", "skor"),
            _join("aida.", "tbso"),
            _join("mcp.", "tbso"),
            _join("cff1", "f67f"),
            _join("9623", "eb7a"),
            _join("63da", "8fe4"),
            _join("73b1", "6040"),
            # Raw API key prefixes
            _join("sk-", "proj-"),
            _join("hf_", "Cknaa"),
            _join("GOC", "SPX-"),
            _join("AKIA", "0"),
        ]
        rx = re.compile("|".join(re.escape(t) for t in forbidden_tokens), re.IGNORECASE)
        real_phone_rx = re.compile(r"\+1727\d{7}\b")

        violations = []
        for rel in _git_tracked_files(REPO_ROOT):
            full = os.path.join(REPO_ROOT, rel)
            if not os.path.isfile(full):
                continue
            try:
                with open(full, "rb") as fh:
                    raw = fh.read()
            except OSError:
                continue
            if b"\x00" in raw[:1024]:
                continue
            text = raw.decode("utf-8", errors="ignore")
            m = rx.search(text)
            if m:
                violations.append(f"{rel}: matched forbidden token (len={len(m.group(0))})")
            mp = real_phone_rx.search(text)
            if mp:
                violations.append(f"{rel}: matched non-555 real phone pattern")

        self.assertEqual(
            violations,
            [],
            "Public-repo hygiene violations found:\n" + "\n".join(violations[:25]),
        )


if __name__ == "__main__":
    unittest.main()
