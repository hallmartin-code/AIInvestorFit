"""The front door: score one pitch deck against one investor's stated mandate.

A single-purpose surface built from the TEN Capital brand design. Three states
— choose, run, result — rendered into the same card so the page never jumps.
The mandate can be a saved one, a bundled example from any of several sectors,
or a file the investor uploads right here. The full console remains one click
away for mandate editing, portfolio input and batch ranking.
"""

from __future__ import annotations

import html
import logging
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import streamlit as st

from ..config import CONFIG
from ..llm.config import load_llm_settings
from ..loaders import EXAMPLE_MANDATES, load_investor_json, load_investor_upload
from ..models.investor import InvestorProfile
from ..models.match_result import ConstraintStatus, MatchResult, Recommendation
from ..notifications.config import load_email_settings
from ..parsers.deck_parser import DeckParseError
from ..pipeline import ANALYSIS_STAGES, analyze
from ..reports.docx_export import DOCX_MIME, generate_docx_bytes
from ..reports.json_export import build_record, record_to_json
from ..reports.pdf_generator import generate_pdf_bytes
from ..storage.database import MatchDatabase
from ..utils.normalization import strip_markdown
from ..utils.validation import validate_deck_path
from . import theme

logger = logging.getLogger(__name__)

ACCEPTED = ["pdf", "pptx", "docx"]
MANDATE_FILE_TYPES = ["json", "csv"]

UPLOAD_OPTION = "Upload the investor's own mandate (.json or .csv)…"
GO_LABEL = "Score against this mandate"

# Kept for callers that imported the old name.
BUNDLED = EXAMPLE_MANDATES


# --------------------------------------------------------------------------- #
# Investor sourcing
# --------------------------------------------------------------------------- #


def _investor_options() -> Dict[str, object]:
    """Upload first, then saved mandates, then the cross-sector examples."""
    options: Dict[str, object] = {UPLOAD_OPTION: UPLOAD_OPTION}
    try:
        for row in MatchDatabase().list_investors():
            label = f"{row['firm'] or row['name']}"
            if row["firm"] and row["name"]:
                label = f"{row['firm']} — {row['name']}"
            options[label] = int(row["id"])
    except Exception:
        logger.exception("Could not list saved investors; falling back to examples")
    options.update(EXAMPLE_MANDATES)
    return options


def _default_index(options: Dict[str, object]) -> int:
    """Open on the first real mandate, not the upload slot."""
    return 1 if len(options) > 1 else 0


def _load_investor(choice, upload=None) -> InvestorProfile:
    if choice == UPLOAD_OPTION:
        if upload is None:
            raise ValueError("Choose the mandate file to upload first.")
        return load_investor_upload(upload.name, bytes(upload.getbuffer()))
    if isinstance(choice, int):
        profile = MatchDatabase().load_investor(choice)
        if profile is not None:
            return profile
        raise ValueError("That saved mandate could not be loaded.")
    return load_investor_json(choice)


# --------------------------------------------------------------------------- #
# Presentation helpers
# --------------------------------------------------------------------------- #


def _md(text: str) -> str:
    """Safe for ``st.markdown``: plain text, and ``$`` shown as a dollar sign.

    Streamlit reads text between two ``$`` as LaTeX, so "$1.25M ... $2.10M"
    would lose both signs and italicise the words between them.
    """
    return strip_markdown(text).replace("$", r"\$")


def _html(text: str) -> str:
    """Safe inside an HTML block rendered by ``st.markdown``."""
    return html.escape(strip_markdown(text)).replace("$", "&#36;")


def _status_color(status: ConstraintStatus) -> str:
    return {
        ConstraintStatus.PASS: theme.TOKENS["teal"],
        ConstraintStatus.REVIEW: theme.TOKENS["amber"],
        ConstraintStatus.FAIL: theme.TOKENS["coral"],
    }[status]


def _recommendation_color(recommendation: Recommendation) -> str:
    return {
        Recommendation.HIGH_PRIORITY: theme.TOKENS["teal"],
        Recommendation.INTRODUCE: theme.TOKENS["teal"],
        Recommendation.REVIEW_FURTHER: theme.TOKENS["amber"],
        Recommendation.MONITOR: theme.TOKENS["amber"],
        Recommendation.DO_NOT_INTRODUCE: theme.TOKENS["coral"],
    }[recommendation]


