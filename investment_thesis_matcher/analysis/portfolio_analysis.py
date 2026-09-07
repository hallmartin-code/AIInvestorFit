"""Portfolio overlap and diversification analysis.

Compares a candidate startup against each existing holding on five dimensions
(sector, technology, customer, market/geography, business model) and classifies
the relationship. Competitive overlap is the single most common reason a
technically strong deal is undeliverable, so it is surfaced explicitly and can
escalate the hard-constraint status.
"""

from __future__ import annotations

import logging
from typing import List, Optional, Sequence, Set, Tuple

from ..models.investor import InvestorProfile, PortfolioCompany, PortfolioStatus
from ..models.match_result import (
    ConflictRisk,
    DiversificationImpact,
    OverlapType,
    PortfolioAnalysis,
    PortfolioOverlap,
)
from ..models.startup import StartupProfile
from ..utils.normalization import (
    clean_text,
    jaccard,
    normalize_geography,
    sector_relationship,
    stage_label,
    tokenize,
)

logger = logging.getLogger(__name__)

# Similarity thresholds for descriptor-token overlap.
STRONG_SIMILARITY = 0.28
MODERATE_SIMILARITY = 0.16

# The single canonical ordering of overlap types, from "demands attention" to
# "ignorable". Both the display order and the portfolio score derive from it, so
# the report never says one holding is closest while the score reflects another.
ATTENTION_ORDER = {
    OverlapType.COMPETITIVE: 0,
    OverlapType.POTENTIAL_CONFLICT: 1,
    OverlapType.ADJACENT: 2,
    OverlapType.COMPLEMENTARY: 3,
    OverlapType.NEUTRAL: 4,
}

# Words that, when shared, suggest the two companies chase the same buyer.
_CUSTOMER_HINT_TOKENS = {
    "hospital", "hospitals", "payer", "payors", "payers", "provider", "providers",
    "clinic", "clinics", "pharma", "enterprise", "smb", "consumer", "consumers",
    "developer", "developers", "government", "municipal", "school", "schools",
    "university", "universities", "retailer", "retailers", "manufacturer",
    "manufacturers", "insurer", "insurers", "bank", "banks", "farmer", "farmers",
    "utility", "utilities", "operator", "operators", "carrier", "carriers",
}


def _competitive_conflict_hits(
    investor: InvestorProfile, startup: StartupProfile
) -> List[str]:
    """Explicit competitive-conflict phrases from the mandate found in the deck."""
    blob = startup.text_blob().lower()
    hits: List[str] = []
    for phrase in investor.exclusions.competitive_conflicts:
        needle = clean_text(phrase).lower()
        if needle and needle in blob:
            hits.append(phrase)
    return hits


def _overlap_dimensions(
    startup: StartupProfile, company: PortfolioCompany
) -> Tuple[List[str], float]:
    """Which dimensions the two companies share, plus descriptor similarity."""
    dimensions: List[str] = []

    startup_sector = startup.normalized_sector
    company_sector = company.normalized_sector
    relationship = sector_relationship(startup_sector, company_sector)
    if relationship == "exact":
        dimensions.append("sector")
    elif relationship == "adjacent":
        dimensions.append("adjacent sector")

    startup_tokens = startup.descriptor_tokens()
    company_tokens = company.descriptor_tokens
    similarity = jaccard(startup_tokens, company_tokens)
    if similarity >= MODERATE_SIMILARITY:
        dimensions.append("technology/product")

    shared_customers = (
        startup_tokens & company_tokens & _CUSTOMER_HINT_TOKENS
    )
    if shared_customers:
        dimensions.append("customer")

    startup_geo = startup.hq_geography_tokens | startup.target_geography_tokens
    company_geo = company.geography_tokens
    if startup_geo and company_geo and (startup_geo & company_geo) - {"global"}:
        dimensions.append("geography")

    if (
        startup.normalized_business_model
        and company.normalized_business_model
        and startup.normalized_business_model == company.normalized_business_model
    ):
        dimensions.append("business model")

    return dimensions, similarity


