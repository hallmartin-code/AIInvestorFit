"""Tests for input validation, loaders and persistence."""

from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest

from investment_thesis_matcher.loaders import (
    investor_from_flat,
    load_investor_csv,
    load_portfolio_csv,
    load_startup_json,
    load_startups_json,
)
from investment_thesis_matcher.models.investor import ConsentStatus, InvestorProfile
from investment_thesis_matcher.models.startup import StartupProfile
from investment_thesis_matcher.storage.database import MatchDatabase
from investment_thesis_matcher.utils.validation import (
    ValidationError,
    ValidationReport,
    validate_deck_path,
    validate_investor,
    validate_startup,
)


class TestInvestorValidation:
    def test_example_profile_has_no_errors(self, investor):
        assert validate_investor(investor).ok

    def test_inverted_check_range_is_an_error(self, investor):
        investor.mandate.check_min = 5_000_000
        investor.mandate.check_max = 1_000_000
        report = validate_investor(investor)
        assert not report.ok
        assert any("Minimum check" in error for error in report.errors)

    def test_out_of_range_ownership_is_an_error(self, investor):
        investor.mandate.target_ownership_pct = 140
        assert not validate_investor(investor).ok

    def test_empty_mandate_warns_but_does_not_block(self):
        profile = investor_from_flat({"name": "Solo Angel"})
        report = validate_investor(profile)
        assert report.ok
        assert len(report.warnings) >= 3

    def test_unknown_consent_is_warned_not_inferred(self):
        profile = investor_from_flat({"name": "Solo Angel"})
        assert profile.consent.consent_status is ConsentStatus.UNKNOWN
        assert any("Consent status is Unknown" in w for w in validate_investor(profile).warnings)

    def test_declined_consent_warns_loudly(self, investor):
        investor.consent.consent_status = ConsentStatus.DECLINED
        assert any("DECLINED" in w for w in validate_investor(investor).warnings)

    def test_raise_if_invalid(self):
        report = ValidationReport(errors=["boom"])
        with pytest.raises(ValidationError):
            report.raise_if_invalid()


class TestStartupValidation:
    def test_inconsistent_market_sizing_warns(self, startup):
        startup.set_value("sam", 20_000_000_000)
        assert any("SAM exceeds TAM" in w for w in validate_startup(startup).warnings)

    def test_committed_above_raise_warns(self, startup):
        startup.set_value("amount_committed", 99_000_000)
        assert any("exceeds the stated raise" in w for w in validate_startup(startup).warnings)

    def test_missing_core_fields_warn(self):
        report = validate_startup(StartupProfile.from_dict({"name": "Thin Co"}))
        assert any("Missing core fields" in w for w in report.warnings)


class TestDeckPathValidation:
    def test_missing_file(self, tmp_path):
        assert not validate_deck_path(tmp_path / "nope.pdf").ok

    def test_wrong_extension(self, tmp_path):
        target = tmp_path / "notes.txt"
        target.write_text("x", encoding="utf-8")
        assert not validate_deck_path(target).ok

    def test_empty_file(self, tmp_path):
        target = tmp_path / "empty.pdf"
        target.write_bytes(b"")
        assert not validate_deck_path(target).ok


class TestLoaders:
    def test_investor_csv(self, tmp_path):
        path = tmp_path / "investors.csv"
        with path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(
                handle,
                fieldnames=["name", "firm", "stages", "sectors", "check_min", "check_max"],
            )
            writer.writeheader()
            writer.writerow(
                {
                    "name": "Ada Chen",
                    "firm": "Foundry Angels",
                    "stages": "Seed; Series A",
                    "sectors": "Healthcare, Software / SaaS",
                    "check_min": "$100k",
                    "check_max": "$500k",
                }
            )
        profiles = load_investor_csv(path)
        assert len(profiles) == 1
        assert profiles[0].mandate.stages == ["Seed", "Series A"]
        assert profiles[0].mandate.check_min == 100_000

    def test_portfolio_csv(self, tmp_path):
        path = tmp_path / "portfolio.csv"
        path.write_text(
            "company,sector,geography,stage,business_model,status\n"
            "Acme Health,Healthcare,Austin TX,Seed,B2B SaaS,Active\n",
            encoding="utf-8",
        )
        companies = load_portfolio_csv(path)
        assert companies[0].company == "Acme Health"
        assert companies[0].normalized_stage == "seed"

    def test_startup_json_array(self, tmp_path):
        path = tmp_path / "startups.json"
        path.write_text(
            json.dumps([{"name": "A", "stage": "Seed"}, {"name": "B", "stage": "Series A"}]),
            encoding="utf-8",
        )
        assert len(load_startups_json(path)) == 2

    def test_single_object_rejects_array_loader_mismatch(self, tmp_path):
        path = tmp_path / "list.json"
        path.write_text(json.dumps([{"name": "A"}]), encoding="utf-8")
        with pytest.raises(ValueError):
            load_startup_json(path)


class TestDatabase:
    def test_round_trips_a_match(self, matcher, investor, startup, tmp_path):
        database = MatchDatabase(tmp_path / "matches.sqlite3")
        result = matcher.match(investor, startup)
        match_id = database.save_match(result, investor, startup)
        assert match_id > 0

        rows = database.list_matches()
        assert rows[0]["startup_name"] == startup.company_name
        assert rows[0]["recommendation"] == result.recommendation.value

        record = database.load_record(match_id)
        assert record["record_type"] == "investor_thesis_match"

    def test_investor_upsert_does_not_duplicate(self, investor, tmp_path):
        database = MatchDatabase(tmp_path / "matches.sqlite3")
        first = database.save_investor(investor)
        second = database.save_investor(investor)
        assert first == second
        assert len(database.list_investors()) == 1

    def test_loads_investor_back(self, investor, tmp_path):
        database = MatchDatabase(tmp_path / "matches.sqlite3")
        investor_id = database.save_investor(investor)
        restored = database.load_investor(investor_id)
        assert isinstance(restored, InvestorProfile)
        assert restored.name == investor.name

    def test_matches_for_startup(self, matcher, investor, startup, tmp_path):
        database = MatchDatabase(tmp_path / "matches.sqlite3")
        database.save_match(matcher.match(investor, startup), investor, startup)
        assert database.matches_for_startup(startup.company_name)
