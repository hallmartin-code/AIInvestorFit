"""Structured-output schemas for the Claude calls.

Every field is required (structured outputs are strict), so "nothing found" is
expressed as an empty string or an empty list rather than a missing key. Keeping
the shapes flat also keeps the generated JSON schema simple, which is what makes
strict decoding reliable.
"""

from __future__ import annotations

from typing import List

from pydantic import BaseModel, Field


# --------------------------------------------------------------------------- #
# Deck extraction
# --------------------------------------------------------------------------- #


class ExtractedField(BaseModel):
    """One startup attribute read off the deck, with its citation."""

    key: str = Field(
        description=(
            "The field key, exactly as listed in the field catalogue. Any key not "
            "in the catalogue is discarded."
        )
    )
    value: str = Field(
        description=(
            "The value as the deck states it. Keep the deck's own units and "
            "wording (e.g. '$4.5M', 'Series A', 'Austin, TX'). Do not convert, "
            "round, or editorialise."
        )
    )
    source: str = Field(
        description=(
            "The exact slide or page label this came from, e.g. 'Slide 12' or "
            "'Page 7'. Must match a label supplied in the deck text; a field whose "
            "citation cannot be matched is discarded."
        )
    )
    quote: str = Field(
        description=(
            "The verbatim snippet from that slide that contains the value. Used to "
            "verify the extraction; an unverifiable field is discarded."
        )
    )
    confidence: float = Field(
        ge=0.0,
        le=1.0,
        description=(
            "1.0 when the deck states this explicitly and unambiguously. Lower it "
            "when the value is implied, spread across slides, or ambiguous."
        ),
    )


class DeckExtraction(BaseModel):
    """Everything the model could evidence from one deck."""

    company_name: str = Field(
        description=(
            "The company's own name only - not its tagline, not a slide title. "
            "Empty string if the deck never states it."
        )
    )
    one_line_description: str = Field(
        description=(
            "One sentence describing what the company does, drawn from the deck's "
            "own language. Empty string if the deck does not support one."
        )
    )
    fields: List[ExtractedField] = Field(
        description=(
            "Every catalogue field the deck actually evidences. Omit a field "
            "entirely rather than guessing at it."
        )
    )
    unavailable: List[str] = Field(
        description=(
            "Catalogue keys a reader would expect in a deck of this type but which "
            "this deck does not state. These are recorded as gaps, not failures."
        )
    )
    warnings: List[str] = Field(
        description=(
            "Anything a human should check: internally inconsistent figures, "
            "undated metrics, unlabelled units, claims without a source."
        )
    )


# --------------------------------------------------------------------------- #
# Written analysis
# --------------------------------------------------------------------------- #


class NarrativeBullet(BaseModel):
    headline: str = Field(
        description="A specific claim in under 60 characters. No trailing period."
    )
    detail: str = Field(
        description=(
            "One sentence of at most 160 characters supporting the headline, citing "
            "the figure or mandate clause it rests on."
        )
    )


class NarrativeObjection(BaseModel):
    title: str = Field(description="The objection in under 45 characters.")
    rationale: str = Field(
        description="One or two sentences explaining the objection using the supplied evidence."
    )
    tied_to: str = Field(
        description=(
            "The specific investor preference this objection derives from, quoted "
            "from the mandate supplied."
        )
    )
    severity: str = Field(description="Exactly one of: High, Medium, Low.")


class NarrativeDiligenceItem(BaseModel):
    category: str = Field(description="A two or three word category label.")
    question: str = Field(
        description="The question to put to the founders, phrased for a partner meeting."
    )
    why_it_matters: str = Field(
        description="One sentence on what a weak answer would change about the decision."
    )


class MatchNarrative(BaseModel):
    """The written half of the report. Contains no scores and no verdict."""

    why_it_fits: List[NarrativeBullet] = Field(
        description=(
            "The three strongest reasons this matches the mandate, strongest first. "
            "Fewer than three if the evidence does not support three."
        )
    )
    key_concerns: List[NarrativeBullet] = Field(
        description=(
            "The three most material misalignments, most severe first. Fewer than "
            "three if fewer exist. Never invent a concern to fill the list."
        )
    )
    objections: List[NarrativeObjection] = Field(
        description="The three objections this specific investor is most likely to raise."
    )
    diligence: List[NarrativeDiligenceItem] = Field(
        description=(
            "The three diligence questions most likely to change the decision, "
            "highest stakes first."
        )
    )
    portfolio_summary: str = Field(
        description=(
            "One sentence on how this sits against the existing portfolio, or an "
            "empty string when no portfolio was supplied."
        )
    )
    recommendation_rationale: str = Field(
        description=(
            "One short paragraph, at most 55 words, justifying the supplied "
            "recommendation. State what would change it. Do not restate the score."
        )
    )


__all__ = [
    "DeckExtraction",
    "ExtractedField",
    "MatchNarrative",
    "NarrativeBullet",
    "NarrativeDiligenceItem",
    "NarrativeObjection",
]
