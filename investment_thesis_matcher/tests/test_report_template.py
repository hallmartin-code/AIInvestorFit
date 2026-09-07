"""Tests for the report structure template.

The template is the contract between the engine and the document. These tests
assert that it stays complete, stays generic (no company or investor data), and
stays in step with the models and the live renderer.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from investment_thesis_matcher.analysis.scoring import COMPONENT_LABELS, SCORER_ORDER
from investment_thesis_matcher.config import CONFIG
from investment_thesis_matcher.models.match_result import (
    ConstraintStatus,
    Recommendation,
)
from investment_thesis_matcher.reports.pdf_generator import generate_pdf_report
from investment_thesis_matcher.reports.template import (
    TEMPLATE_PATH,
    blank_match_result,
    load_template,
    render_template_pdf,
    section,
    template_fields,
)

PLACEHOLDER_RE = re.compile(r"\{\{[A-Z0-9_ |]+\}\}")

EXPECTED_SECTIONS = [
    "header",
    "match_summary",
    "scorecard",
    "why_it_fits",
    "key_concerns",
    "opportunity_snapshot",
    "portfolio_impact",
    "likely_investor_objections",
    "diligence_priorities",
    "recommended_next_action",
    "footer",
]


@pytest.fixture(scope="module")
def template() -> dict:
    return load_template()


class TestStructure:
    def test_template_file_is_valid_json(self):
        json.loads(TEMPLATE_PATH.read_text(encoding="utf-8"))

    def test_declares_every_required_section_in_order(self, template):
        assert [s["id"] for s in template["sections"]] == EXPECTED_SECTIONS

    def test_section_order_numbers_are_sequential(self, template):
        orders = [s["order"] for s in template["sections"]]
        assert orders == sorted(orders) == list(range(1, len(orders) + 1))

    def test_every_section_declares_a_region(self, template):
        valid = {"full_width", "left_column", "right_column"}
        assert all(s["region"] in valid for s in template["sections"])

    def test_document_title_matches_the_configured_title(self, template):
        assert template["document_title"] == CONFIG.report_title

    def test_page_geometry_matches_the_layout_config(self, template):
        page = template["page"]
        assert page["pages"] == 1
        assert page["width_pt"] == CONFIG.layout.page_width
        assert page["height_pt"] == CONFIG.layout.page_height
        assert page["margins_pt"]["left"] == CONFIG.layout.margin_left

    def test_footer_statement_is_the_configured_one(self, template):
        footer = section(template, "footer")
        statement = next(f for f in footer["fields"] if f["key"] == "confidentiality_statement")
        assert statement["value"] == CONFIG.pdf_footer
        assert statement["immutable"] is True


class TestFieldsStayInStepWithTheEngine:
    def test_scorecard_rows_match_the_scorer_set(self, template):
        rows = section(template, "scorecard")["rows"]
        assert [row["key"] for row in rows] == list(SCORER_ORDER)
        assert [row["label"] for row in rows] == [
            COMPONENT_LABELS[key] for key in SCORER_ORDER
        ]

    def test_scorecard_points_match_the_configured_weights(self, template):
        rows = section(template, "scorecard")["rows"]
        weights = CONFIG.weights.as_dict()
        for row in rows:
            assert row["available_points"] == weights[row["key"]], row["key"]
        assert sum(row["available_points"] for row in rows) == CONFIG.weights.total

    def test_constraint_status_values_match_the_enum(self, template):
        field = next(
            f
            for f in section(template, "match_summary")["fields"]
            if f["key"] == "constraint_status"
        )
        assert field["allowed_values"] == [s.value for s in ConstraintStatus]

    def test_recommendation_values_match_the_enum(self, template):
        field = next(
            f
            for f in section(template, "recommended_next_action")["fields"]
            if f["key"] == "action"
        )
        assert field["allowed_values"] == [r.value for r in Recommendation]

    def test_tile_recommendation_values_match_the_short_labels(self, template):
        field = next(
            f
            for f in section(template, "match_summary")["fields"]
            if f["key"] == "recommendation"
        )
        assert field["allowed_values"] == [r.short_label for r in Recommendation]

    def test_bullet_sections_respect_the_layout_cap(self, template):
        for section_id in (
            "why_it_fits",
            "key_concerns",
            "likely_investor_objections",
            "diligence_priorities",
        ):
            assert section(template, section_id)["max_items"] <= CONFIG.layout.max_bullets


class TestTemplateIsGeneric:
    """The template must carry structure only - never data from a real deal."""

    def test_contains_no_example_company_or_investor_names(self):
        text = TEMPLATE_PATH.read_text(encoding="utf-8")
        for name in (
            "Stratus",
            "Meridian",
            "Dana Whitfield",
            "AccuBreath",
            "PulseGrid",
            "Cadence",
            "Vantage",
            "Brightloom",
            "Meadowlark",
            "Austin",
        ):
            assert name not in text, f"template leaks specific data: {name}"

    def test_no_rendered_string_carries_a_monetary_or_percentage_value(self, template):
        """Placeholders and literals must never contain amounts from a real deal."""
        for row in template_fields(template):
            for candidate in (row["placeholder"], row["label"]):
                if not candidate:
                    continue
                assert not re.search(r"[$€£¥]\s?\d", candidate), candidate
                assert not re.search(r"\b\d+(?:\.\d+)?\s?%", candidate), candidate

    def test_every_rendered_field_declares_a_placeholder_and_a_source(self, template):
        for row in template_fields(template):
            if row["type"] in {"static_text", "image"} or not row["rendered_in_pdf"]:
                continue
            assert row["placeholder"], f"{row['section']}.{row['field']} has no placeholder"
            assert row["source"], f"{row['section']}.{row['field']} has no data binding"

    def test_record_only_fields_are_marked_as_such(self, template):
        """Fields carried in the JSON record but not drawn must say so."""
        record_only = [
            row for row in template_fields(template) if not row["rendered_in_pdf"]
        ]
        assert {row["field"] for row in record_only} == {
            "likely_investor_objections.tied_to",
            "diligence_priorities.why_it_matters",
        }

    def test_placeholders_use_the_declared_syntax(self, template):
        pattern = template["placeholder_syntax"]["pattern"]
        assert pattern == "{{FIELD_NAME}}"
        for row in template_fields(template):
            placeholder = row["placeholder"] or ""
            if "{{" in placeholder:
                assert PLACEHOLDER_RE.search(placeholder), placeholder

    def test_fields_that_can_be_empty_declare_empty_text(self, template):
        """A field with no data must render fallback text, never a fabrication."""
        for section_id in ("opportunity_snapshot", "portfolio_impact"):
            for field in section(template, section_id)["fields"]:
                if field["key"] == "conflict_risk":
                    continue
                assert field.get("empty_text"), f"{section_id}.{field['key']}"


class TestBlankSkeleton:
    def test_blank_result_is_fully_placeholdered(self):
        result = blank_match_result()
        assert result.investor_name.startswith("{{")
        assert result.startup_name.startswith("{{")
        assert result.overall_score == 0.0

    def test_blank_components_carry_the_configured_points(self):
        result = blank_match_result()
        assert [c.key for c in result.components] == list(SCORER_ORDER)
        assert result.max_score == CONFIG.weights.total


@pytest.fixture(scope="module")
def rendered(tmp_path_factory) -> Path:
    target = tmp_path_factory.mktemp("template") / "blank.pdf"
    return render_template_pdf(target)


class TestRenderedTemplateDocument:
    def test_renders_one_page(self, rendered):
        pymupdf = pytest.importorskip("pymupdf")
        with pymupdf.open(rendered) as document:
            assert document.page_count == 1

    def test_shows_every_section_heading(self, rendered, template):
        pymupdf = pytest.importorskip("pymupdf")
        with pymupdf.open(rendered) as document:
            text = document[0].get_text()
        for entry in template["sections"]:
            if entry.get("heading"):
                assert entry["heading"] in text, entry["id"]

    def test_shows_placeholders_not_data(self, rendered):
        pymupdf = pytest.importorskip("pymupdf")
        with pymupdf.open(rendered) as document:
            text = document[0].get_text()
        assert "{{INVESTOR_NAME}}" in text
        assert "{{STARTUP_NAME}}" in text
        assert "{{FIT_SCORE}}" in text
        assert "$" not in text

    def test_keeps_the_confidential_footer(self, rendered):
        pymupdf = pytest.importorskip("pymupdf")
        with pymupdf.open(rendered) as document:
            assert CONFIG.pdf_footer in document[0].get_text()

    def test_uses_the_same_layout_as_a_live_report(
        self, rendered, matcher, investor, startup, tmp_path, config
    ):
        """Headings and their order must be identical in template and report."""
        pymupdf = pytest.importorskip("pymupdf")
        live = generate_pdf_report(
            matcher.match(investor, startup), tmp_path / "live.pdf", config
        )

        def headings(path: Path) -> list:
            with pymupdf.open(path) as document:
                text = document[0].get_text()
            found = [
                (text.index(h), h)
                for h in (
                    "SCORECARD",
                    "WHY IT FITS",
                    "KEY CONCERNS",
                    "OPPORTUNITY SNAPSHOT",
                    "PORTFOLIO IMPACT",
                    "LIKELY INVESTOR OBJECTIONS",
                    "DILIGENCE PRIORITIES",
                    "RECOMMENDED NEXT ACTION",
                )
                if h in text
            ]
            return [h for _, h in sorted(found)]

        assert headings(rendered) == headings(live)
