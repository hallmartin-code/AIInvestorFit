"""PowerPoint deck parsing.

python-pptx reads the Open XML ``.pptx`` format. Legacy binary ``.ppt`` files
cannot be read by any pure-Python library, so they are rejected with an
actionable message rather than silently producing an empty profile.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import List, Optional, Tuple

from ..models.startup import SlideRef
from ..utils.normalization import clean_text
from .pdf_parser import DeckParseError

logger = logging.getLogger(__name__)


def _shape_text(shape) -> str:
    """Recursively collect text from a shape, including tables and groups."""
    parts: List[str] = []
    try:
        if shape.shape_type is not None and getattr(shape, "shapes", None) is not None:
            for child in shape.shapes:  # grouped shapes
                parts.append(_shape_text(child))
    except Exception:  # pragma: no cover - python-pptx quirk on some shapes
        pass
    if getattr(shape, "has_text_frame", False):
        for paragraph in shape.text_frame.paragraphs:
            line = "".join(run.text for run in paragraph.runs)
            if line.strip():
                parts.append(line)
    if getattr(shape, "has_table", False):
        for row in shape.table.rows:
            cells = [cell.text for cell in row.cells if cell.text and cell.text.strip()]
            if cells:
                parts.append(" | ".join(cells))
    return "\n".join(part for part in parts if part)


def _slide_title(slide) -> Optional[str]:
    try:
        if slide.shapes.title is not None and slide.shapes.title.text.strip():
            return clean_text(slide.shapes.title.text)
    except Exception:  # pragma: no cover
        pass
    for shape in slide.shapes:
        if getattr(shape, "has_text_frame", False):
            text = clean_text(shape.text_frame.text)
            if text:
                return text.splitlines()[0][:120] if text else None
    return None


def parse_pptx(path: str | Path) -> Tuple[List[SlideRef], List[str]]:
    """Return (slides, warnings) for a PowerPoint deck."""
    target = Path(path)
    warnings: List[str] = []

    if target.suffix.lower() == ".ppt":
        raise DeckParseError(
            "Legacy .ppt files cannot be parsed directly. Re-save the deck as .pptx "
            "or export it to PDF, then upload again."
        )

    try:
        from pptx import Presentation  # type: ignore
    except ImportError as exc:
        raise DeckParseError(
            "python-pptx is not installed; run 'pip install python-pptx'."
        ) from exc

    try:
        presentation = Presentation(str(target))
    except Exception as exc:
        raise DeckParseError(f"Could not read PowerPoint file '{target.name}': {exc}") from exc

    slides: List[SlideRef] = []
    for index, slide in enumerate(presentation.slides, start=1):
        chunks = [_shape_text(shape) for shape in slide.shapes]
        notes = ""
        try:
            if slide.has_notes_slide and slide.notes_slide.notes_text_frame is not None:
                notes = slide.notes_slide.notes_text_frame.text or ""
        except Exception:  # pragma: no cover
            notes = ""
        text = clean_text("\n".join([chunk for chunk in chunks if chunk] + [notes]))
        slides.append(
            SlideRef(
                index=index,
                label=f"Slide {index}",
                text=text,
                title=_slide_title(slide),
            )
        )

    if not any(slide.text for slide in slides):
        warnings.append(
            "No text could be extracted from this presentation; content may be entirely "
            "images. Fields will need to be entered manually."
        )
    return slides, warnings


__all__ = ["parse_pptx"]
