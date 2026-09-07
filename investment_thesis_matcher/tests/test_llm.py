"""Tests for the Claude integration.

Every test here is hermetic: a fake client returns canned structured responses,
so the suite never calls the API, never needs a key and never costs anything.
What is actually under test is the code around the model — the verification that
drops uncited fields, the guardrails that stop the narrative inventing findings,
and the fallbacks that keep the app working when the API is unavailable.
"""

from __future__ import annotations

from typing import Any, List, Optional

import pytest

from investment_thesis_matcher.analysis.thesis_matcher import ThesisMatcher
from investment_thesis_matcher.llm.client import ClaudeClient, LLMUnavailable
from investment_thesis_matcher.llm.config import LLMSettings
from investment_thesis_matcher.llm.extraction import extract_with_claude
from investment_thesis_matcher.llm.narrative import build_brief, write_narrative
from investment_thesis_matcher.llm.schemas import (
    DeckExtraction,
    ExtractedField,
    MatchNarrative,
    NarrativeBullet,
    NarrativeDiligenceItem,
    NarrativeObjection,
)
from investment_thesis_matcher.models.match_result import MismatchSeverity
from investment_thesis_matcher.models.startup import Provenance, SlideRef, StartupProfile

SLIDE_TEXT = (
    "The Ask\nWe are raising $4.5M in a Seed round\n$1.6M already committed\n"
    "Pre-money valuation $18M\nHeadquartered in Austin, TX"
)


class FakeClient(ClaudeClient):
    """A ClaudeClient that returns canned objects instead of calling the API."""

    def __init__(self, responses: List[Any], settings: Optional[LLMSettings] = None):
        super().__init__(
            settings
            or LLMSettings(
                api_key="sk-ant-test", enabled=True, use_for_extraction=True,
                use_for_narrative=True,
            )
        )
        self.responses = list(responses)
        self.calls: List[str] = []

    def structured(self, system, user_content, schema, *, effort=None, label="request"):
        self.calls.append(label)
        if not self.responses:
            raise LLMUnavailable("no canned response left")
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


def _deck_profile() -> StartupProfile:
    return StartupProfile(
        name="Test Co",
        slides=[SlideRef(index=1, label="Slide 1", text=SLIDE_TEXT, title="The Ask")],
        source_file="test.pdf",
    )


def _field(key: str, value: str, source: str = "Slide 1", quote: str = "raising $4.5M"):
    return ExtractedField(key=key, value=value, source=source, quote=quote, confidence=0.9)


# --------------------------------------------------------------------------- #
# Settings
# --------------------------------------------------------------------------- #


class TestSettings:
    def test_no_key_means_unavailable(self):
        settings = LLMSettings(api_key=None)
        assert settings.available is False
        assert settings.extraction_enabled is False
        assert settings.narrative_enabled is False

    def test_key_present_but_disabled(self):
        settings = LLMSettings(api_key="sk-ant-test", enabled=False)
        assert settings.available is False
        assert "disabled" in settings.status_line()

    def test_stage_toggles_are_independent(self):
        settings = LLMSettings(
            api_key="sk-ant-test", enabled=True, use_for_extraction=False,
            use_for_narrative=True,
        )
        assert settings.extraction_enabled is False
        assert settings.narrative_enabled is True

    def test_fingerprint_never_exposes_the_key(self):
        key = "sk-ant-api03-" + "S" * 90 + "ABCD"
        settings = LLMSettings(api_key=key)
        assert key not in settings.key_fingerprint
        assert key not in settings.status_line()
        assert settings.key_fingerprint.endswith("ABCD")

    def test_unknown_effort_falls_back_to_default(self):
        assert LLMSettings(effort="turbo").effort == "high"

    def test_missing_key_status_is_actionable(self):
        assert "no key configured" in LLMSettings(api_key=None).status_line()


# --------------------------------------------------------------------------- #
# Extraction verification
# --------------------------------------------------------------------------- #


