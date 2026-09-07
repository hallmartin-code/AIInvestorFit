"""Result objects produced by the thesis matching engine.

These are pure data containers: the engine fills them, and the PDF/JSON/UI
layers only read them. That separation is what lets the same engine drive the
one-startup-to-many-investors workflow without touching the renderers.
"""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field


class ConstraintStatus(str, Enum):
    """Hard-constraint verdict, independent of the weighted score."""

    PASS = "PASS"
    REVIEW = "REVIEW"
    FAIL = "FAIL"

    @property
    def severity(self) -> int:
        return {"PASS": 0, "REVIEW": 1, "FAIL": 2}[self.value]

    @classmethod
    def worst(cls, statuses) -> "ConstraintStatus":
        worst = cls.PASS
        for status in statuses:
            if status.severity > worst.severity:
                worst = status
        return worst


class Recommendation(str, Enum):
    HIGH_PRIORITY = "HIGH PRIORITY INTRODUCTION"
    INTRODUCE = "INTRODUCE"
    REVIEW_FURTHER = "REVIEW FURTHER"
    MONITOR = "MONITOR"
    DO_NOT_INTRODUCE = "DO NOT INTRODUCE"

    @property
    def short_label(self) -> str:
        return {
            "HIGH PRIORITY INTRODUCTION": "HIGH PRIORITY",
            "INTRODUCE": "INTRODUCE",
            "REVIEW FURTHER": "REVIEW",
            "MONITOR": "MONITOR",
            "DO NOT INTRODUCE": "DO NOT INTRODUCE",
        }[self.value]

    @property
    def rank(self) -> int:
        """Outreach priority ordering; lower is more urgent."""
        return [
            "HIGH PRIORITY INTRODUCTION",
            "INTRODUCE",
            "REVIEW FURTHER",
            "MONITOR",
            "DO NOT INTRODUCE",
        ].index(self.value)


class MismatchSeverity(str, Enum):
    MINOR = "Minor mismatch"
    MATERIAL = "Material mismatch"
    VIOLATION = "Thesis violation"


class OverlapType(str, Enum):
    COMPLEMENTARY = "Complementary"
    NEUTRAL = "Neutral"
    ADJACENT = "Adjacent"
    COMPETITIVE = "Competitive"
    POTENTIAL_CONFLICT = "Potential conflict"


class ConflictRisk(str, Enum):
    NONE = "None"
    LOW = "Low"
    MODERATE = "Moderate"
    HIGH = "High"


class ComponentScore(BaseModel):
    """One row of the scorecard, with the reasoning that produced it."""

    model_config = ConfigDict(str_strip_whitespace=True)

    key: str
    label: str
    score: float
    max_points: float
    rationale: str = ""
    evidence: List[str] = Field(default_factory=list)
    data_complete: bool = True
    neutral_award: bool = Field(
        default=False,
        description="True when points were awarded neutrally due to missing data.",
    )

    @property
    def ratio(self) -> float:
        return self.score / self.max_points if self.max_points else 0.0

    @property
    def display(self) -> str:
        return f"{self.score:.0f} / {self.max_points:.0f}"


class ConstraintFinding(BaseModel):
    """A mandate constraint evaluated against the startup."""

    model_config = ConfigDict(str_strip_whitespace=True)

    dimension: str
    level: str
    status: ConstraintStatus
    message: str
    evidence: Optional[str] = None

    @property
    def failed(self) -> bool:
        return self.status == ConstraintStatus.FAIL


