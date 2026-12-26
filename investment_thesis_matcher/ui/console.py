"""The full console: seven tabs for the work the one-click analyzer cannot do.

Mandate editing, portfolio input, per-field provenance review, multi-company
ranking and the JSON record all live here. The analyze surface
(:mod:`investment_thesis_matcher.ui.analyze`) is the front door; this is the
workbench behind it.

Like the analyze surface, this is a thin shell: it collects inputs, hands them to
the engine, and renders what comes back. No analytical logic lives here.
"""

from __future__ import annotations

import json
import logging
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import pandas as pd
import streamlit as st

from investment_thesis_matcher.analysis.thesis_matcher import ThesisMatcher
from investment_thesis_matcher.config import CONFIG, configure_logging
from investment_thesis_matcher.llm.client import get_client
from investment_thesis_matcher.llm.config import VALID_EFFORTS, LLMSettings, load_llm_settings
from investment_thesis_matcher.notifications.config import EmailSettings, load_email_settings
from investment_thesis_matcher.notifications.sender import notify_match, send_test_email
from investment_thesis_matcher.pipeline import RunReport, analyze_many, load_startup
from investment_thesis_matcher.loaders import (
    investor_from_flat,
    load_example_batch,
    load_example_investor,
    load_example_startup,
    load_portfolio_csv,
)
from investment_thesis_matcher.models.investor import (
    MANDATE_DIMENSIONS,
    ConsentStatus,
    ConstraintLevel,
    InvestorProfile,
    InvestorType,
    PortfolioCompany,
    PortfolioStatus,
    RiskTolerance,
)
from investment_thesis_matcher.models.match_result import ConstraintStatus, MatchResult
from investment_thesis_matcher.models.startup import (
    FIELD_REGISTRY,
    FieldCategory,
    StartupProfile,
)
from investment_thesis_matcher.parsers.deck_parser import DeckParseError
from investment_thesis_matcher.reports.json_export import build_record, record_to_json
from investment_thesis_matcher.reports.pdf_generator import generate_pdf_bytes
from investment_thesis_matcher.storage.database import MatchDatabase
from investment_thesis_matcher.ui import theme
from investment_thesis_matcher.utils.normalization import (
    STAGE_LABELS,
    SECTOR_LABELS,
    format_money,
)
from investment_thesis_matcher.utils.validation import (
    validate_deck_path,
    validate_investor,
    validate_startup,
)

configure_logging()
logger = logging.getLogger(__name__)

STAGE_OPTIONS = list(STAGE_LABELS.values())
SECTOR_OPTIONS = list(SECTOR_LABELS.values())
GEOGRAPHY_OPTIONS = [
    "United States", "Canada", "Mexico", "United Kingdom", "Europe", "Nordics",
    "DACH", "Israel", "Middle East", "Africa", "India", "Southeast Asia",
    "Japan", "Australia", "Latin America", "Global",
]
BUSINESS_MODEL_OPTIONS = [
    "B2B SaaS", "B2B", "B2C", "B2B2C", "Marketplace", "Hardware",
    "Licensing / Royalty", "Services", "Usage-Based", "Government / Public Sector",
    "Pharma Partnership",
]


# --------------------------------------------------------------------------- #
# Session helpers
# --------------------------------------------------------------------------- #


def _init_state() -> None:
    defaults: Dict[str, Any] = {
        "investor": None,
        "startups": [],
        "results": [],
        "portfolio_rows": [],
        "status_message": None,
    }
    for key, value in defaults.items():
        st.session_state.setdefault(key, value)