class TestExtractionVerification:
    def _run(self, fields, profile=None):
        profile = profile or _deck_profile()
        client = FakeClient(
            [
                DeckExtraction(
                    company_name="Test Co",
                    one_line_description="",
                    fields=fields,
                    unavailable=[],
                    warnings=[],
                )
            ]
        )
        outcome = extract_with_claude(profile, client)
        return profile, outcome

    def test_accepts_a_verified_field(self):
        profile, outcome = self._run([_field("raise_amount", "$4.5M")])
        assert outcome.accepted == 1
        assert profile.money("raise_amount") == pytest.approx(4_500_000)
        assert profile.point("raise_amount").source == "Slide 1"
        assert profile.point("raise_amount").provenance is Provenance.EXTRACTED

    def test_rejects_an_unknown_field_key(self):
        profile, outcome = self._run([_field("vibe_score", "great")])
        assert outcome.accepted == 0 and outcome.rejected == 1
        assert "Unknown field key" in outcome.warnings[0]

    def test_rejects_a_citation_to_a_slide_that_does_not_exist(self):
        profile, outcome = self._run([_field("raise_amount", "$4.5M", source="Slide 99")])
        assert outcome.rejected == 1
        assert not profile.point("raise_amount").is_present
        assert "not a slide in this deck" in outcome.warnings[0]

    def test_rejects_a_quote_that_is_not_on_the_slide(self):
        """The core anti-hallucination check."""
        profile, outcome = self._run(
            [_field("raise_amount", "$99M", quote="we are raising ninety nine million")]
        )
        assert outcome.rejected == 1
        assert not profile.point("raise_amount").is_present
        assert "unverifiable" in outcome.warnings[0]

    def test_rejects_a_value_that_cannot_be_parsed(self):
        profile, outcome = self._run([_field("raise_amount", "quite a lot")])
        assert outcome.rejected == 1
        assert "could not be parsed" in outcome.warnings[0]

    def test_tolerates_reordered_words_in_a_quote(self):
        """Table extraction reorders text; token overlap keeps those usable."""
        profile, outcome = self._run(
            [_field("raise_amount", "$4.5M", quote="Seed round raising $4.5M we are")]
        )
        assert outcome.accepted == 1

    def test_coerces_each_field_type(self):
        slide = SlideRef(
            index=1,
            label="Slide 1",
            text="Gross margin 78% and 11 customers, founded 2022, Series A round",
        )
        profile = StartupProfile(slides=[slide])
        _, outcome = self._run(
            [
                ExtractedField(
                    key="gross_margin_pct", value="78%", source="Slide 1",
                    quote="Gross margin 78%", confidence=1.0,
                ),
                ExtractedField(
                    key="customer_count", value="11", source="Slide 1",
                    quote="11 customers", confidence=1.0,
                ),
                ExtractedField(
                    key="founding_year", value="2022", source="Slide 1",
                    quote="founded 2022", confidence=1.0,
                ),
            ],
            profile=profile,
        )
        assert outcome.accepted == 3
        assert profile.percent("gross_margin_pct") == 78.0
        assert profile.number("customer_count") == 11
        assert profile.year("founding_year") == 2022

    def test_records_the_quote_for_audit(self):
        profile, _ = self._run([_field("raise_amount", "$4.5M")])
        assert profile.point("raise_amount").note == "raising $4.5M"

    def test_company_name_is_taken_from_the_model(self):
        profile, _ = self._run([_field("raise_amount", "$4.5M")])
        assert profile.company_name == "Test Co"


class TestExtractionFallback:
    def test_disabled_settings_do_nothing(self):
        profile = _deck_profile()
        client = FakeClient([], LLMSettings(api_key=None))
        outcome = extract_with_claude(profile, client)
        assert outcome.used is False
        assert client.calls == []

    def test_api_failure_is_not_fatal(self):
        profile = _deck_profile()
        client = FakeClient([LLMUnavailable("rate limited")])
        outcome = extract_with_claude(profile, client)
        assert outcome.used is False
        assert "rate limited" in outcome.error

    def test_deck_with_no_text_is_reported_not_sent(self):
        profile = StartupProfile(slides=[SlideRef(index=1, label="Slide 1", text="")])
        client = FakeClient([])
        outcome = extract_with_claude(profile, client)
        assert "no extractable text" in outcome.error
        assert client.calls == []

    def test_large_decks_are_batched_never_truncated(self):
        slides = [
            SlideRef(index=i, label=f"Slide {i}", text="raising $4.5M " * 400)
            for i in range(1, 9)
        ]
        profile = StartupProfile(slides=slides)
        empty = DeckExtraction(
            company_name="", one_line_description="", fields=[], unavailable=[], warnings=[]
        )
        client = FakeClient(
            [empty] * 8,
            LLMSettings(api_key="sk-ant-test", enabled=True, batch_char_limit=6000),
        )
        outcome = extract_with_claude(profile, client)
        assert outcome.batches > 1
        assert len(client.calls) == outcome.batches


# --------------------------------------------------------------------------- #
# Narrative guardrails
# --------------------------------------------------------------------------- #


def _narrative(concerns: int = 3) -> MatchNarrative:
    return MatchNarrative(
        why_it_fits=[
            NarrativeBullet(headline=f"Fit {i}", detail=f"Detail {i}") for i in range(1, 4)
        ],
        key_concerns=[
            NarrativeBullet(headline=f"Concern {i}", detail=f"Detail {i}")
            for i in range(1, concerns + 1)
        ],
        objections=[
            NarrativeObjection(
                title=f"Objection {i}", rationale="Because.", tied_to="Stage mandate",
                severity="Medium",
            )
            for i in range(1, 4)
        ],
        diligence=[
            NarrativeDiligenceItem(
                category=f"Category {i}", question="What?", why_it_matters="It matters."
            )
            for i in range(1, 4)
        ],
        portfolio_summary="Complements the portfolio.",
        recommendation_rationale="Introduce because the mandate matches.",
    )


