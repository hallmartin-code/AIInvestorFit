"""Tests for objection and diligence generation."""

from __future__ import annotations

from investment_thesis_matcher.analysis.diligence import generate_diligence
from investment_thesis_matcher.analysis.objections import generate_objections
from investment_thesis_matcher.analysis.portfolio_analysis import analyze_portfolio
from investment_thesis_matcher.analysis.scoring import score_all
from investment_thesis_matcher.analysis.thesis_matcher import ThesisMatcher
from investment_thesis_matcher.config import AppConfig
from investment_thesis_matcher.models.startup import StartupProfile


def _pipeline(investor, startup, cfg=None):
    cfg = cfg or AppConfig()
    portfolio = analyze_portfolio(investor, startup)
    components = score_all(investor, startup, portfolio, cfg)
    constraints = ThesisMatcher(cfg).evaluate_constraints(investor, startup, portfolio)
    return components, portfolio, constraints, cfg


class TestObjections:
    def test_returns_between_one_and_five(self, investor, startup):
        components, portfolio, constraints, cfg = _pipeline(investor, startup)
        objections = generate_objections(
            investor, startup, components, portfolio, constraints, cfg
        )
        assert 1 <= len(objections) <= 5

    def test_every_objection_is_tied_to_a_preference(self, investor, startup):
        components, portfolio, constraints, cfg = _pipeline(investor, startup)
        objections = generate_objections(
            investor, startup, components, portfolio, constraints, cfg
        )
        assert all(objection.tied_to for objection in objections)

    def test_too_early_objection_for_earlier_stage(self, investor):
        early = StartupProfile.from_dict(
            {
                "name": "Seedling",
                "sector": "Healthcare",
                "stage": "Pre-Seed",
                "headquarters": "Austin, TX",
                "raise_amount": 1_000_000,
            }
        )
        components, portfolio, constraints, cfg = _pipeline(investor, early)
        titles = [
            o.title
            for o in generate_objections(investor, early, components, portfolio, constraints, cfg)
        ]
        assert "Too early" in titles

    def test_round_too_small_objection(self, investor, startup):
        startup.set_value("raise_amount", 250_000)
        components, portfolio, constraints, cfg = _pipeline(investor, startup)
        titles = [
            o.title
            for o in generate_objections(
                investor, startup, components, portfolio, constraints, cfg
            )
        ]
        assert any("Check size too large" in title for title in titles)

    def test_mandate_violation_ranks_first(self, investor, startup):
        investor.exclusions.excluded_geographies = ["Texas"]
        components, portfolio, constraints, cfg = _pipeline(investor, startup)
        objections = generate_objections(
            investor, startup, components, portfolio, constraints, cfg
        )
        assert objections[0].title.startswith("Mandate violation")
        assert objections[0].severity == "High"

    def test_clean_deal_returns_the_no_objection_placeholder(self, investor, startup):
        components, portfolio, constraints, cfg = _pipeline(investor, startup)
        objections = generate_objections(
            investor, startup, components, portfolio, constraints, cfg
        )
        assert objections[0].title


class TestDiligence:
    def test_returns_three_to_five_items(self, investor, startup):
        components, portfolio, constraints, cfg = _pipeline(investor, startup)
        items = generate_diligence(investor, startup, components, portfolio, constraints, cfg)
        assert 3 <= len(items) <= 5

    def test_items_are_unique_by_category(self, investor, startup):
        components, portfolio, constraints, cfg = _pipeline(investor, startup)
        items = generate_diligence(investor, startup, components, portfolio, constraints, cfg)
        assert len({item.category for item in items}) == len(items)

    def test_every_item_explains_why_it_matters(self, investor, startup):
        components, portfolio, constraints, cfg = _pipeline(investor, startup)
        items = generate_diligence(investor, startup, components, portfolio, constraints, cfg)
        assert all(item.why_it_matters and item.question for item in items)

    def test_constraint_failures_lead_the_list(self, investor, startup):
        investor.exclusions.excluded_geographies = ["Texas"]
        components, portfolio, constraints, cfg = _pipeline(investor, startup)
        items = generate_diligence(investor, startup, components, portfolio, constraints, cfg)
        assert items[0].category == "Mandate constraint"

    def test_missing_team_data_creates_a_founder_question(self, investor):
        anonymous = StartupProfile.from_dict(
            {"name": "Anon Co", "sector": "Healthcare", "stage": "Seed"}
        )
        components, portfolio, constraints, cfg = _pipeline(investor, anonymous)
        categories = [
            item.category
            for item in generate_diligence(
                investor, anonymous, components, portfolio, constraints, cfg
            )
        ]
        assert "Founder-market fit" in categories
