"""Tests for portfolio overlap, diversification and conflict classification."""

from __future__ import annotations

from investment_thesis_matcher.analysis.portfolio_analysis import analyze_portfolio
from investment_thesis_matcher.models.match_result import ConflictRisk, OverlapType
from investment_thesis_matcher.models.startup import StartupProfile


def _competitor() -> StartupProfile:
    return StartupProfile.from_dict(
        {
            "name": "Rhythm Reader",
            "sector": "Medical Devices / Diagnostics",
            "subsector": "automated ECG interpretation",
            "headquarters": "San Diego, CA",
            "business_model": "B2B",
            "description": (
                "FDA cleared automated ECG interpretation software sold to hospitals and "
                "cardiology groups."
            ),
        }
    )


class TestOverlapClassification:
    def test_every_holding_is_classified(self, investor, startup):
        analysis = analyze_portfolio(investor, startup)
        assert len(analysis.overlaps) == len(investor.active_portfolio())
        assert all(overlap.rationale for overlap in analysis.overlaps)

    def test_direct_competitor_is_flagged(self, investor):
        analysis = analyze_portfolio(investor, _competitor())
        assert analysis.competitive_overlaps()
        assert analysis.conflict_risk in (ConflictRisk.HIGH, ConflictRisk.MODERATE)

    def test_unrelated_company_has_no_conflict(self, investor):
        unrelated = StartupProfile.from_dict(
            {
                "name": "Sandcastle Rentals",
                "sector": "Consumer",
                "headquarters": "Lisbon, Portugal",
                "description": "Beach furniture rental marketplace for coastal towns.",
            }
        )
        analysis = analyze_portfolio(investor, unrelated)
        assert analysis.conflict_risk in (ConflictRisk.NONE, ConflictRisk.LOW)

    def test_overlaps_are_sorted_most_pressing_first(self, investor):
        from investment_thesis_matcher.analysis.portfolio_analysis import ATTENTION_ORDER

        analysis = analyze_portfolio(investor, _competitor())
        ranks = [ATTENTION_ORDER[o.overlap_type] for o in analysis.overlaps]
        assert ranks == sorted(ranks)


class TestDiversification:
    def test_reports_dimensions_added(self, investor, startup):
        impact = analyze_portfolio(investor, startup).diversification
        assert impact.summary
        assert impact.risk_effect in {"Diversifies", "Neutral", "Concentrates", "Unknown"}

    def test_off_sector_company_adds_sector_diversification(self, investor):
        outsider = StartupProfile.from_dict(
            {
                "name": "Helios Grid",
                "sector": "Climate / Energy",
                "headquarters": "Denver, CO",
                "business_model": "Hardware",
                "description": "Grid-scale battery controllers for utility load balancing.",
            }
        )
        impact = analyze_portfolio(investor, outsider).diversification
        assert impact.adds_sector_diversification is True

    def test_competitor_concentrates_risk(self, investor):
        impact = analyze_portfolio(investor, _competitor()).diversification
        assert impact.risk_effect == "Concentrates"


class TestNoPortfolio:
    def test_flags_data_unavailable(self, investor, startup):
        investor.portfolio = []
        analysis = analyze_portfolio(investor, startup)
        assert analysis.data_available is False
        assert analysis.overlaps == []
        assert "No portfolio" in analysis.summary
