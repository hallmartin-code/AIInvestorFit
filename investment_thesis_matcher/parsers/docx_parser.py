"""Word document parsing.

Executive summaries and one-pagers arrive as ``.docx`` at least as often as
decks arrive as ``.pptx``. A Word file has no slides or pages to cite, so this
parser reconstructs *sections* and cites those instead — the citation contract
the rest of the pipeline depends on is preserved, just with a different unit.

Sections are cut at headings. Real ``Heading`` styles are used when the author
applied them; when they did not (which is the common case for documents exported
from other tools), a fully-bold short paragraph is treated as a heading, which is
what such documents use visually anyway.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import List, Optional, Tuple

from ..models.startup import SlideRef
from ..utils.normalization import clean_text
from .pdf_parser import DeckParseError

logger = logging.getLogger(__name__)

# A fully-bold paragraph no longer than this reads as a heading.
PSEUDO_HEADING_MAX_CHARS = 60
# Sections longer than this are split so a citation stays specific enough to check.
MAX_SECTION_CHARS = 2500


def _looks_like_heading(paragraph) -> bool:
    text = clean_text(paragraph.text)
    if not text:
        return False
    try:
        style = (paragraph.style.name or "").lower()
    except Exception:  # pragma: no cover - defensive
        style = ""
    if style.startswith("heading") or style in {"title", "subtitle"}:
        return True
    if len(text) > PSEUDO_HEADING_MAX_CHARS:
        return False
    runs = [run for run in paragraph.runs if run.text and run.text.strip()]
    if not runs:
        return False
    # run.bold is True (explicitly bold), False (explicitly not) or None
    # (inherit). A heading is bold somewhere and un-bolded nowhere.
    weights = [run.bold for run in runs]
    return any(weight is True for weight in weights) and not any(
        weight is False for weight in weights
    )


def _table_text(table) -> str:
    lines: List[str] = []
    for row in table.rows:
        cells = [clean_text(cell.text) for cell in row.cells]
        cells = [cell for cell in cells if cell]
        if cells:
            # De-duplicate merged cells repeated across a row.
            deduped: List[str] = []
            for cell in cells:
                if not deduped or deduped[-1] != cell:
                    deduped.append(cell)
            lines.append(" | ".join(deduped))
    return "\n".join(lines)


def _iter_blocks(document):
    """Yield ('paragraph', p) and ('table', t) in true document order."""
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    body = document.element.body
    for child in body.iterchildren():
        tag = child.tag.split("}")[-1]
        if tag == "p":
            yield "paragraph", Paragraph(child, document)
        elif tag == "tbl":
            yield "table", Table(child, document)


def parse_docx(path: str | Path) -> Tuple[List[SlideRef], List[str]]:
    """Return (sections, warnings) for a Word document."""
    target = Path(path)
    warnings: List[str] = []

    if target.suffix.lower() == ".doc":
        raise DeckParseError(
            "Legacy .doc files cannot be parsed directly. Re-save the document as "
            ".docx or export it to PDF, then upload again."
        )

    try:
        from docx import Document
    except ImportError as exc:  # pragma: no cover - dependency guard
        raise DeckParseError(
            "python-docx is not installed; run 'pip install python-docx'."
        ) from exc

    try:
        document = Document(str(target))
    except Exception as exc:
        raise DeckParseError(f"Could not read Word file '{target.name}': {exc}") from exc

    sections: List[SlideRef] = []
    title: Optional[str] = None
    buffer: List[str] = []

    def flush() -> None:
        nonlocal title, buffer
        body = clean_text("\n".join(part for part in buffer if part))
        if not body and not title:
            buffer = []
            return
        index = len(sections) + 1
        heading = title or f"Section {index}"
        text = f"{title}\n{body}" if title else body
        sections.append(
            SlideRef(index=index, label=f"Section {index}", text=text, title=heading)
        )
        title, buffer = None, []

    for kind, block in _iter_blocks(document):
        if kind == "paragraph":
            text = clean_text(block.text)
            if not text:
                continue
            if _looks_like_heading(block):
                flush()
                title = text
                continue
            buffer.append(text)
            if sum(len(part) for part in buffer) > MAX_SECTION_CHARS:
                carried = title
                flush()
                title = f"{carried} (continued)" if carried else None
        else:
            table = _table_text(block)
            if table:
                buffer.append(table)
    flush()

    if not sections:
        warnings.append(
            "No text could be extracted from this document; it may be empty or "
            "image-only. Fields will need to be entered manually."
        )
    elif len(sections) == 1 and not sections[0].title:
        warnings.append(
            "The document has no headings, so the whole file is cited as one "
            "section. Citations will be less specific than for a deck."
        )

    logger.info("Parsed %s: %d sections", target.name, len(sections))
    return sections, warnings


__all__ = ["MAX_SECTION_CHARS", "PSEUDO_HEADING_MAX_CHARS", "parse_docx"]
