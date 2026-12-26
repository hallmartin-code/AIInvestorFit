"""Regression tests for the fit-score review findings.

Each class pins one finding: the headline must agree with the analysis beneath
it, the sector must come from the product not the team, money keeps its dollar
signs, model Markdown never prints literally, and the outputs a client needs
(editable Word, JSON) are produced.
"""

from __future__ import annotations

import io
import json

import pytest

from investment_thesis_matcher.analysis.thesis_matcher import ThesisMatcher
from investment_thesis_matcher.config import AppConfig
from investment_thesis_matcher.llm.config import DEFAULT_MODEL, LLMSettings
from investment_thesis_matcher.llm.extraction import ExtractionOutcome, _accept
from investment_thesis_matcher.llm.schemas import ExtractedField
from investment_thesis_matcher.loaders import (
    EXAMPLE_MANDATES,
    load_investor_json,
    load_investor_upload,
)
from investment_thesis_matcher.models.investor import ConstraintLevel
from investment_thesis_matcher.models.match_result import (
    ComponentScore,
    ConstraintStatus,
    Recommendation,
)
from investment_thesis_matcher.models.startup import DataPoint, SlideRef, StartupProfile
from investment_thesis_matcher.parsers.deck_parser import (
    extract_fields,
    is_team_slide,
    reconcile_sector,
)
from investment_thesis_matcher.reports.docx_export import generate_docx_bytes
from investment_thesis_matcher.utils.normalization import strip_markdown


def _agtech_startup() -> StartupProfile:
    return StartupProfile.from_dict(
        {
            "name": "FieldLedger",
            "sector": "Agriculture / Food",
            "stage": "Seed",
            "headquarters": "Boston, MA",
            "target_geography": "United States",
            "description": "Precision agriculture platform that helps row-crop growers plan inputs.",
            "raise_amount": 3_000_000,
            "amount_committed": 900_000,
            "valuation": 12_000_000,
            "valuation_basis": "pre-money",
            "som": 20_000_000,
        }
    )


def _component(key: str, score: float, max_points: float, neutral: bool = False):
    return ComponentScore(
        key=key, label=key.replace("_", " ").title(), score=score,
        max_points=max_points, neutral_award=neutral,
    )


# --------------------------------------------------------------------------- #
# 1. Score and recommendation follow the material mismatches
# --------------------------------------------------------------------------- #


class TestThesisCoreGate:
    def test_off_sector_deck_is_not_introduced_even_when_constraints_pass(self, investor):
        investor.mandate.constraint_levels["sector"] = ConstraintLevel.PREFERENCE
        result = ThesisMatcher().match(investor, _agtech_startup())
        assert result.constraint_status is ConstraintStatus.PASS
        assert result.recommendation is Recommendation.DO_NOT_INTRODUCE
        assert result.overall_score <= AppConfig().bands.off_thesis_score_cap
        assert "capped" in result.recommendation_rationale

    def test_two_core_mismatches_block_introduction(self):
        gate = ThesisMatcher().core_mismatch_gate(
            [_component("sector", 5.5, 20), _component("return_potential", 0, 10)]
        )
        assert gate is not None
        cap, recommendation, rationale = gate
        assert recommendation is Recommendation.DO_NOT_INTRODUCE
        assert cap <= 45
        assert "sector (6 / 20)" in rationale or "sector (5 / 20)" in rationale

    def test_single_return_mismatch_holds_at_review(self):
        gate = ThesisMatcher().core_mismatch_gate(
            [_component("sector", 20, 20), _component("return_potential", 1, 10)]
        )
        assert gate is not None
        cap, recommendation, _ = gate
        assert recommendation is Recommendation.REVIEW_FURTHER
        assert cap < AppConfig().bands.introduce

    def test_missing_data_never_trips_the_gate(self):
        gate = ThesisMatcher().core_mismatch_gate(
            [_component("sector", 20, 20), _component("return_potential", 0, 10, neutral=True)]
        )
        assert gate is None

    def test_strong_fit_is_untouched(self, matcher, investor, startup):
        result = matcher.match(investor, startup)
        assert result.recommendation in (Recommendation.HIGH_PRIORITY, Recommendation.INTRODUCE)


# --------------------------------------------------------------------------- #
# 2. Sector comes from the product, not the team's biographies
# --------------------------------------------------------------------------- #


TEAM = SlideRef(
    index=9,
    label="Slide 9",
    title="Team",
    text="Dana Whitlock, CEO - 12 years in agricultural lending at a farm credit bank\n"
    "Sam Ortiz, CTO - built loan underwriting systems",
)
PRODUCT = SlideRef(
    index=3,
    label="Slide 3",
    title="Solution",
    text="Precision agriculture platform for row-crop growers: soil and crop analytics "
    "that cut fertilizer spend for farming operations.",
)


