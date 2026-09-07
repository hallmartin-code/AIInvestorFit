"""End-to-end orchestration.

One place that knows the full order of operations, so the CLI, the Streamlit app
and any future API all behave identically:

    deck file
      -> parse slides            (PyMuPDF / python-pptx)
      -> read with Claude        (optional; verified against the slides)
      -> backfill with the rules (whatever Claude left out)
      -> score deterministically (the engine; unchanged, auditable)
      -> write up with Claude    (optional; prose only, never the numbers)
      -> render PDF + JSON
      -> email the result       (optional; Resend, with both files attached)

Every Claude and email stage is optional and every failure is non-fatal: the run
continues on the deterministic path and the degradation is recorded in the result
and stated in the email itself.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence

from .analysis.thesis_matcher import ThesisMatcher
from .config import CONFIG, AppConfig
from .llm.client import ClaudeClient, get_client
from .llm.config import LLMSettings, load_llm_settings
from .llm.extraction import ExtractionOutcome, extract_with_claude
from .llm.narrative import NarrativeOutcome, write_narrative
from .models.investor import InvestorProfile
from .models.match_result import MatchResult
from .models.startup import StartupProfile
from .notifications.client import SendOutcome
from .notifications.config import EmailSettings, load_email_settings
from .notifications.sender import notify_batch, notify_match
from .parsers.deck_parser import extract_fields, parse_deck

logger = logging.getLogger(__name__)

DECK_SUFFIXES = {".pdf", ".pptx", ".ppt", ".docx", ".doc"}

# The user-visible stages of a run, in order. A UI can subscribe to these via
# the `progress` callback so a 90-second analysis does not look like a hang.
ANALYSIS_STAGES = (
    "Reading the document",
    "Scoring against the mandate",
    "Writing the analysis",
    "Emailing the report",
)


@dataclass
class RunReport:
    """What actually happened during a run — shown in the UI and stored in JSON."""

    extraction: ExtractionOutcome = field(default_factory=ExtractionOutcome)
    narrative: NarrativeOutcome = field(default_factory=NarrativeOutcome)
    emails: List[SendOutcome] = field(default_factory=list)
    llm_available: bool = False
    email_available: bool = False
    usage: Dict[str, Any] = field(default_factory=dict)
    notes: List[str] = field(default_factory=list)

    @property
    def degraded(self) -> bool:
        return bool(
            self.extraction.error
            or self.narrative.error
            or any(outcome.error for outcome in self.emails)
        )

    def lines(self) -> List[str]:
        return [
            self.extraction.summary(),
            self.narrative.summary(),
            *[outcome.summary() for outcome in self.emails],
            *self.notes,
        ]

    def as_dict(self) -> Dict[str, Any]:
        return {
            "llm_available": self.llm_available,
            "email_available": self.email_available,
            "extraction": self.extraction.as_dict(),
            "narrative": self.narrative.as_dict(),
            "emails": [outcome.as_dict() for outcome in self.emails],
            "usage": self.usage,
            "notes": self.notes,
            "degraded": self.degraded,
        }


def load_startup(
    source: str | Path | StartupProfile,
    client: Optional[ClaudeClient] = None,
    report: Optional[RunReport] = None,
) -> StartupProfile:
    """Build a startup profile from a deck path, a JSON path or a profile."""
    report = report or RunReport()
    if isinstance(source, StartupProfile):
        return source

    path = Path(source)
    if path.suffix.lower() not in DECK_SUFFIXES:
        from .loaders import load_startup_json

        return load_startup_json(path)

    client = client or get_client()
    use_claude = client.settings.extraction_enabled

    # Slides only, so Claude reads the deck before the rules stake a claim.
    profile = parse_deck(path, run_rules=not use_claude)
    if use_claude:
        report.extraction = extract_with_claude(profile, client)
        # The rules backfill only what Claude did not evidence.
        extract_fields(profile)
        profile.name = profile.company_name
        if report.extraction.error:
            report.notes.append(
                "Fell back to the rule parser for this deck; field coverage and "
                "citations will be weaker."
            )
    return profile


def analyze(
    investor: InvestorProfile,
    source: str | Path | StartupProfile,
    config: AppConfig = CONFIG,
    llm_settings: Optional[LLMSettings] = None,
    email_settings: Optional[EmailSettings] = None,
    notify: bool = True,
    progress: Optional[Callable[[int, str], None]] = None,
) -> tuple:
    """Run the full pipeline for one pairing.

    ``progress(index, label)`` is called as each stage in ``ANALYSIS_STAGES``
    begins, so a UI can show where a long run has got to.

    Returns ``(result, startup_profile, run_report)``.
    """
    client = get_client(llm_settings) if llm_settings else get_client()
    email_settings = email_settings or load_email_settings()
    report = RunReport(
        llm_available=client.settings.available,
        email_available=email_settings.available,
    )

    def announce(index: int) -> None:
        if progress:
            progress(index, ANALYSIS_STAGES[index])

    announce(0)
    startup = load_startup(source, client, report)

    announce(1)
    result = ThesisMatcher(config).match(investor, startup)

    announce(2)
    report.narrative = write_narrative(result, investor, client)
    if report.narrative.error:
        report.notes.append(
            "Report text came from the rule engine rather than Claude."
        )
    report.usage = client.usage.as_dict(client.settings)

    _attach(result, report)
    if notify:
        announce(3)
        report.emails.append(
            notify_match(
                result,
                investor,
                startup,
                email_settings,
                config=config,
                note=_degradation_note(report),
            )
        )
    logger.info("Pipeline complete for %s: %s", startup.company_name, result.score_display)
    return result, startup, report


def analyze_many(
    investor: InvestorProfile,
    sources: Sequence[str | Path | StartupProfile],
    config: AppConfig = CONFIG,
    llm_settings: Optional[LLMSettings] = None,
    email_settings: Optional[EmailSettings] = None,
    notify: bool = True,
) -> tuple:
    """Rank several companies for one investor. Returns ``(results, profiles, report)``."""
    client = get_client(llm_settings) if llm_settings else get_client()
    email_settings = email_settings or load_email_settings()
    report = RunReport(
        llm_available=client.settings.available,
        email_available=email_settings.available,
    )

    profiles: List[StartupProfile] = []
    for source in sources:
        per_deck = RunReport()
        profiles.append(load_startup(source, client, per_deck))
        if per_deck.extraction.used:
            report.extraction.used = True
            report.extraction.accepted += per_deck.extraction.accepted
            report.extraction.rejected += per_deck.extraction.rejected
            report.extraction.batches += per_deck.extraction.batches
        if per_deck.extraction.error and not report.extraction.error:
            report.extraction.error = per_deck.extraction.error

    matcher = ThesisMatcher(config)
    results = matcher.match_many_startups(investor, profiles)
    for result in results:
        outcome = write_narrative(result, investor, client)
        if outcome.used:
            report.narrative.used = True
        elif outcome.error and not report.narrative.error:
            report.narrative.error = outcome.error
        _attach(result, report)

    report.usage = client.usage.as_dict(client.settings)
    if notify:
        report.emails.extend(
            notify_batch(results, investor, email_settings, config=config)
        )
    return results, profiles, report


def analyze_investors(
    startup: StartupProfile,
    investors: Iterable[InvestorProfile],
    config: AppConfig = CONFIG,
    llm_settings: Optional[LLMSettings] = None,
    email_settings: Optional[EmailSettings] = None,
    notify: bool = True,
) -> tuple:
    """The reverse workflow: one startup against many investors."""
    client = get_client(llm_settings) if llm_settings else get_client()
    email_settings = email_settings or load_email_settings()
    report = RunReport(
        llm_available=client.settings.available,
        email_available=email_settings.available,
    )

    matcher = ThesisMatcher(config)
    results = matcher.match_many_investors(startup, list(investors))
    for result in results:
        outcome = write_narrative(result, None, client)
        if outcome.used:
            report.narrative.used = True
        elif outcome.error and not report.narrative.error:
            report.narrative.error = outcome.error
        _attach(result, report)

    report.usage = client.usage.as_dict(client.settings)
    if notify:
        report.emails.extend(notify_batch(results, None, email_settings, config=config))
    return results, report


def _attach(result: MatchResult, report: RunReport) -> None:
    """Record how the analysis was produced, inside the result itself."""
    result.startup_snapshot["_analysis_provenance"] = {
        "extraction": "Claude" if report.extraction.used else "Rule parser",
        "narrative": "Claude" if report.narrative.used else "Rule engine",
        "scoring": "Deterministic engine",
        "model": report.usage.get("model") if report.usage else None,
        "degraded": report.degraded,
    }


def _degradation_note(report: RunReport) -> Optional[str]:
    """A line for the email when the analysis ran on a degraded path."""
    problems = [
        outcome
        for outcome in (report.extraction.error, report.narrative.error)
        if outcome
    ]
    if not problems:
        return None
    return (
        "This analysis ran on the deterministic fallback path: "
        + "; ".join(problems)
        + ". Field coverage and wording are weaker than a full run."
    )


def email_status() -> str:
    """One line describing the current notification configuration."""
    return load_email_settings().status_line()


def llm_status() -> str:
    """One line describing the current Claude configuration, for logs and UI."""
    return load_llm_settings().status_line()


__all__ = [
    "ANALYSIS_STAGES",
    "DECK_SUFFIXES",
    "RunReport",
    "analyze",
    "analyze_investors",
    "analyze_many",
    "email_status",
    "llm_status",
    "load_startup",
]
