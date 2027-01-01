#!/usr/bin/env python3
"""
TDD tests for Mobile-First UI Overhaul + Milestone 2 Macro Studio & Settings Modal (Issues #62, #63, #66, #67):
  - aim-connect visualViewport & soft-keyboard state engine
  - Zero-redundancy 5-tab mobile bottom nav (`More` on far left, NO top-left hamburger duplicate)
  - Zero stacked mobile subtab bars (slide-up sheets for Threads, Calendar/Vault, and New Event)
  - Milestone 2 (#63): Macro Studio Modal (All/Pinned/Voice filters, CRUD, pin, reorder, voice triggers, export/import)
  - Milestone 2 (#63): Settings Modal (4 themes, bubble color/alignment, font size, Lightweight Mode,
    TTS voice picker + Test Voice, completion chime, Parked Reading Mode, ? InfoBubbles, Install PWA)
  - 16px iOS anti-zoom inputs, safe-area insets, multiline auto-resize composer, native scroll guard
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

    def test_zero_redundancy_bottom_nav_more_on_left_and_no_top_hamburger(self):
        # Top-left hamburger button MUST NOT exist (More on bottom-left is the sole drawer opener)
        self.assertNotIn('id="mobileMenuBtn"', self.html)
        for token in (
            'id="sidebarBackdrop"',
            'id="sheetBackdrop"',
            'id="mobileBottomNav"',
            'id="mobileMoreBtn"',
            'id="mobileAnalystBtn"',
            'id="mobileAnalystLabel"',
            'id="mobileFocusBtn"',
            'id="mobileFocusBadge"',
            "grid-template-columns: repeat(5, 1fr);",
            "body.view-is-analyst.mobile-keyboard-open .mobile-bottom-nav { display: none !important; }",
        ):
            self.assertIn(token, self.html, f"Missing mobile nav token: {token}")

        # Verify More is placed on the far LEFT of #mobileBottomNav (before Chat, Focus, Timeline, Schedule)
        nav_m = re.search(r'<nav[^>]+id="mobileBottomNav"[\s\S]*?</nav>', self.html)
        self.assertIsNotNone(nav_m, "Missing #mobileBottomNav")
        nav_html = nav_m.group(0)
        idx_more = nav_html.find('id="mobileMoreBtn"')
        idx_chat = nav_html.find('id="mobileAnalystBtn"')
        idx_focus = nav_html.find('id="mobileFocusBtn"')
        idx_time = nav_html.find('data-mobile-view="view-timeline"')
        idx_sched = nav_html.find('data-mobile-view="view-schedule"')
        self.assertTrue(
            0 <= idx_more < idx_chat < idx_focus < idx_time < idx_sched,
            "Bottom nav order must be [More | Chat | Focus | Timeline | Schedule]",
        )

    def test_zero_redundant_mobile_subtab_bars_and_slide_up_sheets(self):
        # Redundant mobile subtab bars must be gone
        for forbidden in (
            'id="analystMobileSubtabs"',
            'id="timelineMobileSubtabs"',
            'id="scheduleMobileSubtabs"',
            'id="reloadFocusQueueBtn"',
        ):
            self.assertNotIn(forbidden, self.html, f"Redundant element still present: {forbidden}")

        # Contextual topbar actions & slide-up sheets replace them cleanly
        for token in (
            'id="topThreadsBtn"',
            'id="topMacrosBtn"',
            'id="topTimelinePickerBtn"',
            'id="topNewEventBtn"',
            'id="openSettingsBtn"',
            'id="analystThreadsPanel"',
            'id="timelineNavSheet"',
            'id="scheduleFormSheet"',
            "window.openMobileSheet",
            "window.closeMobileSheets",
            "function syncTopbarContext(",
            "function setAnalystMobilePane(",
            "window.innerWidth <= 768",
            "switchView('view-analyst', { mobilePane: 'chat' });",
        ):
            self.assertIn(token, self.html, f"Missing streamlined sheet/topbar token: {token}")

    def test_milestone2_settings_modal_and_infobubbles(self):
        for token in (
            'id="settingsModal"',
            'id="settingsTabs"',
            'data-settings-pane="set-appearance"',
            'data-settings-pane="set-voice"',
            'data-settings-pane="set-reading"',
            'data-settings-pane="set-app"',
            'id="settingBubbleAlign"',
            'id="settingBubbleColor"',
            'id="settingFontSize"',
            'id="settingLightweight"',
            'id="analystAutoSpeak"',
            'id="settingTtsVoice"',
            'id="settingTestVoiceBtn"',
            'id="settingChime"',
            'id="settingVoiceMacros"',
            'id="analystAutoScroll"',
            'id="settingShowMacroBar"',
            'id="installPwaBtn"',
            'class="info-bubble-btn"',
            'class="info-bubble-pop"',
            "body.lightweight-mode",
            "function applyUiSettings(",
            "function populateTtsVoices(",
            "function playCompletionChime(",
            "aim_ui_settings_v1",
        ):
            self.assertIn(token, self.html, f"Missing Settings Modal (#63) token: {token}")

    def test_milestone2_macro_studio_modal(self):
        for token in (
            'id="macroStudioModal"',
            'id="macroFilterChips"',
            'data-macro-filter="all"',
            'data-macro-filter="pinned"',
            'data-macro-filter="voice"',
            'id="macroEditorForm"',
            'id="macroLabelInput"',
            'id="macroPromptInput"',
            'id="macroVoiceInput"',
            'id="macroPinnedInput"',
            'id="macroStudioList"',
            'id="macroExportBtn"',
            'id="macroImportBtn"',
            'id="macroResetBtn"',
            "window.openMacroStudio",
            "function matchVoiceMacro(",
            "function persistMacros(",
        ):
            self.assertIn(token, self.html, f"Missing Macro Studio (#63) token: {token}")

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
        self.assertIn("overflow-x: clip;", self.html)

    def test_no_scroll_locking_overflow_hidden_on_html_or_body(self):
        """Regression guard for Issue #67: html/body MUST NOT set overflow-x: hidden (breaks mobile touch scroll)."""
        style_m = re.search(r"<style>([\s\S]*?)</style>", self.html)
        self.assertIsNotNone(style_m)
        css = style_m.group(1)
        html_m = re.search(r"html\s*\{([^}]*)\}", css)
        body_m = re.search(r"body\s*\{([^}]*)\}", css)
        self.assertIsNotNone(html_m)
        self.assertIsNotNone(body_m)
        self.assertNotIn("overflow-x: hidden", html_m.group(1))
        self.assertNotIn("overflow-x: hidden", body_m.group(1))
        self.assertNotIn("overscroll-behavior-y: none", html_m.group(1))
        self.assertNotIn("overscroll-behavior-y: none", body_m.group(1))

    def test_mobile_sidebar_fixed_rule_comes_after_desktop_sticky_rule(self):
        """Regression guard for Issue #66: mobile @media fixed drawer MUST come after base .sidebar sticky."""
        style_m = re.search(r"<style>([\s\S]*?)</style>", self.html)
        self.assertIsNotNone(style_m)
        css = style_m.group(1)
        sticky_idx = css.find("position: sticky;")
        mobile_sidebar_m = re.search(r"@media\s*\(max-width:\s*960px\)[\s\S]*?\.sidebar\s*\{[\s\S]*?position:\s*fixed;", css)
        self.assertIsNotNone(mobile_sidebar_m, "Mobile fixed .sidebar rule missing")
        self.assertGreater(
            mobile_sidebar_m.start(),
            sticky_idx,
            "Mobile @media .sidebar { position: fixed } must appear AFTER desktop .sidebar { position: sticky } in CSS cascade!",
        )

    def test_css_grid_blowout_clipping_guards(self):
        """Regression guard: CSS Grid split containers MUST use minmax(0, 1fr) + min-width: 0 so long strings never clip right."""
        for token in (
            "grid-template-columns: 260px minmax(0, 1fr);",
            "grid-template-columns: minmax(0, 1.15fr) minmax(0, 1fr);",
            "grid-template-columns: 310px minmax(0, 1fr);",
            "grid-template-columns: 390px minmax(0, 1fr);",
            "grid-template-columns: 270px minmax(0, 1fr);",
            "overflow-wrap: anywhere;",
            'id="timelineVaultSelect"',
        ):
            self.assertIn(token, self.html, f"Missing CSS Grid clipping guard: {token}")

    def test_docs_demo_in_sync_with_mobile_overhaul(self):
        with open(DOCS_PATH, "r", encoding="utf-8") as f:
            docs_html = f.read()
        for token in (
            "computeMobileViewportState",
            "settingsModal",
            "macroStudioModal",
            "analystHopBottomBtn",
            "mobileFocusBadge",
            "openMobileSheet",
        ):
            self.assertIn(token, docs_html, f"Missing {token} in docs/index.html")


if __name__ == "__main__":
    unittest.main()
