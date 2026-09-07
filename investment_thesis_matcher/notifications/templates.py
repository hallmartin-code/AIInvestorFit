"""Email rendering.

The email mirrors the one-page report's section order, so an analyst reading the
inbox sees the same document they would open. Written as tables with inline
styles because that is what actually renders in Outlook and Gmail — no flexbox,
no grid, no external stylesheet, no remote images.

Every message carries a plain-text alternative built from the same data.
"""

from __future__ import annotations

import html
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from ..config import CONFIG, AppConfig
from ..models.match_result import ConstraintStatus, MatchResult, Recommendation
from ..utils.normalization import clean_text, format_money, format_percent
from .client import EmailMessage

MAX_WIDTH = 640

INK = "#1C2126"
MUTED = "#6E757C"
RULE = "#D8DDE2"
PANEL = "#F4F6F8"
NAVY = "#0D3559"
GOOD = "#21824C"
WARN = "#CC8C0D"
BAD = "#B32A2A"


def _esc(value: Any) -> str:
    return html.escape(clean_text(str(value)) if value is not None else "")


def _status_color(status: ConstraintStatus) -> str:
    return {ConstraintStatus.PASS: GOOD, ConstraintStatus.REVIEW: WARN, ConstraintStatus.FAIL: BAD}[
        status
    ]


def _recommendation_color(recommendation: Recommendation) -> str:
    return {
        Recommendation.HIGH_PRIORITY: GOOD,
        Recommendation.INTRODUCE: GOOD,
        Recommendation.REVIEW_FURTHER: WARN,
        Recommendation.MONITOR: WARN,
        Recommendation.DO_NOT_INTRODUCE: BAD,
    }[recommendation]


def _score_color(ratio: float) -> str:
    if ratio >= 0.75:
        return GOOD
    if ratio >= 0.5:
        return WARN
    return BAD


# --------------------------------------------------------------------------- #
# HTML building blocks
# --------------------------------------------------------------------------- #


def _section(title: str, body: str) -> str:
    return f"""
      <tr><td style="padding:18px 24px 0 24px;">
        <div style="font:600 11px/1.3 Arial,Helvetica,sans-serif;letter-spacing:.08em;
                    color:{NAVY};text-transform:uppercase;">{_esc(title)}</div>
        <div style="border-top:1px solid {RULE};margin:5px 0 9px 0;"></div>
        {body}
      </td></tr>"""


def _bullets(items: Sequence[Tuple[str, str]], empty: str) -> str:
    if not items:
        return (
            f'<div style="font:400 13px/1.5 Arial,Helvetica,sans-serif;color:{MUTED};">'
            f"{_esc(empty)}</div>"
        )
    rows = []
    for head, detail in items:
        rows.append(
            f"""<tr><td style="padding:0 0 9px 0;">
                 <div style="font:700 13px/1.4 Arial,Helvetica,sans-serif;color:{INK};">
                   &bull;&nbsp;{_esc(head)}</div>
                 <div style="font:400 13px/1.5 Arial,Helvetica,sans-serif;color:{MUTED};
                             padding-left:13px;">{_esc(detail)}</div></td></tr>"""
        )
    return f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0">{"".join(rows)}</table>'


def _labelled_rows(rows: Sequence[Tuple[str, str]]) -> str:
    cells = []
    for label, value in rows:
        cells.append(
            f"""<tr>
                 <td style="font:700 13px/1.5 Arial,Helvetica,sans-serif;color:{INK};
                            padding:0 10px 5px 0;white-space:nowrap;vertical-align:top;">
                   {_esc(label)}</td>
                 <td style="font:400 13px/1.5 Arial,Helvetica,sans-serif;color:{INK};
                            padding:0 0 5px 0;">{_esc(value)}</td>
               </tr>"""
        )
    return f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0">{"".join(cells)}</table>'


def _kpi_tiles(result: MatchResult) -> str:
    ratio = result.overall_score / result.max_score if result.max_score else 0
    tiles = [
        ("THESIS FIT SCORE", result.score_display, _score_color(ratio)),
        ("CONSTRAINTS", result.constraint_status.value, _status_color(result.constraint_status)),
        (
            "RECOMMENDATION",
            result.recommendation.short_label,
            _recommendation_color(result.recommendation),
        ),
        ("CONFIDENCE", result.confidence_display, NAVY),
    ]
    cells = []
    for label, value, color in tiles:
        cells.append(
            f"""<td width="25%" style="background:{PANEL};border-left:3px solid {color};
                     padding:10px 8px;vertical-align:top;">
                  <div style="font:600 9px/1.2 Arial,Helvetica,sans-serif;color:{MUTED};
                              letter-spacing:.06em;">{_esc(label)}</div>
                  <div style="font:700 17px/1.3 Arial,Helvetica,sans-serif;color:{color};
                              padding-top:3px;">{_esc(value)}</div>
                </td>"""
        )
    return f"""
      <tr><td style="padding:16px 24px 0 24px;">
        <table role="presentation" width="100%" cellpadding="0" cellspacing="6"
               style="border-collapse:separate;"><tr>{''.join(cells)}</tr></table>
      </td></tr>"""