def _seed_from_profile(profile: InvestorProfile) -> None:
    """Copy a loaded profile into the widget-backed session keys."""
    identity, mandate = profile.identity, profile.mandate
    returns, strategic = profile.return_profile, profile.strategic_interests
    exclusions, consent = profile.exclusions, profile.consent

    st.session_state.update(
        {
            "inv_name": identity.name,
            "inv_firm": identity.firm,
            "inv_type": identity.investor_type.value,
            "inv_website": identity.website or "",
            "inv_email": identity.email or "",
            "inv_linkedin": identity.linkedin_url or "",
            "inv_location": identity.location or "",
            "man_stages": [s for s in mandate.stages if s in STAGE_OPTIONS],
            "man_stages_extra": ", ".join(s for s in mandate.stages if s not in STAGE_OPTIONS),
            "man_sectors": [s for s in mandate.sectors if s in SECTOR_OPTIONS],
            "man_sectors_extra": ", ".join(
                s for s in mandate.sectors if s not in SECTOR_OPTIONS
            ),
            "man_subsectors": ", ".join(mandate.subsectors),
            "man_geographies": [g for g in mandate.geographies if g in GEOGRAPHY_OPTIONS],
            "man_geographies_extra": ", ".join(
                g for g in mandate.geographies if g not in GEOGRAPHY_OPTIONS
            ),
            "man_check_min": float(mandate.check_min or 0),
            "man_check_max": float(mandate.check_max or 0),
            "man_check_typical": float(mandate.check_typical or 0),
            "man_ownership": float(mandate.target_ownership_pct or 0),
            "man_lead": bool(mandate.will_lead),
            "man_followon": bool(mandate.follow_on_capacity),
            "man_models": [m for m in mandate.business_models if m in BUSINESS_MODEL_OPTIONS],
            "man_traction": mandate.minimum_traction or "",
            "man_revenue": float(mandate.minimum_revenue or 0),
            "man_maturity": mandate.target_company_maturity or "",
            "ret_multiple": float(returns.target_multiple or 0),
            "ret_irr": float(returns.target_irr_pct or 0),
            "ret_horizon": float(returns.investment_horizon_years or 0),
            "ret_exit": returns.exit_expectations or "",
            "ret_paths": ", ".join(returns.preferred_exit_paths),
            "ret_risk": returns.risk_tolerance.value,
            "str_tech": "\n".join(strategic.technology_themes),
            "str_market": "\n".join(strategic.market_themes),
            "str_corp": "\n".join(strategic.corporate_priorities),
            "str_dist": "\n".join(strategic.distribution_opportunities),
            "str_partner": "\n".join(strategic.partnership_interests),
            "str_geo": "\n".join(strategic.geographic_expansion),
            "str_ip": "\n".join(strategic.intellectual_property_interests),
            "str_data": "\n".join(strategic.data_asset_interests),
            "str_platform": "\n".join(strategic.platform_opportunities),
            "str_impact": "\n".join(strategic.impact_goals),
            "exc_sectors": ", ".join(exclusions.excluded_sectors),
            "exc_geographies": ", ".join(exclusions.excluded_geographies),
            "exc_stages": ", ".join(exclusions.excluded_stages),
            "exc_models": ", ".join(exclusions.excluded_business_models),
            "exc_revenue": float(exclusions.minimum_revenue_required or 0),
            "exc_regulatory": ", ".join(exclusions.regulatory_restrictions),
            "exc_conflict": ", ".join(exclusions.conflict_restrictions),
            "exc_esg": ", ".join(exclusions.esg_restrictions),
            "exc_competitive": ", ".join(exclusions.competitive_conflicts),
            "exc_notes": exclusions.notes or "",
            "con_source": consent.data_source or "",
            "con_status": consent.consent_status.value,
            "con_store": bool(consent.permission_store_profile),
            "con_match": bool(consent.permission_use_for_matching),
            "con_contact": bool(consent.permission_to_contact),
            "con_notes": consent.notes or "",
            "portfolio_rows": [
                {
                    "company": company.company,
                    "sector": company.sector or "",
                    "subsector": company.subsector or "",
                    "geography": company.geography or "",
                    "stage": company.stage or "",
                    "business_model": company.business_model or "",
                    "status": company.status.value,
                    "relationship": company.relationship or "",
                    "description": company.description or "",
                }
                for company in profile.portfolio
            ],
        }
    )
    for dimension in MANDATE_DIMENSIONS:
        st.session_state[f"lvl_{dimension}"] = mandate.level(dimension).value
    st.session_state["investor"] = profile


def _split_csv(value: str) -> List[str]:
    return [part.strip() for part in (value or "").replace("\n", ",").split(",") if part.strip()]


def _lines(value: str) -> List[str]:
    return [part.strip() for part in (value or "").splitlines() if part.strip()]


def _none_if_zero(value: float) -> Optional[float]:
    return float(value) if value else None


def _portfolio_from_rows() -> List[PortfolioCompany]:
    companies: List[PortfolioCompany] = []
    for row in st.session_state.get("portfolio_rows", []):
        name = str(row.get("company") or "").strip()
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
                status=row.get("status") or PortfolioStatus.UNKNOWN.value,
                relationship=row.get("relationship") or None,
                description=row.get("description") or None,
            )
        )
    return companies


