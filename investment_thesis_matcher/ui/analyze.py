"""The front door: upload a document, get an investor one-pager.

A single-purpose surface built from the TEN Capital one-pager design. Three
states — choose, run, result — rendered into the same card so the page never
jumps. The full console remains one click away for mandate editing, portfolio
input, batch ranking and the JSON record.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import streamlit as st

from ..config import CONFIG
from ..llm.config import load_llm_settings
from ..loaders import (
    EXAMPLE_INVESTOR,
    EXAMPLE_INVESTOR_CORPORATE,
    load_investor_json,
)
from ..models.investor import InvestorProfile
from ..models.match_result import ConstraintStatus, MatchResult, Recommendation
from ..notifications.config import load_email_settings
from ..parsers.deck_parser import DeckParseError
from ..pipeline import ANALYSIS_STAGES, analyze
from ..reports.pdf_generator import generate_pdf_bytes
from ..storage.database import MatchDatabase
from ..utils.validation import validate_deck_path
from . import theme

logger = logging.getLogger(__name__)

ACCEPTED = ["pdf", "pptx", "docx"]

BUNDLED = {
    "Meridian Health Ventures (example)": EXAMPLE_INVESTOR,
    "Helix Health Systems Ventures (example)": EXAMPLE_INVESTOR_CORPORATE,
}


# --------------------------------------------------------------------------- #
# Investor sourcing
# --------------------------------------------------------------------------- #


def _investor_options() -> Dict[str, object]:
    """Saved mandates first, bundled examples after, so real data leads."""
    options: Dict[str, object] = {}
    try:
        for row in MatchDatabase().list_investors():
            label = f"{row['firm'] or row['name']}"
            if row["firm"] and row["name"]:
                label = f"{row['firm']} — {row['name']}"
            options[label] = int(row["id"])
    except Exception:
        logger.exception("Could not list saved investors; falling back to examples")
    options.update(BUNDLED)
    return options


def _load_investor(choice) -> InvestorProfile:
    if isinstance(choice, int):
        profile = MatchDatabase().load_investor(choice)
        if profile is not None:
            return profile
        raise ValueError("That saved mandate could not be loaded.")
    return load_investor_json(choice)


# --------------------------------------------------------------------------- #
# Presentation helpers
# --------------------------------------------------------------------------- #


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
            f"The uploaded file is processed on the server. Email delivery is not "
            f"configured, so no copy will be sent. Uploads up to {limit}&nbsp;MB."
        )
    recipients = " and ".join(f"<code>{address}</code>" for address in email.to)
    return (
        "The uploaded file is processed on the server and a copy of every generated "
        f"one-pager is emailed to {recipients}."
    )


# --------------------------------------------------------------------------- #
# States
# --------------------------------------------------------------------------- #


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
            ("Confidence", result.confidence_display, theme.TOKENS["ink_300"]),
        ]
    )

    st.markdown(
        f'<p class="tc-lede" style="margin-bottom:18px;">{result.recommendation_rationale}</p>',
        unsafe_allow_html=True,
    )

    with st.expander("What the analysis found"):
        st.markdown("**Why it fits**")
        for point in result.top_alignment(3):
            st.markdown(f"- **{point.headline}** — {point.detail}")
        concerns = result.top_misalignment(3)
        st.markdown("**Key concerns**")
        if concerns:
            for point in concerns:
                st.markdown(f"- **[{point.severity.value}] {point.headline}** — {point.detail}")
        else:
            st.markdown("- None identified against this mandate.")

    st.download_button(
        "Download the one-pager PDF",
        data=generate_pdf_bytes(result, CONFIG),
        file_name=f"{result.startup_name.replace(' ', '_')}_one_pager.pdf",
        mime="application/pdf",
        width="stretch",
    )

    for outcome in run.emails:
        if outcome.sent:
            st.caption(f"✓ {outcome.summary()}")
        elif outcome.error:
            st.caption(f"⚠ {outcome.summary()}")
    if run.usage.get("calls"):
        st.caption(
            f"{run.usage['calls']} Claude call(s) · {run.usage['seconds']:.0f}s · "
            f"~${run.usage['estimated_cost_usd']:.2f}"
        )

    if st.button("Analyze another document"):
        for key in ("tc_result", "tc_run", "tc_startup"):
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
    st.session_state["startups"] = [startup]
    st.session_state["results"] = [result]
    st.rerun()


def render() -> None:
    """Draw the analyze surface."""
    theme.brand_lockup()

    result: Optional[MatchResult] = st.session_state.get("tc_result")
    if result is not None:
        with theme.card(
            "Analysis complete",
            f'{result.startup_name}<span class="arrow">&rarr;</span>'
            f'<span class="to">{result.investor_firm or result.investor_name}</span>',
        ):
            _render_result(result, st.session_state["tc_run"])
        return

    with theme.card(
        "Deck Analyzer",
        'Pitch Deck<span class="arrow">&rarr;</span>'
        '<span class="to">Investor One&#8209;Pager</span>',
        "Upload a pitch deck or executive summary and get a polished single-page "
        "investor PDF, analyzed and structured by Claude.",
    ):
        options = _investor_options()
        theme.label("Match against")
        choice = st.selectbox(
            "Investor mandate",
            list(options),
            key="tc_investor",
            label_visibility="collapsed",
        )

        theme.label("Document")
        upload = st.file_uploader(
            "Document",
            type=ACCEPTED,
            key="tc_upload",
            label_visibility="collapsed",
        )

        if st.button("Generate one-pager PDF", type="primary", key="tc_go"):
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
                        investor = _load_investor(options[choice])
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
