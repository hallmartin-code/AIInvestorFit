"""One-page Investment Thesis Match PDF.

The layout is budgeted rather than flowed: every block has a fixed vertical
allowance and every text run is measured with ``pdfmetrics.stringWidth`` and
truncated to fit. That is what makes "exactly one page, no clipping" a
structural property of the generator rather than something that happens to hold
for the sample data.

All geometry, fonts and colours come from
:class:`~investment_thesis_matcher.config.PDFLayout` and
:class:`~investment_thesis_matcher.config.BrandColors`, so the report can be
restyled without touching this module's logic.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime
from pathlib import Path
from typing import Any, List, Optional, Sequence, Tuple

from reportlab.lib.colors import Color
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfgen import canvas as pdfcanvas

from ..config import CONFIG, AppConfig
from ..models.match_result import ConstraintStatus, MatchResult, Recommendation
from ..utils.normalization import (
    clean_text,
    format_money,
    format_percent,
    stage_label,
)

logger = logging.getLogger(__name__)

_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")


def _rgb(triple: Sequence[float]) -> Color:
    return Color(triple[0], triple[1], triple[2])


def _safe_filename(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", clean_text(value)).strip("_")
    return cleaned or "report"


class OnePageReport:
    """Renders a single :class:`MatchResult` onto exactly one page."""

    def __init__(self, result: MatchResult, config: AppConfig = CONFIG) -> None:
        self.result = result
        self.config = config
        self.layout = config.layout
        self.palette = config.colors
        self.canvas: Optional[pdfcanvas.Canvas] = None

        self.left = self.layout.margin_left
        self.right = self.layout.page_width - self.layout.margin_right
        self.width = self.right - self.left
        self.top = self.layout.page_height - self.layout.margin_top
        self.bottom = self.layout.margin_bottom
        # Everything above this line belongs to the columns; below it sits the
        # recommended-action block and the footer.
        self.action_anchor = self.bottom + 122

    # ------------------------------------------------------------------ #
    # Measurement and text helpers
    # ------------------------------------------------------------------ #

    def _text_width(self, text: str, font: str, size: float) -> float:
        return pdfmetrics.stringWidth(text, font, size)

    def _fit(self, text: str, font: str, size: float, width: float) -> str:
        """Truncate a single line with an ellipsis so it never overruns."""
        text = clean_text(text)
        if self._text_width(text, font, size) <= width:
            return text
        ellipsis = "..."
        budget = width - self._text_width(ellipsis, font, size)
        if budget <= 0:
            return ""
        low, high = 0, len(text)
        while low < high:
            mid = (low + high + 1) // 2
            if self._text_width(text[:mid], font, size) <= budget:
                low = mid
            else:
                high = mid - 1
        return text[:low].rstrip() + ellipsis

    def _wrap_widths(
        self,
        text: str,
        font: str,
        size: float,
        widths: Sequence[float],
        max_lines: int,
    ) -> List[str]:
        """Greedy wrap where each line may have its own width.

        ``widths[i]`` is used for line ``i``; the last entry repeats. This is
        what makes hanging indents (a bold label followed by wrapped body text)
        come out right instead of being sliced by character count.
        """
        words = clean_text(text).split()
        if not words:
            return []
        lines: List[str] = []
        current = ""
        index = 0
        while index < len(words):
            width = widths[min(len(lines), len(widths) - 1)]
            word = words[index]
            candidate = f"{current} {word}".strip()
            if not current or self._text_width(candidate, font, size) <= width:
                current = candidate
                index += 1
                continue
            lines.append(current)
            current = ""
            if len(lines) >= max_lines:
                break
        if current and len(lines) < max_lines:
            lines.append(current)
            index = len(words)
        if index < len(words) and lines:
            width = widths[min(len(lines) - 1, len(widths) - 1)]
            lines[-1] = self._fit(lines[-1] + " ...", font, size, width)
        return lines[:max_lines]

    def _wrap(
        self, text: str, font: str, size: float, width: float, max_lines: int
    ) -> List[str]:
        return self._wrap_widths(text, font, size, [width], max_lines)

    def _draw(
        self,
        x: float,
        y: float,
        text: str,
        font: str,
        size: float,
        color: Color,
        align: str = "left",
        max_width: Optional[float] = None,
    ) -> None:
        if not text:
            return
        if max_width is not None:
            text = self._fit(text, font, size, max_width)
        canvas = self.canvas
        assert canvas is not None
        canvas.setFont(font, size)
        canvas.setFillColor(color)
        if align == "right":
            canvas.drawRightString(x, y, text)
        elif align == "center":
            canvas.drawCentredString(x, y, text)
        else:
            canvas.drawString(x, y, text)

    def _rule(self, y: float, x0: float, x1: float, color: Color, weight: float = 0.5) -> None:
        canvas = self.canvas
        assert canvas is not None
        canvas.setStrokeColor(color)
        canvas.setLineWidth(weight)
        canvas.line(x0, y, x1, y)

    def _section(self, x: float, y: float, width: float, title: str) -> float:
        self._draw(
            x,
            y,
            title.upper(),
            self.layout.bold_font,
            self.layout.section_size,
            _rgb(self.palette.primary),
            max_width=width,
        )
        self._rule(y - 4.0, x, x + width, _rgb(self.palette.rule), 0.6)
        return y - 4.0 - self.layout.body_size - 5.0

    def _paragraph(
        self,
        x: float,
        y: float,
        width: float,
        text: str,
        max_lines: int,
        size: Optional[float] = None,
        color: Optional[Color] = None,
        font: Optional[str] = None,
    ) -> float:
        size = size or self.layout.body_size
        font = font or self.layout.base_font
        color = color or _rgb(self.palette.text)
        leading = size + self.layout.line_gap
        for line in self._wrap(text, font, size, width, max_lines):
            self._draw(x, y, line, font, size, color)
            y -= leading
        return y

    def _labelled_row(
        self,
        x: float,
        y: float,
        width: float,
        label: str,
        value: str,
        max_lines: int = 2,
        size: Optional[float] = None,
    ) -> float:
        """Bold label with the value flowing beside it and wrapping underneath."""
        layout = self.layout
        size = size or layout.body_size
        leading = size + layout.line_gap
        label_text = f"{label}:"
        self._draw(x, y, label_text, layout.bold_font, size, _rgb(self.palette.text))
        offset = self._text_width(label_text + " ", layout.bold_font, size)
        lines = self._wrap_widths(
            value, layout.base_font, size, [width - offset, width], max_lines
        )
        for index, line in enumerate(lines):
            self._draw(
                x + (offset if index == 0 else 0),
                y,
                line,
                layout.base_font,
                size,
                _rgb(self.palette.text) if index == 0 else _rgb(self.palette.muted),
            )
            y -= leading
        return y if lines else y - leading

    # ------------------------------------------------------------------ #
    # Colour helpers
    # ------------------------------------------------------------------ #

    def _status_color(self, status: ConstraintStatus) -> Color:
        return {
            ConstraintStatus.PASS: _rgb(self.palette.good),
            ConstraintStatus.REVIEW: _rgb(self.palette.warn),
            ConstraintStatus.FAIL: _rgb(self.palette.bad),
        }[status]

    def _recommendation_color(self, recommendation: Recommendation) -> Color:
        return {
            Recommendation.HIGH_PRIORITY: _rgb(self.palette.good),
            Recommendation.INTRODUCE: _rgb(self.palette.good),
            Recommendation.REVIEW_FURTHER: _rgb(self.palette.warn),
            Recommendation.MONITOR: _rgb(self.palette.warn),
            Recommendation.DO_NOT_INTRODUCE: _rgb(self.palette.bad),
        }[recommendation]

    def _score_color(self, ratio: float) -> Color:
        if ratio >= 0.75:
            return _rgb(self.palette.good)
        if ratio >= 0.5:
            return _rgb(self.palette.accent)
        return _rgb(self.palette.bad)

    # ------------------------------------------------------------------ #
    # Snapshot helpers
    # ------------------------------------------------------------------ #

    def _snap(self, key: str) -> Any:
        entry = self.result.startup_snapshot.get(key)
        if isinstance(entry, dict):
            return entry.get("value")
        return entry

    def _analyzed_label(self) -> str:
        return self.result.analyzed_at.strftime("Analyzed %d %b %Y")

    def _document_metadata_title(self) -> str:
        return (
            f"{self.config.report_title} - {self.result.startup_name} / "
            f"{self.result.investor_firm}"
        )

    def _component_display(self, component) -> str:
        return component.display

    def _total_display(self) -> str:
        return self.result.score_display

    def _next_action_headline(self) -> str:
        return self.result.recommendation.value

    def _next_action_body(self) -> str:
        return self.result.recommendation_rationale

    def _data_gaps_line(self) -> Optional[str]:
        gaps = self.result.data_gaps
        if not gaps:
            return None
        return (
            "Data gaps affecting confidence: "
            + ", ".join(gaps[:6])
            + ("..." if len(gaps) > 6 else "")
        )

    def _mandate_line(self) -> str:
        mandate = self.result.mandate_snapshot
        parts: List[str] = []
        if mandate.get("stages"):
            parts.append(" / ".join(mandate["stages"][:3]))
        if mandate.get("sectors"):
            parts.append(" / ".join(mandate["sectors"][:3]))
        if mandate.get("geographies"):
            parts.append(" / ".join(mandate["geographies"][:2]))
        check_min, check_max = mandate.get("check_min"), mandate.get("check_max")
        if check_min or check_max:
            parts.append(f"{format_money(check_min)}-{format_money(check_max)} cheque")
        if mandate.get("target_ownership"):
            parts.append(f"{format_percent(mandate['target_ownership'], 0)} target")
        if mandate.get("target_multiple"):
            horizon = mandate.get("horizon_years")
            parts.append(
                f"{mandate['target_multiple']:g}x"
                + (f" / {horizon:g}yr" if horizon else "")
            )
        return "MANDATE   " + "  ·  ".join(parts) if parts else "MANDATE   Not recorded"

    def _snapshot_rows(self) -> List[Tuple[str, str]]:
        raise_amount = self._snap("raise_amount")
        committed = self._snap("amount_committed")
        valuation = self._snap("valuation")
        security = self._snap("security_type")
        revenue = self._snap("revenue") or self._snap("arr")
        customers = self._snap("customer_count")

        round_text = format_money(raise_amount) if raise_amount else "Not stated"
        if committed:
            round_text += f" · {format_money(committed)} committed"
        terms_text = format_money(valuation) if valuation else "Not stated"
        if security:
            terms_text += f" · {clean_text(str(security))}"
        traction_text = format_money(revenue) if revenue else "No revenue stated"
        if customers:
            traction_text += f" · {int(float(customers)):,} customers"

        stage = self._snap("stage")
        return [
            ("Stage", clean_text(str(stage)) if stage else "Not stated"),
            ("Sector", clean_text(str(self._snap("sector") or "Not classified"))),
            ("Location", clean_text(str(self._snap("headquarters") or "Not stated"))),
            ("Round", round_text),
            ("Terms", terms_text),
            ("Traction", traction_text),
        ]

    # ------------------------------------------------------------------ #
    # Blocks
    # ------------------------------------------------------------------ #

    def _draw_header(self) -> float:
        layout, result = self.layout, self.result
        y = self.top - layout.title_size + 3

        self._draw(
            self.left,
            y,
            self.config.report_title,
            layout.bold_font,
            layout.title_size,
            _rgb(self.palette.primary),
        )
        self._draw(
            self.right,
            y + 1,
            self._analyzed_label(),
            layout.base_font,
            layout.small_size + 0.4,
            _rgb(self.palette.muted),
            align="right",
        )

        y -= layout.body_size + 6.0
        investor = clean_text(result.investor_name)
        firm = clean_text(result.investor_firm)
        investor_label = f"{investor} · {firm}" if firm and firm != investor else investor
        self._draw(
            self.left,
            y,
            f"INVESTOR   {investor_label}",
            layout.bold_font,
            layout.body_size + 0.8,
            _rgb(self.palette.text),
            max_width=self.width * 0.58,
        )
        self._draw(
            self.right,
            y,
            f"STARTUP   {clean_text(result.startup_name)}",
            layout.bold_font,
            layout.body_size + 0.8,
            _rgb(self.palette.text),
            align="right",
            max_width=self.width * 0.4,
        )

        y -= layout.small_size + 5.0
        self._draw(
            self.left,
            y,
            self._mandate_line(),
            layout.base_font,
            layout.small_size + 0.6,
            _rgb(self.palette.muted),
            max_width=self.width,
        )

        y -= 7.0
        self._rule(y, self.left, self.right, _rgb(self.palette.accent), 1.4)
        return y - 13.0

    def _summary_tiles(self) -> List[Tuple[str, str, Color, float]]:
        """The four headline tiles: (label, value, colour, base font size)."""
        result = self.result
        return [
            (
                "THESIS FIT SCORE",
                result.score_display,
                self._score_color(
                    result.overall_score / result.max_score if result.max_score else 0
                ),
                16.0,
            ),
            (
                "CONSTRAINT STATUS",
                result.constraint_status.value,
                self._status_color(result.constraint_status),
                15.0,
            ),
            (
                "RECOMMENDATION",
                result.recommendation.short_label,
                self._recommendation_color(result.recommendation),
                12.5,
            ),
            (
                "ANALYSIS CONFIDENCE",
                result.confidence_display,
                _rgb(self.palette.primary),
                16.0,
            ),
        ]

    def _draw_summary(self, y: float) -> float:
        layout = self.layout
        canvas = self.canvas
        assert canvas is not None

        height = 48.0
        gap = 8.0
        box_width = (self.width - 3 * gap) / 4.0
        top = y
        bottom = y - height

        for index, (label, value, color, value_size) in enumerate(self._summary_tiles()):
            x = self.left + index * (box_width + gap)
            canvas.setFillColor(_rgb(self.palette.panel))
            canvas.setStrokeColor(_rgb(self.palette.rule))
            canvas.setLineWidth(0.5)
            canvas.rect(x, bottom, box_width, height, stroke=1, fill=1)
            canvas.setFillColor(color)
            canvas.rect(x, bottom, 2.8, height, stroke=0, fill=1)

            self._draw(
                x + 9,
                top - 12,
                label,
                layout.bold_font,
                layout.small_size - 0.2,
                _rgb(self.palette.muted),
                max_width=box_width - 16,
            )
            size = value_size
            while size > 7 and self._text_width(value, layout.bold_font, size) > box_width - 18:
                size -= 0.5
            self._draw(
                x + 9,
                bottom + 10,
                value,
                layout.bold_font,
                size,
                color,
                max_width=box_width - 16,
            )
        return bottom - 15.0

    def _draw_scorecard(self, x: float, y: float, width: float) -> float:
        layout = self.layout
        canvas = self.canvas
        assert canvas is not None

        y = self._section(x, y, width, "Scorecard")
        label_width = 96.0
        score_width = 44.0
        bar_x = x + label_width + 4
        bar_width = width - label_width - score_width - 12
        row_height = 15.0

        for component in self.result.components:
            ratio = max(0.0, min(1.0, component.ratio))
            self._draw(
                x,
                y,
                component.label,
                layout.base_font,
                layout.body_size,
                _rgb(self.palette.text),
                max_width=label_width,
            )
            bar_y = y - 1.4
            canvas.setFillColor(_rgb(self.palette.rule))
            canvas.rect(bar_x, bar_y, bar_width, 5.2, stroke=0, fill=1)
            canvas.setFillColor(self._score_color(ratio))
            canvas.rect(bar_x, bar_y, max(1.0, bar_width * ratio), 5.2, stroke=0, fill=1)
            if component.neutral_award:
                self._draw(
                    bar_x + bar_width + 2.5,
                    y,
                    "*",
                    layout.bold_font,
                    layout.body_size,
                    _rgb(self.palette.muted),
                )
            self._draw(
                x + width,
                y,
                self._component_display(component),
                layout.bold_font,
                layout.body_size,
                _rgb(self.palette.text),
                align="right",
            )
            y -= row_height

        self._rule(y + 8, x, x + width, _rgb(self.palette.rule), 0.6)
        self._draw(
            x, y, "TOTAL", layout.bold_font, layout.body_size + 0.4,
            _rgb(self.palette.primary),
        )
        self._draw(
            x + width,
            y,
            self._total_display(),
            layout.bold_font,
            layout.body_size + 0.8,
            _rgb(self.palette.primary),
            align="right",
        )
        y -= row_height
        if any(component.neutral_award for component in self.result.components):
            self._draw(
                x,
                y + 3,
                "* scored neutrally - data unavailable; reflected in confidence, not score",
                layout.oblique_font,
                layout.small_size - 0.4,
                _rgb(self.palette.muted),
                max_width=width,
            )
            y -= 9.0
        return y - 4.0

    def _draw_bullets(
        self,
        x: float,
        y: float,
        width: float,
        title: str,
        items: Sequence[Tuple[str, str]],
        max_items: Optional[int] = None,
        body_lines: Optional[int] = None,
        empty_message: str = "None identified.",
    ) -> float:
        layout = self.layout
        max_items = max_items or layout.max_bullets
        body_lines = layout.max_bullet_lines - 1 if body_lines is None else body_lines

        y = self._section(x, y, width, title)
        if not items:
            return self._paragraph(
                x, y, width, empty_message, 2, color=_rgb(self.palette.muted)
            ) - 4.0

        indent = 9.0
        size = layout.body_size
        leading = size + layout.line_gap
        for head, body in list(items)[:max_items]:
            self._draw(x, y, "•", layout.bold_font, size, _rgb(self.palette.accent))
            self._draw(
                x + indent,
                y,
                clean_text(head),
                layout.bold_font,
                size,
                _rgb(self.palette.text),
                max_width=width - indent,
            )
            y -= leading
            if body and body_lines > 0:
                y = self._paragraph(
                    x + indent,
                    y,
                    width - indent,
                    body,
                    body_lines,
                    size=size - 0.4,
                    color=_rgb(self.palette.muted),
                )
            y -= 3.0
        return y - 2.0

    def _bullets_height(
        self, items: Sequence[Tuple[str, str]], body_lines: Optional[int] = None
    ) -> float:
        """Upper bound on the height a bullets block will occupy.

        Used to decide whether a block fits before drawing it, which is how the
        columns are prevented from ever running into the action block.
        """
        layout = self.layout
        body_lines = layout.max_bullet_lines - 1 if body_lines is None else body_lines
        header = 4.0 + layout.body_size + 5.0 + layout.section_size
        if not items:
            return header + 2 * (layout.body_size + layout.line_gap) + 4.0
        per_item = (layout.body_size + layout.line_gap) * (1 + body_lines) + 3.0
        return header + per_item * min(len(items), layout.max_bullets) + 2.0

    def _draw_snapshot(self, x: float, y: float, width: float) -> float:
        y = self._section(x, y, width, "Opportunity Snapshot")
        for label, value in self._snapshot_rows():
            y = self._labelled_row(x, y, width, label, value, max_lines=1)
        return y - 4.0

    def _portfolio_rows(self) -> Optional[List[Tuple[str, str]]]:
        """Overlap / diversification / conflict rows, or None when unavailable."""
        analysis = self.result.portfolio_analysis
        if not analysis.data_available:
            return None
        closest = analysis.overlaps[0] if analysis.overlaps else None
        overlap_text = (
            (
                f"{closest.overlap_type.value} with {closest.company}"
                + (f" ({', '.join(closest.dimensions)})" if closest.dimensions else "")
            )
            if closest
            else "No overlapping holdings."
        )
        return [
            ("Overlap", overlap_text),
            ("Diversification", analysis.diversification.summary or "Not assessed."),
            (
                "Conflict risk",
                f"{analysis.conflict_risk.value} - {analysis.conflict_rationale}",
            ),
        ]

    def _draw_portfolio(self, x: float, y: float, width: float) -> float:
        y = self._section(x, y, width, "Portfolio Impact")

        rows = self._portfolio_rows()
        if rows is None:
            return self._paragraph(
                x,
                y,
                width,
                "No portfolio was supplied, so overlap, diversification and conflict risk "
                "could not be assessed.",
                3,
                color=_rgb(self.palette.muted),
            ) - 4.0

        for label, value in rows:
            y = self._labelled_row(x, y, width, label, value, max_lines=2)
            y -= 2.0
        return y - 3.0

    def _draw_next_action(self, y: float) -> float:
        layout = self.layout
        y = self._section(self.left, y, self.width, "Recommended Next Action")
        headline = self._next_action_headline()
        size = layout.body_size + 1.0
        self._draw(
            self.left,
            y,
            headline,
            layout.bold_font,
            size,
            self._recommendation_color(self.result.recommendation),
        )
        offset = self._text_width(headline + "   ", layout.bold_font, size)
        lines = self._wrap_widths(
            self._next_action_body(),
            layout.base_font,
            layout.body_size,
            [self.width - offset, self.width],
            4,
        )
        leading = layout.body_size + layout.line_gap
        for index, line in enumerate(lines):
            self._draw(
                self.left + (offset if index == 0 else 0),
                y,
                line,
                layout.base_font,
                layout.body_size,
                _rgb(self.palette.text),
            )
            y -= leading

        gaps_line = self._data_gaps_line()
        if gaps_line:
            self._draw(
                self.left,
                y - 1,
                gaps_line,
                layout.oblique_font,
                layout.small_size,
                _rgb(self.palette.muted),
                max_width=self.width,
            )
            y -= 10.0
        return y

    def _draw_footer(self) -> None:
        layout = self.layout
        canvas = self.canvas
        assert canvas is not None

        y = self.bottom + 12
        self._rule(y + 7, self.left, self.right, _rgb(self.palette.rule), 0.5)
        self._draw(
            self.layout.page_width / 2,
            y - 2,
            self.config.pdf_footer,
            layout.base_font,
            layout.small_size + 0.4,
            _rgb(self.palette.muted),
            align="center",
        )
        meta = f"Engine v{self.result.engine_version} · Consent: {self.result.consent_status}"
        self._draw(
            self.left,
            y - 2,
            meta,
            layout.base_font,
            layout.small_size - 0.6,
            _rgb(self.palette.muted),
            max_width=self.width * 0.30,
        )
        logo = Path(self.config.logo_path)
        if logo.exists():
            try:
                canvas.drawImage(
                    ImageReader(str(logo)),
                    self.right - 48,
                    y - 7,
                    width=48,
                    height=18,
                    mask="auto",
                    preserveAspectRatio=True,
                    anchor="e",
                )
            except Exception:  # pragma: no cover - never fail a report over a logo
                logger.warning("Could not draw footer logo from %s", logo)

    # ------------------------------------------------------------------ #
    # Content adapters
    # ------------------------------------------------------------------ #

    @staticmethod
    def _first_sentences(text: str, count: int = 1) -> str:
        cleaned = clean_text(text)
        if not cleaned:
            return ""
        return " ".join(_SENTENCE_SPLIT.split(cleaned)[:count])

    def _fit_items(self) -> List[Tuple[str, str]]:
        return [
            (point.headline, self._first_sentences(point.detail))
            for point in self.result.top_alignment(self.layout.max_bullets)
        ]

    def _concern_items(self) -> List[Tuple[str, str]]:
        items: List[Tuple[str, str]] = []
        for point in self.result.top_misalignment(self.layout.max_bullets):
            prefix = (
                "" if point.severity.value == "Minor mismatch" else f"[{point.severity.value}] "
            )
            items.append((prefix + point.headline, self._first_sentences(point.detail)))
        return items

    def _objection_items(self) -> List[Tuple[str, str]]:
        return [
            (objection.title, self._first_sentences(objection.rationale))
            for objection in self.result.top_objections(self.layout.max_bullets)
        ]

    def _diligence_items(self) -> List[Tuple[str, str]]:
        return [
            (item.category or "Diligence", self._first_sentences(item.question, 2))
            for item in self.result.top_diligence(self.layout.max_bullets)
        ]

    # ------------------------------------------------------------------ #
    # Render
    # ------------------------------------------------------------------ #

    def render(self, output_path: str | Path) -> Path:
        target = Path(output_path)
        target.parent.mkdir(parents=True, exist_ok=True)

        self.canvas = pdfcanvas.Canvas(
            str(target), pagesize=(self.layout.page_width, self.layout.page_height)
        )
        self.canvas.setTitle(self._document_metadata_title())
        self.canvas.setAuthor(self.config.organization)
        self.canvas.setSubject("Investment thesis match analysis")

        y = self._draw_header()
        y = self._draw_summary(y)

        column_gap = self.layout.column_gap
        left_width = (self.width - column_gap) * 0.545
        right_width = self.width - column_gap - left_width
        right_x = self.left + left_width + column_gap
        column_top = y
        floor = self.action_anchor + 6

        fit_items = self._fit_items()
        concern_items = self._concern_items()
        objection_items = self._objection_items()
        diligence_items = self._diligence_items()

        left_y = self._draw_scorecard(self.left, column_top, left_width)
        if left_y - self._bullets_height(fit_items) > floor:
            left_y = self._draw_bullets(
                self.left,
                left_y,
                left_width,
                "Why It Fits",
                fit_items,
                empty_message=(
                    "No dimension scored strongly enough to list as a reason to invest."
                ),
            )
        if left_y - self._bullets_height(concern_items) > floor:
            left_y = self._draw_bullets(
                self.left,
                left_y,
                left_width,
                "Key Concerns",
                concern_items,
                empty_message=(
                    "No material misalignment identified against the recorded mandate."
                ),
            )

        right_y = self._draw_snapshot(right_x, column_top, right_width)
        right_y = self._draw_portfolio(right_x, right_y, right_width)
        if right_y - self._bullets_height(objection_items) > floor:
            right_y = self._draw_bullets(
                right_x,
                right_y,
                right_width,
                "Likely Investor Objections",
                objection_items,
            )
        if right_y - self._bullets_height(diligence_items) > floor:
            right_y = self._draw_bullets(
                right_x,
                right_y,
                right_width,
                "Diligence Priorities",
                diligence_items,
            )

        # The action block sits directly beneath the taller column when there is
        # slack, and is pinned above the footer when there is not.
        action_top = max(min(left_y, right_y) - 10.0, self.action_anchor)
        self._draw_next_action(action_top)
        self._draw_footer()

        self.canvas.showPage()
        self.canvas.save()
        logger.info("Wrote one-page report to %s", target)
        return target


def default_report_path(result: MatchResult, config: AppConfig = CONFIG) -> Path:
    stamp = datetime.now().strftime("%Y%m%d")
    name = (
        f"{_safe_filename(result.startup_name)}__"
        f"{_safe_filename(result.investor_firm or result.investor_name)}__{stamp}.pdf"
    )
    return Path(config.output_dir) / name


def generate_pdf_report(
    result: MatchResult,
    output_path: str | Path | None = None,
    config: AppConfig = CONFIG,
) -> Path:
    """Render ``result`` to a one-page PDF and return the file path."""
    target = Path(output_path) if output_path else default_report_path(result, config)
    return OnePageReport(result, config).render(target)


def generate_pdf_bytes(result: MatchResult, config: AppConfig = CONFIG) -> bytes:
    """Render to an in-memory PDF (used by the Streamlit download button)."""
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        path = generate_pdf_report(result, Path(tmp) / "report.pdf", config)
        return path.read_bytes()


__all__ = [
    "OnePageReport",
    "default_report_path",
    "generate_pdf_bytes",
    "generate_pdf_report",
]