def _build_investor() -> InvestorProfile:
    """Assemble an InvestorProfile from the current widget state."""
    get = st.session_state.get
    consent_status = get("con_status", ConsentStatus.UNKNOWN.value)
    payload: Dict[str, Any] = {
        "name": get("inv_name", ""),
        "firm": get("inv_firm", ""),
        "investor_type": get("inv_type", InvestorType.OTHER.value),
        "website": get("inv_website", ""),
        "email": get("inv_email", ""),
        "linkedin_url": get("inv_linkedin", ""),
        "location": get("inv_location", ""),
        "stages": list(get("man_stages", [])) + _split_csv(get("man_stages_extra", "")),
        "sectors": list(get("man_sectors", [])) + _split_csv(get("man_sectors_extra", "")),
        "subsectors": _split_csv(get("man_subsectors", "")),
        "geographies": list(get("man_geographies", []))
        + _split_csv(get("man_geographies_extra", "")),
        "check_min": _none_if_zero(get("man_check_min", 0)),
        "check_max": _none_if_zero(get("man_check_max", 0)),
        "check_typical": _none_if_zero(get("man_check_typical", 0)),
        "target_ownership_pct": _none_if_zero(get("man_ownership", 0)),
        "will_lead": get("man_lead", False),
        "follow_on_capacity": get("man_followon", False),
        "business_models": list(get("man_models", [])),
        "minimum_traction": get("man_traction", ""),
        "minimum_revenue": _none_if_zero(get("man_revenue", 0)),
        "target_company_maturity": get("man_maturity", ""),
        "constraint_levels": {
            dimension: get(f"lvl_{dimension}", ConstraintLevel.PREFERENCE.value)
            for dimension in MANDATE_DIMENSIONS
        },
        "target_multiple": _none_if_zero(get("ret_multiple", 0)),
        "target_irr_pct": _none_if_zero(get("ret_irr", 0)),
        "investment_horizon_years": _none_if_zero(get("ret_horizon", 0)),
        "exit_expectations": get("ret_exit", ""),
        "preferred_exit_paths": _split_csv(get("ret_paths", "")),
        "risk_tolerance": get("ret_risk", RiskTolerance.UNKNOWN.value),
        "technology_themes": _lines(get("str_tech", "")),
        "market_themes": _lines(get("str_market", "")),
        "corporate_priorities": _lines(get("str_corp", "")),
        "distribution_opportunities": _lines(get("str_dist", "")),
        "partnership_interests": _lines(get("str_partner", "")),
        "geographic_expansion": _lines(get("str_geo", "")),
        "intellectual_property_interests": _lines(get("str_ip", "")),
        "data_asset_interests": _lines(get("str_data", "")),
        "platform_opportunities": _lines(get("str_platform", "")),
        "impact_goals": _lines(get("str_impact", "")),
        "excluded_sectors": _split_csv(get("exc_sectors", "")),
        "excluded_geographies": _split_csv(get("exc_geographies", "")),
        "excluded_stages": _split_csv(get("exc_stages", "")),
        "excluded_business_models": _split_csv(get("exc_models", "")),
        "minimum_revenue_required": _none_if_zero(get("exc_revenue", 0)),
        "regulatory_restrictions": _split_csv(get("exc_regulatory", "")),
        "conflict_restrictions": _split_csv(get("exc_conflict", "")),
        "esg_restrictions": _split_csv(get("exc_esg", "")),
        "competitive_conflicts": _split_csv(get("exc_competitive", "")),
        "exclusion_notes": get("exc_notes", ""),
        "data_source": get("con_source", ""),
        "consent_status": consent_status,
        "permission_store_profile": get("con_store", False),
        "permission_use_for_matching": get("con_match", False),
        "permission_to_contact": get("con_contact", False),
        "consent_notes": get("con_notes", ""),
        "portfolio": _portfolio_from_rows(),
    }
    if consent_status == ConsentStatus.EXPLICIT.value:
        existing = st.session_state.get("investor")
        stamp = existing.consent.consent_timestamp if existing else None
        payload["consent_timestamp"] = stamp or datetime.now(timezone.utc)
    return investor_from_flat(payload)


def _llm_settings() -> LLMSettings:
    """Environment settings with the sidebar controls applied on top."""
    settings = load_llm_settings()
    return settings.with_overrides(
        enabled=st.session_state.get("llm_enabled", settings.enabled),
        use_for_extraction=st.session_state.get(
            "llm_extraction", settings.use_for_extraction
        ),
        use_for_narrative=st.session_state.get("llm_narrative", settings.use_for_narrative),
        effort=st.session_state.get("llm_effort", settings.effort),
    )


def _email_settings() -> EmailSettings:
    """Environment settings with the sidebar controls applied on top."""
    settings = load_email_settings()
    # Recipients come only from ITM_EMAIL_TO (default Info@tencapital.group).
    # A visitor cannot redirect reports sent from the TEN Capital address.
    return settings.with_overrides(
        enabled=st.session_state.get("email_enabled", settings.enabled),
    )


def _save_uploaded(uploaded) -> Path:
    directory = Path(tempfile.mkdtemp(prefix="itm_upload_"))
    target = directory / uploaded.name
    target.write_bytes(uploaded.getbuffer())
    return target


# --------------------------------------------------------------------------- #
# Tabs
# --------------------------------------------------------------------------- #


def tab_investor_profile() -> None:
    st.subheader("1. Investor Profile")
    left, right = st.columns(2)
    with left:
        st.text_input("Investor name", key="inv_name")
        st.text_input("Firm name", key="inv_firm")
        st.selectbox(
            "Investor type",
            [t.value for t in InvestorType],
            key="inv_type",
        )
        st.text_input("Location", key="inv_location")
    with right:
        st.text_input("Website", key="inv_website")
        st.text_input("Email", key="inv_email")
        st.text_input("LinkedIn URL", key="inv_linkedin")

    st.markdown("---")
    st.markdown("#### Consent and data handling")
    st.caption(
        "Consent is never inferred. If it has not been captured, leave it as Unknown - "
        "the record will store it as Unknown."
    )
    consent_left, consent_right = st.columns(2)
    with consent_left:
        st.selectbox(
            "Consent status", [c.value for c in ConsentStatus], key="con_status"
        )
        st.text_input("Investor data source", key="con_source")
    with consent_right:
        st.checkbox("Permission to store profile", key="con_store")
        st.checkbox("Permission to use for startup matching", key="con_match")
        st.checkbox("Permission to contact investor", key="con_contact")
    st.text_area("Consent notes", key="con_notes", height=70)

    if st.session_state.get("con_status") == ConsentStatus.DECLINED.value:
        st.error(
            "This investor has declined consent. Matches will be recorded as a hard "
            "constraint failure and must not be used for outreach."
        )


