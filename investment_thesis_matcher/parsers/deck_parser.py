"""Deck-to-schema extraction.

Reads a PDF deck, a PowerPoint deck or a Word document, then applies an ordered,
declarative rule set to populate the normalised :class:`StartupProfile`. Three
principles:

* **Nothing is invented.** A rule that does not fire leaves the field MISSING.
* **Everything is traceable.** Every extracted value records the slide, page or
  section it came from, so a reader can check it.
* **Inference is labelled.** Values the parser derives rather than reads (the
  sector classification, for example) are stored with ``Provenance.INFERRED``
  and a lower confidence, never as if they were printed on the slide.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional, Pattern, Sequence, Tuple

from ..models.startup import DataPoint, Provenance, SlideRef, StartupProfile
from ..utils.normalization import (
    SECTOR_KEYWORDS,
    clean_text,
    normalize_sectors,
    normalize_stage,
    parse_money,
    parse_number,
    parse_percent,
    parse_year,
    sector_label,
    stage_label,
    truncate,
)
from .docx_parser import parse_docx
from .pdf_parser import DeckParseError, parse_pdf
from .pptx_parser import parse_pptx

logger = logging.getLogger(__name__)

# --------------------------------------------------------------------------- #
# Regex building blocks
# --------------------------------------------------------------------------- #

MONEY = r"([$€£¥]?\s?\d[\d,]*(?:\.\d+)?\s*(?:k|mm|mn|m|bn|b|tn|thousand|million|billion|trillion)?)"
PCT = r"(\d{1,3}(?:\.\d+)?)\s*%"
COUNT = r"([\d][\d,]*(?:\.\d+)?\s*(?:k|m)?)"
# Filler between a label and its value. Deliberately excludes currency
# symbols so the symbol stays inside the captured group and can be used as
# evidence that the number really is money.
GAP = r"[^\d$€£¥]{0,25}"

FLAGS = re.IGNORECASE


def rx(pattern: str) -> Pattern[str]:
    return re.compile(pattern, FLAGS)


ValueParser = Callable[[str], object]


# A bare number in a deck is usually a table cell, a percentage or a footnote --
# not a dollar figure. Monetary fields therefore require an explicit currency
# marker or magnitude word before the value is trusted. Leaving a field MISSING
# is always preferable to importing a number that means something else.
_CURRENCY_EVIDENCE = re.compile(
    r"[$€£¥]|\b(?:usd|eur|gbp|aud|cad)\b|\b(?:k|m|mm|mn|bn|b|tn|thousand|million|billion|trillion)\b",
    FLAGS,
)


def _money(text: str) -> Optional[float]:
    """Money with an explicit currency symbol or magnitude suffix."""
    if not _CURRENCY_EVIDENCE.search(text or ""):
        return None
    return parse_money(text)


def _big_money(text: str) -> Optional[float]:
    """Money that must also be at least $1M to be credible as a market/exit."""
    value = _money(text)
    return value if value is not None and value >= 1_000_000 else None


def _percent(text: str) -> Optional[float]:
    return parse_percent(text)


def _count(text: str) -> Optional[float]:
    value = parse_money(text)  # reuses the k/m multiplier handling
    return value


def _year(text: str) -> Optional[int]:
    return parse_year(text)


def _text(text: str) -> Optional[str]:
    cleaned = clean_text(text)
    return cleaned or None


def _stage_text(text: str) -> Optional[str]:
    """Present the stage using its canonical label rather than deck casing."""
    canonical = normalize_stage(text)
    return stage_label(canonical) if canonical else _text(text)


_SECURITY_LABELS = (
    ("safe", "SAFE"),
    ("convertible", "Convertible Note"),
    ("priced", "Priced Equity Round"),
    ("common stock", "Common Stock"),
    ("revenue", "Revenue Share Agreement"),
)


def _security_text(text: str) -> Optional[str]:
    """Canonicalise security names so 'safe' reads as 'SAFE'."""
    cleaned = clean_text(text)
    if not cleaned:
        return None
    lowered = cleaned.lower()
    series = re.match(r"series\s*([a-f])\s*preferred", lowered)
    if series:
        return f"Series {series.group(1).upper()} Preferred"
    if "preferred" in lowered:
        return "Preferred Equity"
    for needle, label in _SECURITY_LABELS:
        if needle in lowered:
            return label
    return cleaned


@dataclass(frozen=True)
class ExtractionRule:
    """One field, one ordered list of patterns, one value parser."""

    key: str
    patterns: Sequence[Pattern[str]]
    parser: ValueParser = _text
    confidence: float = 0.85
    group: int = 1
    max_length: Optional[int] = None


RULES: List[ExtractionRule] = [
    # -- Fundraise --------------------------------------------------------- #
    ExtractionRule(
        "raise_amount",
        [
            rx(r"(?:we are |currently |now )?rais(?:ing|e of)" + GAP + MONEY),
            rx(r"(?:seeking|target raise|round size|raise amount)" + GAP + MONEY),
            rx(MONEY + r"\s*(?:seed|pre-?seed|series\s*[a-f]|bridge)\s+round"),
            rx(r"(?:the ask|our ask)" + GAP + MONEY),
        ],
        _money,
        0.9,
    ),
    ExtractionRule(
        "amount_committed",
        [
            rx(MONEY + r"\s*(?:already\s*)?(?:committed|subscribed|soft[- ]circled)"),
            rx(r"(?:committed|subscribed|soft[- ]circled|closed to date|raised to date)" + GAP + MONEY),
        ],
        _money,
        0.85,
    ),
    ExtractionRule(
        "valuation",
        [
            # "$15M post-money cap": the figure comes before the label.
            rx(MONEY + r"\s*(?:pre|post)[- ]?money(?:\s+(?:valuation|cap))?"),
            rx(r"(?:pre-?money|post-?money)\s*(?:valuation)?" + GAP + MONEY),
            rx(r"(?:valuation cap|val\.? cap|cap of|cap:)" + GAP + MONEY),
            rx(r"\bvaluation\b" + GAP + MONEY),
        ],
        _money,
        0.85,
    ),
    ExtractionRule(
        "valuation_basis",
        [rx(r"\b(pre-?money|post-?money|valuation cap|discount to next round)\b")],
        _text,
        0.85,
    ),
    ExtractionRule(
        "security_type",
        [
            rx(
                r"\b(SAFE(?:\s*note)?|convertible (?:promissory )?note|priced (?:equity )?round"
                r"|series\s*[a-f]\s*preferred|preferred (?:stock|equity|shares)|common stock"
                r"|revenue[- ]share agreement)\b"
            )
        ],
        _security_text,
        0.8,
    ),
    ExtractionRule(
        "minimum_investment",
        [
            rx(r"(?:minimum (?:investment|check|ticket|subscription)|min\.?\s*(?:investment|check))" + GAP + MONEY),
        ],
        _money,
        0.9,
    ),
    ExtractionRule(
        "expected_close_date",
        [
            rx(
                r"(?:expected clos(?:e|ing)|target clos(?:e|ing)|closing|first close|final close)"
                r"\s*(?:date)?\s*[:\-]?\s*"
                r"([A-Z][a-z]{2,9}\.?\s+\d{1,2},?\s+20\d{2}|[A-Z][a-z]{2,9}\.?\s+20\d{2}"
                r"|Q[1-4]\s*20\d{2}|\d{1,2}/\d{1,2}/\d{2,4})"
            )
        ],
        _text,
        0.8,
    ),
    # -- Commercial -------------------------------------------------------- #
    ExtractionRule(
        "arr",
        [
            rx(MONEY + r"\s*(?:in\s*)?ARR\b"),
            rx(r"\bARR\b" + GAP + MONEY),
            rx(r"annual recurring revenue" + GAP + MONEY),
        ],
        _money,
        0.9,
    ),
    ExtractionRule(
        "mrr",
        [rx(MONEY + r"\s*(?:in\s*)?MRR\b"), rx(r"\bMRR\b" + GAP + MONEY)],
        _money,
        0.9,
    ),
    ExtractionRule(
        "revenue",
        [
            rx(r"(?:annual|total|net|current|trailing)\s+revenue" + GAP + MONEY),
            rx(r"revenue\s*(?:run[- ]rate)?\s*[:\-]?\s*" + MONEY),
            rx(MONEY + r"\s*(?:in\s*)?(?:annual\s*)?revenue\b"),
        ],
        _money,
        0.85,
    ),
    ExtractionRule(
        "revenue_growth_pct",
        [
            rx(r"(?:revenue growth|yo[y/]y growth|year[- ]over[- ]year|growth rate)\D{0,20}" + PCT),
            rx(r"growing\s+(?:at\s+)?" + PCT),
        ],
        _percent,
        0.8,
    ),
    ExtractionRule(
        "gross_margin_pct",
        [rx(r"gross margin[s]?\D{0,20}" + PCT), rx(PCT + r"\s*gross margin")],
        _percent,
        0.9,
    ),
    ExtractionRule(
        "retention_pct",
        [
            rx(r"(?:net revenue retention|net dollar retention|\bNRR\b|\bNDR\b)\D{0,20}" + PCT),
            rx(r"(?:gross\s+)?retention\D{0,20}" + PCT),
        ],
        _percent,
        0.85,
    ),
    ExtractionRule(
        "customer_count",
        [
            rx(COUNT + r"\+?\s*(?:paying\s+|enterprise\s+|active\s+)?(?:customers|clients|accounts)\b"),
            rx(r"(?:customers|clients)\s*[:\-]\s*" + COUNT),
        ],
        _count,
        0.85,
    ),
    ExtractionRule(
        "user_count",
        [
            rx(COUNT + r"\+?\s*(?:active\s+|registered\s+|monthly\s+)?(?:users|patients|members|subscribers)\b"),
        ],
        _count,
        0.8,
    ),
    ExtractionRule(
        "customer_concentration",
        [rx(r"(top\s+\d+\s+customers[^.\n]{0,70})"), rx(r"(customer concentration[^.\n]{0,70})")],
        _text,
        0.75,
        max_length=110,
    ),
    ExtractionRule(
        "contracts",
        [
            rx(r"((?:signed|executed)\s+(?:contracts?|agreements?|LOIs?|MSAs?)[^.\n]{0,70})"),
            rx(r"((?:\d+\s+)?(?:LOIs?|letters? of intent|purchase orders?)[^.\n]{0,60})"),
        ],
        _text,
        0.8,
        max_length=120,
    ),
    ExtractionRule(
        "pipeline",
        [rx(r"(pipeline\s+of[^.\n]{0,70})"), rx(r"(qualified pipeline[^.\n]{0,70})")],
        _text,
        0.75,
        max_length=120,
    ),
    ExtractionRule(
        "pilots",
        [rx(r"((?:\d+\s+)?(?:active\s+|paid\s+)?pilots?[^.\n]{0,70})")],
        _text,
        0.75,
        max_length=120,
    ),
    ExtractionRule(
        "partnerships",
        [
            rx(r"((?:strategic\s+)?partnerships?\s+(?:with|include)[^.\n]{0,80})"),
            rx(r"(partnered with[^.\n]{0,80})"),
        ],
        _text,
        0.75,
        max_length=130,
    ),
    # -- Market ------------------------------------------------------------- #
    ExtractionRule(
        "tam",
        [
            rx(r"\bTAM\b" + GAP + MONEY),
            rx(MONEY + r"\s*(?:\+\s*)?TAM\b"),
            rx(r"total addressable market" + GAP + MONEY),
        ],
        _big_money,
        0.85,
    ),
    ExtractionRule(
        "sam",
        [
            rx(r"\bSAM\b" + GAP + MONEY),
            rx(MONEY + r"\s*(?:\+\s*)?SAM\b"),
            rx(r"serviceable (?:available |addressable )?market" + GAP + MONEY),
        ],
        _big_money,
        0.85,
    ),
    ExtractionRule(
        "som",
        [
            rx(r"\bSOM\b" + GAP + MONEY),
            rx(MONEY + r"\s*(?:\+\s*)?SOM\b"),
            rx(r"serviceable obtainable market" + GAP + MONEY),
        ],
        _big_money,
        0.85,
    ),
    ExtractionRule(
        "target_customer",
        [
            rx(r"(?:target customers?|our customers? (?:are|is)|we sell to|primary buyers?)\s*[:\-]?\s*([^\n.]{4,90})"),
            rx(r"(?:buyer|decision maker)\s*[:\-]\s*([^\n.]{4,90})"),
        ],
        _text,
        0.75,
        max_length=110,
    ),
    ExtractionRule(
        "target_geography",
        [
            rx(r"(?:target market|initial market|launch market|go[- ]to[- ]market in|expanding into)\s*[:\-]?\s*([^\n.]{3,60})"),
        ],
        _text,
        0.7,
        max_length=80,
    ),
    ExtractionRule(
        "market_growth",
        [
            rx(r"([^\n.]{0,40}\bCAGR\b[^\n.]{0,50})"),
            rx(r"(market (?:is )?growing[^\n.]{0,60})"),
        ],
        _text,
        0.75,
        max_length=120,
    ),
    # -- Company ------------------------------------------------------------ #
    ExtractionRule(
        "headquarters",
        [
            rx(r"(?:headquarter(?:s|ed)(?:\s+in)?|\bHQ\b|based in|located in)\s*[:\-]?\s*([A-Za-z][A-Za-z .'’-]{2,30}(?:,\s*[A-Za-z .'’-]{2,25})?)"),
        ],
        _text,
        0.85,
        max_length=60,
    ),
    ExtractionRule(
        "website",
        [rx(r"\b((?:https?://)?(?:www\.)?[a-z0-9][a-z0-9-]{1,40}\.(?:com|io|ai|co|net|org|health|bio|tech|inc)(?:/[^\s]*)?)\b")],
        _text,
        0.8,
        max_length=80,
    ),
    ExtractionRule(
        "founding_year",
        [rx(r"(?:founded|established|incorporated|inception|est\.)\D{0,12}((?:19|20)\d{2})")],
        _year,
        0.9,
    ),
    ExtractionRule(
        "stage",
        [
            rx(r"\b(pre-?seed|seed(?:\+|\s*extension)?|series\s*[a-f])\s*(?:round|financing)\b"),
            rx(r"\b(pre-?seed|series\s*[a-f])\b"),
            rx(r"\b(seed)\s*(?:stage|investment)\b"),
        ],
        _stage_text,
        0.85,
        max_length=30,
    ),
    ExtractionRule(
        "business_model",
        [
            rx(r"(?:business model|revenue model|monetization)\s*[:\-]?\s*([^\n]{4,90})"),
            rx(r"\b(B2B\s*SaaS|B2B2C|B2B|B2C|D2C|marketplace|licensing model|SaaS subscription)\b"),
        ],
        _text,
        0.8,
        max_length=110,
    ),
    # -- Team --------------------------------------------------------------- #
    ExtractionRule(
        "prior_exits",
        [
            rx(r"((?:previously (?:founded|sold|built)|prior exit|second[- ]time founder|exited)[^.\n]{0,80})"),
        ],
        _text,
        0.75,
        max_length=120,
    ),
    ExtractionRule(
        "domain_expertise",
        [rx(r"(\d{1,2}\+?\s*years?\s+(?:of\s+)?(?:experience|in)[^.\n]{0,60})")],
        _text,
        0.7,
        max_length=110,
    ),
    ExtractionRule(
        "technical_expertise",
        [rx(r"((?:PhD|Ph\.D\.|MD|professor|principal investigator)[^.\n]{0,70})")],
        _text,
        0.75,
        max_length=110,
    ),
    # -- Technology --------------------------------------------------------- #
    ExtractionRule(
        "patents",
        [
            rx(r"(\d+\s+(?:issued|granted|pending|filed|allowed)\s+patents?[^.\n]{0,40})"),
            rx(r"((?:\d+\s+)?patents?\s+(?:issued|granted|pending|filed|allowed)[^.\n]{0,40})"),
            rx(r"\b(patent[- ]pending|patents? pending)\b"),
        ],
        _text,
        0.85,
        max_length=100,
    ),
    ExtractionRule(
        "intellectual_property",
        [
            rx(r"((?:composition[- ]of[- ]matter|method[- ]of[- ]use|trade secrets?|exclusive licen[cs]e|patent portfolio|IP portfolio)[^.\n]{0,70})"),
        ],
        _text,
        0.8,
        max_length=120,
    ),
    ExtractionRule(
        "proprietary_data",
        [rx(r"((?:proprietary (?:data|dataset|database)|data moat|data advantage)[^.\n]{0,70})")],
        _text,
        0.8,
        max_length=120,
    ),
    ExtractionRule(
        "regulatory_status",
        [
            rx(r"\b(FDA\s+(?:cleared|approved|breakthrough\s+(?:device\s+)?designation)|510\(k\)(?:\s+cleared)?|De Novo|PMA\s+approval|IND\s+(?:filed|cleared)|orphan drug designation|CE[- ]mark(?:ed)?|EMA approval)\b"),
            rx(r"\b(HIPAA compliant|SOC\s*2(?:\s*Type\s*(?:I{1,2}|\d))?|GDPR compliant|FedRAMP)\b"),
        ],
        _text,
        0.85,
        max_length=90,
    ),
    ExtractionRule(
        "clinical_status",
        [
            rx(r"\b(pre-?clinical|phase\s*(?:1|2|3|i{1,3})(?:[ab])?|first[- ]in[- ]human|IND[- ]enabling|IRB[- ]approved|pivotal trial)\b"),
        ],
        _text,
        0.85,
        max_length=60,
    ),
    # -- Exit ---------------------------------------------------------------- #
    ExtractionRule(
        "likely_acquirers",
        [
            rx(r"(?:potential acquirers?|strategic buyers?|likely acquirers?|acquirer universe)\s*[:\-]?\s*([^\n]{4,110})"),
        ],
        _text,
        0.8,
        max_length=130,
    ),
    ExtractionRule(
        "comparable_exits",
        [
            rx(r"((?:acquired by|acquisition of|exited to)\s+[A-Z][A-Za-z&.\- ]{2,40}(?:\s+for\s+[$€£]?[\d.,]+\s*(?:m|b|million|billion))?)"),
            rx(r"(comparable (?:exits?|transactions?)[^\n]{0,90})"),
        ],
        _text,
        0.75,
        max_length=130,
    ),
    ExtractionRule(
        "comparable_exit_value",
        [
            rx(r"(?:acquired|acquisition|exited)\s+(?:by\s+[A-Z][A-Za-z&.\- ]{2,30}\s+)?for\s+" + MONEY),
            rx(r"(?:exit value|exit multiple of|sold for)" + GAP + MONEY),
        ],
        _big_money,
        0.8,
    ),
    ExtractionRule(
        "ipo_potential",
        [rx(r"((?:IPO|public offering|public markets)[^.\n]{0,70})")],
        _text,
        0.7,
        max_length=110,
    ),
    ExtractionRule(
        "exit_horizon_years",
        [
            rx(r"exit\D{0,25}(\d{1,2})\s*(?:[-–]\s*\d{1,2}\s*)?years?"),
            rx(r"(\d{1,2})\s*(?:[-–]\s*\d{1,2}\s*)?years?\s+to\s+exit"),
        ],
        lambda text: parse_number(text),
        0.75,
    ),
]

# Slide titles that hand their whole body to a field.
SECTION_RULES: List[Tuple[Pattern[str], str, int]] = [
    (rx(r"use of (?:funds|proceeds)|allocation of (?:funds|proceeds)"), "use_of_funds", 600),
    (rx(r"^\s*(?:the )?ask\b|funding (?:ask|request)|investment ask"), "use_of_funds", 400),
    (rx(r"business model|revenue model|how we (?:make|earn) money"), "business_model", 300),
    (rx(r"^team$|our team|leadership|founders|management team"), "executive_team", 600),
    (rx(r"exit|acquirer|liquidity|comparable transactions"), "likely_acquirers", 400),
    (rx(r"use case|target customer|who we serve|our customers"), "target_customer", 300),
]

_TITLE_ROLE_RE = rx(
    r"\b(founder|co[- ]?founder|chief executive|ceo|cto|coo|cfo|cso|cmo|chief \w+|"
    r"vp of \w+|head of \w+|president|managing director)\b"
)

_GENERIC_TITLES = {
    "overview", "agenda", "introduction", "disclaimer", "confidential", "team",
    "problem", "solution", "market", "traction", "financials", "the ask",
    "thank you", "contact", "appendix", "summary", "company overview",
    "untitled", "presentation", "powerpoint presentation", "document",
    "slide 1", "title", "cover", "word document", "untitled document",
    "document1", "executive summary", "company overview", "one pager",
    "one-pager",
}


# --------------------------------------------------------------------------- #
# Extraction
# --------------------------------------------------------------------------- #


_TEAM_TITLE_RE = rx(
    r"^\s*(?:the |our |meet the )?(?:team|leadership|founders?|founding team|"
    r"management(?: team)?|advisors?|board)\b"
)


def is_team_slide(slide: SlideRef) -> bool:
    """A team / leadership slide: biographies, not a description of the company.

    Founders' past roles (an ag-lender, a bank CFO) must never classify the
    company's sector, so sector evidence skips these slides.
    """
    title = clean_text(slide.title or "")
    if title and _TEAM_TITLE_RE.search(title):
        return True
    role_lines = sum(
        1
        for line in (slide.text or "").splitlines()
        if len(clean_text(line)) <= 110 and _TITLE_ROLE_RE.search(line)
    )
    return role_lines >= 2


def company_text(slides: Sequence[SlideRef]) -> str:
    """Deck text describing the company itself: every slide except team bios."""
    return " ".join(slide.text for slide in slides if slide.text and not is_team_slide(slide))


def reconcile_sector(profile: StartupProfile) -> None:
    """Collapse a blended sector ("Fintech / agriculture") to the product's sector.

    When the stated sector maps onto several canonical sectors, keep the one the
    company's own slides (team bios excluded) support most strongly.
    """
    point = profile.point("sector")
    if not point.is_present or not profile.slides:
        return
    stated = normalize_sectors(clean_text(str(point.value)), limit=3)
    if len(stated) < 2:
        return
    evidence = normalize_sectors(company_text(profile.slides), limit=len(SECTOR_KEYWORDS))
    chosen = next((sector for sector in evidence if sector in stated), None)
    if chosen is None:
        return
    profile.set(
        "sector",
        DataPoint(
            value=sector_label(chosen),
            source=point.source,
            confidence=min(point.confidence, 0.8),
            provenance=point.provenance,
            note=(
                f"Stated as '{clean_text(str(point.value))}'; resolved to "
                f"{sector_label(chosen)} from the company's own slides."
            ),
        ),
    )


def _apply_rule(rule: ExtractionRule, slides: Sequence[SlideRef]) -> Optional[DataPoint]:
    """Return the first believable match for a rule, with its slide reference."""
    for pattern in rule.patterns:
        for slide in slides:
            if not slide.text:
                continue
            match = pattern.search(slide.text)
            if not match:
                continue
            raw = match.group(rule.group) if match.groups() else match.group(0)
            if raw is None:
                continue
            value = rule.parser(raw)
            if value in (None, "", []):
                continue
            if isinstance(value, str) and rule.max_length:
                value = truncate(value, rule.max_length)
            return DataPoint.extracted(value, slide.label, rule.confidence)
    return None


def _apply_sections(profile: StartupProfile, slides: Sequence[SlideRef]) -> None:
    """Assign whole slide bodies to fields based on the slide title."""
    for pattern, key, max_length in SECTION_RULES:
        if profile.point(key).is_present:
            continue
        for slide in slides:
            title = clean_text(slide.title or "")
            if not title or not pattern.search(title):
                continue
            body = clean_text(slide.text)
            if title and body.lower().startswith(title.lower()):
                body = clean_text(body[len(title):])
            if len(body) < 8:
                continue
            profile.set(
                key,
                DataPoint.extracted(truncate(body, max_length), slide.label, 0.7),
            )
            break


_BULLET_SPLIT_RE = re.compile(r"\n|\s[-*\u2022\u25aa\u25cf\u2013\u2014]\s(?=[A-Z0-9])")
_BULLET_RE = re.compile(r"^\s*(?:[-*\u2022\u25aa\u25cf\u2013\u2014>]+|\d+[.)])\s*")
# Where a person's "Name, Role" ends and the biography begins.
_BIO_SPLIT_RE = re.compile(r"\s*(?::|\s[-\u2013\u2014|]\s|[\u2013\u2014|(;])\s*")
_NAME_WORD = r"[A-Z][A-Za-z'\u2019.\-]+"
_NAME_RE = re.compile(rf"^(?:Dr\.?\s+)?{_NAME_WORD}(?:\s+{_NAME_WORD}){{1,3}}$")
_NOT_A_NAME = {
    "head", "chief", "vice", "president", "director", "manager", "team", "our",
    "the", "meet", "advisor", "advisors", "board", "founder", "co-founder",
    "leadership", "management",
}


def _looks_like_name(text: str) -> bool:
    words = text.split()
    if not _NAME_RE.match(text) or _TITLE_ROLE_RE.search(text):
        return False
    return words[0].lower().strip(".") not in _NOT_A_NAME


_CAP_WORD = r"[A-Z][a-z'\u2019\-]+\.?"
_INLINE_PERSON_RE = re.compile(
    rf"(?P<name>(?:Dr\.?\s+)?{_CAP_WORD}(?:\s+{_CAP_WORD}){{1,3}}),\s+"
    r"(?P<role>[^,:;()|\n]{2,60}?)"
    rf"(?=\s*(?:[:;|(\n]|\s[-\u2013\u2014]\s|$)|\s+(?:Dr\.?\s+)?{_CAP_WORD}\s+{_CAP_WORD},)"
)


def _inline_people(text: str) -> List[Tuple[str, str]]:
    """Every "Name, Role" pair in running text, where line breaks were lost.

    "Team Dr. Priya Raman, Co-Founder and CEO Marcus Bell, Co-Founder and CTO"
    gives two people.
    """
    people: List[Tuple[str, str]] = []
    for match in _INLINE_PERSON_RE.finditer(text):
        words = match.group("name").split()
        while words and words[0].lower().strip(".:") in _NOT_A_NAME:
            words = words[1:]
        name = " ".join(words)
        role = clean_text(match.group("role"))
        if name and _looks_like_name(name) and _TITLE_ROLE_RE.search(role):
            people.append((name, role))
    return people


def _person_from_line(line: str) -> Optional[Tuple[str, str]]:
    """Read "Name, Role: bio" (or "Name - Role", "Role Name") into (name, role)."""
    head = _BIO_SPLIT_RE.split(_BULLET_RE.sub("", line), maxsplit=1)[0]
    parts = [clean_text(part) for part in head.split(",") if clean_text(part)]
    if len(parts) >= 2 and _looks_like_name(parts[0]):
        role = ", ".join(parts[1:3])
        if _TITLE_ROLE_RE.search(role):
            return parts[0], role
    # "Dana Whitlock - CEO: ..." splits the role into the bio segment.
    segments = [clean_text(seg) for seg in _BIO_SPLIT_RE.split(_BULLET_RE.sub("", line)) if clean_text(seg)]
    if len(segments) >= 2 and _looks_like_name(segments[0]) and len(segments[1]) <= 60:
        if _TITLE_ROLE_RE.search(segments[1]):
            return segments[0], segments[1]
    # "CEO Dana Whitlock"
    match = _TITLE_ROLE_RE.match(head)
    if match:
        rest = clean_text(head[match.end():]).lstrip(",&- ").strip()
        if _looks_like_name(rest):
            return rest, clean_text(head[: match.end()])
    return None


def _extract_people(slides: Sequence[SlideRef]) -> Tuple[List[str], List[str]]:
    """Read the leadership on the deck's team slides as ("Name, Role") entries.

    Returns ``(founders, team)``: ``team`` is everyone named with a role, CEO and
    CTO included; ``founders`` only those the deck itself calls a founder.
    """
    founders: List[str] = []
    team: List[str] = []
    seen: set = set()

    def add(name: str, role: str) -> None:
        key = name.lower()
        if key in seen:
            return
        seen.add(key)
        entry = f"{name}, {role}"
        team.append(entry)
        if "founder" in role.lower():
            founders.append(entry)

    for slide in slides:
        # PDF text often flattens bullets onto one line: "Team - Dana ... - Ravi ...".
        units = _BULLET_SPLIT_RE.split(slide.text or "")
        lines = [clean_text(line) for line in units if line and clean_text(line)]
        pending_name: Optional[str] = None
        for line in lines:
            inline = _inline_people(_BULLET_RE.sub("", line))
            if len(inline) > 1 or (inline and len(line) > 110):
                for person in inline:
                    add(*person)
                pending_name = None
                continue
            person = _person_from_line(line) or (inline[0] if inline else None)
            if person:
                add(*person)
                pending_name = None
                continue
            bare = _BULLET_RE.sub("", line)
            if _looks_like_name(bare):
                pending_name = bare
                continue
            # A name on one line and the role on the next.
            if pending_name and len(line) <= 60 and _TITLE_ROLE_RE.search(line):
                add(pending_name, _BIO_SPLIT_RE.split(line, maxsplit=1)[0])
            pending_name = None
    return founders[:8], team[:12]


def _merge_people(existing: object, found: List[str]) -> Optional[List[str]]:
    """Add rule-found people a reader missed; ``None`` when nothing is new."""
    if isinstance(existing, str):
        current = [part.strip() for part in re.split(r";|\n", existing) if part.strip()]
    elif isinstance(existing, (list, tuple)):
        current = [clean_text(str(item)) for item in existing if clean_text(str(item))]
    else:
        current = []
    names = " ".join(current).lower()
    added = [entry for entry in found if entry.split(",")[0].strip().lower() not in names]
    if not added:
        return None
    ordered = added + current
    # Keep the deck's order where a reader dropped people: rule order first.
    found_order = {entry.split(",")[0].strip().lower(): i for i, entry in enumerate(found)}
    ordered.sort(key=lambda e: found_order.get(e.split(",")[0].strip().lower(), len(found)))
    return ordered


_YEAR_MONEY_RE = re.compile(
    r"\b(?:FY\s?)?(20\d{2})[A-Za-z]?\b[^\d$\n]{0,30}?\$\s?(\d[\d,]*(?:\.\d+)?\s*(?:k|m|mm|bn|b|thousand|million|billion)?)"
    r"(?P<tail>[^\n;]{0,25})",
    FLAGS,
)
_ESTIMATE_RE = re.compile(r"\b(?:est\.?|estimated?|projected?|forecast|target|plan(?:ned)?|e)\b|\(\s*e\s*\)", FLAGS)


def derive_revenue_growth(slides: Sequence[SlideRef]) -> Optional[DataPoint]:
    """Year-on-year revenue growth from two dated revenue figures on one slide.

    "FY2025 revenue $160,000; FY2026 revenue $430,000 (estimate)" gives 168.75%,
    labelled as calculated and noting when the later year is an estimate.
    """
    for slide in slides:
        text = slide.text or ""
        if not re.search(r"revenue|sales|arr\b", text, FLAGS):
            continue
        figures: Dict[int, Tuple[float, bool]] = {}
        for match in _YEAR_MONEY_RE.finditer(text):
            window = text[max(0, match.start() - 40): match.end()]
            if not re.search(r"revenue|sales|arr\b", window, FLAGS):
                continue
            amount = _money("$" + match.group(2))
            if not amount:
                continue
            year = int(match.group(1))
            if year not in figures:
                figures[year] = (amount, bool(_ESTIMATE_RE.search(match.group("tail") or "")))
        years = sorted(figures)
        for earlier, later in zip(years, years[1:]):
            if later - earlier != 1:
                continue
            (base, _), (current, estimate) = figures[earlier], figures[later]
            if base <= 0:
                continue
            growth = round((current - base) / base * 100, 2)
            note = (
                f"Calculated from {earlier} revenue (${base:,.0f}) and {later} revenue "
                f"(${current:,.0f}{', an estimate' if estimate else ''})."
            )
            point = DataPoint.calculated(growth, slide.label, 0.6 if estimate else 0.75)
            point.note = note
            return point
    return None


_FILENAME_NOISE = re.compile(
    r"\((?:[^()]*)\)"                                    # parenthesised chunks
    r"|\bv?\d+(?:\.\d+)*\b"                              # version and bare numbers
    r"|\b(?:deck|pitch|pitchdeck|slides?|investor|investors|presentation|final"
    r"|draft|copy|confidential|overview|teaser|update|round|seed|series[ _-]?[a-f]"
    r"|executive|summary|memo|onepager|one[ _-]?pager|profile|doc|document)\b"
    r"|\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec"
    r"|january|february|march|april|june|july|august|september|october"
    r"|november|december)\b",
    FLAGS,
)


def _title_looks_like_a_name(title: str) -> bool:
    """A company name is short and label-like; a tagline is neither."""
    if not title or len(title) > 45:
        return False
    if any(ch in title for ch in ":;|"):
        return False
    if len(title.split()) > 5:
        return False
    if title.lower().strip(" .:-") in _GENERIC_TITLES:
        return False
    return not title.lower().startswith(("the ", "a ", "our ", "how ", "why "))


# A heading that opens with a run of ALL-CAPS words and then drops into title
# case is almost always "<COMPANY> <descriptor>" -- e.g. "ACCUBREATH Company
# Overview & Executive Summary". Splitting on punctuation was tried and rejected:
# it happily turns the tagline "Next-Gen Ventilation: Faster, Safer" into a
# company name, which is exactly the mistake this guard exists to prevent.
_CAPS_PREFIX = re.compile(
    r"^([A-Z][A-Z0-9&.'\-]{2,}(?:\s+[A-Z][A-Z0-9&.'\-]{1,})*)\s+[A-Z][a-z]"
)


def _leading_name_segment(title: str) -> Optional[str]:
    """The all-caps company name at the head of a descriptive heading."""
    if not title:
        return None
    match = _CAPS_PREFIX.match(title)
    if not match:
        return None
    lead = clean_text(match.group(1))
    return lead if len(lead) >= 3 else None


def _guess_company_name(
    slides: Sequence[SlideRef], source: Optional[Path], metadata_title: Optional[str] = None
) -> Tuple[str, str, float]:
    """Return (name, source_label, confidence)."""
    candidate = clean_text(metadata_title or "")
    if _title_looks_like_a_name(candidate):
        return candidate, "Document metadata", 0.75

    for slide in slides[:2]:
        title = clean_text(slide.title or "")
        # The caps-prefix split runs first: "ACME ROBOTICS Company Overview" is
        # short enough to pass as a name on its own, but the name is the caps
        # part and the rest is a descriptor.
        lead = _leading_name_segment(title)
        if lead and _title_looks_like_a_name(lead):
            return lead, slide.label, 0.7
        if _title_looks_like_a_name(title):
            return title, slide.label, 0.7

    if source is not None:
        stem = re.sub(r"[_\-]+", " ", source.stem)
        stem = clean_text(_FILENAME_NOISE.sub(" ", stem))
        if stem and (stem.islower() or stem.isupper()):
            stem = stem.title()
        if stem:
            return stem, f"Filename '{source.name}'", 0.4

    # Fall back to the longest opening-slide title so the record is at least
    # identifiable, but flag the low confidence.
    for slide in slides[:2]:
        title = clean_text(slide.title or "")
        if title:
            return truncate(title, 60), slide.label, 0.3
    return "Unnamed Company", "Not determined", 0.0


def _infer_description(slides: Sequence[SlideRef], company: str) -> Optional[Tuple[str, str]]:
    """Take a tagline from the opening slides, if one reads like a tagline."""
    for slide in slides[:3]:
        for line in slide.text.splitlines()[:6]:
            candidate = clean_text(line)
            if not candidate or candidate.lower() == company.lower():
                continue
            if 20 <= len(candidate) <= 180 and not candidate.endswith(":"):
                if re.search(r"\d{3,}", candidate):
                    continue
                return candidate, slide.label
    return None


def extract_fields(profile: StartupProfile) -> StartupProfile:
    """Run every rule against the profile's slides, filling missing fields."""
    slides = profile.slides
    if not slides:
        return profile

    for rule in RULES:
        if profile.point(rule.key).is_present:
            continue
        point = _apply_rule(rule, slides)
        if point is not None:
            profile.set(rule.key, point)

    # People first, so the team slide becomes a list of names, not a text blob.
    founders, team = _extract_people(slides)
    if founders and not profile.point("founders").is_present:
        profile.set("founders", DataPoint.extracted(founders, "Team slides", 0.7))
    if team:
        current = profile.point("executive_team")
        if not current.is_present:
            profile.set("executive_team", DataPoint.extracted(team, "Team slides", 0.7))
        else:
            merged = _merge_people(current.value, team)
            if merged:
                profile.set(
                    "executive_team",
                    DataPoint(
                        value=merged,
                        source=current.source,
                        confidence=current.confidence,
                        provenance=current.provenance,
                        note="Leaders missing from the first read were added from the team slide.",
                    ),
                )

    _apply_sections(profile, slides)

    if not profile.point("revenue_growth_pct").is_present:
        growth = derive_revenue_growth(slides)
        if growth is not None:
            profile.set("revenue_growth_pct", growth)

    # -- inferred sector classification (explicitly labelled) --------------- #
    reconcile_sector(profile)
    if not profile.point("sector").is_present:
        # Team bios describe the founders' careers, not the company's market.
        blob = company_text(slides)
        sectors = normalize_sectors(blob, limit=2)
        if sectors:
            profile.set(
                "sector",
                DataPoint.inferred(
                    sector_label(sectors[0]),
                    "Inferred from deck language",
                    0.5,
                ),
            )
            # A second keyword sector is not a subsector, so none is guessed.

    # -- product / description ---------------------------------------------- #
    if not profile.point("description").is_present:
        tagline = _infer_description(slides, profile.company_name)
        if tagline:
            text, label = tagline
            profile.set("description", DataPoint.extracted(text, label, 0.55))

    # -- calculated fields --------------------------------------------------- #
    if not profile.point("revenue").is_present:
        mrr = profile.money("mrr")
        if mrr:
            profile.set(
                "revenue",
                DataPoint.calculated(mrr * 12, "MRR x 12 (calculated)", 0.8),
            )

    return profile


