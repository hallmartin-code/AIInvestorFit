"""The report structure template.

``templates/one_page_report_template.json`` is the canonical definition of the
one-page report: every section, field, placeholder, data binding and length
limit, with no company-, investor- or deal-specific content in it.

This module loads that definition and can render it as a **blank template
document** — the real report with placeholder tokens in place of data. The blank
is produced by the production :class:`OnePageReport` with only its content seams
overridden, so the template document and a live report are guaranteed to share
one layout: there is no second renderer to drift out of step.

    from investment_thesis_matcher.reports.template import render_template_pdf
    render_template_pdf("report_template_blank.pdf")
"""

from __future__ import annotations

import json
import logging
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from reportlab.lib.colors import Color

from ..config import CONFIG, AppConfig
from ..models.match_result import (
    ComponentScore,
    ConstraintStatus,
    MatchResult,
    Recommendation,
)
from .pdf_generator import OnePageReport, _rgb

logger = logging.getLogger(__name__)

TEMPLATE_DIR = Path(__file__).resolve().parent / "templates"
TEMPLATE_PATH = TEMPLATE_DIR / "one_page_report_template.json"


# --------------------------------------------------------------------------- #
# Loading and introspection
# --------------------------------------------------------------------------- #


@lru_cache(maxsize=4)
def load_template(path: str | Path | None = None) -> Dict[str, Any]:
    """Load the report structure definition."""
    target = Path(path) if path else TEMPLATE_PATH
    if not target.exists():
        raise FileNotFoundError(f"Report template not found: {target}")
    return json.loads(target.read_text(encoding="utf-8"))


def section(template: Dict[str, Any], section_id: str) -> Dict[str, Any]:
    """Return one section definition by id."""
    for entry in template.get("sections", []):
        if entry.get("id") == section_id:
            return entry
    raise KeyError(f"Unknown template section: {section_id}")