def tab_mandate() -> None:
    st.subheader("2. Investor Mandate")

    st.markdown("#### Where they invest")
    col1, col2 = st.columns(2)
    with col1:
        st.multiselect("Preferred stages", STAGE_OPTIONS, key="man_stages")
        st.text_input("Additional stages (comma separated)", key="man_stages_extra")
        st.multiselect("Preferred sectors", SECTOR_OPTIONS, key="man_sectors")
        st.text_input("Additional sectors (comma separated)", key="man_sectors_extra")
        st.text_input("Preferred subsectors (comma separated)", key="man_subsectors")
    with col2:
        st.multiselect("Preferred geographies", GEOGRAPHY_OPTIONS, key="man_geographies")
        st.text_input("Additional geographies (comma separated)", key="man_geographies_extra")
        st.multiselect("Preferred business models", BUSINESS_MODEL_OPTIONS, key="man_models")
        st.text_input("Target company maturity", key="man_maturity")

    st.markdown("#### Cheque and ownership")
    col3, col4, col5 = st.columns(3)
    with col3:
        st.number_input("Minimum check size ($)", min_value=0.0, step=50000.0, key="man_check_min")
        st.number_input("Maximum check size ($)", min_value=0.0, step=50000.0, key="man_check_max")
    with col4:
        st.number_input(
            "Typical check size ($)", min_value=0.0, step=50000.0, key="man_check_typical"
        )
        st.number_input(
            "Target ownership (%)", min_value=0.0, max_value=100.0, step=0.5, key="man_ownership"
        )
    with col5:
        st.checkbox("Willing to lead", key="man_lead")
        st.checkbox("Follow-on capacity", key="man_followon")

    st.markdown("#### Minimum bar")
    col6, col7 = st.columns(2)
    with col6:
        st.text_input("Minimum traction requirement", key="man_traction")
    with col7:
        st.number_input(
            "Minimum revenue ($)", min_value=0.0, step=50000.0, key="man_revenue"
        )

    st.markdown("#### Return profile")
    col8, col9, col10 = st.columns(3)
    with col8:
        st.number_input("Target return multiple (x)", min_value=0.0, step=0.5, key="ret_multiple")
        st.number_input("Target IRR (%)", min_value=0.0, step=1.0, key="ret_irr")
    with col9:
        st.number_input(
            "Investment horizon (years)", min_value=0.0, step=1.0, key="ret_horizon"
        )
        st.selectbox("Risk tolerance", [r.value for r in RiskTolerance], key="ret_risk")
    with col10:
        st.text_input("Preferred exit pathways (comma separated)", key="ret_paths")
        st.text_input("Exit expectations", key="ret_exit")

    st.markdown("#### How binding is each dimension?")
    st.caption(
        "Preference and Strong preference only move the score. Requirement and Exclusion "
        "can force the constraint status to REVIEW or FAIL."
    )
    level_columns = st.columns(4)
    for index, dimension in enumerate(MANDATE_DIMENSIONS):
        with level_columns[index % 4]:
            st.selectbox(
                dimension.replace("_", " ").title(),
                [level.value for level in ConstraintLevel],
                key=f"lvl_{dimension}",
            )

    st.markdown("#### Strategic interests")
    st.caption("One interest per line. These drive the Strategic Alignment score.")
    strat1, strat2 = st.columns(2)
    with strat1:
        st.text_area("Technology themes", key="str_tech", height=90)
        st.text_area("Market themes", key="str_market", height=90)
        st.text_area("Corporate priorities", key="str_corp", height=90)
        st.text_area("Distribution opportunities", key="str_dist", height=90)
        st.text_area("Partnership interests", key="str_partner", height=90)
    with strat2:
        st.text_area("Geographic expansion", key="str_geo", height=90)
        st.text_area("Intellectual property interests", key="str_ip", height=90)
        st.text_area("Data asset interests", key="str_data", height=90)
        st.text_area("Platform opportunities", key="str_platform", height=90)
        st.text_area("Impact goals", key="str_impact", height=90)

    st.markdown("#### Exclusions")
    st.caption("Anything listed here is a hard stop and will fail the constraint check.")
    exc1, exc2 = st.columns(2)
    with exc1:
        st.text_input("Excluded sectors", key="exc_sectors")
        st.text_input("Excluded geographies", key="exc_geographies")
        st.text_input("Excluded stages", key="exc_stages")
        st.text_input("Excluded business models", key="exc_models")
        st.number_input(
            "Required minimum revenue ($)", min_value=0.0, step=50000.0, key="exc_revenue"
        )
    with exc2:
        st.text_input("Regulatory restrictions", key="exc_regulatory")
        st.text_input("Conflict restrictions", key="exc_conflict")
        st.text_input("ESG restrictions", key="exc_esg")
        st.text_input("Competitive conflicts", key="exc_competitive")
        st.text_input("Notes", key="exc_notes")


