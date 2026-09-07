"""Deck parsing: PDF, PowerPoint and manual/JSON input."""

from .deck_parser import (
    DeckParseError,
    extract_fields,
    parse_deck,
    parse_slides,
    profile_from_manual,
)
from .docx_parser import parse_docx
from .pdf_parser import parse_pdf
from .pptx_parser import parse_pptx

__all__ = [
    "DeckParseError",
    "extract_fields",
    "parse_deck",
    "parse_docx",
    "parse_pdf",
    "parse_pptx",
    "parse_slides",
    "profile_from_manual",
]
