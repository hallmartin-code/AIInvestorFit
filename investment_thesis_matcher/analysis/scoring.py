"""Weighted Investment Thesis Fit scoring.

Eight independent scorers, each returning a :class:`ComponentScore` that carries
its own rationale and evidence. Two rules run through all of them:

* **Missing data never penalises the startup.** When the inputs needed for a
  component are absent, the component is awarded ``neutral_award_ratio`` of its
  points, flagged ``neutral_award=True``, and the gap is pushed into the
  confidence model instead.
* **Every score is explainable.** No component returns a number without a
  sentence saying how it got there.
"""

from __future__ import annotations

import logging
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from ..config import CONFIG, AppConfig
from ..models.investor import InvestorProfile
from ..models.match_result import ComponentScore, OverlapType, PortfolioAnalysis
from ..models.startup import StartupProfile
from ..utils.normalization import (
    STAGE_ORDER,
    clamp,
    clean_text,
    coverage,
    format_money,
    format_percent,
    geography_match,
    normalize_geography,
    normalize_stage,
    safe_ratio,
    sector_label,
    sector_relationship,
    stage_label,
    tokenize,
)
from .portfolio_analysis import ATTENTION_ORDER

logger = logging.getLogger(__name__)

COMPONENT_LABELS: Dict[str, str] = {
    "stage": "Stage",
    "sector": "Sector",
    "geography": "Geography",
    "check_size": "Check Size",
    "ownership": "Ownership",
    "return_potential": "Return Potential",
    "strategic": "Strategic Alignment",
    "portfolio": "Portfolio Fit",
}

# Broad regional tokens that justify partial geography credit.
_CONTINENTAL_TOKENS = {
    "north america", "americas", "latin america", "europe", "emea", "asia",
    "apac", "africa", "middle east", "oceania",
}


def _neutral(
    key: str,
    max_points: float,
    reason: str,
    cfg: AppConfig,
    evidence: Optional[Sequence[str]] = None,
) -> ComponentScore:
    """Award the neutral share of a component when data is unavailable."""
    return ComponentScore(
        key=key,
        label=COMPONENT_LABELS[key],
        score=round(max_points * cfg.thresholds.neutral_award_ratio, 2),
        max_points=max_points,
        rationale=f"{reason} Scored neutrally at "
        f"{int(cfg.thresholds.neutral_award_ratio * 100)}% of available points; "
        "analysis confidence is reduced instead.",
        evidence=list(evidence or []),
        data_complete=False,
        neutral_award=True,
    )


def _score(
    key: str,
    max_points: float,
    credit: float,
    rationale: str,
    evidence: Optional[Sequence[str]] = None,
    data_complete: bool = True,
) -> ComponentScore:
    return ComponentScore(
        key=key,
        label=COMPONENT_LABELS[key],
        score=round(max_points * clamp(credit), 2),
        max_points=max_points,
        rationale=rationale,
        evidence=list(evidence or []),
        data_complete=data_complete,
    )


# --------------------------------------------------------------------------- #
# 1. Stage fit
# --------------------------------------------------------------------------- #


def score_stage(
    investor: InvestorProfile, startup: StartupProfile, cfg: AppConfig = CONFIG
) -> ComponentScore:
    max_points = cfg.weights.stage
    mandate_stages = investor.mandate.normalized_stages

    if not mandate_stages:
        return _neutral("stage", max_points, "Investor has not specified preferred stages.", cfg)

    startup_stage = startup.normalized_stage
    if not startup_stage:
        return _neutral(
            "stage",
            max_points,
            "The financing stage could not be determined from the source materials.",
            cfg,
            evidence=[f"Stage field: {startup.source_of('stage')}"],
        )

    credits = cfg.thresholds.stage_distance_credit
    best_credit = 0.0
    best_stage = mandate_stages[0]
    for stage in mandate_stages:
        distance = abs(STAGE_ORDER.index(startup_stage) - STAGE_ORDER.index(stage))
        credit = credits[distance] if distance < len(credits) else 0.0
        if credit > best_credit:
            best_credit, best_stage = credit, stage

    preferred = ", ".join(stage_label(s) for s in mandate_stages)
    if best_credit >= 1.0:
        rationale = (
            f"{stage_label(startup_stage)} is an exact match for the mandate ({preferred})."
        )
    elif best_credit > 0:
        rationale = (
            f"{stage_label(startup_stage)} is adjacent to the mandate ({preferred}); "
            f"closest preferred stage is {stage_label(best_stage)}."
        )
    else:
        rationale = (
            f"{stage_label(startup_stage)} sits outside the mandate ({preferred}) by more "
            "than two stages."
        )

    return _score(
        "stage",
        max_points,
        best_credit,
        rationale,
        evidence=[f"Startup stage from: {startup.source_of('stage')}"],
    )