def tab_portfolio() -> None:
    st.subheader("3. Portfolio")
    st.caption(
        "Existing holdings drive overlap, diversification and conflict analysis. "
        "Leave empty and Portfolio Fit will score neutrally with reduced confidence."
    )

    theme.uploader_hint("portfolio_csv", ["csv"], CONFIG.max_upload_mb)
    uploaded = st.file_uploader("Import portfolio CSV", type=["csv"], key="portfolio_csv")
    if uploaded is not None and st.button("Load CSV into the table"):
        path = _save_uploaded(uploaded)
        companies = load_portfolio_csv(path)
        st.session_state["portfolio_rows"] = [
            {
                "company": c.company,
                "sector": c.sector or "",
                "subsector": c.subsector or "",
                "geography": c.geography or "",
                "stage": c.stage or "",
                "business_model": c.business_model or "",
                "status": c.status.value,
                "relationship": c.relationship or "",
                "description": c.description or "",
            }
            for c in companies
        ]
        st.success(f"Loaded {len(companies)} portfolio companies.")

    rows = st.session_state.get("portfolio_rows", [])
    frame = pd.DataFrame(
        rows
        or [
            {
                "company": "",
                "sector": "",
                "subsector": "",
                "geography": "",
                "stage": "",
                "business_model": "",
                "status": PortfolioStatus.ACTIVE.value,
                "relationship": "",
                "description": "",
            }
        ]
    )
    edited = st.data_editor(
        frame,
        num_rows="dynamic",
        width="stretch",
        key="portfolio_editor",
        column_config={
            "status": st.column_config.SelectboxColumn(
                "status", options=[s.value for s in PortfolioStatus]
            ),
            "description": st.column_config.TextColumn("description", width="large"),
        },
    )
    st.session_state["portfolio_rows"] = [
        row for row in edited.to_dict("records") if str(row.get("company") or "").strip()
    ]
    st.caption(f"{len(st.session_state['portfolio_rows'])} portfolio companies captured.")


def _startup_summary_frame(startups: List[StartupProfile]) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "Company": profile.company_name,
                "Sector": profile.get("sector") or "-",
                "Stage": profile.get("stage") or "-",
                "HQ": profile.get("headquarters") or "-",
                "Raise": format_money(profile.money("raise_amount")),
                "Fields populated": len(profile.present_fields()),
                "Source": profile.source_file or "Manual / JSON",
            }
            for profile in startups
        ]
    )