def _scorecard(result: MatchResult) -> str:
    rows = []
    for component in result.components:
        pct = max(0.0, min(1.0, component.ratio)) * 100
        color = _score_color(component.ratio)
        marker = (
            f'<span style="color:{MUTED};" title="scored neutrally - data unavailable">&nbsp;*</span>'
            if component.neutral_award
            else ""
        )
        rows.append(
            f"""<tr>
              <td style="font:400 13px/1.5 Arial,Helvetica,sans-serif;color:{INK};
                         padding:0 8px 5px 0;white-space:nowrap;">{_esc(component.label)}{marker}</td>
              <td width="45%" style="padding:0 8px 5px 0;">
                <table role="presentation" width="100%" cellpadding="0" cellspacing="0"
                       style="background:{RULE};border-collapse:collapse;">
                  <tr><td width="{pct:.0f}%" style="background:{color};height:6px;
                          font-size:0;line-height:0;">&nbsp;</td>
                      <td style="height:6px;font-size:0;line-height:0;">&nbsp;</td></tr>
                </table></td>
              <td align="right" style="font:700 13px/1.5 Arial,Helvetica,sans-serif;
                         color:{INK};padding:0 0 5px 0;white-space:nowrap;">
                {_esc(component.display)}</td>
            </tr>"""
        )
    footnote = ""
    if any(c.neutral_award for c in result.components):
        footnote = (
            f'<div style="font:italic 400 11px/1.4 Arial,Helvetica,sans-serif;color:{MUTED};'
            f'padding-top:4px;">* scored neutrally &mdash; data unavailable; reflected in '
            f"confidence, not score</div>"
        )
    total = f"""<tr>
        <td colspan="2" style="border-top:1px solid {RULE};padding:6px 0 0 0;
                   font:700 13px/1.5 Arial,Helvetica,sans-serif;color:{NAVY};">TOTAL</td>
        <td align="right" style="border-top:1px solid {RULE};padding:6px 0 0 0;
                   font:700 14px/1.5 Arial,Helvetica,sans-serif;color:{NAVY};">
          {_esc(result.score_display)}</td></tr>"""
    return (
        f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0">'
        f'{"".join(rows)}{total}</table>{footnote}'
    )


def _snapshot_rows(result: MatchResult) -> List[Tuple[str, str]]:
    def value(key: str) -> Any:
        entry = result.startup_snapshot.get(key)
        return entry.get("value") if isinstance(entry, dict) else entry

    raise_amount, committed = value("raise_amount"), value("amount_committed")
    valuation, security = value("valuation"), value("security_type")
    revenue = value("revenue") or value("arr")
    customers = value("customer_count")

    round_text = format_money(raise_amount) if raise_amount else "Not stated"
    if committed:
        round_text += f" · {format_money(committed)} committed"
    terms = format_money(valuation) if valuation else "Not stated"
    if security:
        terms += f" · {clean_text(str(security))}"
    traction = format_money(revenue) if revenue else "No revenue stated"
    if customers:
        traction += f" · {int(float(customers)):,} customers"

    return [
        ("Stage", clean_text(str(value("stage") or "Not stated"))),
        ("Sector", clean_text(str(value("sector") or "Not classified"))),
        ("Location", clean_text(str(value("headquarters") or "Not stated"))),
        ("Round", round_text),
        ("Terms", terms),
        ("Traction", traction),
    ]


def _portfolio_rows(result: MatchResult) -> List[Tuple[str, str]]:
    analysis = result.portfolio_analysis
    if not analysis.data_available:
        return [("Portfolio", "No portfolio supplied; overlap could not be assessed.")]
    closest = analysis.overlaps[0] if analysis.overlaps else None
    overlap = (
        f"{closest.overlap_type.value} with {closest.company}"
        + (f" ({', '.join(closest.dimensions)})" if closest.dimensions else "")
        if closest
        else "No overlapping holdings."
    )
    return [
        ("Overlap", overlap),
        ("Diversification", analysis.diversification.summary or "Not assessed."),
        ("Conflict risk", f"{analysis.conflict_risk.value} — {analysis.conflict_rationale}"),
    ]


