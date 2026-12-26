"""The matching engine.

``ThesisMatcher`` is deliberately UI-free: it takes model objects in and returns
model objects out. That is what allows the same engine to serve the
one-investor-to-many-startups workflow, the future one-startup-to-many-investors
workflow, a CLI, a Streamlit app or a batch job without modification.
"""

from __future__ import annotations

import logging
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from ..config import CONFIG, AppConfig
from ..models.investor import ConstraintLevel, InvestorProfile
from ..models.match_result import (
    AlignmentPoint,
    ComponentScore,
    ConfidenceBreakdown,
    ConstraintFinding,
    ConstraintStatus,
    MatchResult,
    MisalignmentPoint,
    MismatchSeverity,
    OverlapType,
    PortfolioAnalysis,
    Recommendation,
)
from ..models.startup import (
    CORE_FIELDS,
    FIELD_REGISTRY,
    FINANCIAL_FIELDS,
    TERM_FIELDS,
    StartupProfile,
)
from ..utils.normalization import (
    clean_text,
    clamp,
    format_money,
    format_percent,
    geography_match,
    normalize_business_model,
    normalize_sector,
    normalize_stage,
    sector_label,
    stage_label,
)
from .diligence import generate_diligence
from .objections import generate_objections
from .portfolio_analysis import analyze_portfolio
from .scoring import COMPONENT_LABELS, score_all, total_score

logger = logging.getLogger(__name__)

ENGINE_VERSION = "1.0.0"