def tab_startups() -> None:
    st.subheader("4. Startup / Pitch Deck Upload")

    theme.uploader_hint("deck_uploads", ["pdf", "pptx", "ppt"], CONFIG.max_upload_mb)
    theme.uploader_hint("startup_json_uploads", ["json"], CONFIG.max_upload_mb)
    decks = st.file_uploader(
        "Upload pitch decks (PDF or PPTX). Multiple files are ranked against the mandate.",
        type=["pdf", "pptx", "ppt"],
        accept_multiple_files=True,
        key="deck_uploads",
    )
    json_files = st.file_uploader(
        "Or upload startup JSON (single object or array)",
        type=["json"],
        accept_multiple_files=True,
        key="startup_json_uploads",
    )

    col1, col2, col3 = st.columns(3)
    with col1:
        if st.button("Parse uploaded files", type="primary"):
            settings = _llm_settings()
            parsed: List[StartupProfile] = []
            notes: List[str] = []
            for uploaded in decks or []:
                path = _save_uploaded(uploaded)
                report = validate_deck_path(path, CONFIG.max_upload_mb)
                if not report.ok:
                    st.error(f"{uploaded.name}: " + "; ".join(report.errors))
                    continue
                reader = "Claude" if settings.extraction_enabled else "the rule parser"
                try:
                    with st.spinner(f"Reading {uploaded.name} with {reader}..."):
                        run = RunReport()
                        parsed.append(load_startup(path, get_client(settings), run))
                    notes.append(f"{uploaded.name}: {run.extraction.summary()}")
                    for warning in run.extraction.warnings[:5]:
                        notes.append(f"  - {warning}")
                except DeckParseError as exc:
                    st.error(f"{uploaded.name}: {exc}")
            for uploaded in json_files or []:
                payload = json.loads(uploaded.getvalue().decode("utf-8"))
                items = payload if isinstance(payload, list) else [payload]
                parsed.extend(StartupProfile.from_dict(dict(item)) for item in items)
            if parsed:
                st.session_state["startups"] = parsed
                st.session_state["results"] = []
                st.success(f"Parsed {len(parsed)} company profile(s).")
                for note in notes:
                    st.caption(note)
    with col2:
        if st.button("Load example company"):
            st.session_state["startups"] = [load_example_startup()]
            st.session_state["results"] = []
            st.success("Loaded the bundled example company.")
    with col3:
        if st.button("Load example portfolio of 4"):
            st.session_state["startups"] = load_example_batch()
            st.session_state["results"] = []
            st.success("Loaded four example companies.")

    startups: List[StartupProfile] = st.session_state.get("startups", [])
    if not startups:
        st.info("No companies loaded yet.")
        return

    st.dataframe(_startup_summary_frame(startups), width="stretch", hide_index=True)

    names = [profile.company_name for profile in startups]
    chosen = st.selectbox("Inspect extracted data for", names, key="inspect_company")
    profile = next(p for p in startups if p.company_name == chosen)

    report = validate_startup(profile)
    for warning in report.warnings:
        st.warning(warning)

    rows = [row for row in profile.provenance_table()]
    show_missing = st.checkbox("Show missing fields", value=False, key="show_missing_fields")
    if not show_missing:
        rows = [row for row in rows if row["provenance"] != "Missing"]
    table = pd.DataFrame(rows)[
        ["category", "field", "display", "provenance", "source", "confidence"]
    ].rename(columns={"display": "value"})
    st.dataframe(
        table,
        width="stretch",
        hide_index=True,
        height=320,
    )

    with st.expander("Add or override a field manually"):
        keys = sorted(FIELD_REGISTRY)
        field_key = st.selectbox(
            "Field",
            keys,
            format_func=lambda k: f"{FIELD_REGISTRY[k].category.value} - {FIELD_REGISTRY[k].label}",
            key="manual_field_key",
        )
        value = st.text_input("Value", key="manual_field_value")
        if st.button("Apply override") and value.strip():
            profile.set_value(field_key, value.strip(), source="Manual entry")
            st.session_state["results"] = []
            st.success(f"Set {FIELD_REGISTRY[field_key].label} for {profile.company_name}.")

    if profile.slides:
        with st.expander(f"Source deck text ({len(profile.slides)} slides/pages)"):
            for slide in profile.slides[:40]:
                st.markdown(f"**{slide.label}** - {slide.title or ''}")
                st.caption(slide.text[:800] or "(no extractable text)")


def _status_badge(status: ConstraintStatus) -> str:
    return {"PASS": "🟢 PASS", "REVIEW": "🟠 REVIEW", "FAIL": "🔴 FAIL"}[status.value]