class TestNarrativeGuardrails:
    def test_cannot_invent_concerns_beyond_what_the_engine_found(
        self, matcher, investor, startup
    ):
        """The engine owns what is wrong; Claude only owns how it reads."""
        result = matcher.match(investor, startup)
        engine_count = len(result.misalignment)
        client = FakeClient([_narrative(concerns=3)])

        outcome = write_narrative(result, investor, client)

        assert outcome.used is True
        assert len(result.misalignment) == engine_count
        assert outcome.dropped_concerns == max(0, 3 - engine_count)

    def test_severity_stays_engine_owned(self, matcher, investor, startup):
        investor.exclusions.excluded_geographies = ["Texas"]
        result = matcher.match(investor, startup)
        before = [point.severity for point in result.top_misalignment(10)]
        write_narrative(result, investor, FakeClient([_narrative()]))
        after = [point.severity for point in result.misalignment]
        assert after == before
        assert MismatchSeverity.VIOLATION in after

    def test_score_cap_sentence_survives_the_rewrite(self, matcher, investor, startup):
        investor.exclusions.excluded_geographies = ["Texas"]
        result = matcher.match(investor, startup)
        assert "capped" in result.recommendation_rationale
        write_narrative(result, investor, FakeClient([_narrative()]))
        assert "capped" in result.recommendation_rationale

    def test_mandate_violation_objections_are_preserved(self, matcher, investor, startup):
        investor.exclusions.excluded_geographies = ["Texas"]
        result = matcher.match(investor, startup)
        write_narrative(result, investor, FakeClient([_narrative()]))
        assert any(o.title.startswith("Mandate violation") for o in result.objections)

    def test_scores_are_untouched(self, matcher, investor, startup):
        result = matcher.match(investor, startup)
        before = (
            result.overall_score,
            result.constraint_status,
            result.recommendation,
            result.confidence,
            result.component_scores(),
        )
        write_narrative(result, investor, FakeClient([_narrative()]))
        after = (
            result.overall_score,
            result.constraint_status,
            result.recommendation,
            result.confidence,
            result.component_scores(),
        )
        assert before == after

    def test_every_objection_keeps_a_tie_to_a_preference(self, matcher, investor, startup):
        result = matcher.match(investor, startup)
        write_narrative(result, investor, FakeClient([_narrative()]))
        assert all(objection.tied_to for objection in result.objections)

    def test_failure_leaves_the_rule_written_text_in_place(
        self, matcher, investor, startup
    ):
        result = matcher.match(investor, startup)
        original = result.recommendation_rationale
        outcome = write_narrative(
            result, investor, FakeClient([LLMUnavailable("timeout")])
        )
        assert outcome.used is False
        assert result.recommendation_rationale == original

    def test_disabled_narrative_makes_no_call(self, matcher, investor, startup):
        result = matcher.match(investor, startup)
        client = FakeClient([], LLMSettings(api_key=None))
        assert write_narrative(result, investor, client).used is False
        assert client.calls == []


class TestBrief:
    def test_contains_the_settled_scores_and_the_evidence(self, matcher, investor, startup):
        brief = build_brief(matcher.match(investor, startup), investor)
        assert "settled_scores" in brief
        assert "constraint_findings" in brief
        assert "data_gaps_lowering_confidence" in brief

    def test_states_the_concern_budget(self, matcher, investor, startup):
        result = matcher.match(investor, startup)
        brief = build_brief(result, investor)
        assert f"engine found {len(result.misalignment)} misalignment" in brief


# --------------------------------------------------------------------------- #
# Client behaviour
# --------------------------------------------------------------------------- #


class TestClient:
    def test_missing_key_raises_actionable_error(self):
        client = ClaudeClient(LLMSettings(api_key=None))
        with pytest.raises(LLMUnavailable, match="ANTHROPIC_API_KEY"):
            client._ensure_client()

    def test_health_check_without_a_key_is_not_ok(self):
        assert ClaudeClient(LLMSettings(api_key=None)).health_check()["ok"] is False

    def test_auth_error_advises_rotation(self):
        import anthropic
        import httpx

        request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
        response = httpx.Response(401, request=request)
        error = anthropic.AuthenticationError("bad key", response=response, body=None)
        mapped = ClaudeClient._classify(error, "test")
        assert isinstance(mapped, LLMUnavailable)
        assert "rotate" in str(mapped)

    def test_usage_accumulates_and_prices(self):
        from investment_thesis_matcher.llm.client import Usage

        usage = Usage()

        class Response:
            class usage:  # noqa: N801
                input_tokens = 1_000_000
                output_tokens = 100_000
                cache_read_input_tokens = 0
                cache_creation_input_tokens = 0

        usage.add(Response(), 1.0, "claude-opus-5")
        cost = usage.estimated_cost(LLMSettings(model="claude-opus-5"))
        assert cost == pytest.approx(5.0 + 2.5, rel=0.01)
        assert usage.calls == 1