def _mandate_line(result: MatchResult) -> str:
    mandate = result.mandate_snapshot
    parts: List[str] = []
    if mandate.get("stages"):
        parts.append(" / ".join(mandate["stages"][:3]))
    if mandate.get("sectors"):
        parts.append(" / ".join(mandate["sectors"][:3]))
    if mandate.get("geographies"):
        parts.append(" / ".join(mandate["geographies"][:2]))
    if mandate.get("check_min") or mandate.get("check_max"):
        parts.append(
            f"{format_money(mandate.get('check_min'))}–{format_money(mandate.get('check_max'))}"
        )
    if mandate.get("target_ownership"):
        parts.append(f"{format_percent(mandate['target_ownership'], 0)} target")
    return " · ".join(parts)


def _provenance_rows(result: MatchResult) -> List[Tuple[str, str]]:
    provenance = result.startup_snapshot.get("_analysis_provenance") or {}
    rows = [
        ("Deck read by", provenance.get("extraction", "Rule parser")),
        ("Analysis written by", provenance.get("narrative", "Rule engine")),
        ("Scored by", provenance.get("scoring", "Deterministic engine")),
    ]
    if provenance.get("model"):
        rows.append(("Model", provenance["model"]))
    if result.data_gaps:
        gaps = ", ".join(result.data_gaps[:8])
        if len(result.data_gaps) > 8:
            gaps += f", and {len(result.data_gaps) - 8} more"
        rows.append(("Data gaps", gaps))
    return rows


def _shell(title_bar: str, sections: str, config: AppConfig) -> str:
    return f"""<!doctype html>
<html><body style="margin:0;padding:0;background:#EEF1F4;">
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0"
         style="background:#EEF1F4;padding:20px 10px;">
    <tr><td align="center">
      <table role="presentation" width="{MAX_WIDTH}" cellpadding="0" cellspacing="0"
             style="max-width:{MAX_WIDTH}px;background:#FFFFFF;border:1px solid {RULE};">
        {title_bar}
        {sections}
        <tr><td style="padding:20px 24px 22px 24px;">
          <div style="border-top:1px solid {RULE};margin-bottom:9px;"></div>
          <div style="font:400 11px/1.5 Arial,Helvetica,sans-serif;color:{MUTED};
                      text-align:center;">{_esc(config.pdf_footer)}</div>
        </td></tr>
      </table>
    </td></tr>
  </table>
</body></html>"""


# --------------------------------------------------------------------------- #
# Single-match email
# --------------------------------------------------------------------------- #


def build_match_email(
    result: MatchResult,
    config: AppConfig = CONFIG,
    note: Optional[str] = None,
) -> EmailMessage:
    """Render one completed analysis as an email."""
    accent = _recommendation_color(result.recommendation)
    title_bar = f"""
      <tr><td style="background:{NAVY};padding:16px 24px;">
        <div style="font:700 17px/1.2 Arial,Helvetica,sans-serif;color:#FFFFFF;
                    letter-spacing:.02em;">{_esc(config.report_title)}</div>
        <div style="font:400 12px/1.5 Arial,Helvetica,sans-serif;color:#B9C7D6;
                    padding-top:4px;">
          {_esc(result.startup_name)} &nbsp;&times;&nbsp;
          {_esc(result.investor_firm or result.investor_name)}
          &nbsp;&middot;&nbsp; {result.analyzed_at.strftime('%d %b %Y')}
        </div>
      </td></tr>
      <tr><td style="height:3px;background:{accent};font-size:0;line-height:0;">&nbsp;</td></tr>"""

    mandate = _mandate_line(result)
    mandate_block = (
        f"""<tr><td style="padding:14px 24px 0 24px;">
              <div style="font:400 11px/1.5 Arial,Helvetica,sans-serif;color:{MUTED};">
                <strong style="color:{INK};">MANDATE</strong> &nbsp;{_esc(mandate)}</div>
            </td></tr>"""
        if mandate
        else ""
    )
    note_block = (
        f"""<tr><td style="padding:14px 24px 0 24px;">
              <div style="background:{PANEL};border-left:3px solid {WARN};padding:9px 12px;
                          font:400 12px/1.5 Arial,Helvetica,sans-serif;color:{INK};">
                {_esc(note)}</div></td></tr>"""
        if note
        else ""
    )

    sections = "".join(
        [
            mandate_block,
            _kpi_tiles(result),
            note_block,
            _section("Recommended next action", _action_block(result)),
            _section("Scorecard", _scorecard(result)),
            _section(
                "Why it fits",
                _bullets(
                    [(p.headline, p.detail) for p in result.top_alignment(3)],
                    "No dimension scored strongly enough to list as a reason to invest.",
                ),
            ),
            _section(
                "Key concerns",
                _bullets(
                    [
                        (
                            (
                                ""
                                if p.severity.value == "Minor mismatch"
                                else f"[{p.severity.value}] "
                            )
                            + p.headline,
                            p.detail,
                        )
                        for p in result.top_misalignment(3)
                    ],
                    "No material misalignment identified against the recorded mandate.",
                ),
            ),
            _section("Opportunity snapshot", _labelled_rows(_snapshot_rows(result))),
            _section("Portfolio impact", _labelled_rows(_portfolio_rows(result))),
            _section(
                "Likely investor objections",
                _bullets(
                    [(o.title, o.rationale) for o in result.top_objections(3)],
                    "No material objection identified.",
                ),
            ),
            _section(
                "Diligence priorities",
                _bullets(
                    [(d.category or "Diligence", d.question) for d in result.top_diligence(3)],
                    "No outstanding diligence items identified.",
                ),
            ),
            _section("How this analysis was produced", _labelled_rows(_provenance_rows(result))),
        ]
    )

    subject = (
        f"{config_prefix(config)} {result.startup_name} × "
        f"{result.investor_firm or result.investor_name} — "
        f"{result.overall_score:.0f}/{result.max_score:.0f} · {result.recommendation.short_label}"
    )
    return EmailMessage(
        subject=subject,
        html=_shell(title_bar, sections, config),
        text=build_match_text(result, config, note),
        tags={
            "type": "thesis_match",
            "recommendation": result.recommendation.short_label,
            "constraint_status": result.constraint_status.value,
        },
    )


