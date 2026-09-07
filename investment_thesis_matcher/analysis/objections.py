"""Likely investor objection generation.

Objections are derived from the gap between what this specific investor said
they want and what the deck actually evidences. Every objection carries the
investor preference it is tied to, so a partner reading the report can see it is
not a generic risk list.
"""

from __future__ import annotations

import logging
from typing import Dict, List, Optional, Sequence

from ..config import CONFIG, AppConfig
from ..models.investor import InvestorProfile
from ..models.match_result import (
    ComponentScore,
    ConstraintFinding,
    Objection,
    OverlapType,
    PortfolioAnalysis,
)
from ..models.startup import StartupProfile
from ..utils.normalization import (
    STAGE_ORDER,
    clean_text,
    format_money,
    format_percent,
    sector_label,
    stage_label,
)

logger = logging.getLogger(__name__)

# Sectors where capital intensity and regulatory exposure are inherent.
_CAPITAL_INTENSIVE_SECTORS = {
    "biotech", "medtech", "semiconductors", "climate", "industrial",
    "aerospace_defense", "mobility", "agtech",
}
_REGULATED_SECTORS = {
    "biotech", "medtech", "healthcare", "fintech", "aerospace_defense", "climate",
}


def _component(components: Sequence[ComponentScore], key: str) -> Optional[ComponentScore]:
    return next((c for c in components if c.key == key), None)


def _stage_direction(investor: InvestorProfile, startup: StartupProfile) -> Optional[str]:
    """'early' if the startup is behind the mandate, 'late' if ahead."""
    mandate = investor.mandate.normalized_stages
    stage = startup.normalized_stage
    if not mandate or not stage:
        return None
    startup_index = STAGE_ORDER.index(stage)
    mandate_indices = [STAGE_ORDER.index(s) for s in mandate]
    if startup_index < min(mandate_indices):
        return "early"
    if startup_index > max(mandate_indices):
        return "late"
    return None