class TestSectorProvenance:
    def test_team_slide_is_recognised(self):
        assert is_team_slide(TEAM)
        assert not is_team_slide(PRODUCT)

    def test_claude_sector_cited_from_team_slide_is_rejected(self):
        profile = StartupProfile(name="FieldLedger", slides=[PRODUCT, TEAM])
        outcome = ExtractionOutcome()
        _accept(
            ExtractedField(
                key="sector", value="Fintech / agriculture", source="Slide 9",
                quote="agricultural lending", confidence=0.8,
            ),
            profile,
            {s.label: s for s in profile.slides},
            outcome,
        )
        assert outcome.rejected == 1
        assert not profile.point("sector").is_present

    def test_blended_sector_resolves_to_the_products_sector(self):
        profile = StartupProfile(name="FieldLedger", slides=[PRODUCT, TEAM])
        profile.set("sector", DataPoint.extracted("Fintech / agriculture", "Slide 3", 0.8))
        reconcile_sector(profile)
        assert profile.get("sector") == "Agriculture / Food"

    def test_rule_parser_ignores_team_bios_for_sector(self):
        profile = StartupProfile(name="FieldLedger", slides=[PRODUCT, TEAM])
        extract_fields(profile)
        assert profile.normalized_sector == "agtech"


# --------------------------------------------------------------------------- #
# 3-4. Money keeps its $; model Markdown never prints literally
# --------------------------------------------------------------------------- #


class TestTextRendering:
    def test_markdown_is_stripped(self):
        assert strip_markdown("**Return gap** is *material*") == "Return gap is material"
        assert "**" not in strip_markdown("A **dangling bold")

    def test_dollar_signs_survive_streamlit_markdown(self):
        pytest.importorskip("streamlit")
        from investment_thesis_matcher.ui.analyze import _html, _md

        text = "A $1.25M cheque leaves $2.10M of the round"
        assert _md(text).count(r"\$") == 2
        assert _html(text).count("&#36;") == 2

    def test_engine_names_the_investor_by_firm(self, matcher, investor, startup):
        result = matcher.match(investor, startup)
        ownership = result.component("ownership")
        lead_notes = [e for e in ownership.evidence if "willing to lead" in e]
        assert lead_notes and lead_notes[0].startswith(investor.identity.display_firm)


# --------------------------------------------------------------------------- #
# 6. Mandates: cross-sector examples and front-page upload
# --------------------------------------------------------------------------- #


class TestMandates:
    def test_examples_span_several_sectors(self):
        sectors = set()
        for path in EXAMPLE_MANDATES.values():
            sectors.update(load_investor_json(path).mandate.normalized_sectors)
        assert {"healthcare", "agtech", "fintech", "climate", "software"} <= sectors

    def test_upload_accepts_nested_json(self):
        payload = EXAMPLE_MANDATES[next(iter(EXAMPLE_MANDATES))].read_bytes()
        profile = load_investor_upload("mandate.json", payload)
        assert profile.identity.firm

    def test_upload_accepts_flat_csv(self):
        csv = (
            "name,firm,stages,sectors,geographies,check_min,check_max\n"
            'Ana Ruiz,Cobalt Seed,"Seed, Series A",Fintech,United States,500000,2000000\n'
        ).encode()
        profile = load_investor_upload("mandate.csv", csv)
        assert profile.identity.firm == "Cobalt Seed"
        assert profile.mandate.normalized_sectors == ["fintech"]

    def test_upload_rejects_other_formats(self):
        with pytest.raises(ValueError):
            load_investor_upload("mandate.txt", b"hello")


# --------------------------------------------------------------------------- #
# 8-9. Current model; editable and machine-readable outputs
# --------------------------------------------------------------------------- #


class TestOutputsAndModel:
    def test_default_model_is_current(self):
        assert DEFAULT_MODEL == "claude-opus-5-5"
        assert LLMSettings(model=DEFAULT_MODEL).price_per_mtok() == (4.00, 20.00)

    def test_word_report_is_a_valid_docx(self, matcher, investor, startup):
        from docx import Document

        result = matcher.match(investor, startup)
        document = Document(io.BytesIO(generate_docx_bytes(result)))
        text = "\n".join(p.text for p in document.paragraphs)
        assert result.startup_name in text
        assert "Key concerns" in text

    def test_json_record_serialises(self, matcher, investor, startup):
        from investment_thesis_matcher.reports.json_export import build_record, record_to_json

        result = matcher.match(investor, startup)
        record = json.loads(record_to_json(build_record(result, investor, startup)))
        assert record["startup"]["name"] == result.startup_name


# --------------------------------------------------------------------------- #
# Second review round (BrightFurrow deck against a health-tech mandate)
# --------------------------------------------------------------------------- #

