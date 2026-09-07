"""Tests for the PDF and JSON renderers."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from investment_thesis_matcher.reports.json_export import (
    RECORD_TYPE,
    build_record,
    export_batch,
    export_json,
)
from investment_thesis_matcher.reports.pdf_generator import (
    OnePageReport,
    generate_pdf_bytes,
    generate_pdf_report,
)


def _page_count(path: Path) -> int:
    try:
        import pymupdf  # type: ignore

        with pymupdf.open(path) as document:
            return document.page_count
    except ImportError:  # pragma: no cover - fallback for minimal installs
        import pdfplumber  # type: ignore

        with pdfplumber.open(str(path)) as document:
            return len(document.pages)


class TestPdfReport:
    def test_writes_exactly_one_page(self, matcher, investor, startup, config, tmp_path):
        result = matcher.match(investor, startup)
        path = generate_pdf_report(result, tmp_path / "report.pdf", config)
        assert path.exists()
        assert _page_count(path) == 1

    def test_stays_one_page_for_a_failing_deal(self, matcher, investor, batch, config, tmp_path):
        """The worst case has the most content: violations, objections and gaps."""
        for index, profile in enumerate(batch):
            result = matcher.match(investor, profile)
            path = generate_pdf_report(result, tmp_path / f"report_{index}.pdf", config)
            assert _page_count(path) == 1, profile.company_name

    def test_stays_one_page_with_no_data_at_all(self, matcher, investor, config, tmp_path):
        from investment_thesis_matcher.models.startup import StartupProfile

        result = matcher.match(investor, StartupProfile.from_dict({"name": "Empty Co"}))
        path = generate_pdf_report(result, tmp_path / "empty.pdf", config)
        assert _page_count(path) == 1

    def test_contains_the_required_headings(self, matcher, investor, startup, config, tmp_path):
        pymupdf = pytest.importorskip("pymupdf")
        result = matcher.match(investor, startup)
        path = generate_pdf_report(result, tmp_path / "report.pdf", config)
        with pymupdf.open(path) as document:
            text = document[0].get_text()
        for heading in (
            "INVESTMENT THESIS MATCH",
            "SCORECARD",
            "WHY IT FITS",
            "KEY CONCERNS",
            "PORTFOLIO IMPACT",
            "LIKELY INVESTOR OBJECTIONS",
            "DILIGENCE PRIORITIES",
            "RECOMMENDED NEXT ACTION",
        ):
            assert heading in text, heading
        assert "Confidential" in text
        assert result.constraint_status.value in text

    def test_generates_bytes_for_download(self, matcher, investor, startup, config):
        result = matcher.match(investor, startup)
        data = generate_pdf_bytes(result, config)
        assert data.startswith(b"%PDF")

    def test_long_text_is_truncated_not_overflowed(self, matcher, investor, startup, config):
        result = matcher.match(investor, startup)
        report = OnePageReport(result, config)
        line = report._fit("x" * 500, config.layout.base_font, 8.0, 100.0)
        assert line.endswith("...")

    def test_wrapping_respects_the_line_cap(self, matcher, investor, startup, config):
        result = matcher.match(investor, startup)
        report = OnePageReport(result, config)
        lines = report._wrap("word " * 200, config.layout.base_font, 8.0, 120.0, 3)
        assert len(lines) == 3
        assert lines[-1].endswith("...")

    def test_hanging_wrap_uses_both_widths(self, matcher, investor, startup, config):
        result = matcher.match(investor, startup)
        report = OnePageReport(result, config)
        lines = report._wrap_widths("alpha beta gamma delta epsilon zeta", "Helvetica", 8.0,
                                    [30.0, 200.0], 3)
        assert len(lines) >= 2
        assert lines[0] != lines[1]


class TestJsonRecord:
    def test_matches_the_ten_capital_schema(self, matcher, investor, startup):
        record = build_record(matcher.match(investor, startup), investor, startup)
        assert record["record_type"] == RECORD_TYPE
        for key in (
            "investor", "startup", "mandate", "fit", "portfolio_analysis",
            "likely_objections", "diligence_priorities", "recommended_action",
            "interests", "activity_timestamp", "consent_status",
        ):
            assert key in record, key

    def test_fit_block_carries_every_component(self, matcher, investor, startup):
        fit = build_record(matcher.match(investor, startup))["fit"]
        for key in (
            "overall_score", "stage_score", "sector_score", "geography_score",
            "check_size_score", "ownership_score", "return_score", "strategic_score",
            "portfolio_score", "constraint_status", "confidence",
        ):
            assert key in fit, key

    def test_consent_is_recorded_verbatim_never_inferred(self, matcher, investor, startup):
        from investment_thesis_matcher.models.investor import ConsentStatus

        investor.consent.consent_status = ConsentStatus.UNKNOWN
        record = build_record(matcher.match(investor, startup), investor)
        assert record["consent_status"] == "Unknown"

    def test_provenance_is_preserved(self, matcher, investor, startup):
        record = build_record(matcher.match(investor, startup), investor, startup)
        sector = record["provenance"]["startup_fields"]["sector"]
        assert sector["provenance"] in {"Provided", "Extracted", "Inferred", "Calculated"}
        assert sector["source"]

    def test_explanations_accompany_every_score(self, matcher, investor, startup):
        record = build_record(matcher.match(investor, startup))
        rationales = record["explanation"]["component_rationales"]
        assert len(rationales) == 8
        assert all(entry["rationale"] for entry in rationales)

    def test_export_writes_valid_json(self, matcher, investor, startup, config, tmp_path):
        result = matcher.match(investor, startup)
        path = export_json(result, tmp_path / "record.json", investor, startup, config)
        payload = json.loads(path.read_text(encoding="utf-8"))
        assert payload["startup"]["name"] == startup.company_name

    def test_batch_export_includes_a_ranking(self, matcher, investor, batch, tmp_path):
        results = matcher.match_many_startups(investor, batch)
        path = export_batch(results, tmp_path / "batch.json", investor)
        payload = json.loads(path.read_text(encoding="utf-8"))
        assert len(payload["ranking"]) == len(batch)
        assert payload["ranking"][0]["rank"] == 1
        assert len(payload["records"]) == len(batch)