def _score_color(ratio: float) -> str:
    if ratio >= 0.75:
        return theme.TOKENS["teal"]
    if ratio >= 0.5:
        return theme.TOKENS["amber"]
    return theme.TOKENS["coral"]


def _capability_chips() -> List[Tuple[str, bool]]:
    """Make a misconfigured deployment visible instead of silently degraded."""
    llm = load_llm_settings()
    email = load_email_settings()
    return [
        (f"Claude {llm.model}" if llm.available else "Claude off — rule parser", llm.available),
        ("Email on" if email.available else "Email off", email.available),
    ]


def _disclosure_html() -> str:
    """Built from live settings so the promise on screen cannot drift."""
    email = load_email_settings()
    limit = CONFIG.max_upload_mb
    if not email.available:
        return (
            f"The uploaded files are processed on the server. Email delivery is not "
            f"configured, so no copy will be sent. Uploads up to {limit}&nbsp;MB."
        )
    recipients = " and ".join(f"<code>{address}</code>" for address in email.to)
    return (
        "The uploaded files are processed on the server and a copy of every fit "
        f"report (PDF and JSON record) is emailed to {recipients}."
    )


def _file_stem(result: MatchResult) -> str:
    investor = result.investor_firm or result.investor_name
    raw = f"{result.startup_name}__{investor}_fit_score"
    return "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in raw)


# --------------------------------------------------------------------------- #
# States
# --------------------------------------------------------------------------- #


def _render_downloads(result: MatchResult) -> None:
    """PDF to share, Word to edit, JSON for systems."""
    stem = _file_stem(result)
    record = build_record(
        result,
        st.session_state.get("tc_investor_profile"),
        st.session_state.get("tc_startup"),
    )
    pdf_col, word_col, json_col = st.columns(3)
    with pdf_col:
        st.download_button(
            "Download PDF",
            data=generate_pdf_bytes(result, CONFIG),
            file_name=f"{stem}.pdf",
            mime="application/pdf",
            width="stretch",
            key="tc_dl_pdf",
        )
    with word_col:
        st.download_button(
            "Download Word (editable)",
            data=generate_docx_bytes(result, CONFIG),
            file_name=f"{stem}.docx",
            mime=DOCX_MIME,
            width="stretch",
            key="tc_dl_docx",
        )
    with json_col:
        st.download_button(
            "Download JSON record",
            data=record_to_json(record),
            file_name=f"{stem}.json",
            mime="application/json",
            width="stretch",
            key="tc_dl_json",
        )


def _render_result(result: MatchResult, run) -> None:
    ratio = result.overall_score / result.max_score if result.max_score else 0.0
    theme.tiles(
        [
            ("Thesis fit", result.score_display, _score_color(ratio)),
            ("Constraints", result.constraint_status.value, _status_color(result.constraint_status)),
            (
                "Recommendation",
                result.recommendation.short_label,
                _recommendation_color(result.recommendation),
            ),
            # Completeness of the inputs, not certainty in the recommendation.
            ("Data confidence", result.confidence_display, theme.TOKENS["ink_300"]),
        ]
    )

    st.markdown(
        f'<p class="tc-lede" style="margin-bottom:18px;">'
        f"{_html(result.recommendation_rationale)}</p>",
        unsafe_allow_html=True,
    )

    with st.expander("What the analysis found"):
        st.markdown("**Why it fits**")
        for point in result.top_alignment(3):
            st.markdown(f"- **{_md(point.headline)}** — {_md(point.detail)}")
        concerns = result.top_misalignment(3)
        st.markdown("**Key concerns**")
        if concerns:
            for point in concerns:
                st.markdown(
                    f"- **[{point.severity.value}] {_md(point.headline)}** — {_md(point.detail)}"
                )
        else:
            st.markdown("- None identified against this mandate.")

    _render_downloads(result)

    for outcome in run.emails:
        if outcome.sent:
            st.caption(f"✓ {outcome.summary()}")
        elif outcome.error:
            st.caption(f"⚠ {outcome.summary()}")
    if run.usage.get("calls"):
        st.caption(
            f"{run.usage['calls']} Claude call(s) · {run.usage['seconds']:.0f}s · "
            f"~\\${run.usage['estimated_cost_usd']:.2f}"
        )

    if st.button("Score another document"):
        for key in ("tc_result", "tc_run", "tc_startup", "tc_investor_profile"):
            st.session_state.pop(key, None)
        st.rerun()