def generate_objections(
    investor: InvestorProfile,
    startup: StartupProfile,
    components: Sequence[ComponentScore],
    portfolio: PortfolioAnalysis,
    constraints: Sequence[ConstraintFinding],
    cfg: AppConfig = CONFIG,
) -> List[Objection]:
    """Return the objections this investor is most likely to raise, ranked."""
    objections: List[Objection] = []
    mandate = investor.mandate
    company = startup.company_name

    def add(
        title: str,
        rationale: str,
        tied_to: str,
        priority: float,
        severity: str = "Medium",
    ) -> None:
        objections.append(
            Objection(
                title=title,
                rationale=rationale,
                tied_to=tied_to,
                severity=severity,
                priority=priority,
            )
        )

    # -- hard constraint violations always lead ---------------------------- #
    for finding in constraints:
        if finding.status.value == "FAIL":
            add(
                f"Mandate violation: {finding.dimension}",
                finding.message,
                f"{finding.level} on {finding.dimension}",
                100.0,
                severity="High",
            )

    # -- stage -------------------------------------------------------------- #
    direction = _stage_direction(investor, startup)
    stage_component = _component(components, "stage")
    if direction == "early":
        add(
            "Too early",
            f"{company} is at {stage_label(startup.normalized_stage)} while the mandate "
            f"targets {', '.join(stage_label(s) for s in mandate.normalized_stages)}.",
            f"Preferred stages: {', '.join(mandate.stages)}",
            80.0 if (stage_component and stage_component.ratio < 0.4) else 60.0,
            severity="High" if (stage_component and stage_component.ratio < 0.4) else "Medium",
        )
    elif direction == "late":
        add(
            "Too late / priced beyond entry point",
            f"{company} is at {stage_label(startup.normalized_stage)}, past the mandate's "
            f"{', '.join(stage_label(s) for s in mandate.normalized_stages)} entry point.",
            f"Preferred stages: {', '.join(mandate.stages)}",
            65.0,
        )

    # -- check size --------------------------------------------------------- #
    check = mandate.likely_check()
    raise_amount = startup.money("raise_amount")
    remaining = startup.remaining_allocation
    minimum = startup.money("minimum_investment")
    if check is not None and raise_amount is not None:
        if mandate.check_min and raise_amount < mandate.check_min:
            add(
                "Check size too large for the round",
                f"The full {format_money(raise_amount)} round is below the investor's "
                f"{format_money(mandate.check_min)} minimum check.",
                f"Minimum check: {format_money(mandate.check_min)}",
                85.0,
                severity="High",
            )
        elif check / raise_amount > cfg.thresholds.check_round_share_ceiling:
            add(
                "Check size too large relative to round",
                f"A {format_money(check)} check would absorb "
                f"{check / raise_amount * 100:.0f}% of a {format_money(raise_amount)} round.",
                f"Typical check: {format_money(check)}",
                70.0,
            )
        if minimum and check < minimum:
            add(
                "Check size too small",
                f"The investor's {format_money(check)} check is below the "
                f"{format_money(minimum)} minimum investment set by the company.",
                f"Typical check: {format_money(check)}",
                75.0,
                severity="High",
            )
        if remaining is not None and 0 < remaining < check:
            add(
                "Insufficient remaining allocation",
                f"Only {format_money(remaining)} of the round is uncommitted against a "
                f"{format_money(check)} target check.",
                "Check size mandate",
                60.0,
            )
        elif remaining == 0:
            add(
                "Round already fully committed",
                f"The deck shows the {format_money(raise_amount)} round as fully committed, "
                "leaving no allocation.",
                "Check size mandate",
                65.0,
            )

    # -- ownership ---------------------------------------------------------- #
    ownership = _component(components, "ownership")
    if ownership and not ownership.neutral_award and ownership.ratio < 0.6:
        add(
            "Ownership insufficient",
            f"{ownership.rationale}",
            f"Target ownership: {format_percent(mandate.target_ownership_pct)}",
            68.0,
        )
    if mandate.will_lead and clean_text(startup.get("security_type") or "").lower().startswith(
        ("safe", "convertible")
    ):
        add(
            "No priced round to lead",
            f"The round is structured as {clean_text(startup.get('security_type'))}, which "
            "gives a lead investor no priced ownership or governance position.",
            "Lead investor willingness: yes",
            55.0,
        )

    # -- geography ---------------------------------------------------------- #
    geography = _component(components, "geography")
    if geography and not geography.neutral_award and geography.ratio < 0.5:
        add(
            "Outside preferred geography",
            f"Headquarters {clean_text(startup.get('headquarters') or 'not stated')} does not "
            f"map to the mandate ({', '.join(mandate.geographies[:3])}).",
            f"Preferred geographies: {', '.join(mandate.geographies[:3])}",
            62.0,
        )

    # -- strategic ---------------------------------------------------------- #
    strategic = _component(components, "strategic")
    if strategic and not strategic.neutral_award and strategic.ratio < 0.45:
        add(
            "Weak strategic alignment",
            strategic.rationale,
            "Stated strategic interests",
            58.0,
        )

    # -- portfolio ---------------------------------------------------------- #
    for overlap in portfolio.overlaps:
        if overlap.overlap_type == OverlapType.COMPETITIVE:
            add(
                "Portfolio conflict",
                f"Competitive overlap with existing holding {overlap.company}: "
                f"{overlap.rationale}",
                "Portfolio / competitive conflict restrictions",
                92.0,
                severity="High",
            )
            break
        if overlap.overlap_type == OverlapType.POTENTIAL_CONFLICT:
            add(
                "Possible portfolio conflict",
                f"{overlap.rationale} Scope will need to be confirmed with both companies.",
                "Portfolio / competitive conflict restrictions",
                72.0,
            )
            break

    # -- traction ----------------------------------------------------------- #
    revenue = startup.best_revenue
    customers = startup.number("customer_count")
    if mandate.minimum_revenue and (revenue is None or revenue < mandate.minimum_revenue):
        add(
            "Below minimum revenue requirement",
            f"Mandate requires {format_money(mandate.minimum_revenue)} revenue; the deck shows "
            + (format_money(revenue) if revenue else "no revenue figure"),
            f"Minimum revenue: {format_money(mandate.minimum_revenue)}",
            84.0,
            severity="High",
        )
    elif revenue is None and customers is None and not startup.get("pilots"):
        add(
            "Limited demonstrated traction",
            "No revenue, customer count or pilot evidence was found in the source materials.",
            mandate.minimum_traction or "Minimum traction expectations",
            66.0,
        )
    elif mandate.minimum_traction and not startup.get("contracts") and revenue is None:
        add(
            "Traction below stated bar",
            f"Mandate expects '{mandate.minimum_traction}'; the deck does not evidence it.",
            f"Minimum traction: {mandate.minimum_traction}",
            57.0,
        )

    # -- market size -------------------------------------------------------- #
    tam = startup.money("tam")
    som = startup.money("som")
    target_multiple = investor.return_profile.target_multiple
    multiple_text = f"{target_multiple:g}x" if target_multiple else "venture-scale"
    if tam is not None and tam < 1e9:
        add(
            "Market too small",
            f"Stated TAM of {format_money(tam)} is thin for a fund targeting "
            f"{multiple_text} outcomes.",
            f"Target return: {multiple_text}",
            64.0,
        )
    elif tam is None and som is None:
        add(
            "Market size unsubstantiated",
            "Neither TAM nor SOM was found, so the return case cannot be sized.",
            "Return expectations",
            50.0,
        )

    # -- exit horizon ------------------------------------------------------- #
    horizon = startup.number("exit_horizon_years")
    investor_horizon = investor.return_profile.investment_horizon_years
    if horizon and investor_horizon and horizon > investor_horizon:
        add(
            "Long time to exit",
            f"A {horizon:.0f}-year exit horizon exceeds the investor's stated "
            f"{investor_horizon:.0f}-year window.",
            f"Investment horizon: {investor_horizon:.0f} years",
            61.0,
        )

    # -- sector-inherent risks ---------------------------------------------- #
    sector = startup.normalized_sector
    if sector in _REGULATED_SECTORS:
        regulatory = startup.get("regulatory_status") or startup.get("clinical_status")
        if not regulatory:
            add(
                "Regulatory exposure unaddressed",
                f"{sector_label(sector)} companies face a mandatory approval pathway, and the "
                "deck does not state one.",
                "Risk tolerance / regulatory restrictions",
                69.0,
            )
        elif investor.return_profile.risk_tolerance.value in ("Low", "Moderate"):
            add(
                "Regulatory exposure",
                f"Regulatory status is '{clean_text(str(regulatory))[:80]}', which carries "
                f"binary risk against a {investor.return_profile.risk_tolerance.value.lower()} "
                "risk tolerance.",
                f"Risk tolerance: {investor.return_profile.risk_tolerance.value}",
                54.0,
            )
    if sector in _CAPITAL_INTENSIVE_SECTORS and mandate.follow_on_capacity is False:
        add(
            "Capital intensity without follow-on capacity",
            f"{sector_label(sector)} businesses typically need several further rounds, and this "
            "investor has no follow-on capacity.",
            "Follow-on capability: no",
            63.0,
        )

    # -- moat --------------------------------------------------------------- #
    if not startup.get("patents") and not startup.get("intellectual_property"):
        add(
            "Unclear moat",
            "No patents, proprietary data or other defensibility evidence was found in the "
            "source materials.",
            "Defensibility expectations",
            52.0,
        )

    # -- de-duplicate and rank --------------------------------------------- #
    seen: Dict[str, Objection] = {}
    for objection in objections:
        existing = seen.get(objection.title)
        if existing is None or objection.priority > existing.priority:
            seen[objection.title] = objection
    ranked = sorted(seen.values(), key=lambda o: -o.priority)

    if not ranked:
        ranked = [
            Objection(
                title="No material objection identified",
                rationale=(
                    "The opportunity matches the recorded mandate on every dimension the "
                    "available data could test."
                ),
                tied_to="Full mandate",
                severity="Low",
                priority=1.0,
            )
        ]
    return ranked[:5]


__all__ = ["generate_objections"]
