"""Tests for the eight scoring components."""

from __future__ import annotations

import pytest

from investment_thesis_matcher.analysis import scoring
from investment_thesis_matcher.analysis.portfolio_analysis import analyze_portfolio
from investment_thesis_matcher.config import AppConfig
from investment_thesis_matcher.models.investor import InvestorProfile
from investment_thesis_matcher.models.startup import StartupProfile


@pytest.fixture()
def cfg() -> AppConfig:
    return AppConfig()


class TestStageScoring:
    def test_exact_match_scores_full(self, investor, startup, cfg):
        component = scoring.score_stage(investor, startup, cfg)
        assert component.score == cfg.weights.stage
        assert "exact match" in component.rationale

    def test_adjacent_stage_scores_partial(self, investor, startup, cfg):
        startup.set_value("stage", "Series B")
        component = scoring.score_stage(investor, startup, cfg)
        assert 0 < component.score < cfg.weights.stage

    def test_distant_stage_scores_zero(self, investor, startup, cfg):
        startup.set_value("stage", "Pre-IPO")
        assert scoring.score_stage(investor, startup, cfg).score == 0

    def test_missing_stage_awards_neutral_not_zero(self, investor, cfg):
        blank = StartupProfile.from_dict({"name": "Blank"})
        component = scoring.score_stage(investor, blank, cfg)
        assert component.neutral_award is True
        assert component.score == pytest.approx(
            cfg.weights.stage * cfg.thresholds.neutral_award_ratio
        )

    def test_no_mandate_stages_awards_neutral(self, investor, startup, cfg):
        investor.mandate.stages = []
        assert scoring.score_stage(investor, startup, cfg).neutral_award is True


class TestSectorScoring:
    def test_in_mandate_sector_scores_well(self, investor, startup, cfg):
        component = scoring.score_sector(investor, startup, cfg)
        assert component.score > cfg.weights.sector * 0.7

    def test_off_thesis_sector_scores_low(self, investor, cfg):
        off = StartupProfile.from_dict(
            {
                "name": "ChainVault",
                "sector": "Web3 / Digital Assets",
                "description": "Token custody and settlement infrastructure for digital assets.",
            }
        )
        assert scoring.score_sector(investor, off, cfg).score < cfg.weights.sector * 0.4


class TestGeographyScoring:
    def test_in_mandate_geography_scores_full(self, investor, startup, cfg):
        assert scoring.score_geography(investor, startup, cfg).score == cfg.weights.geography

    def test_out_of_mandate_geography_scores_zero(self, investor, startup, cfg):
        startup.set_value("headquarters", "Munich, Germany")
        startup.set_value("target_geography", "Europe")
        assert scoring.score_geography(investor, startup, cfg).score == 0


class TestCheckSizeScoring:
    def test_comfortable_check_scores_full(self, investor, startup, cfg):
        assert scoring.score_check_size(investor, startup, cfg).score == cfg.weights.check_size

    def test_round_smaller_than_minimum_check_is_penalised(self, investor, startup, cfg):
        startup.set_value("raise_amount", 300_000)
        component = scoring.score_check_size(investor, startup, cfg)
        assert component.score < cfg.weights.check_size * 0.4
        assert "minimum check" in component.rationale

    def test_company_minimum_above_check_is_penalised(self, investor, startup, cfg):
        startup.set_value("minimum_investment", 5_000_000)
        assert scoring.score_check_size(investor, startup, cfg).score < 4

    def test_fully_committed_round_is_penalised(self, investor, startup, cfg):
        startup.set_value("amount_committed", startup.money("raise_amount"))
        component = scoring.score_check_size(investor, startup, cfg)
        assert "fully committed" in component.rationale

    def test_missing_raise_amount_awards_neutral(self, investor, cfg):
        blank = StartupProfile.from_dict({"name": "Blank"})
        assert scoring.score_check_size(investor, blank, cfg).neutral_award is True


class TestOwnershipScoring:
    def test_achievable_ownership_scores_well(self, investor, startup, cfg):
        assert scoring.score_ownership(investor, startup, cfg).score >= cfg.weights.ownership * 0.8

    def test_expensive_round_reduces_ownership_score(self, investor, startup, cfg):
        startup.set_value("valuation", 200_000_000)
        assert scoring.score_ownership(investor, startup, cfg).score == 0

    def test_missing_valuation_awards_neutral(self, investor, startup, cfg):
        startup.data.pop("valuation")
        assert scoring.score_ownership(investor, startup, cfg).neutral_award is True


class TestReturnScoring:
    def test_large_comparable_exit_supports_target(self, investor, startup, cfg):
        assert (
            scoring.score_return_potential(investor, startup, cfg).score
            == cfg.weights.return_potential
        )

    def test_small_market_fails_the_return_test(self, investor, startup, cfg):
        startup.data.pop("comparable_exit_value")
        startup.set_value("som", 5_000_000)
        assert scoring.score_return_potential(investor, startup, cfg).score < 4

    def test_no_target_multiple_awards_neutral(self, investor, startup, cfg):
        investor.return_profile.target_multiple = None
        assert scoring.score_return_potential(investor, startup, cfg).neutral_award is True


class TestStrategicScoring:
    def test_matching_themes_score_well(self, investor, startup, cfg):
        component = scoring.score_strategic(investor, startup, cfg)
        assert component.score > cfg.weights.strategic * 0.5
        assert "Matches" in component.rationale

    def test_unrelated_company_scores_low(self, investor, cfg):
        unrelated = StartupProfile.from_dict(
            {"name": "Sandcastle", "description": "Artisanal beach furniture rentals."}
        )
        assert scoring.score_strategic(investor, unrelated, cfg).score < cfg.weights.strategic * 0.4


class TestPortfolioScoring:
    def test_no_portfolio_awards_neutral(self, investor, startup, cfg):
        investor.portfolio = []
        analysis = analyze_portfolio(investor, startup)
        assert scoring.score_portfolio(investor, startup, analysis, cfg).neutral_award is True

    def test_competitive_overlap_scores_low(self, investor, cfg):
        clone = StartupProfile.from_dict(
            {
                "name": "EKG Reader",
                "sector": "Medical Devices / Diagnostics",
                "subsector": "automated ECG interpretation",
                "headquarters": "San Diego, CA",
                "business_model": "B2B",
                "description": (
                    "FDA cleared automated ECG interpretation software sold to hospitals "
                    "and cardiology groups."
                ),
            }
        )
        analysis = analyze_portfolio(investor, clone)
        component = scoring.score_portfolio(investor, clone, analysis, cfg)
        assert component.score <= cfg.weights.portfolio * 0.4


class TestOrchestration:
    def test_score_all_returns_every_component(self, investor, startup, cfg):
        analysis = analyze_portfolio(investor, startup)
        components = scoring.score_all(investor, startup, analysis, cfg)
        assert [c.key for c in components] == list(scoring.SCORER_ORDER)

    def test_total_never_exceeds_the_weight_total(self, investor, startup, cfg):
        analysis = analyze_portfolio(investor, startup)
        components = scoring.score_all(investor, startup, analysis, cfg)
        assert scoring.total_score(components) <= cfg.weights.total

    def test_every_component_explains_itself(self, investor, startup, cfg):
        analysis = analyze_portfolio(investor, startup)
        for component in scoring.score_all(investor, startup, analysis, cfg):
            assert component.rationale.strip(), f"{component.key} has no rationale"

    def test_weights_sum_to_one_hundred(self, cfg):
        assert cfg.weights.total == 100.0