def _action_block(result: MatchResult) -> str:
    color = _recommendation_color(result.recommendation)
    return f"""
      <div style="font:700 14px/1.4 Arial,Helvetica,sans-serif;color:{color};">
        {_esc(result.recommendation.value)}</div>
      <div style="font:400 13px/1.6 Arial,Helvetica,sans-serif;color:{INK};padding-top:4px;">
        {_esc(result.recommendation_rationale)}</div>"""


def config_prefix(config: AppConfig) -> str:
    from .config import load_email_settings

    return load_email_settings().subject_prefix or "[TEN Capital]"


# --------------------------------------------------------------------------- #
# Plain text
# --------------------------------------------------------------------------- #


def _text_block(title: str, lines: Iterable[str]) -> str:
    body = "\n".join(f"  {line}" for line in lines if line)
    return f"\n{title.upper()}\n{'-' * len(title)}\n{body or '  (none)'}\n"


def build_match_text(
    result: MatchResult, config: AppConfig = CONFIG, note: Optional[str] = None
) -> str:
    parts = [
        config.report_title,
        f"{result.startup_name} x {result.investor_firm or result.investor_name}",
        f"Analyzed {result.analyzed_at.strftime('%d %b %Y')}",
        "",
        f"Thesis fit score : {result.score_display}",
        f"Constraints      : {result.constraint_status.value}",
        f"Recommendation   : {result.recommendation.value}",
        f"Confidence       : {result.confidence_display}",
    ]
    if note:
        parts += ["", f"NOTE: {note}"]
    parts.append(_text_block("Recommended next action", [result.recommendation_rationale]))
    parts.append(
        _text_block(
            "Scorecard",
            [
                f"{c.label:<22}{c.display}" + (" *" if c.neutral_award else "")
                for c in result.components
            ]
            + [f"{'TOTAL':<22}{result.score_display}"],
        )
    )
    parts.append(
        _text_block(
            "Why it fits", [f"* {p.headline} - {p.detail}" for p in result.top_alignment(3)]
        )
    )
    parts.append(
        _text_block(
            "Key concerns",
            [f"* [{p.severity.value}] {p.headline} - {p.detail}" for p in result.top_misalignment(3)],
        )
    )
    parts.append(
        _text_block("Opportunity snapshot", [f"{k}: {v}" for k, v in _snapshot_rows(result)])
    )
    parts.append(
        _text_block("Portfolio impact", [f"{k}: {v}" for k, v in _portfolio_rows(result)])
    )
    parts.append(
        _text_block(
            "Likely investor objections",
            [f"* {o.title} - {o.rationale}" for o in result.top_objections(3)],
        )
    )
    parts.append(
        _text_block(
            "Diligence priorities",
            [f"* {d.category}: {d.question}" for d in result.top_diligence(3)],
        )
    )
    parts.append(
        _text_block(
            "How this analysis was produced", [f"{k}: {v}" for k, v in _provenance_rows(result)]
        )
    )
    parts += ["", config.pdf_footer]
    return "\n".join(parts)


