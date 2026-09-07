"""Tests for the investor and startup data models."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from investment_thesis_matcher.models.investor import (
    ConsentRecord,
    ConsentStatus,
    ConstraintLevel,
    InvestmentMandate,
    InvestorIdentity,
    InvestorProfile,
    PortfolioCompany,
)
from investment_thesis_matcher.models.startup import (
    DataPoint,
    Provenance,
    StartupProfile,
)


class TestInvestorModel:
    def test_requires_a_name(self):
        with pytest.raises(ValidationError):
            InvestorIdentity(name="")

    def test_mandate_coerces_money_strings(self):
        mandate = InvestmentMandate(check_min="$500k", check_max="2.5M")
        assert mandate.check_min == 500_000
        assert mandate.check_max == 2_500_000

    def test_mandate_coerces_comma_separated_lists(self):
        mandate = InvestmentMandate(stages="Seed, Series A")
        assert mandate.stages == ["Seed", "Series A"]

    def test_likely_check_prefers_typical(self):
        mandate = InvestmentMandate(check_min=1, check_max=3, check_typical=2)
        assert mandate.likely_check() == 2

    def test_likely_check_falls_back_to_midpoint(self):
        mandate = InvestmentMandate(check_min=1_000_000, check_max=3_000_000)
        assert mandate.likely_check() == 2_000_000

    def test_constraint_level_defaults_to_preference(self):
        mandate = InvestmentMandate()
        assert mandate.level("stage") is ConstraintLevel.PREFERENCE
        assert not mandate.level("stage").is_binding

    def test_requirement_is_binding(self):
        assert ConstraintLevel.REQUIREMENT.is_binding
        assert ConstraintLevel.EXCLUSION.is_binding

    def test_example_profile_completeness(self, investor: InvestorProfile):
        assert investor.mandate_completeness() > 0.8
        assert investor.portfolio_completeness() > 0.8

    def test_active_portfolio_excludes_exits(self, investor: InvestorProfile):
        assert all(c.status.value != "Exited" for c in investor.active_portfolio())

    def test_round_trips_through_dict(self, investor: InvestorProfile):
        clone = InvestorProfile.from_dict(investor.to_dict())
        assert clone.name == investor.name
        assert len(clone.portfolio) == len(investor.portfolio)


class TestConsent:
    def test_unknown_by_default_never_inferred(self):
        consent = ConsentRecord()
        assert consent.consent_status is ConsentStatus.UNKNOWN
        assert consent.is_actionable() is False

    def test_actionable_requires_explicit_and_permission(self):
        consent = ConsentRecord(
            consent_status=ConsentStatus.EXPLICIT, permission_use_for_matching=True
        )
        assert consent.is_actionable() is True

    def test_explicit_without_permission_is_not_actionable(self):
        consent = ConsentRecord(consent_status=ConsentStatus.EXPLICIT)
        assert consent.is_actionable() is False


class TestPortfolioCompany:
    def test_parses_dates_in_several_formats(self):
        assert PortfolioCompany(company="X", investment_date="2023-04-11").investment_date
        assert PortfolioCompany(company="X", investment_date="2023").investment_date
        assert PortfolioCompany(company="X", investment_date="nonsense").investment_date is None

    def test_normalizes_taxonomy_fields(self):
        company = PortfolioCompany(
            company="PulseGrid", sector="Healthcare", stage="Series A",
            business_model="B2B SaaS", geography="Nashville, TN",
        )
        assert company.normalized_sector == "healthcare"
        assert company.normalized_stage == "series_a"
        assert company.normalized_business_model == "b2b_saas"
        assert "united states" in company.geography_tokens


class TestStartupModel:
    def test_missing_field_is_falsy_and_labelled(self):
        profile = StartupProfile()
        point = profile.point("revenue")
        assert not point
        assert point.provenance is Provenance.MISSING
        assert profile.source_of("revenue") == "Missing"

    def test_rejects_unknown_field_keys(self):
        with pytest.raises(KeyError):
            StartupProfile().set("not_a_field", DataPoint.provided(1))

    def test_flat_dict_marks_values_as_provided(self):
        profile = StartupProfile.from_dict(
            {"name": "Acme", "revenue": 100_000, "_source": "Form"}
        )
        assert profile.point("revenue").provenance is Provenance.PROVIDED
        assert profile.point("revenue").source == "Form"

    def test_best_revenue_prefers_revenue_then_arr_then_mrr(self):
        profile = StartupProfile.from_dict({"name": "A", "mrr": 100_000})
        assert profile.best_revenue == 1_200_000
        profile.set_value("arr", 2_000_000)
        assert profile.best_revenue == 2_000_000

    def test_remaining_allocation(self, startup: StartupProfile):
        assert startup.remaining_allocation == pytest.approx(2_900_000)

    def test_completeness_is_a_ratio(self, startup: StartupProfile):
        assert 0.0 < startup.completeness() <= 1.0

    def test_provenance_table_covers_every_registered_field(self, startup: StartupProfile):
        from investment_thesis_matcher.models.startup import FIELD_REGISTRY

        assert len(startup.provenance_table()) == len(FIELD_REGISTRY)

    def test_datapoint_constructors_set_provenance(self):
        assert DataPoint.extracted(1, "Slide 3").provenance is Provenance.EXTRACTED
        assert DataPoint.calculated(1, "x").provenance is Provenance.CALCULATED
        assert DataPoint.inferred(1, "x").provenance is Provenance.INFERRED
        assert DataPoint.missing().provenance is Provenance.MISSING
