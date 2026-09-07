"""Tests for Word document ingestion.

Word files have no slides or pages, so the parser reconstructs sections and
cites those. These tests pin that contract: sections are cut at real headings
and at the bold-short-paragraph headings that documents actually use, tables
survive, and every section carries a citable label.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from investment_thesis_matcher.parsers.deck_parser import DeckParseError, parse_deck
from investment_thesis_matcher.parsers.docx_parser import parse_docx
from investment_thesis_matcher.utils.validation import (
    SUPPORTED_DECK_SUFFIXES,
    validate_deck_path,
)


def _build(tmp_path: Path, name: str = "Acme Exec Summary.docx") -> Path:
    from docx import Document

    document = Document()

    # A bold short paragraph, which is how most real documents mark a heading.
    heading = document.add_paragraph()
    run = heading.add_run("ACME ROBOTICS")
    run.bold = True
    second = heading.add_run("   Company Overview")
    second.bold = True

    document.add_paragraph(
        "Autonomous mobile robots for warehouse picking, sold to third-party "
        "logistics operators."
    )

    products = document.add_paragraph()
    products.add_run("Products & Platform").bold = True
    document.add_paragraph("We are raising $4.5M in a Seed round at a $18M pre-money valuation.")
    document.add_paragraph("Headquartered in Austin, TX. Founded 2022.")

    metrics = document.add_paragraph()
    metrics.add_run("Traction").bold = True
    table = document.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "ARR"
    table.cell(0, 1).text = "$1.4M"
    table.cell(1, 0).text = "Gross margin"
    table.cell(1, 1).text = "78%"

    target = tmp_path / name
    document.save(str(target))
    return target


@pytest.fixture()
def document(tmp_path: Path) -> Path:
    return _build(tmp_path)


class TestSectioning:
    def test_cuts_a_section_at_each_heading(self, document):
        sections, _ = parse_docx(document)
        assert [s.title for s in sections] == [
            "ACME ROBOTICS Company Overview",
            "Products & Platform",
            "Traction",
        ]

    def test_every_section_has_a_citable_label(self, document):
        sections, _ = parse_docx(document)
        assert [s.label for s in sections] == ["Section 1", "Section 2", "Section 3"]

    def test_heading_text_is_kept_in_the_body_so_quotes_verify(self, document):
        sections, _ = parse_docx(document)
        assert "Products & Platform" in sections[1].text

    def test_tables_are_flattened_into_their_section(self, document):
        sections, _ = parse_docx(document)
        traction = sections[-1].text
        assert "ARR" in traction and "$1.4M" in traction
        assert "78%" in traction

    def test_a_long_run_of_prose_is_split_rather_than_left_unciteable(self, tmp_path):
        from docx import Document

        document = Document()
        head = document.add_paragraph()
        head.add_run("Overview").bold = True
        for _ in range(12):
            document.add_paragraph("word " * 60)
        target = tmp_path / "long.docx"
        document.save(str(target))

        sections, _ = parse_docx(target)
        assert len(sections) > 1
        assert any("continued" in (s.title or "") for s in sections)

    def test_empty_document_warns_rather_than_raising(self, tmp_path):
        from docx import Document

        target = tmp_path / "empty.docx"
        Document().save(str(target))
        sections, warnings = parse_docx(target)
        assert sections == []
        assert any("No text" in warning for warning in warnings)


class TestExtraction:
    def test_fields_are_extracted_with_section_citations(self, document):
        profile = parse_deck(document)
        assert profile.money("raise_amount") == pytest.approx(4_500_000)
        assert profile.point("raise_amount").source.startswith("Section")

    def test_company_name_is_split_from_the_descriptor(self, document):
        """'ACME ROBOTICS Company Overview' is a heading, not a company name."""
        assert parse_deck(document).company_name == "ACME ROBOTICS"

    def test_source_type_is_recorded(self, document):
        assert parse_deck(document).source_type == "docx"

    def test_manual_company_name_still_wins(self, document):
        assert parse_deck(document, company_name="Acme Robotics, Inc.").company_name == (
            "Acme Robotics, Inc."
        )


class TestGuards:
    def test_docx_is_an_accepted_upload(self, document):
        assert ".docx" in SUPPORTED_DECK_SUFFIXES
        assert validate_deck_path(document).ok

    def test_legacy_doc_is_rejected_with_guidance(self, tmp_path):
        target = tmp_path / "old.doc"
        target.write_bytes(b"\xd0\xcf\x11\xe0")
        with pytest.raises(DeckParseError, match="docx"):
            parse_deck(target)

    def test_a_corrupt_docx_raises_a_readable_error(self, tmp_path):
        target = tmp_path / "broken.docx"
        target.write_bytes(b"not a zip archive")
        with pytest.raises(DeckParseError, match="Could not read"):
            parse_deck(target)
