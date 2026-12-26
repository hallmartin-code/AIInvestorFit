"""Claude-written analysis over deterministic scores.

The engine decides *what is true* — the eight component scores, the constraint
status, the confidence and the recommendation. Claude decides *how it reads* —
the alignment bullets, the concerns, the objections, the diligence questions and
the recommendation rationale.

Two guardrails keep that split honest:

* Claude never sees a chance to change a number. It is given the scores as
  settled inputs and its schema has no field for them.
* Claude cannot invent a concern. The engine's misalignment list caps how many
  concerns can appear, and their severities stay engine-owned; a fourth bullet
  from the model is dropped because the engine found only three problems.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from ..models.investor import InvestorProfile
from ..models.match_result import (
    AlignmentPoint,
    ConstraintStatus,
    DiligenceItem,
    MatchResult,
    MisalignmentPoint,
    MismatchSeverity,
    Objection,
)
from ..utils.normalization import clean_text, strip_markdown, truncate
from .client import ClaudeClient, LLMRefusal, LLMUnavailable, get_client
from .config import LLMSettings
from .prompts import NARRATIVE_SYSTEM
from .schemas import MatchNarrative

logger = logging.getLogger(__name__)

_SEVERITY_WORDS = {"high": "High", "medium": "Medium", "low": "Low"}


@dataclass
class NarrativeOutcome:
    used: bool = False
    error: Optional[str] = None
    dropped_concerns: int = 0

    def summary(self) -> str:
        if self.error:
            return f"Claude analysis unavailable ({self.error}); used the rule-written text."
        if not self.used:
            return "Claude analysis not enabled; used the rule-written text."
        return "Analysis text written by Claude over the engine's scores."

    def as_dict(self) -> Dict[str, Any]:
        return {
            "used": self.used,
            "error": self.error,
            "dropped_concerns": self.dropped_concerns,
        }


# --------------------------------------------------------------------------- #
# The brief
# --------------------------------------------------------------------------- #


def build_brief(result: MatchResult, investor: Optional[InvestorProfile] = None) -> str:
    """Everything Claude is allowed to reason from, and nothing else."""
    snapshot = {
        key: entry.get("value")
        for key, entry in result.startup_snapshot.items()
        if isinstance(entry, dict) and entry.get("value") not in (None, "", [])
    }
    sources = {
        key: entry.get("source")
        for key, entry in result.startup_snapshot.items()
        if isinstance(entry, dict) and entry.get("value") not in (None, "", [])
    }

    payload: Dict[str, Any] = {
        "investor": {
            "name": result.investor_name,
            "firm": result.investor_firm,
            "type": result.investor_type,
            # Never a bare first name: it can collide with a founder's.
            "refer_to_as": result.investor_firm or result.investor_name,
        },
        "mandate": result.mandate_snapshot,
        "startup": {"name": result.startup_name, "facts": snapshot, "sources": sources},
        "settled_scores": {
            "total": f"{result.overall_score:.0f} / {result.max_score:.0f}",
            "constraint_status": result.constraint_status.value,
            "recommendation": result.recommendation.value,
            "confidence_pct": round(result.confidence),
            "components": [
                {
                    "component": component.label,
                    "score": f"{component.score:.1f} / {component.max_points:.0f}",
                    "engine_rationale": component.rationale,
                    "evidence": component.evidence,
                    "scored_neutrally_for_missing_data": component.neutral_award,
                }
                for component in result.components
            ],
        },
        "constraint_findings": [
            {
                "dimension": finding.dimension,
                "level": finding.level,
                "status": finding.status.value,
                "explanation": finding.message,
            }
            for finding in result.constraint_findings
        ],
        "portfolio": {
            "available": result.portfolio_analysis.data_available,
            "summary": result.portfolio_analysis.summary,
            "conflict_risk": result.portfolio_analysis.conflict_risk.value,
            "conflict_rationale": result.portfolio_analysis.conflict_rationale,
            "diversification": result.portfolio_analysis.diversification.summary,
            "overlaps": [
                {
                    "company": overlap.company,
                    "type": overlap.overlap_type.value,
                    "shared": overlap.dimensions,
                }
                for overlap in result.portfolio_analysis.overlaps[:6]
            ],
        },
        "engine_findings_you_are_rewriting": {
            "alignment": [
                {"dimension": point.dimension, "point": point.headline}
                for point in result.top_alignment(4)
            ],
            "misalignment": [
                {
                    "dimension": point.dimension,
                    "severity": point.severity.value,
                    "point": point.headline,
                }
                for point in result.top_misalignment(4)
            ],
            "objections": [
                {"title": o.title, "tied_to": o.tied_to} for o in result.top_objections(5)
            ],
            "diligence": [
                {"category": d.category, "question": d.question}
                for d in result.top_diligence(5)
            ],
        },
        "data_gaps_lowering_confidence": result.data_gaps[:20],
    }
    if investor is not None:
        payload["investor"]["strategic_interests"] = investor.strategic_interests.all_interests()
        payload["investor"]["exclusions"] = investor.exclusions.summary()

    concern_budget = len(result.misalignment)
    return (
        "Write the prose sections of this report.\n\n"
        f"The engine found {concern_budget} misalignment(s). Return at most that "
        "many key_concerns — if it found none, return an empty list rather than "
        "inventing one.\n\n"
        "ANALYSIS MATERIAL (this is everything you may use):\n"
        + json.dumps(payload, indent=2, default=str)
    )


# --------------------------------------------------------------------------- #
# Merge
# --------------------------------------------------------------------------- #


def _merge_alignment(narrative: MatchNarrative, result: MatchResult) -> List[AlignmentPoint]:
    dimensions = [point.dimension for point in result.top_alignment(4)] or ["Overall fit"]
    points: List[AlignmentPoint] = []
    for index, bullet in enumerate(narrative.why_it_fits[:4]):
        points.append(
            AlignmentPoint(
                dimension=dimensions[min(index, len(dimensions) - 1)],
                headline=truncate(strip_markdown(bullet.headline), 70),
                detail=strip_markdown(bullet.detail),
                weight=100.0 - index,
            )
        )
    return points or result.alignment


def _merge_misalignment(
    narrative: MatchNarrative, result: MatchResult, outcome: NarrativeOutcome
) -> List[MisalignmentPoint]:
    """Rewrite the engine's misalignments; never add to them."""
    engine = result.top_misalignment(len(result.misalignment))
    if not engine:
        outcome.dropped_concerns = len(narrative.key_concerns)
        return []
    points: List[MisalignmentPoint] = []
    for index, existing in enumerate(engine):
        if index >= len(narrative.key_concerns):
            points.append(existing)
            continue
        bullet = narrative.key_concerns[index]
        points.append(
            MisalignmentPoint(
                dimension=existing.dimension,
                severity=existing.severity,  # severity stays engine-owned
                headline=truncate(strip_markdown(bullet.headline), 70),
                detail=strip_markdown(bullet.detail),
                evidence=existing.evidence,
            )
        )
    outcome.dropped_concerns = max(0, len(narrative.key_concerns) - len(engine))
    return points


