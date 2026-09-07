"""End-to-end tests for the matching engine: constraints, confidence, ranking."""

from __future__ import annotations

import pytest

from investment_thesis_matcher.analysis.thesis_matcher import ThesisMatcher
from investment_thesis_matcher.models.investor import ConsentStatus, ConstraintLevel
from investment_thesis_matcher.models.match_result import (
    ConstraintStatus,
    MismatchSeverity,
    Recommendation,
)
from investment_thesis_matcher.models.startup import StartupProfile


class TestHappyPath:
    def test_strong_fit_passes_and_is_recommended(self, matcher, investor, startup):
        result = matcher.match(investor, startup)
        assert result.constraint_status is ConstraintStatus.PASS
        assert result.overall_score > 80
        assert result.recommendation in (
            Recommendation.HIGH_PRIORITY,
            Recommendation.INTRODUCE,
        )
        assert result.recommendation_rationale

    def test_result_carries_full_explanation(self, matcher, investor, startup):
        result = matcher.match(investor, startup)
        assert len(result.components) == 8
        assert result.alignment
        assert result.objections
        assert result.diligence
        assert result.mandate_snapshot["stages"]
        assert result.startup_snapshot["sector"]["provenance"]

    def test_confidence_is_a_percentage(self, matcher, investor, startup):
        result = matcher.match(investor, startup)
        assert 0 <= result.confidence <= 100


class TestHardConstraints:
    def test_excluded_sector_fails(self, matcher, investor):
        crypto = StartupProfile.from_dict(
            {
                "name": "ChainVault",
                "sector": "Web3 / Digital Assets",
                "stage": "Seed",
                "headquarters": "Austin, TX",
                "description": "Token custody infrastructure for digital assets.",
                "raise_amount": 4_000_000,
            }
        )
        result = matcher.match(investor, crypto)
        assert result.constraint_status is ConstraintStatus.FAIL
        assert result.recommendation is Recommendation.DO_NOT_INTRODUCE
        assert any("sector" in f.dimension for f in result.failed_constraints())

    def test_geography_requirement_fails(self, matcher, investor, batch):
        brightloom = next(b for b in batch if "Brightloom" in b.company_name)
        result = matcher.match(investor, brightloom)
        assert result.constraint_status is ConstraintStatus.FAIL
        assert any("geograph" in f.dimension for f in result.failed_constraints())

    def test_stage_requirement_fails(self, matcher, investor, batch):
        meadowlark = next(b for b in batch if "Meadowlark" in b.company_name)
        result = matcher.match(investor, meadowlark)
        assert result.constraint_status is ConstraintStatus.FAIL

    def test_competitive_conflict_phrase_fails(self, matcher, investor, batch):
        vantage = next(b for b in batch if "Vantage" in b.company_name)
        result = matcher.match(investor, vantage)
        assert result.constraint_status is ConstraintStatus.FAIL

    def test_failed_constraint_caps_the_headline_score(self, matcher, investor, startup):
        """A violation must not be able to hide behind an otherwise strong score."""
        clean = matcher.match(investor, startup)
        investor.exclusions.excluded_geographies = ["Texas"]
        capped = matcher.match(investor, startup)
        assert clean.overall_score > 80
        assert capped.constraint_status is ConstraintStatus.FAIL
        assert capped.overall_score <= matcher.config.bands.fail_score_cap
        assert "capped" in capped.recommendation_rationale

    def test_violation_appears_as_a_misalignment(self, matcher, investor, startup):
        investor.exclusions.excluded_geographies = ["Texas"]
        result = matcher.match(investor, startup)
        assert any(
            point.severity is MismatchSeverity.VIOLATION for point in result.misalignment
        )

    def test_declined_consent_blocks_the_match(self, matcher, investor, startup):
        investor.consent.consent_status = ConsentStatus.DECLINED
        result = matcher.match(investor, startup)
        assert result.constraint_status is ConstraintStatus.FAIL
        assert result.consent_status == "Declined"

    def test_soft_preference_does_not_fail(self, matcher, investor, startup):
        investor.mandate.constraint_levels["geography"] = ConstraintLevel.PREFERENCE
        startup.set_value("headquarters", "Munich, Germany")
        result = matcher.match(investor, startup)
        assert result.constraint_status is not ConstraintStatus.FAIL

    def test_revenue_requirement_below_floor_fails(self, matcher, investor, startup):
        investor.exclusions.minimum_revenue_required = 10_000_000
        result = matcher.match(investor, startup)
        assert result.constraint_status is ConstraintStatus.FAIL


class TestMissingData:
    def test_missing_data_lowers_confidence_not_score(self, matcher, investor, startup):
        full = matcher.match(investor, startup)
        sparse = StartupProfile.from_dict(
            {
                "name": startup.company_name,
                "sector": startup.get("sector"),
                "stage": startup.get("stage"),
                "headquarters": startup.get("headquarters"),
            }
        )
        thin = matcher.match(investor, sparse)
        assert thin.confidence < full.confidence
        # Neutral awards keep the score in a defensible middle band.
        assert thin.overall_score > 40
        assert any(component.neutral_award for component in thin.components)

    def test_data_gaps_are_listed(self, matcher, investor):
        sparse = StartupProfile.from_dict({"name": "Sparse Co"})
        result = matcher.match(investor, sparse)
        assert "Revenue" in result.data_gaps
        assert result.confidence_breakdown.notes


class TestRanking:
    def test_batch_ranks_passes_above_failures(self, matcher, investor, batch):
        results = matcher.match_many_startups(investor, batch)
        statuses = [r.constraint_status.severity for r in results]
        assert statuses == sorted(statuses)

    def test_summary_row_has_the_required_columns(self, matcher, investor, batch):
        row = matcher.match_many_startups(investor, batch)[0].summary_row()
        assert set(row) == {
            "company", "fit_score", "constraint_status", "confidence",
            "major_alignment", "major_concern", "recommended_action",
        }

    def test_reverse_workflow_ranks_investors(self, matcher, startup):
        from investment_thesis_matcher.loaders import load_example_investors

        results = matcher.match_many_investors(startup, load_example_investors())
        assert len(results) == 2
        ranks = [r.recommendation.rank for r in results]
        assert ranks == sorted(ranks)
        row = results[0].investor_row()
        assert row["likelihood_of_interest"]
        assert row["outreach_priority"]


class TestConfigurability:
    def test_reweighting_changes_the_score(self, investor, startup, config):
        heavy = config.with_overrides({"weights": {"sector": 40.0, "stage": 0.0}})
        base = ThesisMatcher(config).match(investor, startup)
        tuned = ThesisMatcher(heavy).match(investor, startup)
        assert tuned.max_score == pytest.approx(105.0)
        assert tuned.overall_score != base.overall_score

    def test_recommendation_bands_are_configurable(self, investor, startup, config):
        strict = config.with_overrides({"bands": {"high_priority": 99.0}})
        result = ThesisMatcher(strict).match(investor, startup)
        assert result.recommendation is not Recommendation.HIGH_PRIORITY