# --------------------------------------------------------------------------- #
# Entry points
# --------------------------------------------------------------------------- #


def parse_slides(path: str | Path) -> Tuple[List[SlideRef], List[str], str]:
    """Dispatch to the right backend and return (slides, warnings, source_type)."""
    target = Path(path)
    suffix = target.suffix.lower()
    if suffix == ".pdf":
        slides, warnings = parse_pdf(target)
        return slides, warnings, "pdf"
    if suffix in {".pptx", ".ppt"}:
        slides, warnings = parse_pptx(target)
        return slides, warnings, "pptx"
    if suffix in {".docx", ".doc"}:
        sections, warnings = parse_docx(target)
        return sections, warnings, "docx"
    raise DeckParseError(
        f"Unsupported format '{suffix}'. Supported formats: .pdf, .pptx, .docx"
    )


def _document_title(path: Path) -> Optional[str]:
    """Best-effort document metadata title; never fatal."""
    try:
        if path.suffix.lower() == ".pdf":
            import pymupdf  # type: ignore

            with pymupdf.open(path) as document:
                return clean_text((document.metadata or {}).get("title") or "") or None
        if path.suffix.lower() == ".pptx":
            from pptx import Presentation  # type: ignore

            return clean_text(Presentation(str(path)).core_properties.title or "") or None
        if path.suffix.lower() == ".docx":
            from docx import Document  # type: ignore

            return clean_text(Document(str(path)).core_properties.title or "") or None
    except Exception:  # pragma: no cover - metadata is a bonus, not a requirement
        logger.debug("Could not read document metadata from %s", path)
    return None


