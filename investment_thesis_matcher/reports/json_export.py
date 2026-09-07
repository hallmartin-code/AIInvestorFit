"""Structured TEN Capital record export.

Produces the ``investor_thesis_match`` record: a machine-readable summary of one
match that can be loaded into the TEN Capital investor-intelligence store. The
required keys from the TEN Capital schema are emitted verbatim; explanatory
fields (rationales, provenance, confidence breakdown) are added alongside them
so the record stays auditable without breaking downstream consumers.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from ..config import CONFIG, AppConfig
from ..models.investor import InvestorProfile
from ..models.match_result import MatchResult
from ..models.startup import StartupProfile

logger = logging.getLogger(__name__)

RECORD_TYPE = "investor_thesis_match"
SCHEMA_VERSION = "1.0"


def _startup_value(result: MatchResult, key: str) -> Any:
    entry = result.startup_snapshot.get(key)
    if isinstance(entry, dict):
        return entry.get("value")
    return entry


def build_record(
    result: MatchResult,
    investor: Optional[InvestorProfile] = None,
    startup: Optional[StartupProfile] = None,
) -> Dict[str, Any]:
    """Build the structured TEN Capital match record for one result."""
    mandate = result.mandate_snapshot
    portfolio = result.portfolio_analysis

    record: Dict[str, Any] = {
        "record_type": RECORD_TYPE,
        "schema_version": SCHEMA_VERSION,
        "investor": {
            "name": result.investor_name,
            "firm": result.investor_firm,
            "email": result.investor_email or "",
            "investor_type": result.investor_type,
        },
        "startup": {
            "name": result.startup_name,
            "sector": _startup_value(result, "sector"),
            "stage": _startup_value(result, "stage"),
            "geography": _startup_value(result, "headquarters"),
            "raise_amount": _startup_value(result, "raise_amount"),
        },
        "mandate": {
            "stages": mandate.get("stages", []),
            "sectors": mandate.get("sectors", []),
            "geographies": mandate.get("geographies", []),
            "check_min": mandate.get("check_min"),
            "check_max": mandate.get("check_max"),
            "target_ownership": mandate.get("target_ownership"),
            "strategic_interests": mandate.get("strategic_interests", []),
            "exclusions": mandate.get("exclusions", []),
        },
        "fit": {
            "overall_score": round(result.overall_score, 1),
            "stage_score": result.component_scores().get("stage", 0),
            "sector_score": result.component_scores().get("sector", 0),
            "geography_score": result.component_scores().get("geography", 0),
            "check_size_score": result.component_scores().get("check_size", 0),
            "ownership_score": result.component_scores().get("ownership", 0),
            "return_score": result.component_scores().get("return_potential", 0),
            "strategic_score": result.component_scores().get("strategic", 0),
            "portfolio_score": result.component_scores().get("portfolio", 0),
            "constraint_status": result.constraint_status.value,
            "confidence": round(result.confidence, 1),
        },
        "portfolio_analysis": {
            "overlap": [
                {
                    "company": overlap.company,
                    "type": overlap.overlap_type.value,
                    "dimensions": overlap.dimensions,
                    "rationale": overlap.rationale,
                    "similarity": overlap.similarity,
                }
                for overlap in portfolio.overlaps
            ],
            "diversification_impact": portfolio.diversification.summary,
            "conflict_risk": portfolio.conflict_risk.value,
        },
        "likely_objections": [
            {
                "title": objection.title,
                "rationale": objection.rationale,
                "tied_to": objection.tied_to,
                "severity": objection.severity,
            }
            for objection in result.top_objections(5)
        ],
        "diligence_priorities": [
            {
                "question": item.question,
                "category": item.category,
                "why_it_matters": item.why_it_matters,
            }
            for item in result.top_diligence(5)
        ],
        "recommended_action": result.recommendation.value,
        "interests": mandate.get("strategic_interests", []),
        "activity_timestamp": result.analyzed_at.isoformat(),
        "consent_status": result.consent_status,
    }

    # -- explanatory extensions (additive; safe for schema consumers) ------- #
    record["explanation"] = {
        "recommendation_rationale": result.recommendation_rationale,
        "component_rationales": [
            {
                "component": component.key,
                "label": component.label,
                "score": component.score,
                "max_points": component.max_points,
                "rationale": component.rationale,
                "evidence": component.evidence,
                "neutral_award": component.neutral_award,
            }
            for component in result.components
        ],
        "constraint_findings": [
            {
                "dimension": finding.dimension,
                "level": finding.level,
                "status": finding.status.value,
                "message": finding.message,
                "evidence": finding.evidence,
            }
            for finding in result.constraint_findings
        ],
        "alignment": [
            {
                "dimension": point.dimension,
                "headline": point.headline,
                "detail": point.detail,
            }
            for point in result.top_alignment(5)
        ],
        "misalignment": [
            {
                "dimension": point.dimension,
                "severity": point.severity.value,
                "headline": point.headline,
                "detail": point.detail,
            }
            for point in result.top_misalignment(5)
        ],
        "confidence_breakdown": result.confidence_breakdown.model_dump(mode="json"),
        "data_gaps": result.data_gaps,
    }
    record["provenance"] = {
        "startup_fields": result.startup_snapshot,
        "mandate_snapshot": result.mandate_snapshot,
        "engine_version": result.engine_version,
        "source_file": result.startup_snapshot.get("_source_file"),
    }
    if investor is not None:
        record["consent"] = investor.consent.model_dump(mode="json")
        record["investor"]["location"] = investor.identity.location
        record["investor"]["website"] = investor.identity.website
        record["investor"]["linkedin_url"] = investor.identity.linkedin_url
    if startup is not None:
        record["startup"]["website"] = startup.get("website")
        record["startup"]["source_file"] = startup.source_file
        record["startup"]["slide_count"] = len(startup.slides)
    return record


def export_json(
    result: MatchResult,
    output_path: str | Path | None = None,
    investor: Optional[InvestorProfile] = None,
    startup: Optional[StartupProfile] = None,
    config: AppConfig = CONFIG,
) -> Path:
    """Write the structured record to disk and return its path."""
    record = build_record(result, investor, startup)
    if output_path is None:
        stamp = datetime.now().strftime("%Y%m%d")
        safe_startup = "".join(
            ch if ch.isalnum() or ch in "-_" else "_" for ch in result.startup_name
        )
        safe_investor = "".join(
            ch if ch.isalnum() or ch in "-_" else "_"
            for ch in (result.investor_firm or result.investor_name)
        )
        output_path = Path(config.output_dir) / f"{safe_startup}__{safe_investor}__{stamp}.json"
    target = Path(output_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(record, indent=2, default=str), encoding="utf-8")
    logger.info("Wrote structured record to %s", target)
    return target


def export_batch(
    results: Iterable[MatchResult],
    output_path: str | Path,
    investor: Optional[InvestorProfile] = None,
) -> Path:
    """Write a ranked multi-company batch as a single JSON document."""
    ordered: List[MatchResult] = list(results)
    payload = {
        "record_type": "investor_thesis_match_batch",
        "schema_version": SCHEMA_VERSION,
        "generated_at": datetime.now().isoformat(),
        "investor": {
            "name": ordered[0].investor_name if ordered else "",
            "firm": ordered[0].investor_firm if ordered else "",
        },
        "ranking": [
            {"rank": index, **result.summary_row()}
            for index, result in enumerate(ordered, start=1)
        ],
        "records": [build_record(result, investor) for result in ordered],
    }
    target = Path(output_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    logger.info("Wrote batch record (%d results) to %s", len(ordered), target)
    return target


def record_to_json(record: Dict[str, Any]) -> str:
    return json.dumps(record, indent=2, default=str)


__all__ = [
    "RECORD_TYPE",
    "SCHEMA_VERSION",
    "build_record",
    "export_batch",
    "export_json",
    "record_to_json",
]
