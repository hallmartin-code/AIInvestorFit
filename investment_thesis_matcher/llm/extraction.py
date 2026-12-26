"""Claude-powered deck extraction.

Replaces the regex rules as the *primary* reader of a deck; the rules stay on as
a backfill for anything the model leaves out. Every value the model returns is
verified against the deck text before it is accepted:

* the key must exist in the field registry,
* the cited slide label must be a real slide in this deck,
* the quoted snippet must actually appear on that slide.

A value that fails any of those checks is dropped and recorded as a warning.
That is what keeps the "nothing is invented, everything is traceable" guarantee
intact when a language model is doing the reading.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence

from ..models.startup import (
    FIELD_REGISTRY,
    DataPoint,
    FieldType,
    Provenance,
    SlideRef,
    StartupProfile,
)
from ..utils.normalization import (
    clean_text,
    parse_money,
    parse_number,
    parse_percent,
    parse_year,
    tokenize,
)
from ..parsers.deck_parser import is_team_slide
from .client import ClaudeClient, LLMRefusal, LLMUnavailable, get_client
from .config import LLMSettings
from .prompts import EXTRACTION_SYSTEM, deck_user_message
from .schemas import DeckExtraction, ExtractedField

logger = logging.getLogger(__name__)

# Fraction of a quote's tokens that must appear on the cited slide for the
# citation to count as verified.
QUOTE_OVERLAP_THRESHOLD = 0.6

_LIST_SPLIT = re.compile(r"\s*[;\n]\s*|\s+\|\s+")

# Fields that classify the company itself and so may not be evidenced by
# founders' biographies.
_COMPANY_DESCRIPTOR_KEYS = {"sector", "subsector"}


@dataclass
class ExtractionOutcome:
    """What the LLM pass did, for logging, the UI and the audit record."""

    used: bool = False
    accepted: int = 0
    rejected: int = 0
    fields_accepted: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    unavailable: List[str] = field(default_factory=list)
    error: Optional[str] = None
    batches: int = 0

    def summary(self) -> str:
        if self.error:
            return f"Claude extraction unavailable ({self.error}); used the rule parser."
        if not self.used:
            return "Claude extraction not enabled; used the rule parser."
        return (
            f"Claude extracted {self.accepted} verified field(s) across "
            f"{self.batches} call(s)"
            + (f", rejected {self.rejected} unverifiable" if self.rejected else "")
            + "."
        )

    def as_dict(self) -> Dict[str, Any]:
        return {
            "used": self.used,
            "accepted": self.accepted,
            "rejected": self.rejected,
            "fields": self.fields_accepted,
            "warnings": self.warnings,
            "unavailable": self.unavailable,
            "error": self.error,
            "batches": self.batches,
        }


# --------------------------------------------------------------------------- #
# Verification
# --------------------------------------------------------------------------- #


def _quote_is_supported(quote: str, slide_text: str) -> bool:
    """Is the quoted snippet really on that slide?"""
    needle = clean_text(quote).lower()
    haystack = clean_text(slide_text).lower()
    if not needle:
        return False
    if needle in haystack:
        return True
    # Extraction from tables and multi-column layouts legitimately reorders
    # words, so fall back to token overlap rather than rejecting outright.
    needle_tokens = tokenize(needle)
    if not needle_tokens:
        return False
    haystack_tokens = tokenize(haystack)
    overlap = len(needle_tokens & haystack_tokens) / len(needle_tokens)
    return overlap >= QUOTE_OVERLAP_THRESHOLD


def _coerce(key: str, raw: str) -> Any:
    """Turn the model's stated value into the type the field expects."""
    spec = FIELD_REGISTRY[key]
    text = clean_text(raw)
    if not text:
        return None
    if spec.type is FieldType.MONEY:
        return parse_money(text)
    if spec.type is FieldType.PERCENT:
        return parse_percent(text)
    if spec.type is FieldType.NUMBER:
        return parse_number(text)
    if spec.type is FieldType.YEAR:
        return parse_year(text)
    if spec.type is FieldType.LIST:
        parts = [clean_text(p) for p in _LIST_SPLIT.split(text) if clean_text(p)]
        return parts or [text]
    return text


