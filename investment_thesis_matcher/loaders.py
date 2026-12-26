"""Input loaders: JSON, CSV and flat form dictionaries.

These sit between the raw inputs (a form post, an uploaded CSV, a JSON file) and
the pydantic models, so the Streamlit app, the CLI and any future API share one
implementation of "how an investor profile is read".
"""

from __future__ import annotations

import csv
import json
import logging
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence

from .config import PACKAGE_ROOT
from .models.investor import (
    ConsentRecord,
    Exclusions,
    InvestmentMandate,
    InvestorIdentity,
    InvestorProfile,
    PortfolioCompany,
    ReturnProfile,
    StrategicInterests,
)
from .models.startup import StartupProfile
from .utils.normalization import clean_text, normalize_list

logger = logging.getLogger(__name__)

EXAMPLES_DIR = PACKAGE_ROOT / "examples"
EXAMPLE_INVESTOR = EXAMPLES_DIR / "investor_profile.json"
EXAMPLE_INVESTOR_CORPORATE = EXAMPLES_DIR / "investor_profile_corporate.json"
EXAMPLE_INVESTOR_AGTECH = EXAMPLES_DIR / "investor_profile_agtech.json"
EXAMPLE_INVESTOR_FINTECH = EXAMPLES_DIR / "investor_profile_fintech.json"
EXAMPLE_INVESTOR_CLIMATE = EXAMPLES_DIR / "investor_profile_climate.json"
EXAMPLE_INVESTOR_ENTERPRISE_AI = EXAMPLES_DIR / "investor_profile_enterprise_ai.json"

# Fictional example mandates across sectors, keyed by the label the UI shows.
EXAMPLE_MANDATES: Dict[str, Path] = {
    "Meridian Health Ventures — health tech (example)": EXAMPLE_INVESTOR,
    "Helix Health Systems Ventures — health systems CVC (example)": EXAMPLE_INVESTOR_CORPORATE,
    "Furrowline AgriFood Ventures — agtech & food (example)": EXAMPLE_INVESTOR_AGTECH,
    "Ledgerpoint Capital — fintech (example)": EXAMPLE_INVESTOR_FINTECH,
    "Northwind Transition Fund — climate & energy (example)": EXAMPLE_INVESTOR_CLIMATE,
    "Keystone Software Partners — enterprise software & AI (example)": (
        EXAMPLE_INVESTOR_ENTERPRISE_AI
    ),
}
EXAMPLE_STARTUP = EXAMPLES_DIR / "startup_profile.json"
EXAMPLE_BATCH = EXAMPLES_DIR / "startups_batch.json"


def _read_json(path: str | Path) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


# --------------------------------------------------------------------------- #
# Investor loading
# --------------------------------------------------------------------------- #


def load_investor_json(path: str | Path) -> InvestorProfile:
    """Load an investor profile from a nested JSON document."""
    payload = _read_json(path)
    if not isinstance(payload, Mapping):
        raise ValueError(f"Investor JSON must be an object, got {type(payload).__name__}")
    profile = InvestorProfile.from_dict(dict(payload))
    logger.info("Loaded investor profile '%s' from %s", profile.name, path)
    return profile


def _split(value: Any) -> List[str]:
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        return normalize_list(list(value))
    return normalize_list(str(value).replace(";", ",").split(","))


