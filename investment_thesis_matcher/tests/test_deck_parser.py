"""Tests for deck ingestion and field extraction.

Synthetic decks are generated at test time (a PDF via reportlab and a PPTX via
python-pptx) so the suite has no binary fixtures to keep in sync.
"""

from __future__ import annotations

from pathlib import Path
from typing import List

import pytest

from investment_thesis_matcher.models.startup import Provenance, SlideRef, StartupProfile
from investment_thesis_matcher.parsers.deck_parser import (
    DeckParseError,
    extract_fields,
    parse_deck,
)

SLIDES: List[List[str]] = [
    ["Northwind Diagnostics", "Earlier answers for critical care teams"],
    [
        "The Problem",
        "Sepsis kills 270,000 Americans a year and costs hospitals $62B annually.",
    ],
    [
        "Traction",
        "$1.4M ARR growing 140% year-over-year",
        "11 paying customers across 4 states",
        "Gross margin 78% and net revenue retention 118%",
        "3 active pilots with integrated delivery networks",
    ],
    [
        "Market",
        "TAM $9.2B for clinical decision support",
        "SAM $2.4B in US acute care",
        "SOM $410M serviceable obtainable market",
        "Market growing at a 17% CAGR through 2031",
    ],
    [
        "Technology",
        "Patent portfolio covering temporal feature encoding",
        "3 issued patents and 2 pending",
        "FDA Breakthrough Device Designation granted",
        "Proprietary dataset of 3.1 million ICU patient-hours",
    ],
    [
        "Team",
        "Dr. Priya Raman, Co-Founder and CEO",
        "Marcus Bell, Co-Founder and CTO",
        "Alicia Gomez, VP of Commercial",
    ],
    [
        "The Ask",
        "We are raising $4.5M in a Seed round",
        "$1.6M already committed",
        "Pre-money valuation $18M",
        "Minimum investment $250,000",
        "Security: Series Seed Preferred",
        "Expected closing November 2026",
    ],
    [
        "Use of Funds",
        "45% clinical AI engineering, 25% commercial team, 18% regulatory affairs",
    ],
    [
        "Exit",
        "Potential acquirers: Philips, GE HealthCare, Oracle Health",
        "Comparable: acquired by Bain Capital for $1.05B",
        "Exit in 6 years",
    ],
    ["Company", "Headquartered in Austin, TX", "Founded 2022", "www.northwinddx.com"],
]


@pytest.fixture(scope="module")
def pdf_deck(tmp_path_factory) -> Path:
    from reportlab.pdfgen import canvas

    target = tmp_path_factory.mktemp("decks") / "Northwind Deck v1.2 (final).pdf"
    pdf = canvas.Canvas(str(target), pagesize=(612, 792))
    for lines in SLIDES:
        pdf.setFont("Helvetica-Bold", 24)
        pdf.drawString(48, 720, lines[0])
        pdf.setFont("Helvetica", 13)
        y = 670
        for line in lines[1:]:
            pdf.drawString(48, y, line)
            y -= 24
        pdf.showPage()
    pdf.save()
    return target


@pytest.fixture(scope="module")
def pptx_deck(tmp_path_factory) -> Path:
    from pptx import Presentation
    from pptx.util import Inches, Pt

    target = tmp_path_factory.mktemp("decks") / "Northwind.pptx"
    presentation = Presentation()
    blank = presentation.slide_layouts[5]
    for lines in SLIDES:
        slide = presentation.slides.add_slide(blank)
        slide.shapes.title.text = lines[0]
        box = slide.shapes.add_textbox(Inches(0.6), Inches(1.6), Inches(8.5), Inches(4.5))
        frame = box.text_frame
        frame.text = lines[1] if len(lines) > 1 else ""
        for line in lines[2:]:
            paragraph = frame.add_paragraph()
            paragraph.text = line
            paragraph.font.size = Pt(14)
    presentation.save(str(target))
    return target


