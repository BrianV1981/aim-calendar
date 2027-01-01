#!/usr/bin/env python3
"""
Tests enforcing permanent 1-to-1 parity between live Web UI (`core/web/index.html`)
and the GitHub Pages interactive preview (`docs/index.html`) (Issue #47).
"""

import os
import re
import unittest

from core.build_demo_docs import ADAPTER_SLOT, generate_demo_html

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


class TestDemoParity(unittest.TestCase):
    def test_docs_index_is_in_exact_sync_with_live_ui(self):
        docs_path = os.path.join(REPO_ROOT, "docs", "index.html")
        self.assertTrue(os.path.isfile(docs_path), "docs/index.html must exist")
        with open(docs_path, "r", encoding="utf-8") as f:
            actual = f.read()
        expected = generate_demo_html(REPO_ROOT)
        self.assertEqual(
            actual,
            expected,
            "docs/index.html drifted from core/web/index.html. Run: python3 core/build_demo_docs.py",
        )

    def test_shared_ui_features_and_inlined_svg_assets(self):
        live_path = os.path.join(REPO_ROOT, "core", "web", "index.html")
        docs_path = os.path.join(REPO_ROOT, "docs", "index.html")
        with open(live_path, "r", encoding="utf-8") as f:
            live_html = f.read()
        with open(docs_path, "r", encoding="utf-8") as f:
            docs_html = f.read()

        self.assertIn(ADAPTER_SLOT, live_html)
        self.assertNotIn(ADAPTER_SLOT, docs_html)
        self.assertIn("window.__AIM_DEMO_MODE__ = true", docs_html)

        # Shared CSS & UI components present in both 1-to-1
        for token in [
            'data-theme="emerald"',
            '[data-theme="oled"]',
            '[data-theme="light"]',
            '[data-theme="navy"]',
            "ld-mask-glass",
            "cal-dots",
            "transcript-box",
            "mms-vision-card",
            "frontmatter-bar",
            "view-cockpit",
            "view-timeline",
            "view-schedule",
            "view-search",
            "view-control",
            "view-guide",
            "renderStructuredEntryBody",
        ]:
            self.assertIn(token, live_html, f"Missing {token} in core/web/index.html")
            self.assertIn(token, docs_html, f"Missing {token} in docs/index.html")

        # No broken root-relative SVG links or host filesystem path leaks in static GitHub Pages build
        self.assertNotIn('src="/icon.svg"', docs_html)
        self.assertNotIn('href="/favicon.svg"', docs_html)
        self.assertIn("data:image/svg+xml;base64,", docs_html)
        self.assertNotIn("/home/", docs_html)
        self.assertNotIn("/Users/", docs_html)

    def test_zero_private_pii_in_live_ui_and_demo(self):
        # Construct pattern tokens dynamically so this test file contains zero literal private strings
        tokens = [
            "".join(["tb", "soft", "wash"]),
            "".join(["jess", "lakins"]),
            "".join(["fran", "ciscan"]),
            "".join(["hondo", "0421"]),
            "".join(["brianv", "1981", "@gmail"]),
        ]
        forbidden = re.compile("(" + "|".join(tokens) + ")", re.IGNORECASE)
        for rel in ("core/web/index.html", "docs/index.html", "core/build_demo_docs.py"):
            full = os.path.join(REPO_ROOT, rel)
            with open(full, "r", encoding="utf-8") as f:
                content = f.read()
            self.assertIsNone(
                forbidden.search(content),
                f"Forbidden private/PII token found in {rel}",
            )


if __name__ == "__main__":
    unittest.main()