def tab_analysis() -> None:
    st.subheader("5. Match Analysis")
    startups: List[StartupProfile] = st.session_state.get("startups", [])
    if not startups:
        st.info("Load at least one company on the Startup tab first.")
        return

    investor = _build_investor()
    st.session_state["investor"] = investor
    report = validate_investor(investor)
    for error in report.errors:
        st.error(error)
    with st.expander(f"Mandate validation ({len(report.warnings)} warnings)"):
        for warning in report.warnings:
            st.warning(warning)

    settings = _llm_settings()
    if st.button("Run thesis match", type="primary") or not st.session_state.get("results"):
        if not report.ok:
            st.stop()
        stage = (
            "Scoring, then writing the analysis with Claude..."
            if settings.narrative_enabled
            else "Scoring..."
        )
        with st.spinner(stage):
            results, _, run = analyze_many(
                investor, startups, CONFIG, settings, _email_settings()
            )
        st.session_state["results"] = results
        st.session_state["run_report"] = run.as_dict()
        for line in run.lines():
            st.caption(line)
        if run.usage.get("calls"):
            st.caption(
                f"{run.usage['calls']} Claude call(s), "
                f"{run.usage['input_tokens']:,} in / {run.usage['output_tokens']:,} out, "
                f"~${run.usage['estimated_cost_usd']:.2f}"
            )

    results: List[MatchResult] = st.session_state.get("results", [])
    if not results:
        return

    st.markdown("#### Ranked results")
    table = pd.DataFrame(
        [{"Rank": index, **result.summary_row()} for index, result in enumerate(results, 1)]
    )
    table.columns = [
        "Rank", "Company", "Fit Score", "Constraint Status", "Confidence",
        "Major Alignment", "Major Concern", "Recommended Action",
    ]
    st.dataframe(table, width="stretch", hide_index=True)

    names = [result.startup_name for result in results]
    selected = st.selectbox("Select a company for the detailed analysis", names, key="selected_company")
    result = next(r for r in results if r.startup_name == selected)

    metric_columns = st.columns(4)
    metric_columns[0].metric("Thesis fit score", result.score_display)
    metric_columns[1].metric("Constraint status", _status_badge(result.constraint_status))
    metric_columns[2].metric("Recommendation", result.recommendation.short_label)
    metric_columns[3].metric("Analysis confidence", result.confidence_display)
    st.info(f"**{result.recommendation.value}** - {result.recommendation_rationale}")

    st.markdown("#### Scorecard")
    st.dataframe(
        pd.DataFrame(
            [
                {
                    "Component": component.label,
                    "Score": f"{component.score:.1f} / {component.max_points:.0f}",
                    "Rationale": component.rationale,
                    "Data complete": "No (neutral award)" if component.neutral_award else "Yes",
                }
                for component in result.components
            ]
        ),
        width="stretch",
        hide_index=True,
    )

    if result.constraint_findings:
        st.markdown("#### Hard constraints")
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "Dimension": finding.dimension,
                        "Level": finding.level,
                        "Status": finding.status.value,
                        "Explanation": finding.message,
                        "Evidence": finding.evidence or "",
                    }
                    for finding in result.constraint_findings
                ]
            ),
            width="stretch",
            hide_index=True,
        )
    else:
        st.success("No hard constraint issues found against the recorded mandate.")

    align_col, misalign_col = st.columns(2)
    with align_col:
        st.markdown("#### Thesis alignment")
        for point in result.top_alignment(5):
            st.markdown(f"**{point.headline}**  \n{point.detail}")
    with misalign_col:
        st.markdown("#### Thesis misalignment")
        if not result.misalignment:
            st.caption("No misalignment identified.")
        for point in result.top_misalignment(5):
            st.markdown(f"**[{point.severity.value}] {point.headline}**  \n{point.detail}")

    st.markdown("#### Portfolio analysis")
    analysis = result.portfolio_analysis
    st.write(
        f"**Summary:** {analysis.summary}  \n"
        f"**Diversification:** {analysis.diversification.summary}  \n"
        f"**Conflict risk:** {analysis.conflict_risk.value} - {analysis.conflict_rationale}"
    )
    if analysis.overlaps:
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "Company": overlap.company,
                        "Overlap": overlap.overlap_type.value,
                        "Shared dimensions": ", ".join(overlap.dimensions) or "-",
                        "Rationale": overlap.rationale,
                    }
                    for overlap in analysis.overlaps
                ]
            ),
            width="stretch",
            hide_index=True,
        )

    objection_col, diligence_col = st.columns(2)
    with objection_col:
        st.markdown("#### Likely investor objections")
        for objection in result.top_objections(5):
            st.markdown(
                f"**{objection.title}** ({objection.severity})  \n{objection.rationale}  \n"
                f"*Tied to: {objection.tied_to}*"
            )
    with diligence_col:
        st.markdown("#### Diligence priorities")
        for item in result.top_diligence(5):
            st.markdown(
                f"**{item.category}**  \n{item.question}  \n*Why: {item.why_it_matters}*"
            )

    st.markdown("#### Analysis confidence")
    st.dataframe(
        pd.DataFrame(result.confidence_breakdown.as_rows()),
        width="stretch",
        hide_index=True,
    )
    for note in result.confidence_breakdown.notes:
        st.caption(note)
    if result.data_gaps:
        st.caption("Missing data: " + ", ".join(result.data_gaps))


def _selected_result() -> Optional[MatchResult]:
    results: List[MatchResult] = st.session_state.get("results", [])
    if not results:
        return None
    selected = st.session_state.get("selected_company")
    return next((r for r in results if r.startup_name == selected), results[0])


def tab_pdf() -> None:
    st.subheader("6. PDF Report")
    result = _selected_result()
    if result is None:
        st.info("Run a match analysis first.")
        return
    st.write(
        f"One-page Investment Thesis Match report for **{result.startup_name}** / "
        f"**{result.investor_firm or result.investor_name}**."
    )
    pdf_bytes = generate_pdf_bytes(result, CONFIG)
    filename = (
        f"{result.startup_name.replace(' ', '_')}__"
        f"{(result.investor_firm or result.investor_name).replace(' ', '_')}.pdf"
    )
    st.download_button(
        "Download one-page PDF",
        data=pdf_bytes,
        file_name=filename,
        mime="application/pdf",
        type="primary",
    )
    st.caption(f"{len(pdf_bytes) / 1024:.0f} KB - exactly one page, US Letter.")

    email_settings = _email_settings()
    st.markdown("---")
    if not email_settings.available:
        st.caption(f"Email not configured: {email_settings.status_line()}")
    else:
        st.caption(f"Send to {', '.join(email_settings.to)}")
        if st.button("Email this report now"):
            investor: Optional[InvestorProfile] = st.session_state.get("investor")
            startup = next(
                (
                    profile
                    for profile in st.session_state.get("startups", [])
                    if profile.company_name == result.startup_name
                ),
                None,
            )
            with st.spinner("Sending via Resend..."):
                outcome = notify_match(result, investor, startup, email_settings)
            if outcome.sent:
                st.success(outcome.summary())
            else:
                st.error(outcome.summary())