def _classify(
    dimensions: Sequence[str],
    similarity: float,
    explicit_conflict: bool,
    company: PortfolioCompany,
) -> OverlapType:
    """Map shared dimensions onto an overlap classification."""
    if explicit_conflict:
        return OverlapType.COMPETITIVE

    same_sector = "sector" in dimensions
    same_tech = "technology/product" in dimensions
    same_customer = "customer" in dimensions

    if same_sector and same_tech and similarity >= STRONG_SIMILARITY:
        return OverlapType.COMPETITIVE
    if same_sector and same_tech:
        return OverlapType.POTENTIAL_CONFLICT
    if same_sector and same_customer:
        # Same buyer, different product: usually sellable together.
        return OverlapType.COMPLEMENTARY
    if same_sector or "adjacent sector" in dimensions:
        return OverlapType.ADJACENT
    if same_customer and company.status != PortfolioStatus.WRITTEN_OFF:
        return OverlapType.COMPLEMENTARY
    if dimensions:
        return OverlapType.ADJACENT
    return OverlapType.NEUTRAL


def _rationale(
    company: PortfolioCompany,
    overlap_type: OverlapType,
    dimensions: Sequence[str],
    explicit_conflict: bool,
) -> str:
    if explicit_conflict:
        return (
            f"{company.company} is named in the investor's competitive-conflict list "
            "and the deck matches that description."
        )
    if not dimensions:
        return f"No shared sector, technology, customer or geography with {company.company}."
    shared = ", ".join(dimensions)
    verbs = {
        OverlapType.COMPETITIVE: "Directly overlaps",
        OverlapType.POTENTIAL_CONFLICT: "May overlap",
        OverlapType.ADJACENT: "Sits adjacent to",
        OverlapType.COMPLEMENTARY: "Complements",
        OverlapType.NEUTRAL: "Is unrelated to",
    }
    return f"{verbs[overlap_type]} {company.company} on {shared}."


def _diversification(
    investor: InvestorProfile, startup: StartupProfile, overlaps: Sequence[PortfolioOverlap]
) -> DiversificationImpact:
    portfolio = investor.active_portfolio()
    if not portfolio:
        return DiversificationImpact(
            summary="No portfolio supplied, so diversification impact cannot be assessed.",
            risk_effect="Unknown",
        )

    sectors = {c.normalized_sector for c in portfolio if c.normalized_sector}
    stages = {c.normalized_stage for c in portfolio if c.normalized_stage}
    models = {c.normalized_business_model for c in portfolio if c.normalized_business_model}
    geographies: Set[str] = set()
    for company in portfolio:
        geographies |= company.geography_tokens
    tech_tokens: Set[str] = set()
    for company in portfolio:
        tech_tokens |= company.descriptor_tokens

    startup_sector = startup.normalized_sector
    startup_stage = startup.normalized_stage
    startup_model = startup.normalized_business_model
    startup_geo = startup.hq_geography_tokens

    adds_sector = bool(startup_sector) and startup_sector not in sectors
    adds_stage = bool(startup_stage) and startup_stage not in stages
    adds_model = bool(startup_model) and startup_model not in models
    adds_geo = bool(startup_geo) and not (startup_geo - {"global"}) & geographies
    adds_tech = jaccard(startup.descriptor_tokens(), tech_tokens) < MODERATE_SIMILARITY

    impact = DiversificationImpact(
        adds_sector_diversification=adds_sector,
        adds_geographic_diversification=adds_geo,
        adds_stage_diversification=adds_stage,
        adds_business_model_diversification=adds_model,
        adds_technology_diversification=adds_tech,
    )

    added = impact.dimensions_added()
    concentrating = [
        overlap
        for overlap in overlaps
        if overlap.overlap_type
        in (OverlapType.COMPETITIVE, OverlapType.POTENTIAL_CONFLICT)
    ]
    if concentrating:
        impact.risk_effect = "Concentrates"
        impact.summary = (
            f"Concentrates exposure alongside {len(concentrating)} existing holding(s) "
            f"({', '.join(o.company for o in concentrating[:2])}); "
            + (f"adds {', '.join(added)} diversification." if added else "adds no new dimension.")
        )
    elif len(added) >= 3:
        impact.risk_effect = "Diversifies"
        impact.summary = (
            f"Adds {', '.join(added)} diversification across a {len(portfolio)}-company portfolio."
        )
    elif added:
        impact.risk_effect = "Diversifies"
        impact.summary = f"Adds {', '.join(added)} diversification; other dimensions already represented."
    else:
        impact.risk_effect = "Neutral"
        stage_note = stage_label(startup_stage) if startup_stage else "the same stage"
        impact.summary = (
            f"Sector, geography, {stage_note.lower()} and business model are all already "
            "represented in the portfolio; risk profile is broadly unchanged."
        )
    return impact