def investor_from_flat(payload: Mapping[str, Any]) -> InvestorProfile:
    """Build an investor profile from a flat mapping (a form post or CSV row).

    Keys map onto the nested model using dotted or underscored names, e.g.
    ``check_min``, ``stages``, ``excluded_sectors``, ``consent_status``.
    """
    data = {str(k).strip(): v for k, v in payload.items()}

    identity = InvestorIdentity(
        name=clean_text(data.get("name") or data.get("investor_name") or "Unnamed investor"),
        firm=clean_text(data.get("firm") or data.get("firm_name") or ""),
        investor_type=data.get("investor_type") or "Other",
        website=data.get("website") or None,
        email=data.get("email") or None,
        linkedin_url=data.get("linkedin_url") or data.get("linkedin") or None,
        location=data.get("location") or None,
    )

    mandate = InvestmentMandate(
        stages=_split(data.get("stages")),
        sectors=_split(data.get("sectors")),
        subsectors=_split(data.get("subsectors")),
        geographies=_split(data.get("geographies")),
        check_min=data.get("check_min"),
        check_max=data.get("check_max"),
        check_typical=data.get("check_typical"),
        target_ownership_pct=data.get("target_ownership_pct"),
        will_lead=data.get("will_lead"),
        follow_on_capacity=data.get("follow_on_capacity"),
        business_models=_split(data.get("business_models")),
        minimum_traction=data.get("minimum_traction") or None,
        minimum_revenue=data.get("minimum_revenue"),
        target_company_maturity=data.get("target_company_maturity") or None,
        constraint_levels=dict(data.get("constraint_levels") or {}),
    )

    returns = ReturnProfile(
        target_multiple=data.get("target_multiple"),
        target_irr_pct=data.get("target_irr_pct"),
        investment_horizon_years=data.get("investment_horizon_years"),
        exit_expectations=data.get("exit_expectations") or None,
        preferred_exit_paths=_split(data.get("preferred_exit_paths")),
        risk_tolerance=data.get("risk_tolerance") or "Unknown",
    )

    strategic = StrategicInterests(
        technology_themes=_split(data.get("technology_themes")),
        market_themes=_split(data.get("market_themes")),
        corporate_priorities=_split(data.get("corporate_priorities")),
        distribution_opportunities=_split(data.get("distribution_opportunities")),
        partnership_interests=_split(data.get("partnership_interests")),
        geographic_expansion=_split(data.get("geographic_expansion")),
        intellectual_property_interests=_split(data.get("intellectual_property_interests")),
        data_asset_interests=_split(data.get("data_asset_interests")),
        platform_opportunities=_split(data.get("platform_opportunities")),
        impact_goals=_split(data.get("impact_goals")),
    )

    exclusions = Exclusions(
        excluded_sectors=_split(data.get("excluded_sectors")),
        excluded_geographies=_split(data.get("excluded_geographies")),
        excluded_stages=_split(data.get("excluded_stages")),
        excluded_business_models=_split(data.get("excluded_business_models")),
        minimum_revenue_required=data.get("minimum_revenue_required"),
        regulatory_restrictions=_split(data.get("regulatory_restrictions")),
        conflict_restrictions=_split(data.get("conflict_restrictions")),
        esg_restrictions=_split(data.get("esg_restrictions")),
        competitive_conflicts=_split(data.get("competitive_conflicts")),
        notes=data.get("exclusion_notes") or None,
    )

    consent = ConsentRecord(
        data_source=data.get("data_source") or None,
        consent_status=data.get("consent_status") or "Unknown",
        consent_timestamp=data.get("consent_timestamp"),
        permission_store_profile=data.get("permission_store_profile"),
        permission_use_for_matching=data.get("permission_use_for_matching"),
        permission_to_contact=data.get("permission_to_contact"),
        notes=data.get("consent_notes") or None,
    )

    portfolio = [
        company if isinstance(company, PortfolioCompany) else PortfolioCompany.model_validate(company)
        for company in (data.get("portfolio") or [])
    ]

    return InvestorProfile(
        identity=identity,
        mandate=mandate,
        return_profile=returns,
        strategic_interests=strategic,
        exclusions=exclusions,
        portfolio=portfolio,
        consent=consent,
        profile_id=data.get("profile_id") or None,
    )


def load_investor_csv(path: str | Path) -> List[InvestorProfile]:
    """Load one investor per row from a CSV with flat column names."""
    profiles: List[InvestorProfile] = []
    with Path(path).open(newline="", encoding="utf-8-sig") as handle:
        for row in csv.DictReader(handle):
            cleaned = {k: v for k, v in row.items() if k and v not in (None, "")}
            profiles.append(investor_from_flat(cleaned))
    logger.info("Loaded %d investor profile(s) from %s", len(profiles), path)
    return profiles