def tab_json() -> None:
    st.subheader("7. JSON Export")
    result = _selected_result()
    if result is None:
        st.info("Run a match analysis first.")
        return
    investor: Optional[InvestorProfile] = st.session_state.get("investor")
    startup = next(
        (
            profile
            for profile in st.session_state.get("startups", [])
            if profile.company_name == result.startup_name
        ),
        None,
    )
    record = build_record(result, investor, startup)
    text = record_to_json(record)
    st.download_button(
        "Download TEN Capital record (JSON)",
        data=text,
        file_name=f"{result.startup_name.replace(' ', '_')}_thesis_match.json",
        mime="application/json",
        type="primary",
    )
    if st.button("Save this match to the database"):
        database = MatchDatabase()
        match_id = database.save_match(result, investor, startup)
        st.success(f"Saved as match {match_id} in {database.path}")
    st.json(record, expanded=False)


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #


def render() -> None:
    """Draw the console. Page config and theming are the router's job."""
    _init_state()

    if st.session_state.get("investor") is None and "inv_name" not in st.session_state:
        _seed_from_profile(load_example_investor())

    st.markdown(
        '<div class="tc-eyebrow">Console</div>'
        '<h1 class="tc-h1">Investment Thesis '
        '<span class="to">Match</span></h1>',
        unsafe_allow_html=True,
    )
    st.caption(
        f"{CONFIG.organization} - score how well a company matches an investor's stated "
        "mandate, and explain why."
    )

    with st.sidebar:
        st.header("Investor profile")
        theme.uploader_hint("investor_json", ["json"], CONFIG.max_upload_mb)
        uploaded = st.file_uploader("Load investor JSON", type=["json"], key="investor_json")
        if uploaded is not None and st.button("Load profile"):
            payload = json.loads(uploaded.getvalue().decode("utf-8"))
            _seed_from_profile(InvestorProfile.from_dict(payload))
            st.session_state["results"] = []
            st.success("Investor profile loaded.")
        if st.button("Reload bundled example investor"):
            _seed_from_profile(load_example_investor())
            st.session_state["results"] = []
            st.rerun()

        current = st.session_state.get("investor")
        if current is not None:
            st.download_button(
                "Download current investor JSON",
                data=json.dumps(current.to_dict(), indent=2, default=str),
                file_name="investor_profile.json",
                mime="application/json",
            )
        st.markdown("---")
        st.header("Claude")
        env_settings = load_llm_settings()
        if not env_settings.api_key:
            st.warning(
                "No ANTHROPIC_API_KEY. Scoring still works and decks are read by the "
                "rule parser, with lower field coverage."
            )
        else:
            st.caption(f"Model `{env_settings.model}`")
            st.checkbox(
                "Use Claude",
                value=env_settings.enabled,
                key="llm_enabled",
                help="Turn off to run the deterministic engine alone.",
            )
            st.checkbox(
                "Read decks with Claude",
                value=env_settings.use_for_extraction,
                key="llm_extraction",
                help="Extracts far more fields than the rule parser, with citations.",
            )
            st.checkbox(
                "Write the analysis with Claude",
                value=env_settings.use_for_narrative,
                key="llm_narrative",
                help="Scores stay deterministic; Claude writes the prose around them.",
            )
            st.selectbox(
                "Reasoning effort",
                list(VALID_EFFORTS),
                index=list(VALID_EFFORTS).index(env_settings.effort),
                key="llm_effort",
                help="Lower effort is faster and cheaper; 'medium' roughly halves latency.",
            )
            if st.button("Test connection"):
                with st.spinner("Calling the Anthropic API..."):
                    check = get_client(_llm_settings()).health_check()
                if check.get("ok"):
                    st.success(
                        f"{check['model']} responded in {check['latency_seconds']}s."
                    )
                else:
                    st.error(check.get("detail", "Unknown error"))

        st.markdown("---")
        st.header("Email")
        email_env = load_email_settings()
        if not email_env.api_key:
            st.warning(
                "No RESEND_API_KEY. Analyses will run but nothing will be emailed."
            )
        else:
            st.caption(f"From `{email_env.sender}`")
            st.checkbox(
                "Email results automatically",
                value=email_env.enabled,
                key="email_enabled",
                help="Sends the report and the JSON record after each analysis run.",
            )
            st.caption(
                "Sends to " + ", ".join(f"`{address}`" for address in email_env.to)
                + ". Recipients are set by ITM_EMAIL_TO on the server, not here."
            )
            if st.button("Send test email"):
                with st.spinner("Sending via Resend..."):
                    outcome = send_test_email(_email_settings())
                if outcome.sent:
                    st.success(outcome.summary())
                else:
                    st.error(outcome.summary())

        st.markdown("---")
        st.caption(f"Engine weights total {CONFIG.weights.total:.0f} points.")
        st.caption(f"Output directory: `{CONFIG.output_dir}`")

    tabs = st.tabs(
        [
            "1. Investor Profile",
            "2. Mandate",
            "3. Portfolio",
            "4. Startups",
            "5. Match Analysis",
            "6. PDF Report",
            "7. JSON Export",
        ]
    )
    with tabs[0]:
        tab_investor_profile()
    with tabs[1]:
        tab_mandate()
    with tabs[2]:
        tab_portfolio()
    with tabs[3]:
        tab_startups()
    with tabs[4]:
        tab_analysis()
    with tabs[5]:
        tab_pdf()
    with tabs[6]:
        tab_json()