class TestPdfExtraction:
    def test_reads_every_page(self, pdf_deck):
        profile = parse_deck(pdf_deck)
        assert len(profile.slides) == len(SLIDES)
        assert profile.slides[0].label == "Page 1"

    def test_company_name_prefers_the_title_slide(self, pdf_deck):
        assert parse_deck(pdf_deck).company_name == "Northwind Diagnostics"

    def test_manual_company_name_wins(self, pdf_deck):
        profile = parse_deck(pdf_deck, company_name="Northwind Diagnostics, Inc.")
        assert profile.company_name == "Northwind Diagnostics, Inc."

    @pytest.mark.parametrize(
        "key,expected",
        [
            ("raise_amount", 4_500_000),
            ("amount_committed", 1_600_000),
            ("valuation", 18_000_000),
            ("minimum_investment", 250_000),
            ("arr", 1_400_000),
            ("tam", 9_200_000_000),
            ("sam", 2_400_000_000),
            ("som", 410_000_000),
            ("comparable_exit_value", 1_050_000_000),
        ],
    )
    def test_money_fields(self, pdf_deck, key, expected):
        assert parse_deck(pdf_deck).money(key) == pytest.approx(expected)

    @pytest.mark.parametrize(
        "key,expected",
        [("gross_margin_pct", 78.0), ("retention_pct", 118.0), ("revenue_growth_pct", 140.0)],
    )
    def test_percentage_fields(self, pdf_deck, key, expected):
        assert parse_deck(pdf_deck).percent(key) == pytest.approx(expected)

    def test_counts_and_text_fields(self, pdf_deck):
        profile = parse_deck(pdf_deck)
        assert profile.number("customer_count") == 11
        assert profile.normalized_stage == "seed"
        assert "Austin" in str(profile.get("headquarters"))
        assert profile.year("founding_year") == 2022
        assert "patent" in str(profile.get("patents")).lower()
        assert "FDA" in str(profile.get("regulatory_status"))
        assert profile.number("exit_horizon_years") == 6

    def test_people_are_split_into_founders_and_executives(self, pdf_deck):
        profile = parse_deck(pdf_deck)
        founders = profile.get("founders") or []
        assert any("Raman" in person for person in founders)
        assert all("founder" in person.lower() for person in founders)

    def test_section_slides_populate_their_field(self, pdf_deck):
        assert "clinical AI engineering" in str(parse_deck(pdf_deck).get("use_of_funds"))

    def test_every_value_records_its_source(self, pdf_deck):
        profile = parse_deck(pdf_deck)
        for key in profile.present_fields():
            point = profile.point(key)
            assert point.source, f"{key} has no source reference"
            assert point.provenance is not Provenance.MISSING

    def test_sector_is_inferred_and_labelled_as_such(self, pdf_deck):
        point = parse_deck(pdf_deck).point("sector")
        assert point.provenance is Provenance.INFERRED
        assert point.confidence < 0.7

    def test_absent_fields_stay_missing(self, pdf_deck):
        """Nothing is invented: fields with no evidence must not be populated."""
        profile = parse_deck(pdf_deck)
        assert not profile.point("mrr").is_present
        assert not profile.point("customer_concentration").is_present


class TestPptxExtraction:
    def test_reads_every_slide(self, pptx_deck):
        profile = parse_deck(pptx_deck)
        assert len(profile.slides) == len(SLIDES)
        assert profile.slides[0].label == "Slide 1"

    def test_extracts_the_same_core_numbers_as_the_pdf(self, pptx_deck):
        profile = parse_deck(pptx_deck)
        assert profile.money("raise_amount") == pytest.approx(4_500_000)
        assert profile.money("tam") == pytest.approx(9_200_000_000)
        assert profile.normalized_stage == "seed"


class TestGuards:
    def test_unsupported_format_raises(self, tmp_path):
        target = tmp_path / "notes.txt"
        target.write_text("hello", encoding="utf-8")
        with pytest.raises(DeckParseError):
            parse_deck(target)

    def test_legacy_ppt_is_rejected_with_guidance(self, tmp_path):
        target = tmp_path / "old.ppt"
        target.write_bytes(b"\xd0\xcf\x11\xe0")
        with pytest.raises(DeckParseError, match="pptx"):
            parse_deck(target)

    def test_bare_numbers_are_not_treated_as_money(self):
        """Regression: a financial table used to leak into the revenue field."""
        profile = StartupProfile(
            slides=[
                SlideRef(
                    index=1,
                    label="Page 1",
                    text="Revenue - 2,430 10,620 69,890 in $000s",
                )
            ]
        )
        extract_fields(profile)
        assert not profile.point("revenue").is_present

    def test_currency_marked_numbers_are_extracted(self):
        profile = StartupProfile(
            slides=[SlideRef(index=1, label="Page 1", text="Total revenue: $2.4M in 2026")]
        )
        extract_fields(profile)
        assert profile.money("revenue") == pytest.approx(2_400_000)