# --------------------------------------------------------------------------- #
# 2. Sector fit
# --------------------------------------------------------------------------- #


def score_sector(
    investor: InvestorProfile, startup: StartupProfile, cfg: AppConfig = CONFIG
) -> ComponentScore:
    max_points = cfg.weights.sector
    thresholds = cfg.thresholds
    mandate = investor.mandate

    if not mandate.sectors:
        return _neutral("sector", max_points, "Investor has not specified preferred sectors.", cfg)

    startup_sectors = startup.normalized_sectors
    if not startup_sectors and not startup.text_blob().strip():
        return _neutral(
            "sector",
            max_points,
            "No sector, product or descriptive text was available for the startup.",
            cfg,
        )

    mandate_sectors = mandate.normalized_sectors
    evidence: List[str] = []

    # -- primary sector ---------------------------------------------------- #
    primary_credit = 0.0
    relationship = "distinct"
    matched_sector: Optional[str] = None
    for candidate in startup_sectors:
        for target in mandate_sectors:
            rel = sector_relationship(candidate, target)
            credit = {"exact": 1.0, "adjacent": 0.5, "distinct": 0.0}[rel]
            if credit > primary_credit:
                primary_credit, relationship, matched_sector = credit, rel, target

    blob_tokens = startup.theme_tokens()
    # Free-text mandate sectors that the taxonomy could not map still count.
    if primary_credit < 1.0:
        for raw in mandate.sectors:
            raw_tokens = tokenize(raw)
            if raw_tokens and raw_tokens <= blob_tokens:
                primary_credit = max(primary_credit, 0.85)
                relationship = "keyword"
                matched_sector = matched_sector or raw

    # -- subsector --------------------------------------------------------- #
    if mandate.subsectors:
        sub_hits = [
            sub
            for sub in mandate.subsectors
            if tokenize(sub) and tokenize(sub) & (blob_tokens | startup.subsector_tokens)
        ]
        subsector_credit = clamp(len(sub_hits) / max(1, min(len(mandate.subsectors), 3)))
        if sub_hits:
            evidence.append("Subsector match: " + ", ".join(sub_hits[:3]))
    else:
        subsector_credit = thresholds.neutral_award_ratio

    # -- thematic keyword overlap ------------------------------------------ #
    mandate_tokens = set()
    for value in list(mandate.sectors) + list(mandate.subsectors):
        mandate_tokens |= tokenize(value)
    theme_credit = clamp(coverage(mandate_tokens, blob_tokens) * 1.5)

    credit = (
        primary_credit * thresholds.sector_primary_ratio
        + subsector_credit * thresholds.sector_subsector_ratio
        + theme_credit * thresholds.sector_theme_ratio
    )

    startup_label = sector_label(startup_sectors[0]) if startup_sectors else "Unclassified"
    if relationship == "exact":
        headline = (
            f"{startup_label} is a direct match for the mandate sector "
            f"{sector_label(matched_sector)}."
        )
    elif relationship == "keyword":
        headline = f"Deck language matches the stated sector interest '{matched_sector}'."
    elif relationship == "adjacent":
        headline = (
            f"{startup_label} is adjacent to the mandate sector "
            f"{sector_label(matched_sector)}."
        )
    else:
        headline = (
            f"{startup_label} does not map to the mandate sectors "
            f"({', '.join(mandate.sectors[:3])})."
        )

    rationale = (
        f"{headline} Subsector alignment {subsector_credit * 100:.0f}%, "
        f"thematic keyword overlap {theme_credit * 100:.0f}%."
    )
    evidence.append(f"Sector inputs from: {startup.source_of('sector')}")

    return _score("sector", max_points, credit, rationale, evidence)


# --------------------------------------------------------------------------- #
# 3. Geography fit
# --------------------------------------------------------------------------- #


