"""Tests for the end-to-end pipeline and its degradation behaviour."""

from __future__ import annotations

from pathlib import Path

import pytest

from investment_thesis_matcher.llm.config import LLMSettings
from investment_thesis_matcher.models.match_result import ConstraintStatus
from investment_thesis_matcher.pipeline import (
    RunReport,
    analyze,
    analyze_investors,
    analyze_many,
    llm_status,
    load_startup,
)

NO_LLM = LLMSettings(api_key=None)


class TestWithoutClaude:
    """With no key the app must still produce a complete, correct analysis."""

    def test_single_analysis_completes(self, investor, startup, config):
        result, profile, report = analyze(investor, startup, config, NO_LLM)
        assert result.overall_score > 0
        assert profile.company_name == startup.company_name
        assert report.llm_available is False
        assert report.degraded is False

    def test_records_how_the_analysis_was_produced(self, investor, startup, config):
        result, _, _ = analyze(investor, startup, config, NO_LLM)
        provenance = result.startup_snapshot["_analysis_provenance"]
        assert provenance["scoring"] == "Deterministic engine"
        assert provenance["extraction"] == "Rule parser"
        assert provenance["narrative"] == "Rule engine"

    def test_batch_ranking_matches_the_engine(self, investor, batch, config):
        results, profiles, report = analyze_many(investor, batch, config, NO_LLM)
        assert len(results) == len(batch) == len(profiles)
        statuses = [r.constraint_status.severity for r in results]
        assert statuses == sorted(statuses)
        assert report.llm_available is False

    def test_reverse_workflow(self, startup, config):
        from investment_thesis_matcher.loaders import load_example_investors

        results, report = analyze_investors(
            startup, load_example_investors(), config, NO_LLM
        )
        assert len(results) == 2
        assert report.llm_available is False

    def test_run_report_lines_explain_the_path_taken(self, investor, startup, config):
        _, _, report = analyze(investor, startup, config, NO_LLM)
        lines = " ".join(report.lines())
        assert "rule parser" in lines
        assert "rule-written text" in lines


class TestDeckLoading:
    def test_deck_path_is_parsed(self, tmp_path: Path):
        from reportlab.pdfgen import canvas

        target = tmp_path / "Mini.pdf"
        pdf = canvas.Canvas(str(target), pagesize=(612, 792))
        pdf.setFont("Helvetica-Bold", 20)
        pdf.drawString(48, 720, "Mini Corp")
        pdf.setFont("Helvetica", 12)
        pdf.drawString(48, 680, "We are raising $2.0M in a Seed round")
        pdf.showPage()
        pdf.save()

        report = RunReport()
        profile = load_startup(target, None, report)
        assert profile.money("raise_amount") == pytest.approx(2_000_000)
        assert report.extraction.used is False  # no key in the test environment

    def test_existing_profile_passes_through(self, startup):
        assert load_startup(startup) is startup

    def test_json_path_is_loaded(self):
        from investment_thesis_matcher.loaders import EXAMPLE_STARTUP

        profile = load_startup(EXAMPLE_STARTUP)
        assert profile.company_name.startswith("Stratus")


class TestStatus:
    def test_status_line_is_safe_to_display(self):
        status = llm_status()
        assert "sk-ant" not in status or "..." in status