from investment_thesis_matcher.models.startup import display_value  # noqa: E402
from investment_thesis_matcher.parsers.deck_parser import (  # noqa: E402
    _extract_people,
    derive_revenue_growth,
)
from investment_thesis_matcher.utils.validation import validate_startup  # noqa: E402

_TEAM_FLAT = (
    "Team - Dana Whitlock, CEO: 9 years in ag-lending at a regional farm credit bank. "
    "- Ravi Menon, CTO: former remote-sensing engineer; 6 papers on yield modeling. "
    "- Luis Ortega, Head of Sales: built a 300-farm co-op network for a seed company."
)


class TestSecondRound:
    def test_tester_case_sector_38pct_and_zero_returns_is_not_introduced(self):
        # 7.6/20 sector beside 0/10 returns scored 69 INTRODUCE in production.
        gate = ThesisMatcher().core_mismatch_gate(
            [_component("sector", 7.6, 20), _component("return_potential", 0, 10)]
        )
        assert gate is not None
        cap, recommendation, _ = gate
        assert recommendation is Recommendation.DO_NOT_INTRODUCE
        assert cap <= 45

    def test_every_leader_on_the_team_slide_is_read(self):
        slides = [SlideRef(index=9, label="Page 9", title="Team", text=_TEAM_FLAT)]
        founders, team = _extract_people(slides)
        assert team == [
            "Dana Whitlock, CEO",
            "Ravi Menon, CTO",
            "Luis Ortega, Head of Sales",
        ]
        assert founders == []  # the deck never says "founder"; none invented

    def test_people_in_running_text_without_bullets(self):
        text = (
            "Team Dr. Priya Raman, Co-Founder and CEO Marcus Bell, Co-Founder and CTO "
            "Alicia Gomez, VP of Commercial"
        )
        founders, team = _extract_people([SlideRef(index=1, label="Page 1", text=text)])
        assert len(team) == 3 and team[2] == "Alicia Gomez, VP of Commercial"
        assert [f.split(",")[0] for f in founders] == ["Dr. Priya Raman", "Marcus Bell"]

    def test_claude_partial_team_is_completed_from_the_slide(self):
        profile = StartupProfile(
            slides=[SlideRef(index=9, label="Page 9", title="Team", text=_TEAM_FLAT)]
        )
        profile.set(
            "executive_team",
            DataPoint.extracted(["Luis Ortega, Head of Sales"], "Page 9", 0.9),
        )
        extract_fields(profile)
        team = profile.get("executive_team")
        assert [entry.split(",")[0] for entry in team] == [
            "Dana Whitlock", "Ravi Menon", "Luis Ortega",
        ]

    def test_revenue_growth_is_calculated_from_dated_figures(self):
        slide = SlideRef(
            index=10, label="Page 10", title="Traction",
            text="FY2025 revenue $160,000; FY2026 revenue $430,000 (estimate).",
        )
        point = derive_revenue_growth([slide])
        assert point is not None and point.value == pytest.approx(168.75)
        assert "estimate" in point.note and point.source == "Page 10"

    def test_post_money_cap_is_the_valuation(self):
        profile = StartupProfile(
            slides=[
                SlideRef(
                    index=11, label="Page 11", title="The ask",
                    text="Raising $3.0M on a SAFE, $15M post-money cap; $900,000 committed.",
                )
            ]
        )
        extract_fields(profile)
        assert profile.money("valuation") == 15_000_000

    def test_net_revenue_retention_over_100_is_not_flagged(self):
        profile = StartupProfile.from_dict({"name": "X", "retention_pct": 121})
        assert not any("retention" in w.lower() for w in validate_startup(profile).warnings)
        profile = StartupProfile.from_dict({"name": "X", "gross_margin_pct": 140})
        warnings = validate_startup(profile).warnings
        assert any(w.startswith("Gross margin of 140%") for w in warnings)
        assert not any("_pct" in w for w in warnings)

    def test_display_values_are_formatted(self):
        assert display_value("raise_amount", 3_000_000.0) == "$3M"
        assert display_value("executive_team", ["A, CEO", "B, CTO"]) == "A, CEO; B, CTO"
        assert display_value("retention_pct", 121.0) == "121%"
        assert display_value("customer_count", 300.0) == "300"

    def test_each_uploader_names_its_own_types(self):
        from investment_thesis_matcher.ui.theme import upload_hint_text

        assert ".json" in upload_hint_text(["json"]) and ".pdf" not in upload_hint_text(["json"])
        assert ".csv" in upload_hint_text(["csv"])
        deck = upload_hint_text(["pdf", "pptx", "ppt"], 25)
        assert ".pptx" in deck and "25 MB" in deck and ".docx" not in deck

    def test_console_has_no_editable_recipient_box(self):
        from pathlib import Path

        source = (Path(__file__).parents[1] / "ui" / "console.py").read_text(encoding="utf-8")
        assert '"email_to"' not in source
        assert 'text_input(\n                "Recipients"' not in source