class ThesisMatcher:
    """Evaluates investor-startup pairings against a configurable thesis model."""

    def __init__(self, config: AppConfig = CONFIG) -> None:
        self.config = config

    # ------------------------------------------------------------------ #
    # Hard constraints
    # ------------------------------------------------------------------ #

    def evaluate_constraints(
        self,
        investor: InvestorProfile,
        startup: StartupProfile,
        portfolio: PortfolioAnalysis,
    ) -> List[ConstraintFinding]:
        """Evaluate every binding mandate rule against the startup."""
        findings: List[ConstraintFinding] = []
        mandate = investor.mandate
        exclusions = investor.exclusions
        descriptor = startup.text_blob(include_deck=False).lower()
        deck_blob = startup.text_blob().lower()

        def add(
            dimension: str,
            level: str,
            status: ConstraintStatus,
            message: str,
            evidence: Optional[str] = None,
        ) -> None:
            findings.append(
                ConstraintFinding(
                    dimension=dimension,
                    level=level,
                    status=status,
                    message=message,
                    evidence=evidence,
                )
            )

        # -- explicit sector exclusions --------------------------------- #
        startup_sectors = set(startup.normalized_sectors)
        for raw in exclusions.excluded_sectors:
            normalized = normalize_sector(raw)
            phrase = clean_text(raw).lower()
            if (normalized and normalized in startup_sectors) or (
                phrase and phrase in descriptor
            ):
                add(
                    "sector",
                    ConstraintLevel.EXCLUSION.value,
                    ConstraintStatus.FAIL,
                    f"The company falls inside the excluded sector '{raw}'.",
                    f"Sector evidence: {startup.source_of('sector')}",
                )

        # -- explicit geography exclusions ------------------------------ #
        hq = startup.get("headquarters")
        if hq and exclusions.excluded_geographies:
            hit, matched = geography_match(hq, exclusions.excluded_geographies)
            if hit:
                add(
                    "geography",
                    ConstraintLevel.EXCLUSION.value,
                    ConstraintStatus.FAIL,
                    f"Headquarters {clean_text(hq)} is inside the excluded geography "
                    f"'{matched}'.",
                    f"HQ from: {startup.source_of('headquarters')}",
                )

        # -- explicit stage exclusions ---------------------------------- #
        startup_stage = startup.normalized_stage
        if startup_stage and startup_stage in exclusions.normalized_excluded_stages:
            add(
                "stage",
                ConstraintLevel.EXCLUSION.value,
                ConstraintStatus.FAIL,
                f"{stage_label(startup_stage)} is explicitly excluded by the mandate.",
                f"Stage from: {startup.source_of('stage')}",
            )

        # -- excluded business models ----------------------------------- #
        startup_model = startup.normalized_business_model
        for raw in exclusions.excluded_business_models:
            normalized = normalize_business_model(raw)
            if (normalized and normalized == startup_model) or clean_text(raw).lower() in descriptor:
                add(
                    "business model",
                    ConstraintLevel.EXCLUSION.value,
                    ConstraintStatus.FAIL,
                    f"The business model matches the excluded model '{raw}'.",
                    f"Business model from: {startup.source_of('business_model')}",
                )

        # -- regulatory / ESG / conflict restrictions -------------------- #
        for label, restrictions in (
            ("regulatory", exclusions.regulatory_restrictions),
            ("ESG", exclusions.esg_restrictions),
            ("conflict", exclusions.conflict_restrictions),
            ("competitive", exclusions.competitive_conflicts),
        ):
            for raw in restrictions:
                phrase = clean_text(raw).lower()
                if not phrase:
                    continue
                if phrase in descriptor:
                    add(
                        f"{label} restriction",
                        ConstraintLevel.EXCLUSION.value,
                        ConstraintStatus.FAIL,
                        f"The company description matches the {label} restriction '{raw}'.",
                        "Company description",
                    )
                elif phrase in deck_blob:
                    add(
                        f"{label} restriction",
                        ConstraintLevel.EXCLUSION.value,
                        ConstraintStatus.REVIEW,
                        f"The phrase '{raw}' appears in the deck; confirm whether the "
                        f"{label} restriction is triggered.",
                        "Deck body text",
                    )

        # -- competitive portfolio conflict ------------------------------ #
        competitive = [
            overlap
            for overlap in portfolio.overlaps
            if overlap.overlap_type == OverlapType.COMPETITIVE
        ]
        if competitive:
            add(
                "portfolio conflict",
                ConstraintLevel.EXCLUSION.value,
                ConstraintStatus.FAIL,
                "Direct competitive conflict with portfolio company "
                + ", ".join(o.company for o in competitive[:2])
                + ".",
                competitive[0].rationale,
            )
        else:
            potential = [
                overlap
                for overlap in portfolio.overlaps
                if overlap.overlap_type == OverlapType.POTENTIAL_CONFLICT
            ]
            if potential:
                add(
                    "portfolio conflict",
                    ConstraintLevel.REQUIREMENT.value,
                    ConstraintStatus.REVIEW,
                    "Possible competitive overlap with "
                    + ", ".join(o.company for o in potential[:2])
                    + "; confirm product scope before proceeding.",
                    potential[0].rationale,
                )

        # -- mandate dimensions with binding levels ---------------------- #
        stage_level = mandate.level("stage")
        if stage_level.is_binding and mandate.normalized_stages:
            if not startup_stage:
                add(
                    "stage",
                    stage_level.value,
                    ConstraintStatus.REVIEW,
                    "Stage is a mandate requirement but could not be determined from the "
                    "source materials.",
                )
            elif startup_stage not in mandate.normalized_stages:
                add(
                    "stage",
                    stage_level.value,
                    ConstraintStatus.FAIL,
                    f"{stage_label(startup_stage)} is outside the required stages "
                    f"({', '.join(stage_label(s) for s in mandate.normalized_stages)}).",
                    f"Stage from: {startup.source_of('stage')}",
                )

        sector_level = mandate.level("sector")
        if sector_level.is_binding and mandate.normalized_sectors:
            if not startup_sectors:
                add(
                    "sector",
                    sector_level.value,
                    ConstraintStatus.REVIEW,
                    "Sector is a mandate requirement but could not be classified from the "
                    "source materials.",
                )
            elif not startup_sectors & set(mandate.normalized_sectors):
                add(
                    "sector",
                    sector_level.value,
                    ConstraintStatus.FAIL,
                    f"{sector_label(next(iter(startup_sectors)))} is outside the required "
                    f"sectors ({', '.join(mandate.sectors[:3])}).",
                    f"Sector from: {startup.source_of('sector')}",
                )

        geography_level = mandate.level("geography")
        if geography_level.is_binding and mandate.geographies:
            if not hq:
                add(
                    "geography",
                    geography_level.value,
                    ConstraintStatus.REVIEW,
                    "Geography is a mandate requirement but headquarters were not stated.",
                )
            else:
                hit, _ = geography_match(hq, mandate.geographies)
                if not hit:
                    add(
                        "geography",
                        geography_level.value,
                        ConstraintStatus.FAIL,
                        f"Headquarters {clean_text(hq)} is outside the mandatory geographies "
                        f"({', '.join(mandate.geographies[:3])}).",
                        f"HQ from: {startup.source_of('headquarters')}",
                    )

        model_level = mandate.level("business_model")
        if model_level.is_binding and mandate.normalized_business_models:
            if startup_model and startup_model not in mandate.normalized_business_models:
                add(
                    "business model",
                    model_level.value,
                    ConstraintStatus.FAIL,
                    f"The business model is outside the required models "
                    f"({', '.join(mandate.business_models[:3])}).",
                    f"Business model from: {startup.source_of('business_model')}",
                )

        # -- check size materially outside range -------------------------- #
        check_level = mandate.level("check_size")
        check = mandate.likely_check()
        raise_amount = startup.money("raise_amount")
        minimum = startup.money("minimum_investment")
        tolerance = self.config.thresholds.check_tolerance
        if check is not None and raise_amount is not None:
            blocking = check_level.is_binding
            if mandate.check_min and raise_amount < mandate.check_min * (1 - tolerance):
                add(
                    "check size",
                    check_level.value,
                    ConstraintStatus.FAIL if blocking else ConstraintStatus.REVIEW,
                    f"The whole round ({format_money(raise_amount)}) is materially below the "
                    f"{format_money(mandate.check_min)} minimum check.",
                    f"Raise from: {startup.source_of('raise_amount')}",
                )
            if minimum and mandate.check_max and minimum > mandate.check_max * (1 + tolerance):
                add(
                    "check size",
                    check_level.value,
                    ConstraintStatus.FAIL if blocking else ConstraintStatus.REVIEW,
                    f"The company's {format_money(minimum)} minimum investment exceeds the "
                    f"investor's {format_money(mandate.check_max)} maximum check.",
                    f"Minimum investment from: {startup.source_of('minimum_investment')}",
                )

        # -- revenue floors ---------------------------------------------- #
        revenue = startup.best_revenue
        revenue_floor = exclusions.minimum_revenue_required or (
            mandate.minimum_revenue if mandate.level("revenue").is_binding else None
        )
        if revenue_floor:
            if revenue is None:
                add(
                    "revenue",
                    ConstraintLevel.REQUIREMENT.value,
                    ConstraintStatus.REVIEW,
                    f"A {format_money(revenue_floor)} revenue floor applies but no revenue "
                    "figure was found.",
                )
            elif revenue < revenue_floor:
                add(
                    "revenue",
                    ConstraintLevel.REQUIREMENT.value,
                    ConstraintStatus.FAIL,
                    f"Revenue of {format_money(revenue)} is below the required "
                    f"{format_money(revenue_floor)}.",
                    f"Revenue from: {startup.source_of('revenue')}",
                )

        # -- ownership requirement ---------------------------------------- #
        ownership_level = mandate.level("ownership")
        if ownership_level.is_binding and mandate.target_ownership_pct and check:
            valuation = startup.money("valuation")
            if valuation:
                post = valuation + (raise_amount or 0.0)
                achievable = check / post * 100 if post else 0.0
                if achievable < mandate.target_ownership_pct * 0.5:
                    add(
                        "ownership",
                        ownership_level.value,
                        ConstraintStatus.REVIEW,
                        f"Achievable ownership of {format_percent(achievable)} is less than half "
                        f"the required {format_percent(mandate.target_ownership_pct)}.",
                        f"Valuation from: {startup.source_of('valuation')}",
                    )

        # -- consent ------------------------------------------------------ #
        if investor.consent.consent_status.value == "Declined":
            add(
                "consent",
                ConstraintLevel.EXCLUSION.value,
                ConstraintStatus.FAIL,
                "The investor has declined consent; this profile must not be used for "
                "matching or outreach.",
                "Consent record",
            )

        # De-duplicate identical findings.
        unique: Dict[Tuple[str, str], ConstraintFinding] = {}
        for finding in findings:
            key = (finding.dimension, finding.message)
            if key not in unique or finding.status.severity > unique[key].status.severity:
                unique[key] = finding
        return sorted(
            unique.values(), key=lambda f: (-f.status.severity, f.dimension)
        )

    # ------------------------------------------------------------------ #
    # Alignment narrative
    # ------------------------------------------------------------------ #

    def build_alignment(
        self,
        investor: InvestorProfile,
        startup: StartupProfile,
        components: Sequence[ComponentScore],
    ) -> List[AlignmentPoint]:
        points: List[AlignmentPoint] = []
        for component in components:
            if component.neutral_award or component.ratio < 0.7:
                continue
            points.append(
                AlignmentPoint(
                    dimension=component.label,
                    headline=self._alignment_headline(component, startup, investor),
                    detail=component.rationale,
                    evidence=component.evidence[0] if component.evidence else None,
                    weight=component.score + component.ratio * 5,
                )
            )
        if not points:
            best = max(components, key=lambda c: c.ratio, default=None)
            if best:
                points.append(
                    AlignmentPoint(
                        dimension=best.label,
                        headline=f"{best.label} is the strongest available point of fit",
                        detail=best.rationale,
                        weight=best.score,
                    )
                )
        return sorted(points, key=lambda p: -p.weight)

    @staticmethod
    def _alignment_headline(
        component: ComponentScore, startup: StartupProfile, investor: InvestorProfile
    ) -> str:
        company = startup.company_name
        mandate = investor.mandate
        if component.key == "stage":
            return f"{stage_label(startup.normalized_stage)} matches the mandate stage"
        if component.key == "sector":
            stated = clean_text(str(startup.get("sector") or "")) or sector_label(
                startup.normalized_sector
            )
            return f"{stated} sits inside the target sectors"
        if component.key == "geography":
            return (
                f"{clean_text(startup.get('headquarters') or 'Location')} falls inside the "
                "mandate geography"
            )
        if component.key == "check_size":
            return (
                f"{format_money(mandate.likely_check())} check fits the "
                f"{format_money(startup.money('raise_amount'))} round"
            )
        if component.key == "ownership":
            return f"Round supports the {format_percent(mandate.target_ownership_pct)} ownership target"
        if component.key == "return_potential":
            return (
                f"Exit evidence supports the {investor.return_profile.target_multiple or 'target'}x "
                "return requirement"
            )
        if component.key == "strategic":
            return "Directly matches stated strategic interests"
        if component.key == "portfolio":
            return "Fits the portfolio without a competitive conflict"
        return f"{component.label} aligns with the mandate"

    def build_misalignment(
        self,
        investor: InvestorProfile,
        startup: StartupProfile,
        components: Sequence[ComponentScore],
        constraints: Sequence[ConstraintFinding],
    ) -> List[MisalignmentPoint]:
        points: List[MisalignmentPoint] = []
        failed_dimensions = {
            finding.dimension.split()[0].lower()
            for finding in constraints
            if finding.status == ConstraintStatus.FAIL
        }

        for finding in constraints:
            if finding.status == ConstraintStatus.FAIL:
                points.append(
                    MisalignmentPoint(
                        dimension=finding.dimension.title(),
                        severity=MismatchSeverity.VIOLATION,
                        headline=f"Mandate violation on {finding.dimension}",
                        detail=finding.message,
                        evidence=finding.evidence,
                    )
                )

        for component in components:
            if component.neutral_award or component.ratio >= 0.6:
                continue
            dimension_key = component.key.split("_")[0].lower()
            if dimension_key in failed_dimensions:
                continue  # already reported as a violation
            severity = (
                MismatchSeverity.MATERIAL
                if component.ratio < self._mismatch_line(component.key)
                else MismatchSeverity.MINOR
            )
            points.append(
                MisalignmentPoint(
                    dimension=component.label,
                    severity=severity,
                    headline=f"{component.label} below mandate expectations "
                    f"({component.display})",
                    detail=component.rationale,
                    evidence=component.evidence[0] if component.evidence else None,
                )
            )

        for finding in constraints:
            if finding.status == ConstraintStatus.REVIEW:
                points.append(
                    MisalignmentPoint(
                        dimension=finding.dimension.title(),
                        severity=MismatchSeverity.MATERIAL,
                        headline=f"Unresolved {finding.dimension} question",
                        detail=finding.message,
                        evidence=finding.evidence,
                    )
                )
        return points

    # ------------------------------------------------------------------ #
    # Confidence
    # ------------------------------------------------------------------ #

    def compute_confidence(
        self,
        investor: InvestorProfile,
        startup: StartupProfile,
        components: Sequence[ComponentScore],
    ) -> ConfidenceBreakdown:
        weights = self.config.confidence
        breakdown = ConfidenceBreakdown(
            investor_mandate=round(investor.mandate_completeness(), 3),
            startup_core=round(startup.completeness(CORE_FIELDS), 3),
            financial_metrics=round(startup.completeness(FINANCIAL_FIELDS), 3),
            portfolio_data=round(investor.portfolio_completeness(), 3),
            investment_terms=round(startup.completeness(TERM_FIELDS), 3),
        )
        weighted = (
            breakdown.investor_mandate * weights.investor_mandate
            + breakdown.startup_core * weights.startup_core
            + breakdown.financial_metrics * weights.financial_metrics
            + breakdown.portfolio_data * weights.portfolio_data
            + breakdown.investment_terms * weights.investment_terms
        )
        total_weight = (
            weights.investor_mandate
            + weights.startup_core
            + weights.financial_metrics
            + weights.portfolio_data
            + weights.investment_terms
        )
        overall = (weighted / total_weight) * 100 if total_weight else 0.0

        neutral = [component for component in components if component.neutral_award]
        if neutral:
            # Each neutrally-scored component means one dimension could not be
            # tested. That is a confidence problem, never a scoring penalty.
            overall *= clamp(1.0 - 0.05 * len(neutral), 0.4, 1.0)
            breakdown.notes.append(
                f"{len(neutral)} of {len(components)} components scored neutrally for lack of "
                "data: " + ", ".join(component.label for component in neutral)
            )
        if breakdown.portfolio_data == 0:
            breakdown.notes.append("No portfolio supplied; overlap analysis is unavailable.")
        if breakdown.investment_terms < 0.4:
            breakdown.notes.append("Round terms are largely absent from the source materials.")

        breakdown.overall = round(clamp(overall, 0.0, 100.0), 1)
        return breakdown

    # ------------------------------------------------------------------ #
    # Recommendation
    # ------------------------------------------------------------------ #

    def material_mismatches(
        self, components: Sequence[ComponentScore]
    ) -> List[ComponentScore]:
        """Components scored on real data that fall below the material line."""
        return [
            component
            for component in components
            if not component.neutral_award
            and component.ratio < self._mismatch_line(component.key)
        ]

    def _mismatch_line(self, key: str) -> float:
        """The material-mismatch ratio for a component; stricter on the core."""
        bands = self.config.bands
        if key in bands.core_dimensions:
            return max(bands.core_mismatch_ratio, bands.material_mismatch_ratio)
        return bands.material_mismatch_ratio

    def core_mismatch_gate(
        self, components: Sequence[ComponentScore]
    ) -> Optional[Tuple[float, Recommendation, str]]:
        """Score cap and recommendation ceiling from thesis-core mismatches.

        Returns ``None`` when sector and return potential are not materially
        mismatched. Otherwise returns ``(score_cap, worst_allowed, rationale)``.
        """
        bands = self.config.bands
        core = [
            component
            for component in self.material_mismatches(components)
            if component.key in bands.core_dimensions
        ]
        if not core:
            return None

        described = " and ".join(
            f"{component.label.lower()} ({component.display})" for component in core
        )
        sector = next((c for c in core if c.key == "sector"), None)
        off_thesis = len(core) >= 2 or (
            sector is not None and sector.ratio < bands.off_thesis_sector_ratio
        )
        if off_thesis:
            return (
                bands.off_thesis_score_cap,
                Recommendation.DO_NOT_INTRODUCE,
                f"Material mismatch on {described}: the company sits outside the core "
                "of this investor's thesis, so an introduction would not be a good use "
                "of the investor's time, whatever the deal mechanics.",
            )
        return (
            bands.core_mismatch_score_cap,
            Recommendation.REVIEW_FURTHER,
            f"Material mismatch on {described}. Other dimensions fit, but this sits at "
            "the core of the thesis; confirm it with the investor before making an "
            "introduction.",
        )

    def recommend(
        self,
        score: float,
        status: ConstraintStatus,
        confidence: float,
        constraints: Sequence[ConstraintFinding],
    ) -> Tuple[Recommendation, str]:
        bands = self.config.bands

        if status == ConstraintStatus.FAIL:
            reasons = [f.message for f in constraints if f.status == ConstraintStatus.FAIL]
            return (
                Recommendation.DO_NOT_INTRODUCE,
                "The opportunity violates a binding element of the mandate, so it should not "
                "be introduced regardless of the other fit dimensions. "
                + (reasons[0] if reasons else ""),
            )

        if status == ConstraintStatus.REVIEW:
            open_items = [f.message for f in constraints if f.status == ConstraintStatus.REVIEW]
            if score < bands.monitor:
                return (
                    Recommendation.MONITOR,
                    "Unresolved mandate questions sit on top of weak overall fit; track the "
                    "company rather than spending partner time now.",
                )
            return (
                Recommendation.REVIEW_FURTHER,
                "Fit is credible but at least one mandate question is unresolved: "
                + (open_items[0] if open_items else "see constraint findings.")
                + " Resolve it before making an introduction.",
            )

        if score >= bands.high_priority:
            if confidence >= bands.high_priority_min_confidence:
                return (
                    Recommendation.HIGH_PRIORITY,
                    "Strong alignment across stage, sector, geography and deal mechanics with "
                    "no mandate conflicts. Move this to the top of the introduction queue.",
                )
            return (
                Recommendation.INTRODUCE,
                "Scores in the high-priority band, but analysis confidence is low because key "
                "data is missing. Introduce once the missing items are collected.",
            )
        if score >= bands.introduce:
            return (
                Recommendation.INTRODUCE,
                "Good mandate fit with manageable diligence questions. Introduce with the "
                "diligence priorities attached to the note.",
            )
        if score >= bands.review_further:
            return (
                Recommendation.REVIEW_FURTHER,
                "Potentially investable, but material questions remain open on the dimensions "
                "flagged below. Resolve those before taking partner time.",
            )
        if score >= bands.monitor:
            return (
                Recommendation.MONITOR,
                "Interesting but outside the current timing, stage or traction requirements. "
                "Track for a future round.",
            )
        return (
            Recommendation.DO_NOT_INTRODUCE,
            "Fit is materially below the mandate on most dimensions; an introduction would "
            "not be a good use of the investor's time.",
        )

    # ------------------------------------------------------------------ #
    # Snapshots
    # ------------------------------------------------------------------ #

    @staticmethod
    def _startup_snapshot(startup: StartupProfile) -> Dict[str, object]:
        keys = (
            "company_name", "website", "headquarters", "sector", "subsector", "stage",
            "business_model", "founding_year", "description", "raise_amount",
            "amount_committed", "valuation", "security_type", "minimum_investment",
            "revenue", "arr", "customer_count", "tam", "sam", "som",
            "regulatory_status", "patents",
        )
        snapshot: Dict[str, object] = {}
        for key in keys:
            point = startup.point(key)
            snapshot[key] = {
                "value": point.value,
                "source": point.source,
                "provenance": point.provenance.value,
                "confidence": round(point.confidence, 2),
            }
        snapshot["_source_file"] = startup.source_file
        snapshot["_slide_count"] = len(startup.slides)
        return snapshot

    @staticmethod
    def _mandate_snapshot(investor: InvestorProfile) -> Dict[str, object]:
        mandate = investor.mandate
        return {
            "stages": list(mandate.stages),
            "sectors": list(mandate.sectors),
            "subsectors": list(mandate.subsectors),
            "geographies": list(mandate.geographies),
            "check_min": mandate.check_min,
            "check_max": mandate.check_max,
            "check_typical": mandate.check_typical,
            "target_ownership": mandate.target_ownership_pct,
            "will_lead": mandate.will_lead,
            "follow_on_capacity": mandate.follow_on_capacity,
            "business_models": list(mandate.business_models),
            "minimum_traction": mandate.minimum_traction,
            "minimum_revenue": mandate.minimum_revenue,
            "target_multiple": investor.return_profile.target_multiple,
            "target_irr": investor.return_profile.target_irr_pct,
            "horizon_years": investor.return_profile.investment_horizon_years,
            "risk_tolerance": investor.return_profile.risk_tolerance.value,
            "strategic_interests": investor.strategic_interests.all_interests(),
            "exclusions": investor.exclusions.summary(),
            "constraint_levels": {
                key: level.value for key, level in mandate.constraint_levels.items()
            },
        }

    @staticmethod
    def _data_gaps(startup: StartupProfile) -> List[str]:
        gaps: List[str] = []
        for key in list(CORE_FIELDS) + list(FINANCIAL_FIELDS) + list(TERM_FIELDS):
            if not startup.point(key).is_present:
                spec = FIELD_REGISTRY.get(key)
                gaps.append(spec.label if spec else key)
        return sorted(set(gaps))

    # ------------------------------------------------------------------ #
    # Public API
    # ------------------------------------------------------------------ #

    def match(self, investor: InvestorProfile, startup: StartupProfile) -> MatchResult:
        """Evaluate one investor against one startup."""
        logger.info(
            "Matching investor '%s' against startup '%s'",
            investor.name,
            startup.company_name,
        )
        portfolio = analyze_portfolio(investor, startup)
        components = score_all(investor, startup, portfolio, self.config)
        constraints = self.evaluate_constraints(investor, startup, portfolio)
        status = ConstraintStatus.worst(finding.status for finding in constraints)

        raw_score = total_score(components)
        score = raw_score
        cap_reason = ""
        if status == ConstraintStatus.FAIL:
            score = min(score, self.config.bands.fail_score_cap)
            cap_reason = "a hard mandate constraint is unmet"
        elif status == ConstraintStatus.REVIEW:
            score = min(score, self.config.bands.review_score_cap)
            cap_reason = "a hard mandate constraint is unmet"

        # Thesis-core gate: material mismatches on sector / returns govern the
        # call, so the headline can never contradict the findings beneath it.
        gate = self.core_mismatch_gate(components)
        if gate is not None and status != ConstraintStatus.FAIL:
            gate_cap, _, _ = gate
            if score > gate_cap:
                score = gate_cap
                cap_reason = "the analysis found a material mismatch on the thesis core"

        confidence = self.compute_confidence(investor, startup, components)
        recommendation, rationale = self.recommend(
            score, status, confidence.overall, constraints
        )
        if gate is not None and status != ConstraintStatus.FAIL:
            _, gate_recommendation, gate_rationale = gate
            if recommendation.rank < gate_recommendation.rank:
                recommendation, rationale = gate_recommendation, gate_rationale
        if score != raw_score:
            rationale += (
                f" (Raw weighted score {raw_score:.0f}/100 was capped at {score:.0f} because "
                f"{cap_reason}.)"
            )

        objections = generate_objections(
            investor, startup, components, portfolio, constraints, self.config
        )
        diligence = generate_diligence(
            investor, startup, components, portfolio, constraints, self.config
        )

        return MatchResult(
            investor_name=investor.identity.name,
            investor_firm=investor.identity.display_firm,
            investor_email=investor.identity.email,
            investor_type=investor.identity.investor_type.value,
            startup_name=startup.company_name,
            overall_score=round(score, 1),
            max_score=self.config.weights.total,
            components=components,
            constraint_status=status,
            constraint_findings=constraints,
            alignment=self.build_alignment(investor, startup, components),
            misalignment=self.build_misalignment(
                investor, startup, components, constraints
            ),
            portfolio_analysis=portfolio,
            objections=objections,
            diligence=diligence,
            recommendation=recommendation,
            recommendation_rationale=rationale,
            confidence=confidence.overall,
            confidence_breakdown=confidence,
            startup_snapshot=self._startup_snapshot(startup),
            mandate_snapshot=self._mandate_snapshot(investor),
            consent_status=investor.consent.consent_status.value,
            data_gaps=self._data_gaps(startup),
            engine_version=ENGINE_VERSION,
        )

    def match_many_startups(
        self, investor: InvestorProfile, startups: Iterable[StartupProfile]
    ) -> List[MatchResult]:
        """One investor against many startups, ranked best-fit first."""
        results = [self.match(investor, startup) for startup in startups]
        return sorted(
            results,
            key=lambda r: (r.constraint_status.severity, -r.overall_score, -r.confidence),
        )

    def match_many_investors(
        self, startup: StartupProfile, investors: Iterable[InvestorProfile]
    ) -> List[MatchResult]:
        """One startup against many investors, ranked by outreach priority.

        This is the reverse workflow. It reuses the identical engine: only the
        iteration order changes.
        """
        results = [self.match(investor, startup) for investor in investors]
        return sorted(
            results,
            key=lambda r: (
                r.recommendation.rank,
                r.constraint_status.severity,
                -r.overall_score,
            ),
        )


def match(
    investor: InvestorProfile, startup: StartupProfile, config: AppConfig = CONFIG
) -> MatchResult:
    """Convenience wrapper for a single pairing."""
    return ThesisMatcher(config).match(investor, startup)


__all__ = ["ENGINE_VERSION", "ThesisMatcher", "match"]