def _merge_objections(narrative: MatchNarrative, result: MatchResult) -> List[Objection]:
    """Constraint-derived objections are facts and keep the engine's wording."""
    mandatory = [
        objection
        for objection in result.objections
        if objection.title.startswith("Mandate violation")
    ]
    merged: List[Objection] = list(mandatory)
    seen = {objection.title.lower() for objection in merged}
    priority = 90.0
    for item in narrative.objections:
        title = truncate(strip_markdown(item.title), 50)
        if not title or title.lower() in seen:
            continue
        seen.add(title.lower())
        merged.append(
            Objection(
                title=title,
                rationale=strip_markdown(item.rationale),
                tied_to=clean_text(item.tied_to) or "Recorded mandate",
                severity=_SEVERITY_WORDS.get(clean_text(item.severity).lower(), "Medium"),
                priority=priority,
            )
        )
        priority -= 5.0
    return merged or result.objections


def _merge_diligence(narrative: MatchNarrative, result: MatchResult) -> List[DiligenceItem]:
    items: List[DiligenceItem] = []
    priority = 100.0
    for entry in narrative.diligence[:5]:
        question = strip_markdown(entry.question)
        if not question:
            continue
        items.append(
            DiligenceItem(
                question=question,
                category=truncate(clean_text(entry.category), 28) or "Diligence",
                why_it_matters=strip_markdown(entry.why_it_matters),
                priority=priority,
            )
        )
        priority -= 5.0
    return items or result.diligence


def _merge_rationale(narrative: MatchNarrative, result: MatchResult) -> str:
    rationale = strip_markdown(narrative.recommendation_rationale) or result.recommendation_rationale
    # The score cap is a fact about the engine, not an opinion; it must survive.
    if "capped" in result.recommendation_rationale and "capped" not in rationale:
        tail = result.recommendation_rationale[result.recommendation_rationale.index("(Raw"):]
        rationale = f"{rationale} {tail}"
    return rationale


# --------------------------------------------------------------------------- #
# Public API
# --------------------------------------------------------------------------- #


def write_narrative(
    result: MatchResult,
    investor: Optional[InvestorProfile] = None,
    client: Optional[ClaudeClient] = None,
    settings: Optional[LLMSettings] = None,
) -> NarrativeOutcome:
    """Rewrite ``result``'s prose with Claude, in place. Never raises."""
    outcome = NarrativeOutcome()
    client = client or get_client(settings)
    settings = client.settings

    if not settings.narrative_enabled:
        return outcome

    try:
        narrative: MatchNarrative = client.structured(
            NARRATIVE_SYSTEM,
            build_brief(result, investor),
            MatchNarrative,
            label="written analysis",
        )
    except (LLMUnavailable, LLMRefusal) as exc:
        outcome.error = str(exc)
        logger.warning("Claude analysis failed: %s", exc)
        return outcome

    outcome.used = True
    result.alignment = _merge_alignment(narrative, result)
    result.misalignment = _merge_misalignment(narrative, result, outcome)
    result.objections = _merge_objections(narrative, result)
    result.diligence = _merge_diligence(narrative, result)
    result.recommendation_rationale = _merge_rationale(narrative, result)

    summary = strip_markdown(narrative.portfolio_summary)
    if summary and result.portfolio_analysis.data_available:
        result.portfolio_analysis.summary = summary

    logger.info(outcome.summary())
    return outcome


__all__ = ["NarrativeOutcome", "build_brief", "write_narrative"]