def _conflict_risk(
    overlaps: Sequence[PortfolioOverlap], explicit_hits: Sequence[str]
) -> Tuple[ConflictRisk, str]:
    if explicit_hits:
        return (
            ConflictRisk.HIGH,
            "Matches an explicit competitive-conflict restriction: "
            + ", ".join(explicit_hits),
        )
    competitive = [o for o in overlaps if o.overlap_type == OverlapType.COMPETITIVE]
    potential = [o for o in overlaps if o.overlap_type == OverlapType.POTENTIAL_CONFLICT]
    if competitive:
        return (
            ConflictRisk.HIGH,
            "Direct competitive overlap with "
            + ", ".join(o.company for o in competitive[:3])
            + ".",
        )
    if potential:
        return (
            ConflictRisk.MODERATE,
            "Possible overlap with "
            + ", ".join(o.company for o in potential[:3])
            + "; confirm product scope before an introduction.",
        )
    if any(o.overlap_type == OverlapType.ADJACENT for o in overlaps):
        return (ConflictRisk.LOW, "Adjacent holdings only; no product-level competition identified.")
    return (ConflictRisk.NONE, "No portfolio conflict identified.")


def analyze_portfolio(
    investor: InvestorProfile, startup: StartupProfile
) -> PortfolioAnalysis:
    """Full portfolio overlap + diversification analysis for one pairing."""
    portfolio = investor.active_portfolio()
    explicit_hits = _competitive_conflict_hits(investor, startup)

    if not portfolio:
        risk, rationale = _conflict_risk([], explicit_hits)
        return PortfolioAnalysis(
            overlaps=[],
            diversification=_diversification(investor, startup, []),
            conflict_risk=risk,
            conflict_rationale=rationale,
            summary=(
                "No portfolio companies supplied; overlap and diversification could not "
                "be assessed."
            ),
            portfolio_size=0,
            data_available=False,
        )

    overlaps: List[PortfolioOverlap] = []
    for company in portfolio:
        dimensions, similarity = _overlap_dimensions(startup, company)
        explicit = any(
            clean_text(hit).lower() in clean_text(company.company).lower()
            or clean_text(company.company).lower() in clean_text(hit).lower()
            for hit in explicit_hits
        )
        overlap_type = _classify(dimensions, similarity, explicit, company)
        overlaps.append(
            PortfolioOverlap(
                company=company.company,
                overlap_type=overlap_type,
                dimensions=dimensions,
                rationale=_rationale(company, overlap_type, dimensions, explicit),
                similarity=round(similarity, 3),
            )
        )

    overlaps.sort(key=lambda o: (ATTENTION_ORDER[o.overlap_type], -o.similarity))

    diversification = _diversification(investor, startup, overlaps)
    risk, rationale = _conflict_risk(overlaps, explicit_hits)

    notable = [o for o in overlaps if o.overlap_type != OverlapType.NEUTRAL]
    if notable:
        summary = (
            f"{len(notable)} of {len(portfolio)} holdings relate to this company; "
            f"closest is {notable[0].company} ({notable[0].overlap_type.value.lower()})."
        )
    else:
        summary = (
            f"None of the {len(portfolio)} portfolio companies overlap with this opportunity."
        )

    return PortfolioAnalysis(
        overlaps=overlaps,
        diversification=diversification,
        conflict_risk=risk,
        conflict_rationale=rationale,
        summary=summary,
        portfolio_size=len(portfolio),
        data_available=True,
    )


def competing_company_names(analysis: PortfolioAnalysis) -> List[str]:
    return [overlap.company for overlap in analysis.competitive_overlaps()]


__all__ = ["ATTENTION_ORDER", "analyze_portfolio", "competing_company_names"]