def parse_deck(
    path: str | Path,
    company_name: Optional[str] = None,
    run_rules: bool = True,
) -> StartupProfile:
    """Parse a deck file into a normalised :class:`StartupProfile`.

    ``run_rules=False`` returns the slides and the company-name guess without
    applying the extraction rules, so a caller can run a different reader first
    (see :mod:`investment_thesis_matcher.llm.extraction`) and then call
    :func:`extract_fields` to backfill whatever that reader left out.
    """
    target = Path(path)
    slides, warnings, source_type = parse_slides(target)

    profile = StartupProfile(
        slides=slides,
        source_file=target.name,
        source_type=source_type,
        extraction_warnings=list(warnings),
    )

    if company_name:
        profile.set("company_name", DataPoint.provided(clean_text(company_name)))
        profile.name = clean_text(company_name)
    else:
        name, source, confidence = _guess_company_name(
            slides, target, _document_title(target)
        )
        profile.name = name
        if name != "Unnamed Company":
            profile.set(
                "company_name",
                DataPoint(
                    value=name,
                    source=source,
                    confidence=confidence,
                    provenance=(
                        Provenance.EXTRACTED if confidence >= 0.6 else Provenance.INFERRED
                    ),
                ),
            )

    if run_rules:
        extract_fields(profile)
    profile.name = profile.company_name

    extracted = len(profile.present_fields())
    logger.info(
        "Parsed %s: %d slides, %d fields populated", target.name, len(slides), extracted
    )
    if run_rules and extracted < 6:
        profile.extraction_warnings.append(
            f"Only {extracted} fields could be extracted automatically; review and "
            "complete the profile manually before relying on the score."
        )
    return profile


def profile_from_manual(payload: Dict[str, object]) -> StartupProfile:
    """Build a profile from manually entered or JSON-supplied values."""
    return StartupProfile.from_dict(dict(payload))


__all__ = [
    "DeckParseError",
    "ExtractionRule",
    "RULES",
    "SECTION_RULES",
    "extract_fields",
    "parse_deck",
    "parse_slides",
    "profile_from_manual",
]
