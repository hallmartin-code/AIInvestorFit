"""Editable Word version of the investor fit report.

The PDF is the fixed one-page artefact; this is the same analysis as a .docx a
client can edit before sending on. It is not page-limited, so it carries the
full scorecard rationale and every finding rather than the PDF's top three.
"""

from __future__ import annotations

import io
from typing import Iterable, List, Sequence, Tuple

from ..config import CONFIG, AppConfig
from ..models.match_result import MatchResult
from ..utils.normalization import clean_text, format_money, format_percent

DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def _rgb(triple: Sequence[float]):
    from docx.shared import RGBColor

    return RGBColor(*(int(round(channel * 255)) for channel in triple))


def _mandate_line(result: MatchResult) -> str:
    mandate = result.mandate_snapshot
    parts: List[str] = []
    for key, limit in (("stages", 3), ("sectors", 3), ("geographies", 3)):
        if mandate.get(key):
            parts.append(" / ".join(mandate[key][:limit]))
    check_min, check_max = mandate.get("check_min"), mandate.get("check_max")
    if check_min or check_max:
        parts.append(f"{format_money(check_min)}-{format_money(check_max)} cheque")
    if mandate.get("target_ownership"):
        parts.append(f"{format_percent(mandate['target_ownership'], 0)} ownership target")
    if mandate.get("target_multiple"):
        horizon = mandate.get("horizon_years")
        parts.append(
            f"{mandate['target_multiple']:g}x" + (f" over {horizon:g} years" if horizon else "")
        )
    return " · ".join(parts) or "Not recorded"


def _table(document, header: Tuple[str, ...], rows: Iterable[Tuple[str, ...]]) -> None:
    rows = list(rows)
    table = document.add_table(rows=1, cols=len(header))
    table.style = "Light Grid Accent 1"
    for cell, text in zip(table.rows[0].cells, header):
        cell.text = text
        for run in cell.paragraphs[0].runs:
            run.bold = True
    for row in rows:
        cells = table.add_row().cells
        for cell, text in zip(cells, row):
            cell.text = clean_text(str(text))


def _bullets(document, items: Iterable[Tuple[str, str]], empty: str) -> None:
    items = list(items)
    if not items:
        document.add_paragraph(empty)
        return
    for head, body in items:
        paragraph = document.add_paragraph(style="List Bullet")
        paragraph.add_run(clean_text(head)).bold = True
        if body:
            paragraph.add_run(f" — {clean_text(body)}")


def build_docx(result: MatchResult, config: AppConfig = CONFIG):
    """Return a python-docx ``Document`` for one match result."""
    from docx import Document
    from docx.shared import Pt

    document = Document()
    styles = document.styles
    styles["Normal"].font.name = "Calibri"
    styles["Normal"].font.size = Pt(10.5)

    title = document.add_heading(config.report_title, level=0)
    for run in title.runs:
        run.font.color.rgb = _rgb(config.colors.primary)

    investor = result.investor_firm or result.investor_name
    subtitle = document.add_paragraph()
    subtitle.add_run(f"{result.startup_name}  →  {investor}").bold = True
    subtitle.add_run(f"\n{result.analyzed_at.strftime('Analyzed %d %b %Y')}")
    document.add_paragraph(f"Mandate: {_mandate_line(result)}")

    document.add_heading("Summary", level=1)
    _table(
        document,
        ("Thesis fit score", "Constraints", "Recommendation", "Data confidence"),
        [
            (
                result.score_display,
                result.constraint_status.value,
                result.recommendation.value,
                result.confidence_display,
            )
        ],
    )
    document.add_paragraph(result.recommendation_rationale)

    document.add_heading("Scorecard", level=1)
    _table(
        document,
        ("Component", "Score", "How it was scored"),
        [
            (
                component.label,
                component.display + (" (neutral: data missing)" if component.neutral_award else ""),
                component.rationale,
            )
            for component in result.components
        ]
        + [("Total", result.score_display, "")],
    )

    if result.constraint_findings:
        document.add_heading("Mandate constraints", level=1)
        _table(
            document,
            ("Dimension", "Level", "Status", "Finding"),
            [
                (f.dimension.title(), f.level, f.status.value, f.message)
                for f in result.constraint_findings
            ],
        )

    document.add_heading("Why it fits", level=1)
    _bullets(
        document,
        [(p.headline, p.detail) for p in result.top_alignment(len(result.alignment))],
        "No point of fit was established against this mandate.",
    )

    document.add_heading("Key concerns", level=1)
    _bullets(
        document,
        [
            (f"[{p.severity.value}] {p.headline}", p.detail)
            for p in result.top_misalignment(len(result.misalignment))
        ],
        "None identified against this mandate.",
    )

    document.add_heading("Likely investor objections", level=1)
    _bullets(
        document,
        [
            (o.title, f"{o.rationale} (Mandate clause: {o.tied_to})" if o.tied_to else o.rationale)
            for o in result.top_objections(len(result.objections))
        ],
        "None anticipated.",
    )

    document.add_heading("Diligence priorities", level=1)
    _bullets(
        document,
        [
            (d.category or "Diligence", f"{d.question} {d.why_it_matters}".strip())
            for d in result.top_diligence(len(result.diligence))
        ],
        "No open diligence questions.",
    )

    portfolio = result.portfolio_analysis
    if portfolio.data_available:
        document.add_heading("Portfolio fit", level=1)
        if portfolio.summary:
            document.add_paragraph(portfolio.summary)
        if portfolio.overlaps:
            _table(
                document,
                ("Portfolio company", "Overlap", "Shared dimensions"),
                [
                    (o.company, o.overlap_type.value, ", ".join(o.dimensions) or "—")
                    for o in portfolio.overlaps[:8]
                ],
            )

    if result.data_gaps:
        document.add_heading("Data gaps affecting confidence", level=1)
        document.add_paragraph(", ".join(result.data_gaps))

    footer = document.sections[0].footer.paragraphs[0]
    footer.text = config.pdf_footer
    return document


def generate_docx_bytes(result: MatchResult, config: AppConfig = CONFIG) -> bytes:
    """The report as .docx bytes, for a download button or an email attachment."""
    buffer = io.BytesIO()
    build_docx(result, config).save(buffer)
    return buffer.getvalue()


__all__ = ["DOCX_MIME", "build_docx", "generate_docx_bytes"]