def load_investor_upload(filename: str, data: bytes) -> InvestorProfile:
    """Read one investor mandate from an uploaded file.

    Accepts the nested JSON profile the console exports, a flat JSON object with
    the same column names as the CSV, or a CSV whose first data row is the
    mandate. Raises ``ValueError`` with a readable message on anything else.
    """
    suffix = Path(filename).suffix.lower()
    text = data.decode("utf-8-sig")
    if suffix == ".json":
        try:
            payload = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ValueError(f"That file is not valid JSON ({exc.msg}, line {exc.lineno}).")
        if isinstance(payload, list):
            if not payload:
                raise ValueError("The JSON list is empty.")
            payload = payload[0]
        if not isinstance(payload, Mapping):
            raise ValueError("The JSON must be an object describing one investor.")
        if any(key in payload for key in ("identity", "mandate", "return_profile")):
            return InvestorProfile.from_dict(dict(payload))
        return investor_from_flat(payload)
    if suffix == ".csv":
        rows = list(csv.DictReader(text.splitlines()))
        if not rows:
            raise ValueError("The CSV has a header but no investor row.")
        cleaned = {k: v for k, v in rows[0].items() if k and v not in (None, "")}
        return investor_from_flat(cleaned)
    raise ValueError("Upload the mandate as .json or .csv.")


def load_portfolio_csv(path: str | Path) -> List[PortfolioCompany]:
    """Load portfolio companies from a CSV.

    Expected columns (all optional except ``company``): company, sector,
    subsector, geography, stage, business_model, investment_date, status,
    relationship, strategic_notes, description.
    """
    companies: List[PortfolioCompany] = []
    with Path(path).open(newline="", encoding="utf-8-sig") as handle:
        for row in csv.DictReader(handle):
            name = clean_text(row.get("company") or row.get("name") or "")
            if not name:
                continue
            companies.append(
                PortfolioCompany(
                    company=name,
                    sector=row.get("sector") or None,
                    subsector=row.get("subsector") or None,
                    geography=row.get("geography") or None,
                    stage=row.get("stage") or None,
                    business_model=row.get("business_model") or None,
                    investment_date=row.get("investment_date") or None,
                    status=row.get("status") or "Unknown",
                    relationship=row.get("relationship") or None,
                    strategic_notes=row.get("strategic_notes") or None,
                    description=row.get("description") or None,
                )
            )
    logger.info("Loaded %d portfolio companies from %s", len(companies), path)
    return companies


# --------------------------------------------------------------------------- #
# Startup loading
# --------------------------------------------------------------------------- #


def load_startup_json(path: str | Path) -> StartupProfile:
    """Load a single startup profile (flat or fully serialised form)."""
    payload = _read_json(path)
    if isinstance(payload, list):
        raise ValueError(
            f"{path} contains a list; use load_startups_json for multi-company files."
        )
    profile = StartupProfile.from_dict(dict(payload))
    logger.info("Loaded startup profile '%s' from %s", profile.company_name, path)
    return profile


def load_startups_json(path: str | Path) -> List[StartupProfile]:
    """Load a list of startup profiles from a JSON array."""
    payload = _read_json(path)
    if isinstance(payload, Mapping):
        payload = [payload]
    profiles = [StartupProfile.from_dict(dict(item)) for item in payload]
    logger.info("Loaded %d startup profile(s) from %s", len(profiles), path)
    return profiles


def load_example_investor() -> InvestorProfile:
    return load_investor_json(EXAMPLE_INVESTOR)


def load_example_startup() -> StartupProfile:
    return load_startup_json(EXAMPLE_STARTUP)


def load_example_batch() -> List[StartupProfile]:
    return [load_example_startup()] + load_startups_json(EXAMPLE_BATCH)


def load_example_investors() -> List[InvestorProfile]:
    return [
        load_investor_json(EXAMPLE_INVESTOR),
        load_investor_json(EXAMPLE_INVESTOR_CORPORATE),
    ]


__all__ = [
    "EXAMPLES_DIR",
    "EXAMPLE_BATCH",
    "EXAMPLE_INVESTOR",
    "EXAMPLE_INVESTOR_AGTECH",
    "EXAMPLE_INVESTOR_CLIMATE",
    "EXAMPLE_INVESTOR_CORPORATE",
    "EXAMPLE_INVESTOR_ENTERPRISE_AI",
    "EXAMPLE_INVESTOR_FINTECH",
    "EXAMPLE_MANDATES",
    "EXAMPLE_STARTUP",
    "load_investor_upload",
    "investor_from_flat",
    "load_example_batch",
    "load_example_investor",
    "load_example_investors",
    "load_example_startup",
    "load_investor_csv",
    "load_investor_json",
    "load_portfolio_csv",
    "load_startup_json",
    "load_startups_json",
]
