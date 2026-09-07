"""Tests for the normalisation layer -- the foundation everything else sits on."""

from __future__ import annotations

import pytest

from investment_thesis_matcher.utils import normalization as norm


class TestMoney:
    @pytest.mark.parametrize(
        "raw,expected",
        [
            ("$2.5M", 2_500_000),
            ("USD 2,500,000", 2_500_000),
            ("2.5 million", 2_500_000),
            ("£800k", 800_000),
            ("$1.2bn", 1_200_000_000),
            ("4,500,000", 4_500_000),
            (3_000_000, 3_000_000),
            ("$750,000 minimum", 750_000),
        ],
    )
    def test_parses_common_formats(self, raw, expected):
        assert norm.parse_money(raw) == pytest.approx(expected)

    def test_returns_none_for_non_money(self):
        assert norm.parse_money("not a number") is None
        assert norm.parse_money(None) is None

    def test_require_currency_rejects_bare_numbers(self):
        assert norm.parse_money("2500", require_currency=True) is None
        assert norm.parse_money("$2500", require_currency=True) == 2500

    @pytest.mark.parametrize(
        "value,expected",
        [(1_050_000_000, "$1.05B"), (4_500_000, "$4.50M"), (750_000, "$750K"), (None, "n/a")],
    )
    def test_format_money(self, value, expected):
        assert norm.format_money(value) == expected


class TestPercentAndNumbers:
    def test_parse_percent_from_text(self):
        assert norm.parse_percent("gross margin of 78%") == 78.0

    def test_parse_percent_accepts_fractions(self):
        assert norm.parse_percent(0.12) == pytest.approx(12.0)

    def test_parse_multiple(self):
        assert norm.parse_multiple("targeting 10x returns") == 10.0

    def test_parse_year(self):
        assert norm.parse_year("Founded in 2022") == 2022
        assert norm.parse_year("no year here") is None


class TestStages:
    @pytest.mark.parametrize(
        "raw,expected",
        [
            ("Series A", "series_a"),
            ("series-a round", "series_a"),
            ("Pre-Seed", "pre_seed"),
            ("SEED", "seed"),
            ("Seed extension", "seed"),
            ("Series D", "series_d_plus"),
            ("Growth equity", "growth"),
        ],
    )
    def test_normalize_stage(self, raw, expected):
        assert norm.normalize_stage(raw) == expected

    def test_unknown_stage_is_none(self):
        assert norm.normalize_stage("mezzanine widget") is None

    def test_stage_distance(self):
        assert norm.stage_distance("seed", "series_a") == 1
        assert norm.stage_distance("seed", "seed") == 0
        assert norm.stage_distance("seed", None) is None


class TestSectors:
    def test_classifies_healthcare_ai(self):
        sectors = norm.normalize_sectors("AI-powered clinical decision support for hospitals")
        assert "healthcare" in sectors or "ai" in sectors

    def test_classifies_industrial(self):
        assert norm.normalize_sector("Autonomous mobile robots for warehouse picking") in {
            "industrial",
            "mobility",
        }

    def test_unclassifiable_text_returns_empty(self):
        assert norm.normalize_sectors("") == []

    def test_relationship(self):
        assert norm.sector_relationship("healthcare", "healthcare") == "exact"
        assert norm.sector_relationship("healthcare", "biotech") == "adjacent"
        assert norm.sector_relationship("healthcare", "web3") == "distinct"


class TestGeography:
    def test_expands_us_city_to_hierarchy(self):
        tokens = norm.normalize_geography("Austin, TX")
        assert {"texas", "united states", "north america"} <= tokens

    def test_country_alias(self):
        assert "united kingdom" in norm.normalize_geography("London")

    def test_match_inside_mandate(self):
        hit, matched = norm.geography_match("Austin, TX", ["United States", "Canada"])
        assert hit and matched == "United States"

    def test_no_false_match_across_countries(self):
        """Regression: every country used to carry an implicit 'global' token."""
        hit, _ = norm.geography_match("Austin, TX", ["China", "Russia"])
        assert hit is False

    def test_global_mandate_matches_anything(self):
        hit, _ = norm.geography_match("Munich, Germany", ["Global"])
        assert hit is True

    def test_global_company_matches_any_mandate(self):
        hit, _ = norm.geography_match("Global", ["United States"])
        assert hit is True


class TestText:
    def test_truncate_adds_ellipsis(self):
        assert norm.truncate("abcdefghij", 6) == "abc..."

    def test_tokenize_drops_stopwords(self):
        assert "the" not in norm.tokenize("The hospital platform")

    def test_normalize_list_dedupes(self):
        assert norm.normalize_list([" Seed ", "seed", "", None, "Series A"]) == [
            "Seed",
            "Series A",
        ]

    def test_business_model(self):
        assert norm.normalize_business_model("B2B SaaS sold to hospitals") == "b2b_saas"