def _accept(
    entry: ExtractedField,
    profile: StartupProfile,
    slides_by_label: Dict[str, SlideRef],
    outcome: ExtractionOutcome,
) -> None:
    """Verify one extracted field and write it to the profile, or reject it."""
    key = clean_text(entry.key).lower().replace(" ", "_")
    if key not in FIELD_REGISTRY:
        outcome.rejected += 1
        outcome.warnings.append(f"Unknown field key '{entry.key}' discarded.")
        return

    slide = slides_by_label.get(clean_text(entry.source))
    if slide is None:
        outcome.rejected += 1
        outcome.warnings.append(
            f"'{FIELD_REGISTRY[key].label}' cited '{entry.source}', which is not a "
            "slide in this deck; discarded."
        )
        return

    if key in _COMPANY_DESCRIPTOR_KEYS and is_team_slide(slide):
        outcome.rejected += 1
        outcome.warnings.append(
            f"'{FIELD_REGISTRY[key].label}' was cited from the team slide "
            f"({slide.label}); a founder's background is not the company's "
            "sector, so it was discarded."
        )
        return

    if not _quote_is_supported(entry.quote, slide.text):
        outcome.rejected += 1
        outcome.warnings.append(
            f"'{FIELD_REGISTRY[key].label}' quoted text not found on {slide.label}; "
            "discarded as unverifiable."
        )
        return

    value = _coerce(key, entry.value)
    if value in (None, "", []):
        outcome.rejected += 1
        outcome.warnings.append(
            f"'{FIELD_REGISTRY[key].label}' value '{entry.value}' could not be parsed "
            f"as {FIELD_REGISTRY[key].type.value}; discarded."
        )
        return

    confidence = max(0.0, min(1.0, float(entry.confidence)))
    profile.set(
        key,
        DataPoint(
            value=value,
            source=slide.label,
            confidence=confidence,
            provenance=Provenance.EXTRACTED,
            note=clean_text(entry.quote)[:200] or None,
        ),
    )
    outcome.accepted += 1
    outcome.fields_accepted.append(key)


# --------------------------------------------------------------------------- #
# Batching
# --------------------------------------------------------------------------- #


def _batch_slides(slides: Sequence[SlideRef], char_limit: int) -> List[List[SlideRef]]:
    """Split a very large deck into slide batches. Never truncates."""
    total = sum(len(slide.text or "") for slide in slides)
    if total <= char_limit:
        return [list(slides)]
    batches: List[List[SlideRef]] = []
    current: List[SlideRef] = []
    size = 0
    for slide in slides:
        length = len(slide.text or "")
        if current and size + length > char_limit:
            batches.append(current)
            current, size = [], 0
        current.append(slide)
        size += length
    if current:
        batches.append(current)
    logger.info(
        "Deck is %d chars; splitting into %d batches rather than truncating",
        total,
        len(batches),
    )
    return batches


# --------------------------------------------------------------------------- #
# Public API
# --------------------------------------------------------------------------- #


def extract_with_claude(
    profile: StartupProfile,
    client: Optional[ClaudeClient] = None,
    settings: Optional[LLMSettings] = None,
) -> ExtractionOutcome:
    """Read ``profile.slides`` with Claude and write verified fields into it.

    Mutates ``profile`` in place. Never raises: on any failure it returns an
    outcome carrying the reason, and the caller falls back to the rule parser.
    """
    outcome = ExtractionOutcome()
    client = client or get_client(settings)
    settings = client.settings

    if not settings.extraction_enabled:
        return outcome
    if not profile.slides or not any(slide.text for slide in profile.slides):
        outcome.error = "the deck contained no extractable text"
        return outcome

    slides_by_label = {slide.label: slide for slide in profile.slides}
    batches = _batch_slides(profile.slides, settings.batch_char_limit)
    company_names: List[tuple] = []

    for index, batch in enumerate(batches, start=1):
        label = f"deck extraction {index}/{len(batches)}"
        try:
            result: DeckExtraction = client.structured(
                EXTRACTION_SYSTEM,
                deck_user_message(batch, company_hint=profile.source_file or ""),
                DeckExtraction,
                label=label,
            )
        except (LLMUnavailable, LLMRefusal) as exc:
            outcome.error = str(exc)
            logger.warning("Claude extraction failed: %s", exc)
            if outcome.accepted:
                break  # keep whatever earlier batches produced
            return outcome

        outcome.used = True
        outcome.batches += 1
        for entry in result.fields:
            _accept(entry, profile, slides_by_label, outcome)
        outcome.warnings.extend(clean_text(w) for w in result.warnings if clean_text(w))
        outcome.unavailable.extend(
            key for key in result.unavailable if key in FIELD_REGISTRY
        )
        if clean_text(result.company_name):
            company_names.append((clean_text(result.company_name), index))
        if clean_text(result.one_line_description) and not profile.point(
            "description"
        ).is_present:
            profile.set(
                "description",
                DataPoint(
                    value=clean_text(result.one_line_description),
                    source=f"{batch[0].label}-{batch[-1].label}",
                    confidence=0.7,
                    provenance=Provenance.INFERRED,
                    note="Summarised from the deck by Claude",
                ),
            )

    # The first batch holds the title slide, so trust its name reading.
    if company_names:
        name = company_names[0][0]
        profile.set(
            "company_name",
            DataPoint(
                value=name,
                source=batches[0][0].label,
                confidence=0.85,
                provenance=Provenance.EXTRACTED,
            ),
        )
        profile.name = name

    profile.extraction_warnings.extend(outcome.warnings)
    logger.info(outcome.summary())
    return outcome


__all__ = ["ExtractionOutcome", "QUOTE_OVERLAP_THRESHOLD", "extract_with_claude"]
