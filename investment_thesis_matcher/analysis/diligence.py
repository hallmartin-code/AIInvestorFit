"""Diligence priority generation.

The output answers one question: *what would have to be true for this investor
to change their mind?* Priorities are driven by decision-relevance -- an
unresolved item that could flip the recommendation ranks above one that would
merely refine it.
"""

from __future__ import annotations

import logging
from typing import Dict, List, Optional, Sequence

from ..config import CONFIG, AppConfig
from ..models.investor import InvestorProfile
from ..models.match_result import (
    ComponentScore,
    ConstraintFinding,
    ConstraintStatus,
    DiligenceItem,
    OverlapType,
    PortfolioAnalysis,
)
from ..models.startup import StartupProfile
from ..utils.normalization import clean_text, format_money, format_percent, sector_label

logger = logging.getLogger(__name__)

_CLINICAL_SECTORS = {"biotech", "medtech", "healthcare"}
_DEEPTECH_SECTORS = {"semiconductors", "aerospace_defense", "climate", "industrial"}


def _component(components: Sequence[ComponentScore], key: str) -> Optional[ComponentScore]:
    return next((c for c in components if c.key == key), None)


def generate_diligence(
    investor: InvestorProfile,
    startup: StartupProfile,
    components: Sequence[ComponentScore],
    portfolio: PortfolioAnalysis,
    constraints: Sequence[ConstraintFinding],
    cfg: AppConfig = CONFIG,
) -> List[DiligenceItem]:
    """Return the highest-value diligence questions for this pairing, ranked."""
    items: List[DiligenceItem] = []
    company = startup.company_name
    mandate = investor.mandate

    def add(question: str, category: str, why: str, priority: float) -> None:
        items.append(
            DiligenceItem(
                question=question,
                category=category,
                why_it_matters=why,
                priority=priority,
            )
        )

    # -- anything that could clear or confirm a hard constraint ------------- #
    for finding in constraints:
        if finding.status == ConstraintStatus.FAIL:
            add(
                f"Confirm whether the {finding.dimension} conflict is real: {finding.message}",
                "Mandate constraint",
                "A failed constraint blocks the introduction regardless of the fit score.",
                100.0,
            )
        elif finding.status == ConstraintStatus.REVIEW:
            add(
                f"Resolve the open {finding.dimension} question: {finding.message}",
                "Mandate constraint",
                "This determines whether the deal is investable under the current mandate.",
                88.0,
            )

    # -- portfolio conflict ------------------------------------------------- #
    for overlap in portfolio.overlaps:
        if overlap.overlap_type in (OverlapType.COMPETITIVE, OverlapType.POTENTIAL_CONFLICT):
            add(
                f"Map {company}'s product scope against {overlap.company} to establish whether "
                "the two compete for the same buyer and budget.",
                "Competitive moat",
                "A live portfolio conflict is the fastest route to a pass and can create "
                "information-sharing problems.",
                90.0,
            )
            break

    # -- revenue quality ---------------------------------------------------- #
    revenue = startup.best_revenue
    if revenue:
        add(
            f"Break down the {format_money(revenue)} revenue by contract type, recognition "
            "basis and customer concentration.",
            "Revenue quality",
            "Pilot, grant and one-off revenue do not underwrite the growth case that the "
            "return model depends on.",
            78.0,
        )
    elif mandate.minimum_revenue:
        add(
            f"Establish the current revenue run-rate against the mandate's "
            f"{format_money(mandate.minimum_revenue)} threshold, and the path to it.",
            "Revenue quality",
            "The mandate sets a revenue floor that the deck does not evidence.",
            86.0,
        )
    else:
        add(
            "Establish the current revenue run-rate, pipeline conversion and how much is "
            "contracted versus forecast.",
            "Revenue quality",
            "No revenue figure was found, so commercial validation is unproven.",
            74.0,
        )

    # -- customer validation ------------------------------------------------ #
    customers = startup.number("customer_count")
    if not customers and not startup.get("contracts"):
        add(
            "Speak with two to three named customers or pilot partners about willingness to "
            "pay and deployment status.",
            "Customer validation",
            "Customer evidence is the cheapest way to falsify the demand thesis.",
            80.0,
        )
    elif startup.get("customer_concentration"):
        add(
            f"Quantify customer concentration ({clean_text(str(startup.get('customer_concentration')))[:60]}) "
            "and contractual renewal terms.",
            "Customer validation",
            "Concentrated revenue makes the growth case dependent on a small number of renewals.",
            70.0,
        )

    # -- valuation and terms ------------------------------------------------ #
    valuation = startup.money("valuation")
    if valuation is None:
        add(
            "Obtain the priced valuation or cap, the security terms and the current close "
            "status of the round.",
            "Deal terms",
            "Without valuation terms, neither ownership nor return capacity can be modelled.",
            84.0,
        )
    else:
        ownership = _component(components, "ownership")
        if ownership and not ownership.neutral_award and ownership.ratio < 0.7:
            add(
                f"Test whether allocation can be increased to reach the "
                f"{format_percent(mandate.target_ownership_pct)} ownership target.",
                "Deal terms",
                "Ownership below target changes the fund's return maths on this position.",
                72.0,
            )

    # -- capital requirements ----------------------------------------------- #
    raise_amount = startup.money("raise_amount")
    if raise_amount and not startup.get("use_of_funds"):
        add(
            f"Obtain a line-item use of proceeds for the {format_money(raise_amount)} round and "
            "the milestones it funds.",
            "Capital requirements",
            "Total capital to the next value inflection determines dilution and follow-on need.",
            76.0,
        )
    else:
        add(
            "Confirm total capital required to reach the next financing milestone and the "
            "runway the round buys.",
            "Capital requirements",
            "A round that does not reach the next milestone creates an immediate bridge risk.",
            68.0,
        )

    # -- technical / regulatory --------------------------------------------- #
    sector = startup.normalized_sector
    if sector in _CLINICAL_SECTORS:
        status = startup.get("clinical_status") or startup.get("regulatory_status")
        add(
            "Confirm the regulatory pathway, current status and the cost and timeline to the "
            "next regulatory milestone."
            + (f" Deck states: {clean_text(str(status))[:60]}." if status else ""),
            "Regulatory path",
            f"{sector_label(sector)} value is gated on regulatory events, not commercial traction.",
            87.0 if not status else 75.0,
        )
    elif sector in _DEEPTECH_SECTORS:
        add(
            "Validate technical readiness level with an independent expert and confirm "
            "manufacturing or scale-up requirements.",
            "Technical validation",
            "Deep-tech risk is technical before it is commercial; an external read de-risks it "
            "cheaply.",
            73.0,
        )

    # -- IP / moat ---------------------------------------------------------- #
    if not startup.get("patents") and not startup.get("intellectual_property"):
        add(
            "Establish what is defensible: filed or granted patents, ownership and assignment "
            "history, trade secrets or proprietary data.",
            "IP ownership",
            "Undocumented or university-owned IP is a structural problem that surfaces late.",
            77.0,
        )
    elif clean_text(str(startup.get("intellectual_property") or "")).lower().find("licen") >= 0:
        add(
            "Review the licence terms behind the IP: exclusivity, field of use, milestones and "
            "royalty stack.",
            "IP ownership",
            "Licensed IP can cap enterprise value and complicate an acquisition.",
            79.0,
        )

    # -- market size -------------------------------------------------------- #
    sector_component = _component(components, "sector")
    if startup.money("tam") is None:
        add(
            "Rebuild the market size bottom-up from target customers, price point and "
            "realistic penetration.",
            "Market size",
            "Top-down market claims cannot support the fund's return threshold on their own.",
            66.0,
        )

    # -- exit --------------------------------------------------------------- #
    if not startup.get("likely_acquirers") and not startup.get("comparable_exits"):
        add(
            "Identify named strategic acquirers and comparable transactions with multiples.",
            "Exit potential",
            (
                f"The {investor.return_profile.target_multiple:g}x"
                if investor.return_profile.target_multiple
                else "The target"
            )
            + " return case needs a credible buyer universe.",
            71.0,
        )

    # -- founder-market fit -------------------------------------------------- #
    if not startup.get("founders") and not startup.get("executive_team"):
        add(
            "Establish the founding team's background, prior operating history and "
            "founder-market fit.",
            "Founder-market fit",
            "No team information was found in the source materials.",
            82.0,
        )

    # -- unit economics ----------------------------------------------------- #
    if startup.percent("gross_margin_pct") is None and revenue:
        add(
            "Obtain gross margin, CAC and payback so unit economics can be tested at scale.",
            "Unit economics",
            "Revenue without margin structure cannot be underwritten to a return.",
            69.0,
        )

    # -- de-duplicate and rank ---------------------------------------------- #
    seen: Dict[str, DiligenceItem] = {}
    for item in items:
        existing = seen.get(item.category)
        if existing is None or item.priority > existing.priority:
            seen[item.category] = item
    ranked = sorted(seen.values(), key=lambda i: -i.priority)
    return ranked[:5]


__all__ = ["generate_diligence"]
