"""Tests for the Streamlit surfaces.

The analyze surface is the front door, so the things that must not break are:
it renders, it never leaks a key, the promises it prints on screen are read from
live settings rather than hardcoded, and the console is still reachable behind it.
"""

from __future__ import annotations

import pytest

pytest.importorskip("streamlit")

from streamlit.testing.v1 import AppTest  # noqa: E402

from investment_thesis_matcher.config import PACKAGE_ROOT  # noqa: E402
from investment_thesis_matcher.models.match_result import (  # noqa: E402
    ConstraintStatus,
    Recommendation,
)
from investment_thesis_matcher.ui import analyze, theme  # noqa: E402

APP_PATH = str(PACKAGE_ROOT / "app.py")


@pytest.fixture(scope="module")
def app() -> AppTest:
    return AppTest.from_file(APP_PATH, default_timeout=120).run()


# --------------------------------------------------------------------------- #
# The analyze surface
# --------------------------------------------------------------------------- #


class TestAnalyzeSurface:
    def test_renders_without_exceptions(self, app: AppTest):
        assert not app.exception, [str(e.value) for e in app.exception]

    def test_leads_with_the_analyzer_not_the_console(self, app: AppTest):
        labels = [button.label for button in app.button]
        assert "Generate one-pager PDF" in labels
        assert "Open the full console" in labels

    def test_offers_a_mandate_picker(self, app: AppTest):
        assert any(select.label == "Investor mandate" for select in app.selectbox)

    def test_mandate_options_include_the_bundled_examples(self):
        options = analyze._investor_options()
        assert any("Meridian" in name for name in options)

    def test_generate_without_a_file_warns_instead_of_failing(self, app: AppTest):
        app.button(key="tc_go").click().run()
        assert not app.exception
        assert any("Choose a document" in warning.value for warning in app.warning)


class TestPromisesMatchConfiguration:
    """What the page tells the user must come from live settings, not a literal."""

    def test_disclosure_names_the_configured_recipient(self, monkeypatch):
        monkeypatch.setenv("RESEND_API_KEY", "re_test")
        monkeypatch.setenv("ITM_EMAIL_ENABLED", "true")
        monkeypatch.setenv("ITM_EMAIL_TO", "desk@example.com")
        assert "desk@example.com" in analyze._disclosure_html()

    def test_disclosure_says_nothing_is_sent_when_email_is_off(self, monkeypatch):
        monkeypatch.delenv("RESEND_API_KEY", raising=False)
        html = analyze._disclosure_html()
        assert "no copy will be sent" in html

    def test_disclosure_never_prints_a_key(self, monkeypatch):
        monkeypatch.setenv("RESEND_API_KEY", "re_secret_value_1234")
        assert "re_secret_value_1234" not in analyze._disclosure_html()

    def test_accepted_formats_match_the_parsers(self):
        from investment_thesis_matcher.utils.validation import SUPPORTED_DECK_SUFFIXES

        for extension in analyze.ACCEPTED:
            assert f".{extension}" in SUPPORTED_DECK_SUFFIXES

    def test_capability_chips_report_a_missing_key(self, monkeypatch):
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
        monkeypatch.delenv("RESEND_API_KEY", raising=False)
        chips = dict((text, on) for text, on in analyze._capability_chips())
        assert all(on is False for on in chips.values())
        assert any("rule parser" in text for text in chips)


class TestResultPresentation:
    def test_score_colours_step_through_the_palette(self):
        assert analyze._score_color(0.9) == theme.TOKENS["teal"]
        assert analyze._score_color(0.6) == theme.TOKENS["amber"]
        assert analyze._score_color(0.2) == theme.TOKENS["coral"]

    def test_every_constraint_status_has_a_colour(self):
        for status in ConstraintStatus:
            assert analyze._status_color(status).startswith("#")

    def test_every_recommendation_has_a_colour(self):
        for recommendation in Recommendation:
            assert analyze._recommendation_color(recommendation).startswith("#")

    def test_do_not_introduce_reads_as_a_stop(self):
        assert analyze._recommendation_color(Recommendation.DO_NOT_INTRODUCE) == (
            theme.TOKENS["coral"]
        )


# --------------------------------------------------------------------------- #
# Theme
# --------------------------------------------------------------------------- #


class TestTheme:
    def test_tokens_cover_the_brand_palette(self):
        for name in ("navy_950", "coral", "amber", "teal", "ink_100"):
            assert theme.TOKENS[name].startswith("#")

    def test_brand_mark_uses_all_three_brand_colours(self):
        for color in (
            theme.TOKENS["coral"],
            theme.TOKENS["amber"],
            theme.TOKENS["teal"],
        ):
            assert color in theme.BRAND_MARK

    def test_brand_mark_is_labelled_for_screen_readers(self):
        assert 'role="img"' in theme.BRAND_MARK
        assert "aria-label" in theme.BRAND_MARK

    def test_card_selector_is_scoped_to_the_marker(self):
        """A bare stVerticalBlock rule would restyle every container on the page."""
        from investment_thesis_matcher.ui.theme import _CSS

        assert "tc-card-marker" in _CSS
        assert '[data-testid="stVerticalBlock"]{' not in _CSS

    def test_stylesheet_documents_its_streamlit_coupling(self):
        assert "data-testid" in theme.__doc__
        assert "pinned" in theme.__doc__.lower()


# --------------------------------------------------------------------------- #
# Routing
# --------------------------------------------------------------------------- #


class TestRouting:
    def test_console_is_reachable_and_keeps_its_seven_tabs(self):
        app = AppTest.from_file(APP_PATH, default_timeout=120).run()
        app.button(key="tc_console").click().run()
        assert not app.exception, [str(e.value) for e in app.exception]
        assert len(app.tabs) == 7

    def test_console_offers_a_way_back(self):
        app = AppTest.from_file(APP_PATH, default_timeout=120).run()
        app.button(key="tc_console").click().run()
        assert any("Back to the analyzer" in button.label for button in app.button)

    def test_returning_from_the_console_restores_the_analyzer(self):
        app = AppTest.from_file(APP_PATH, default_timeout=120).run()
        app.button(key="tc_console").click().run()
        app.button(key="tc_back").click().run()
        assert not app.exception
        assert any(button.label == "Generate one-pager PDF" for button in app.button)