def score_geography(
    investor: InvestorProfile, startup: StartupProfile, cfg: AppConfig = CONFIG
) -> ComponentScore:
    max_points = cfg.weights.geography
    thresholds = cfg.thresholds
    mandate_geos = investor.mandate.geographies

    if not mandate_geos:
        return _neutral(
            "geography", max_points, "Investor has not specified preferred geographies.", cfg
        )

    hq = startup.get("headquarters")
    target = startup.get("target_geography")
    if not hq and not target:
        return _neutral(
            "geography",
            max_points,
            "Neither headquarters nor target geography was available.",
            cfg,
        )

    mandate_tokens = set()
    for geo in mandate_geos:
        mandate_tokens |= normalize_geography(geo)

    evidence: List[str] = []

    # Headquarters
    if hq:
        hit, matched = geography_match(hq, mandate_geos)
        if hit:
            hq_credit = 1.0
            evidence.append(f"HQ {clean_text(hq)} falls inside mandate geography '{matched}'.")
        elif normalize_geography(hq) & mandate_tokens & _CONTINENTAL_TOKENS:
            hq_credit = 0.45
            evidence.append(f"HQ {clean_text(hq)} shares a broad region with the mandate.")
        else:
            hq_credit = 0.0
            evidence.append(f"HQ {clean_text(hq)} is outside the mandate geographies.")
    else:
        hq_credit = thresholds.neutral_award_ratio
        evidence.append("Headquarters not stated; scored neutrally.")

    # Target market
    if target:
        hit, matched = geography_match(target, mandate_geos)
        if hit:
            market_credit = 1.0
            evidence.append(f"Target market '{clean_text(target)}' matches '{matched}'.")
        elif normalize_geography(target) & mandate_tokens & _CONTINENTAL_TOKENS:
            market_credit = 0.5
        else:
            market_credit = 0.0
    else:
        market_credit = thresholds.neutral_award_ratio

    credit = (
        hq_credit * thresholds.geography_hq_ratio
        + market_credit * thresholds.geography_market_ratio
    )

    rationale = (
        f"Mandate geographies: {', '.join(mandate_geos[:4])}. "
        f"HQ alignment {hq_credit * 100:.0f}%, target-market alignment {market_credit * 100:.0f}%."
    )
    return _score(
        "geography",
        max_points,
        credit,
        rationale,
        evidence,
        data_complete=bool(hq and target),
    )


# --------------------------------------------------------------------------- #
# 4. Check size fit
# --------------------------------------------------------------------------- #


def _post_money(startup: StartupProfile) -> Tuple[Optional[float], str]:
    """Best available post-money valuation and how it was derived."""
    valuation = startup.money("valuation")
    if valuation is None:
        return None, "missing"
    basis = clean_text(startup.get("valuation_basis") or "").lower()
    raise_amount = startup.money("raise_amount") or 0.0
    if "post" in basis:
        return valuation, "stated post-money"
    if "pre" in basis:
        return valuation + raise_amount, "pre-money plus round size (calculated)"
    if "cap" in basis or "safe" in basis or "note" in basis:
        return valuation, "valuation cap treated as post-money proxy (inferred)"
    return valuation + raise_amount, "valuation treated as pre-money plus round (inferred)"