def template_fields(template: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    """Flatten the template into one row per field, for docs and validation."""
    template = template or load_template()
    rows: List[Dict[str, Any]] = []
    for entry in template.get("sections", []):
        base = {
            "section": entry["id"],
            "heading": entry.get("heading"),
            "region": entry.get("region"),
            "order": entry.get("order"),
        }
        for field in entry.get("fields", []) or []:
            rows.append(
                {
                    **base,
                    "field": field.get("key"),
                    "label": field.get("label"),
                    "type": field.get("type"),
                    "placeholder": field.get("placeholder") or field.get("value"),
                    "source": field.get("source"),
                    "required": field.get("required", False),
                }
            )
        for row in entry.get("rows", []) or []:
            rows.append(
                {
                    **base,
                    "field": row.get("key"),
                    "label": row.get("label"),
                    "type": "score_row",
                    "placeholder": f"{{{{AWARDED}}}} / {row.get('available_points')}",
                    "source": row.get("source"),
                    "required": True,
                }
            )
        if entry.get("item_template"):
            for name, spec in entry["item_template"].items():
                rows.append(
                    {
                        **base,
                        "field": f"{entry['id']}.{name}",
                        "label": name.replace("_", " ").title(),
                        "type": "repeating_item",
                        "placeholder": spec.get("placeholder"),
                        "source": spec.get("source"),
                        "required": spec.get("rendered_in_pdf", True),
                        "rendered_in_pdf": spec.get("rendered_in_pdf", True),
                    }
                )
    for row in rows:
        row.setdefault("rendered_in_pdf", True)
    return rows


def _labels(entry: Dict[str, Any]) -> List[Tuple[str, str]]:
    """(label, placeholder) pairs for a labelled-row section."""
    return [
        (field.get("label", field.get("key", "")), field.get("placeholder", ""))
        for field in entry.get("fields", []) or []
    ]


# --------------------------------------------------------------------------- #
# Blank result skeleton
# --------------------------------------------------------------------------- #


def blank_match_result(template: Optional[Dict[str, Any]] = None) -> MatchResult:
    """A MatchResult carrying placeholders instead of data.

    The scorecard rows and their available points come from the template file,
    so editing the template changes the blank document without code changes.
    """
    template = template or load_template()
    scorecard = section(template, "scorecard")

    components = [
        ComponentScore(
            key=row["key"],
            label=row["label"],
            score=0.0,
            max_points=float(row.get("available_points", 0) or 0),
            rationale="{{COMPONENT_RATIONALE}}",
            neutral_award=True,
        )
        for row in scorecard.get("rows", [])
    ]
    return MatchResult(
        investor_name="{{INVESTOR_NAME}}",
        investor_firm="{{INVESTOR_FIRM}}",
        startup_name="{{STARTUP_NAME}}",
        overall_score=0.0,
        max_score=sum(component.max_points for component in components) or 100.0,
        components=components,
        constraint_status=ConstraintStatus.PASS,
        recommendation=Recommendation.INTRODUCE,
        confidence=0.0,
        consent_status="{{CONSENT_STATUS}}",
    )


# --------------------------------------------------------------------------- #
# Blank template renderer
# --------------------------------------------------------------------------- #


class TemplateReport(OnePageReport):
    """Renders the blank structure template using the production layout.

    Only the *content* seams of :class:`OnePageReport` are overridden. Geometry,
    typography, section order, wrapping and the one-page budget are inherited
    unchanged, which is what makes this a faithful template rather than a
    look-alike.
    """

    def __init__(
        self,
        config: AppConfig = CONFIG,
        template: Optional[Dict[str, Any]] = None,
    ) -> None:
        self.template = template or load_template()
        super().__init__(blank_match_result(self.template), config)

    # -- neutral palette: a template must not imply a verdict --------------- #

    def _score_color(self, ratio: float) -> Color:
        return _rgb(self.palette.muted)

    def _recommendation_color(self, recommendation: Recommendation) -> Color:
        return _rgb(self.palette.primary)

    def _status_color(self, status: ConstraintStatus) -> Color:
        return _rgb(self.palette.primary)

    # -- header ------------------------------------------------------------- #

    def _analyzed_label(self) -> str:
        header = section(self.template, "header")
        for field in header["fields"]:
            if field["key"] == "analysis_date":
                return field["placeholder"]
        return "Analyzed {{DD MON YYYY}}"

    def _mandate_line(self) -> str:
        header = section(self.template, "header")
        for field in header["fields"]:
            if field["key"] == "mandate_summary":
                return field["placeholder"]
        return "MANDATE   {{MANDATE_SUMMARY}}"

    # -- summary tiles ------------------------------------------------------ #

    def _summary_tiles(self) -> List[Tuple[str, str, Color, float]]:
        summary = section(self.template, "match_summary")
        sizes = {
            "thesis_fit_score": 16.0,
            "constraint_status": 12.0,
            "recommendation": 11.0,
            "analysis_confidence": 16.0,
        }
        return [
            (
                field["label"],
                field["placeholder"],
                _rgb(self.palette.primary),
                sizes.get(field["key"], 12.0),
            )
            for field in summary["fields"]
        ]

    # -- scorecard ---------------------------------------------------------- #

    def _component_display(self, component: ComponentScore) -> str:
        return f"__ / {component.max_points:.0f}"

    def _total_display(self) -> str:
        scorecard = section(self.template, "scorecard")
        return scorecard.get("total_row", {}).get(
            "placeholder", "{{FIT_SCORE}} / {{MAX_SCORE}}"
        )

    # -- labelled row blocks ------------------------------------------------ #

    def _snapshot_rows(self) -> List[Tuple[str, str]]:
        return _labels(section(self.template, "opportunity_snapshot"))

    def _portfolio_rows(self) -> Optional[List[Tuple[str, str]]]:
        return _labels(section(self.template, "portfolio_impact"))

    # -- bullet blocks ------------------------------------------------------ #

    def _bullet_items(self, section_id: str, head_key: str, body_key: str) -> List[Tuple[str, str]]:
        entry = section(self.template, section_id)
        item = entry.get("item_template", {})
        head = item.get(head_key, {}).get("placeholder", "{{HEADLINE_N}}")
        body = item.get(body_key, {}).get("placeholder", "{{DETAIL_N}}")
        count = min(int(entry.get("max_items", 3)), self.layout.max_bullets)
        return [
            (head.replace("_N}}", f"_{index}}}}}"), body.replace("_N}}", f"_{index}}}}}"))
            for index in range(1, count + 1)
        ]

    def _fit_items(self) -> List[Tuple[str, str]]:
        return self._bullet_items("why_it_fits", "headline", "detail")

    def _concern_items(self) -> List[Tuple[str, str]]:
        entry = section(self.template, "key_concerns")
        prefix = entry["item_template"]["severity_prefix"]["placeholder"]
        return [
            (f"{prefix} {head}", body)
            for head, body in self._bullet_items("key_concerns", "headline", "detail")
        ]

    def _objection_items(self) -> List[Tuple[str, str]]:
        return self._bullet_items("likely_investor_objections", "title", "rationale")

    def _diligence_items(self) -> List[Tuple[str, str]]:
        return self._bullet_items("diligence_priorities", "category", "question")

    # -- next action -------------------------------------------------------- #

    def _next_action_fields(self) -> Dict[str, Dict[str, Any]]:
        entry = section(self.template, "recommended_next_action")
        return {field["key"]: field for field in entry["fields"]}

    def _next_action_headline(self) -> str:
        return self._next_action_fields()["action"]["placeholder"]

    def _next_action_body(self) -> str:
        field = self._next_action_fields()["rationale"]
        return f"{field['placeholder']} — {field.get('content_rule', '')}".strip(" —")

    def _data_gaps_line(self) -> Optional[str]:
        return self._next_action_fields()["data_gaps"].get("placeholder")

    # -- document metadata --------------------------------------------------- #

    def render(self, output_path: str | Path) -> Path:
        path = super().render(output_path)
        logger.info("Wrote blank report template to %s", path)
        return path

    def _document_metadata_title(self) -> str:
        return (
            f"{self.config.report_title} - Structure Template "
            f"v{self.template.get('template_version', '1.0')}"
        )


def render_template_pdf(
    output_path: str | Path | None = None,
    config: AppConfig = CONFIG,
    template: Optional[Dict[str, Any]] = None,
) -> Path:
    """Render the blank one-page structure template and return its path."""
    target = (
        Path(output_path)
        if output_path
        else Path(config.output_dir) / "investment_thesis_match_TEMPLATE.pdf"
    )
    return TemplateReport(config, template).render(target)


__all__ = [
    "TEMPLATE_DIR",
    "TEMPLATE_PATH",
    "TemplateReport",
    "blank_match_result",
    "load_template",
    "render_template_pdf",
    "section",
    "template_fields",
]
