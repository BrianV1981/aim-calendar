#!/usr/bin/env python3
"""
TDD tests for Milestone 1 Mobile-First UI Overhaul (Issue #62):
  - aim-connect visualViewport & soft-keyboard state engine
  - 5-tab mobile bottom nav + sidebar backdrop + mobile-first A.I.D.A. default entry
  - Edge-to-edge mobile A.I.D.A. pane switcher (Chat / Focus / Threads)
  - Parked Reading Mode (auto-scroll OFF by default) + floating hop-to-bottom button
  - 16px iOS anti-zoom inputs, safe-area insets, multiline auto-resize composer
  - Demo parity (`docs/index.html`) preserved 1-to-1
"""

import os
import re
import unittest

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
INDEX_PATH = os.path.join(REPO_ROOT, "core", "web", "index.html")
DOCS_PATH = os.path.join(REPO_ROOT, "docs", "index.html")


class TestMobileFirstUI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(INDEX_PATH, "r", encoding="utf-8") as f:
            cls.html = f.read()

    def test_aim_connect_mobile_viewport_engine_present(self):
        for token in (
            "function isTextInputElement(",
            "function computeMobileViewportState(",
            "function syncMobileViewport(",
            "window.visualViewport",
            "--vv-height",
            "--vv-top",
            "mobile-keyboard-open",
            "env(safe-area-inset-bottom)",
            "env(safe-area-inset-top)",
            "100dvh",
        ):
            self.assertIn(token, self.html, f"Missing mobile viewport token: {token}")

    def test_five_tab_mobile_bottom_nav_and_sidebar_backdrop(self):
        for token in (
            'id="sidebarBackdrop"',
            'id="mobileBottomNav"',
            'id="mobileAnalystBtn"',
            'id="mobileAnalystLabel"',
            'id="mobileFocusBtn"',
            'id="mobileFocusBadge"',
            'id="mobileMoreBtn"',
            "grid-template-columns: repeat(5, 1fr);",
            "body.view-is-analyst.mobile-keyboard-open .mobile-bottom-nav { display: none !important; }",
        ):
            self.assertIn(token, self.html, f"Missing mobile nav token: {token}")

    def test_edge_to_edge_mobile_analyst_pane_switcher_and_default_entry(self):
        for token in (
            'id="analystMobileSubtabs"',
            'data-analyst-pane="chat"',
            'data-analyst-pane="focus"',
            'data-analyst-pane="threads"',
            'id="analystThreadsPanel"',
            'id="analystFocusPanel"',
            "function setAnalystMobilePane(",
            '#view-analyst[data-mobile-pane="chat"] .analyst-side-col { display: none; }',
            "window.innerWidth <= 768",
            "switchView('view-analyst', { mobilePane: 'chat' });",
        ):
            self.assertIn(token, self.html, f"Missing mobile analyst pane token: {token}")

    def test_parked_reading_mode_and_hop_to_bottom_button(self):
        for token in (
            'id="analystAutoScroll"',
            'id="analystHopBottomBtn"',
            "aim_analyst_autoscroll",
            "function isStreamNearBottom(",
            "function updateHopBottomBtn(",
            "function scrollAnalystToBottom(",
            "has-unread",
        ):
            self.assertIn(token, self.html, f"Missing Parked Reading Mode token: {token}")

    def test_multiline_composer_and_ios_anti_zoom(self):
        self.assertRegex(self.html, r'<textarea[^>]+id="analystInput"')
        self.assertIn("function autoResizeAnalystInput(", self.html)
        self.assertIn("input, select, textarea { font-size: 16px !important; }", self.html)
        self.assertIn("overflow-x: hidden;", self.html)

    def test_mobile_sidebar_fixed_rule_comes_after_desktop_sticky_rule(self):
        """Regression guard for Issue #66: mobile @media fixed drawer MUST come after base .sidebar sticky."""
        style_m = re.search(r"<style>([\s\S]*?)</style>", self.html)
        self.assertIsNotNone(style_m)
        css = style_m.group(1)
        sticky_idx = css.find("position: sticky;")
        # Find the mobile fixed sidebar rule
        mobile_sidebar_m = re.search(r"@media\s*\(max-width:\s*960px\)[\s\S]*?\.sidebar\s*\{[\s\S]*?position:\s*fixed;", css)
        self.assertIsNotNone(mobile_sidebar_m, "Mobile fixed .sidebar rule missing")
        self.assertGreater(
            mobile_sidebar_m.start(),
            sticky_idx,
            "Mobile @media .sidebar { position: fixed } must appear AFTER desktop .sidebar { position: sticky } in CSS cascade!",
        )

    def test_docs_demo_in_sync_with_mobile_overhaul(self):
        with open(DOCS_PATH, "r", encoding="utf-8") as f:
            docs_html = f.read()
        for token in (
            "computeMobileViewportState",
            "analystMobileSubtabs",
            "analystHopBottomBtn",
            "mobileFocusBadge",
        ):
            self.assertIn(token, docs_html, f"Missing {token} in docs/index.html")


if __name__ == "__main__":
    unittest.main()