def score_check_size(
    investor: InvestorProfile, startup: StartupProfile, cfg: AppConfig = CONFIG
) -> ComponentScore:
    max_points = cfg.weights.check_size
    thresholds = cfg.thresholds
    mandate = investor.mandate
    check = mandate.likely_check()

    if check is None:
        return _neutral(
            "check_size", max_points, "No check size information in the investor mandate.", cfg
        )

    raise_amount = startup.money("raise_amount")
    if raise_amount is None:
        return _neutral(
            "check_size",
            max_points,
            "The round size was not stated, so check compatibility cannot be assessed.",
            cfg,
            evidence=[f"Raise amount: {startup.source_of('raise_amount')}"],
        )

    remaining = startup.remaining_allocation
    minimum = startup.money("minimum_investment")
    evidence: List[str] = [
        f"Likely check {format_money(check)} against a {format_money(raise_amount)} round.",
        f"Round data from: {startup.source_of('raise_amount')}",
    ]

    credit = 1.0
    notes: List[str] = []

    if minimum is not None and check < minimum:
        credit *= 0.15
        notes.append(
            f"check is below the {format_money(minimum)} stated minimum investment"
        )
    if mandate.check_min is not None and raise_amount < mandate.check_min:
        credit *= 0.2
        notes.append(
            f"the entire round ({format_money(raise_amount)}) is smaller than the "
            f"investor's {format_money(mandate.check_min)} minimum check"
        )

    share = check / raise_amount
    if share > thresholds.check_round_share_ceiling:
        scaled = clamp(thresholds.check_round_share_ceiling / share, 0.2, 1.0)
        credit *= scaled
        notes.append(
            f"the check would absorb {share * 100:.0f}% of the round "
            f"(ceiling {thresholds.check_round_share_ceiling * 100:.0f}%)"
        )

    if remaining is not None and remaining > 0 and check > remaining:
        overshoot = check / remaining
        credit *= clamp(1.0 / overshoot, 0.35, 1.0)
        notes.append(
            f"only {format_money(remaining)} of allocation remains against a "
            f"{format_money(check)} check"
        )
    elif remaining == 0:
        credit *= 0.35
        notes.append("the round is shown as fully committed")

    if notes:
        rationale = "Check size fits the round except that " + "; ".join(notes) + "."
    else:
        rationale = (
            f"A {format_money(check)} check sits comfortably inside a "
            f"{format_money(raise_amount)} round"
            + (f" with {format_money(remaining)} remaining." if remaining is not None else ".")
        )

    return _score(
        "check_size",
        max_points,
        credit,
        rationale,
        evidence,
        data_complete=remaining is not None,
    )


# --------------------------------------------------------------------------- #
# 5. Ownership fit
# --------------------------------------------------------------------------- #


def score_ownership(
    investor: InvestorProfile, startup: StartupProfile, cfg: AppConfig = CONFIG
) -> ComponentScore:
    max_points = cfg.weights.ownership
    thresholds = cfg.thresholds
    mandate = investor.mandate
    target = mandate.target_ownership_pct

    if target is None:
        return _neutral(
            "ownership", max_points, "Investor has not stated a target ownership level.", cfg
        )

    check = mandate.likely_check()
    post_money, basis = _post_money(startup)
    if check is None or post_money is None or post_money <= 0:
        return _neutral(
            "ownership",
            max_points,
            "Valuation or check size was unavailable, so achievable ownership "
            "cannot be computed.",
            cfg,
            evidence=[f"Valuation: {startup.source_of('valuation')}"],
        )

    achievable = check / post_money * 100.0
    ratio = achievable / target
    if ratio >= thresholds.ownership_full_credit_ratio:
        credit = 1.0
    elif ratio <= thresholds.ownership_zero_credit_ratio:
        credit = 0.0
    else:
        span = thresholds.ownership_full_credit_ratio - thresholds.ownership_zero_credit_ratio
        credit = (ratio - thresholds.ownership_zero_credit_ratio) / span

    rationale = (
        f"A {format_money(check)} check into a {format_money(post_money)} post-money "
        f"({basis}) implies {format_percent(achievable)} ownership against a "
        f"{format_percent(target)} target."
    )
    evidence = [
        f"Valuation from: {startup.source_of('valuation')}",
        f"Ownership basis: {basis}",
    ]
    if mandate.will_lead and startup.money("raise_amount"):
        who = investor.identity.display_firm or investor.identity.name or "The investor"
        evidence.append(
            f"{who} is willing to lead, so a larger allocation may be negotiable."
        )
    return _score("ownership", max_points, credit, rationale, evidence)


# --------------------------------------------------------------------------- #
# 6. Return potential
# --------------------------------------------------------------------------- #


def _exit_capacity(startup: StartupProfile, cfg: AppConfig) -> Tuple[Optional[float], str]:
    """Best available proxy for a plausible exit value, plus its provenance."""
    comparable = startup.money("comparable_exit_value")
    if comparable:
        return comparable, f"comparable exit value ({startup.source_of('comparable_exit_value')})"
    som = startup.money("som")
    if som:
        return (
            som * cfg.thresholds.return_som_exit_multiple,
            f"inferred from SOM x{cfg.thresholds.return_som_exit_multiple:g} "
            f"({startup.source_of('som')})",
        )
    sam = startup.money("sam")
    if sam:
        return (
            sam * 0.1 * cfg.thresholds.return_som_exit_multiple,
            f"inferred from 10% of SAM x{cfg.thresholds.return_som_exit_multiple:g} "
            f"({startup.source_of('sam')})",
        )
    return None, "no exit-scale evidence in the source materials"