class AlignmentPoint(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    dimension: str
    headline: str
    detail: str = ""
    evidence: Optional[str] = None
    weight: float = 0.0


class MisalignmentPoint(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    dimension: str
    severity: MismatchSeverity
    headline: str
    detail: str = ""
    evidence: Optional[str] = None


class PortfolioOverlap(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    company: str
    overlap_type: OverlapType
    dimensions: List[str] = Field(default_factory=list)
    rationale: str = ""
    similarity: float = 0.0


class DiversificationImpact(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    adds_sector_diversification: bool = False
    adds_geographic_diversification: bool = False
    adds_stage_diversification: bool = False
    adds_business_model_diversification: bool = False
    adds_technology_diversification: bool = False
    summary: str = ""
    risk_effect: str = Field(
        default="Unknown",
        description="'Diversifies', 'Neutral' or 'Concentrates' portfolio risk.",
    )

    def dimensions_added(self) -> List[str]:
        mapping = {
            "sector": self.adds_sector_diversification,
            "geography": self.adds_geographic_diversification,
            "stage": self.adds_stage_diversification,
            "business model": self.adds_business_model_diversification,
            "technology": self.adds_technology_diversification,
        }
        return [name for name, added in mapping.items() if added]


class PortfolioAnalysis(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    overlaps: List[PortfolioOverlap] = Field(default_factory=list)
    diversification: DiversificationImpact = Field(default_factory=DiversificationImpact)
    conflict_risk: ConflictRisk = ConflictRisk.NONE
    conflict_rationale: str = ""
    summary: str = ""
    portfolio_size: int = 0
    data_available: bool = True

    def competitive_overlaps(self) -> List[PortfolioOverlap]:
        return [
            overlap
            for overlap in self.overlaps
            if overlap.overlap_type
            in (OverlapType.COMPETITIVE, OverlapType.POTENTIAL_CONFLICT)
        ]


class Objection(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    title: str
    rationale: str = ""
    tied_to: str = Field(default="", description="Investor preference this maps to")
    severity: str = "Medium"
    priority: float = 0.0


class DiligenceItem(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    question: str
    category: str = ""
    why_it_matters: str = ""
    priority: float = 0.0


class ConfidenceBreakdown(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    investor_mandate: float = 0.0
    startup_core: float = 0.0
    financial_metrics: float = 0.0
    portfolio_data: float = 0.0
    investment_terms: float = 0.0
    overall: float = 0.0
    notes: List[str] = Field(default_factory=list)

    def as_rows(self) -> List[Dict[str, Any]]:
        return [
            {"domain": "Investor mandate", "completeness": round(self.investor_mandate * 100)},
            {"domain": "Startup core data", "completeness": round(self.startup_core * 100)},
            {"domain": "Financial metrics", "completeness": round(self.financial_metrics * 100)},
            {"domain": "Portfolio data", "completeness": round(self.portfolio_data * 100)},
            {"domain": "Investment terms", "completeness": round(self.investment_terms * 100)},
        ]


class MatchResult(BaseModel):
    """Complete output of one investor-startup evaluation."""

    model_config = ConfigDict(str_strip_whitespace=True)

    investor_name: str
    investor_firm: str = ""
    investor_email: Optional[str] = None
    investor_type: str = ""
    startup_name: str
    analyzed_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    overall_score: float = 0.0
    max_score: float = 100.0
    components: List[ComponentScore] = Field(default_factory=list)

    constraint_status: ConstraintStatus = ConstraintStatus.PASS
    constraint_findings: List[ConstraintFinding] = Field(default_factory=list)

    alignment: List[AlignmentPoint] = Field(default_factory=list)
    misalignment: List[MisalignmentPoint] = Field(default_factory=list)

    portfolio_analysis: PortfolioAnalysis = Field(default_factory=PortfolioAnalysis)
    objections: List[Objection] = Field(default_factory=list)
    diligence: List[DiligenceItem] = Field(default_factory=list)

    recommendation: Recommendation = Recommendation.REVIEW_FURTHER
    recommendation_rationale: str = ""

    confidence: float = 0.0
    confidence_breakdown: ConfidenceBreakdown = Field(default_factory=ConfidenceBreakdown)

    startup_snapshot: Dict[str, Any] = Field(default_factory=dict)
    mandate_snapshot: Dict[str, Any] = Field(default_factory=dict)
    consent_status: str = "Unknown"
    data_gaps: List[str] = Field(default_factory=list)
    engine_version: str = "1.0.0"

    # -- helpers ------------------------------------------------------------ #

    def component(self, key: str) -> Optional[ComponentScore]:
        for component in self.components:
            if component.key == key:
                return component
        return None

    def component_scores(self) -> Dict[str, float]:
        return {component.key: round(component.score, 1) for component in self.components}

    def failed_constraints(self) -> List[ConstraintFinding]:
        return [finding for finding in self.constraint_findings if finding.failed]

    def review_constraints(self) -> List[ConstraintFinding]:
        return [
            finding
            for finding in self.constraint_findings
            if finding.status == ConstraintStatus.REVIEW
        ]

    def top_alignment(self, limit: int = 3) -> List[AlignmentPoint]:
        return sorted(self.alignment, key=lambda a: -a.weight)[:limit]

    def top_misalignment(self, limit: int = 3) -> List[MisalignmentPoint]:
        order = {
            MismatchSeverity.VIOLATION: 0,
            MismatchSeverity.MATERIAL: 1,
            MismatchSeverity.MINOR: 2,
        }
        return sorted(self.misalignment, key=lambda m: order[m.severity])[:limit]

    def top_objections(self, limit: int = 3) -> List[Objection]:
        return sorted(self.objections, key=lambda o: -o.priority)[:limit]

    def top_diligence(self, limit: int = 3) -> List[DiligenceItem]:
        return sorted(self.diligence, key=lambda d: -d.priority)[:limit]

    @property
    def score_display(self) -> str:
        return f"{self.overall_score:.0f} / {self.max_score:.0f}"

    @property
    def confidence_display(self) -> str:
        return f"{self.confidence:.0f}%"

    def summary_row(self) -> Dict[str, Any]:
        """One row for the multi-company ranking table."""
        alignment = self.top_alignment(1)
        objections = self.top_objections(1)
        misalignment = self.top_misalignment(1)
        concern = ""
        if objections:
            concern = objections[0].title
        elif misalignment:
            concern = misalignment[0].headline
        return {
            "company": self.startup_name,
            "fit_score": round(self.overall_score, 1),
            "constraint_status": self.constraint_status.value,
            "confidence": round(self.confidence),
            "major_alignment": alignment[0].headline if alignment else "Not established",
            "major_concern": concern or "None identified",
            "recommended_action": self.recommendation.value,
        }

    def investor_row(self) -> Dict[str, Any]:
        """One row for the reverse (one startup -> many investors) table."""
        objections = self.top_objections(1)
        check_component = self.component("check_size")
        portfolio_component = self.component("portfolio")
        return {
            "investor": self.investor_name,
            "firm": self.investor_firm,
            "fit_score": round(self.overall_score, 1),
            "check_size_fit": round(check_component.score, 1) if check_component else None,
            "portfolio_alignment": (
                round(portfolio_component.score, 1) if portfolio_component else None
            ),
            "likelihood_of_interest": self.likelihood_of_interest(),
            "likely_objection": objections[0].title if objections else "None identified",
            "constraint_status": self.constraint_status.value,
            "outreach_priority": self.recommendation.value,
        }

    def likelihood_of_interest(self) -> str:
        """Qualitative read used by the multi-investor workflow."""
        if self.constraint_status == ConstraintStatus.FAIL:
            return "Very low"
        if self.overall_score >= 80 and self.confidence >= 60:
            return "High"
        if self.overall_score >= 65:
            return "Moderate-high"
        if self.overall_score >= 50:
            return "Moderate"
        if self.overall_score >= 35:
            return "Low"
        return "Very low"


__all__ = [
    "AlignmentPoint",
    "ComponentScore",
    "ConfidenceBreakdown",
    "ConflictRisk",
    "ConstraintFinding",
    "ConstraintStatus",
    "DiligenceItem",
    "DiversificationImpact",
    "MatchResult",
    "MisalignmentPoint",
    "MismatchSeverity",
    "Objection",
    "OverlapType",
    "PortfolioAnalysis",
    "PortfolioOverlap",
    "Recommendation",
]