# --------------------------------------------------------------------------- #
# Batch ranking email
# --------------------------------------------------------------------------- #


def build_batch_email(
    results: Sequence[MatchResult], config: AppConfig = CONFIG
) -> EmailMessage:
    """Render a multi-company ranking as one summary email."""
    if not results:
        raise ValueError("build_batch_email requires at least one result")

    investor = results[0].investor_firm or results[0].investor_name
    header_cells = "".join(
        f"""<th align="{align}" style="font:700 11px/1.4 Arial,Helvetica,sans-serif;
                 color:{MUTED};border-bottom:1px solid {RULE};padding:0 6px 5px 0;
                 text-transform:uppercase;letter-spacing:.05em;">{label}</th>"""
        for label, align in (
            ("#", "left"),
            ("Company", "left"),
            ("Score", "right"),
            ("Status", "left"),
            ("Conf", "right"),
            ("Action", "left"),
        )
    )
    rows = []
    for index, result in enumerate(results, start=1):
        row = result.summary_row()
        rows.append(
            f"""<tr>
              <td style="font:400 13px/1.5 Arial,Helvetica,sans-serif;color:{MUTED};
                         padding:5px 6px 5px 0;">{index}</td>
              <td style="font:700 13px/1.5 Arial,Helvetica,sans-serif;color:{INK};
                         padding:5px 6px 5px 0;">{_esc(row['company'])}</td>
              <td align="right" style="font:700 13px/1.5 Arial,Helvetica,sans-serif;
                         color:{_score_color(result.overall_score / result.max_score if result.max_score else 0)};
                         padding:5px 6px 5px 0;">{row['fit_score']:.0f}</td>
              <td style="font:400 13px/1.5 Arial,Helvetica,sans-serif;
                         color:{_status_color(result.constraint_status)};
                         padding:5px 6px 5px 0;">{_esc(row['constraint_status'])}</td>
              <td align="right" style="font:400 13px/1.5 Arial,Helvetica,sans-serif;
                         color:{MUTED};padding:5px 6px 5px 0;">{row['confidence']:.0f}%</td>
              <td style="font:400 13px/1.5 Arial,Helvetica,sans-serif;
                         color:{_recommendation_color(result.recommendation)};
                         padding:5px 0 5px 0;">{_esc(result.recommendation.short_label)}</td>
            </tr>"""
        )
    table = (
        f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0">'
        f"<tr>{header_cells}</tr>{''.join(rows)}</table>"
    )

    concerns = _bullets(
        [
            (result.startup_name, result.summary_row()["major_concern"])
            for result in results[:5]
        ],
        "No concerns recorded.",
    )

    title_bar = f"""
      <tr><td style="background:{NAVY};padding:16px 24px;">
        <div style="font:700 17px/1.2 Arial,Helvetica,sans-serif;color:#FFFFFF;">
          THESIS MATCH RANKING</div>
        <div style="font:400 12px/1.5 Arial,Helvetica,sans-serif;color:#B9C7D6;padding-top:4px;">
          {_esc(investor)} &nbsp;&middot;&nbsp; {len(results)} companies
          &nbsp;&middot;&nbsp; {datetime.now().strftime('%d %b %Y')}</div>
      </td></tr>
      <tr><td style="height:3px;background:{GOOD};font-size:0;line-height:0;">&nbsp;</td></tr>"""

    sections = _section("Ranked results", table) + _section("Leading concern per company", concerns)

    actionable = [
        result
        for result in results
        if result.recommendation
        in (Recommendation.HIGH_PRIORITY, Recommendation.INTRODUCE)
    ]
    subject = (
        f"{config_prefix(config)} {investor} — {len(results)} companies ranked, "
        f"{len(actionable)} to introduce"
    )

    text_lines = [
        f"{index}. {r.summary_row()['company']}  {r.overall_score:.0f}/{r.max_score:.0f}  "
        f"{r.constraint_status.value}  {r.recommendation.value}"
        for index, r in enumerate(results, start=1)
    ]
    text = "\n".join(
        [
            f"THESIS MATCH RANKING — {investor}",
            f"{len(results)} companies, {datetime.now().strftime('%d %b %Y')}",
            _text_block("Ranked results", text_lines),
            "",
            config.pdf_footer,
        ]
    )

    return EmailMessage(
        subject=subject,
        html=_shell(title_bar, sections, config),
        text=text,
        tags={"type": "thesis_match_batch", "companies": str(len(results))},
    )


__all__ = ["build_batch_email", "build_match_email", "build_match_text"]