def score_return_potential(
    investor: InvestorProfile, startup: StartupProfile, cfg: AppConfig = CONFIG
) -> ComponentScore:
    max_points = cfg.weights.return_potential
    thresholds = cfg.thresholds
    target_multiple = investor.return_profile.target_multiple

    if target_multiple is None:
        return _neutral(
            "return_potential",
            max_points,
            "Investor has not stated a target return multiple.",
            cfg,
        )

    post_money, basis = _post_money(startup)
    capacity, capacity_source = _exit_capacity(startup, cfg)
    if post_money is None or capacity is None:
        return _neutral(
            "return_potential",
            max_points,
            "Valuation or exit-scale evidence was unavailable, so return capacity "
            "cannot be modelled.",
            cfg,
            evidence=[f"Exit evidence: {capacity_source}"],
        )

    required_exit = post_money * target_multiple / thresholds.return_dilution_factor
    ratio = capacity / required_exit
    if ratio >= thresholds.return_full_credit_ratio:
        credit = 1.0
    elif ratio <= thresholds.return_zero_credit_ratio:
        credit = 0.0
    else:
        span = thresholds.return_full_credit_ratio - thresholds.return_zero_credit_ratio
        credit = (ratio - thresholds.return_zero_credit_ratio) / span

    evidence = [
        f"Exit capacity {format_money(capacity)} ({capacity_source}).",
        f"Valuation basis: {basis}.",
        f"Assumes {thresholds.return_dilution_factor:.0%} of ownership survives to exit.",
    ]

    horizon_note = ""
    investor_horizon = investor.return_profile.investment_horizon_years
    startup_horizon = startup.number("exit_horizon_years")
    if investor_horizon and startup_horizon and startup_horizon > investor_horizon + 2:
        credit *= thresholds.return_horizon_penalty
        horizon_note = (
            f" The {startup_horizon:.0f}-year exit horizon overruns the investor's "
            f"{investor_horizon:.0f}-year window."
        )

    rationale = (
        f"A {target_multiple:g}x target on a {format_money(post_money)} entry requires an "
        f"exit of roughly {format_money(required_exit)}; available evidence supports "
        f"{format_money(capacity)}.{horizon_note}"
    )
    return _score(
        "return_potential",
        max_points,
        credit,
        rationale,
        evidence,
        data_complete=bool(startup.money("comparable_exit_value")),
    )


# --------------------------------------------------------------------------- #
# 7. Strategic alignment
# --------------------------------------------------------------------------- #


def _interest_hits(interests: Sequence[str], blob: str, blob_tokens) -> List[str]:
    """Interests evidenced in the startup's own text."""
    hits: List[str] = []
    lowered = blob.lower()
    for interest in interests:
        phrase = clean_text(interest).lower()
        if not phrase:
            continue
        if phrase in lowered:
            hits.append(interest)
            continue
        interest_tokens = tokenize(interest)
        if interest_tokens and len(interest_tokens & blob_tokens) >= max(
            1, len(interest_tokens) - 1
        ):
            hits.append(interest)
    return hits


def score_strategic(
    investor: InvestorProfile, startup: StartupProfile, cfg: AppConfig = CONFIG
) -> ComponentScore:
    max_points = cfg.weights.strategic
    interests = investor.strategic_interests.all_interests()

    if not interests:
        return _neutral(
            "strategic", max_points, "Investor has not recorded strategic interests.", cfg
        )

    blob = startup.text_blob()
    if not blob.strip():
        return _neutral(
            "strategic",
            max_points,
            "No startup text was available to test against strategic interests.",
            cfg,
        )

    blob_tokens = startup.theme_tokens()
    hits = _interest_hits(interests, blob, blob_tokens)
    hit_ratio = len(hits) / len(interests)
    # Matching ~60% of stated interests is treated as full strategic alignment.
    credit = clamp(hit_ratio / 0.6)

    if hits:
        rationale = (
            f"Matches {len(hits)} of {len(interests)} stated strategic interests: "
            + ", ".join(hits[:4])
            + ("." if len(hits) <= 4 else ", and others.")
        )
    else:
        rationale = (
            "None of the investor's stated strategic interests "
            f"({', '.join(interests[:3])}) appear in the source materials."
        )

    evidence = [f"Tested against {len(interests)} recorded strategic interests."]
    if hits:
        evidence.append("Matched: " + ", ".join(hits[:5]))
    return _score("strategic", max_points, credit, rationale, evidence)