def _run_analysis(investor: InvestorProfile, path: Path) -> None:
    """Execute the pipeline, painting each stage as it starts."""
    slot = st.empty()

    def paint(index: int, _label: str) -> None:
        with slot.container():
            theme.steps(ANALYSIS_STAGES, index)

    paint(0, ANALYSIS_STAGES[0])
    try:
        result, startup, run = analyze(investor, path, CONFIG, progress=paint)
    except DeckParseError as exc:
        slot.empty()
        st.error(str(exc))
        return
    except Exception as exc:  # pragma: no cover - surfaced to the analyst
        logger.exception("Analysis failed")
        slot.empty()
        st.error(f"The analysis could not be completed: {exc}")
        return

    slot.empty()
    st.session_state["tc_result"] = result
    st.session_state["tc_run"] = run
    st.session_state["tc_startup"] = startup
    st.session_state["tc_investor_profile"] = investor
    st.session_state["startups"] = [startup]
    st.session_state["results"] = [result]
    st.rerun()


def render() -> None:
    """Draw the analyze surface."""
    theme.brand_lockup()

    result: Optional[MatchResult] = st.session_state.get("tc_result")
    if result is not None:
        with theme.card(
            "AI Investor Fit Score",
            f'{html.escape(result.startup_name)}<span class="arrow">&rarr;</span>'
            f'<span class="to">{html.escape(result.investor_firm or result.investor_name)}</span>',
        ):
            _render_result(result, st.session_state["tc_run"])
        return

    with theme.card(
        "AI Investor Fit Score",
        'Pitch Deck<span class="arrow">&rarr;</span>'
        '<span class="to">Investor Thesis Fit</span>',
        "Score one pitch deck or executive summary against one investor's stated "
        "mandate: stage, sector, geography, check size, ownership, return potential, "
        "strategic interests and portfolio fit. You get a fit score out of 100, a "
        "recommendation on whether to introduce, and the reasons behind it, as a "
        "PDF, an editable Word report and a JSON record.",
    ):
        options = _investor_options()
        theme.label("Investor mandate")
        choice = st.selectbox(
            "Investor mandate",
            list(options),
            index=_default_index(options),
            key="tc_investor",
            label_visibility="collapsed",
        )

        mandate_upload = None
        if options[choice] == UPLOAD_OPTION:
            theme.uploader_hint("tc_mandate_upload", MANDATE_FILE_TYPES, CONFIG.max_upload_mb)
            mandate_upload = st.file_uploader(
                "Mandate file",
                type=MANDATE_FILE_TYPES,
                key="tc_mandate_upload",
                help=(
                    "A JSON profile exported from the console, or a CSV / flat JSON "
                    "with columns such as name, firm, stages, sectors, geographies, "
                    "check_min, check_max, target_ownership_pct, target_multiple."
                ),
            )

        theme.label("Pitch deck or executive summary")
        theme.uploader_hint(
            "tc_upload", ACCEPTED, CONFIG.max_upload_mb, lead="Click to choose a document"
        )
        upload = st.file_uploader(
            "Document",
            type=ACCEPTED,
            key="tc_upload",
            label_visibility="collapsed",
        )

        if st.button(GO_LABEL, type="primary", key="tc_go"):
            if upload is None:
                st.warning("Choose a document first.")
            else:
                directory = Path(st.session_state.setdefault("tc_tmp", _tmp_dir()))
                target = directory / upload.name
                target.write_bytes(upload.getbuffer())
                report = validate_deck_path(target, CONFIG.max_upload_mb)
                if not report.ok:
                    st.error("; ".join(report.errors))
                else:
                    try:
                        investor = _load_investor(options[choice], mandate_upload)
                    except Exception as exc:
                        st.error(f"Could not load that mandate: {exc}")
                    else:
                        _run_analysis(investor, target)

        theme.disclosure(_disclosure_html())
        theme.chips(_capability_chips())


def _tmp_dir() -> str:
    import tempfile

    return tempfile.mkdtemp(prefix="tc_upload_")


__all__ = ["render"]
