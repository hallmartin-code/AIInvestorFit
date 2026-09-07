"""PDF deck parsing.

Uses PyMuPDF when available (fast, reliable text extraction with font metrics
for title detection) and falls back to pdfplumber. Output is always a list of
:class:`SlideRef`, one per page, so downstream extraction can cite "Page 7".
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import List, Optional, Tuple

from ..models.startup import SlideRef
from ..utils.normalization import clean_text

logger = logging.getLogger(__name__)


class DeckParseError(RuntimeError):
    """Raised when a deck cannot be read at all."""


def _import_pymupdf():
    try:
        import pymupdf  # type: ignore

        return pymupdf
    except ImportError:
        try:
            import fitz  # type: ignore

            return fitz
        except ImportError:
            return None


def _page_title_from_blocks(page) -> Optional[str]:
    """Pick the largest-font line on the page as its title."""
    try:
        data = page.get_text("dict")
    except Exception:  # pragma: no cover - defensive
        return None
    best_size = 0.0
    best_text = ""
    for block in data.get("blocks", []):
        for line in block.get("lines", []):
            text_parts = []
            size = 0.0
            for span in line.get("spans", []):
                text_parts.append(span.get("text", ""))
                size = max(size, float(span.get("size", 0)))
            text = clean_text(" ".join(text_parts))
            if not text or len(text) > 120:
                continue
            if size > best_size:
                best_size, best_text = size, text
    return best_text or None


def _first_line_title(text: str) -> Optional[str]:
    for line in text.splitlines():
        candidate = clean_text(line)
        if candidate and len(candidate) <= 120:
            return candidate
    return None


def parse_pdf(path: str | Path) -> Tuple[List[SlideRef], List[str]]:
    """Return (pages, warnings) for a PDF deck."""
    target = Path(path)
    warnings: List[str] = []
    pymupdf = _import_pymupdf()

    if pymupdf is not None:
        try:
            pages: List[SlideRef] = []
            with pymupdf.open(target) as document:
                for index, page in enumerate(document, start=1):
                    text = page.get_text("text") or ""
                    pages.append(
                        SlideRef(
                            index=index,
                            label=f"Page {index}",
                            text=clean_text(text.replace("\r", "\n")),
                            title=_page_title_from_blocks(page) or _first_line_title(text),
                        )
                    )
            if any(page.text for page in pages):
                return pages, warnings
            warnings.append(
                "PyMuPDF found no extractable text; the deck may be image-only. "
                "Falling back to pdfplumber."
            )
        except Exception as exc:
            logger.warning("PyMuPDF failed on %s: %s", target, exc)
            warnings.append(f"PyMuPDF could not read the file ({exc}); trying pdfplumber.")

    try:
        import pdfplumber  # type: ignore
    except ImportError as exc:
        raise DeckParseError(
            "No PDF backend available. Install pymupdf or pdfplumber."
        ) from exc

    try:
        pages = []
        with pdfplumber.open(str(target)) as document:
            for index, page in enumerate(document.pages, start=1):
                text = page.extract_text() or ""
                pages.append(
                    SlideRef(
                        index=index,
                        label=f"Page {index}",
                        text=clean_text(text),
                        title=_first_line_title(text),
                    )
                )
    except Exception as exc:
        raise DeckParseError(f"Could not read PDF '{target.name}': {exc}") from exc

    if not any(page.text for page in pages):
        warnings.append(
            "No text could be extracted from this PDF. It is likely a scanned or "
            "image-only deck; fields will need to be entered manually."
        )
    return pages, warnings


__all__ = ["DeckParseError", "parse_pdf"]