# --------------------------------------------------------------------------- #
# 8. Portfolio fit
# --------------------------------------------------------------------------- #


def score_portfolio(
    investor: InvestorProfile,
    startup: StartupProfile,
    analysis: PortfolioAnalysis,
    cfg: AppConfig = CONFIG,
) -> ComponentScore:
    max_points = cfg.weights.portfolio
    thresholds = cfg.thresholds

    if not analysis.data_available:
        return _neutral(
            "portfolio", max_points, "No portfolio companies were supplied.", cfg
        )

    credit_table = dict(thresholds.portfolio_overlap_credit)
    worst = min(
        (overlap.overlap_type for overlap in analysis.overlaps),
        key=lambda t: ATTENTION_ORDER[t],
        default=OverlapType.NEUTRAL,
    )
    base_credit = credit_table.get(worst.value, 0.7)

    added = analysis.diversification.dimensions_added()
    bonus = 0.0
    if added and worst not in (OverlapType.COMPETITIVE, OverlapType.POTENTIAL_CONFLICT):
        bonus = thresholds.portfolio_diversification_bonus_ratio * min(1.0, len(added) / 3)
    credit = clamp(base_credit + bonus)

    closest = next(
        (o for o in analysis.overlaps if o.overlap_type == worst), None
    )
    if worst in (OverlapType.COMPETITIVE, OverlapType.POTENTIAL_CONFLICT) and closest:
        rationale = (
            f"{worst.value} overlap with {closest.company} across "
            f"{', '.join(closest.dimensions) or 'shared positioning'}. "
            f"{analysis.diversification.summary}"
        )
    elif closest:
        rationale = (
            f"Closest holding {closest.company} is {worst.value.lower()}. "
            f"{analysis.diversification.summary}"
        )
    else:
        rationale = analysis.diversification.summary or "No overlap identified."

    evidence = [analysis.summary, analysis.conflict_rationale]
    return _score("portfolio", max_points, credit, rationale, [e for e in evidence if e])


# --------------------------------------------------------------------------- #
# Orchestration
# --------------------------------------------------------------------------- #

SCORER_ORDER: Tuple[str, ...] = (
    "stage",
    "sector",
    "geography",
    "check_size",
    "ownership",
    "return_potential",
    "strategic",
    "portfolio",
)


def score_all(
    investor: InvestorProfile,
    startup: StartupProfile,
    portfolio: PortfolioAnalysis,
    cfg: AppConfig = CONFIG,
) -> List[ComponentScore]:
    """Run every scorer in the configured order."""
    simple_scorers: Dict[str, Callable[..., ComponentScore]] = {
        "stage": score_stage,
        "sector": score_sector,
        "geography": score_geography,
        "check_size": score_check_size,
        "ownership": score_ownership,
        "return_potential": score_return_potential,
        "strategic": score_strategic,
    }
    components: List[ComponentScore] = []
    for key in SCORER_ORDER:
        try:
            if key == "portfolio":
                components.append(score_portfolio(investor, startup, portfolio, cfg))
            else:
                components.append(simple_scorers[key](investor, startup, cfg))
        except Exception:
            logger.exception("Scorer '%s' failed; awarding neutral points", key)
            components.append(
                _neutral(
                    key,
                    getattr(cfg.weights, key if key != "return_potential" else "return_potential"),
                    "The scorer could not complete for this pairing.",
                    cfg,
                )
            )
    return components


def total_score(components: Sequence[ComponentScore]) -> float:
    return round(sum(component.score for component in components), 1)


__all__ = [
    "COMPONENT_LABELS",
    "SCORER_ORDER",
    "score_all",
    "score_check_size",
    "score_geography",
    "score_ownership",
    "score_portfolio",
    "score_return_potential",
    "score_sector",
    "score_stage",
    "score_strategic",
    "total_score",
]
