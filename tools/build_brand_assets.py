"""Generate the TEN Capital brand mark: favicon set, SVG and PNG.

Run from the project root::

    python tools/build_brand_assets.py

The mark is three round-capped arcs forming a ring, each with a "head" dot
inside its curve — the three figures in the TEN Capital logo. Geometry lives in
:data:`GEOMETRY` so the SVG and the rasterised PNGs are generated from one set
of numbers and cannot drift apart.

Rasterising is done with Pillow at 8x and downsampled, because Pillow has no
round line caps: each arc is stroked and then capped with a circle at both ends.

**The drawn mark is a reconstruction.** If you have the original artwork, drop it
at ``static/source/logo.png`` (or pass ``--source path/to/logo.png``) and every
asset is regenerated from that file instead — no geometry involved::

    python tools/build_brand_assets.py --source ~/Downloads/ten-capital-mark.png
"""

from __future__ import annotations

import argparse
import math
from dataclasses import dataclass
from pathlib import Path
from typing import List, Tuple

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
# Streamlit serves <main-script-dir>/static, and the main script is
# investment_thesis_matcher/app.py -- so that directory is the app's public root.
STATIC = ROOT / "investment_thesis_matcher" / "static"
SOURCE = STATIC / "source" / "logo.png"

CORAL = "#EE5A4E"
AMBER = "#F3A22A"
TEAL = "#35BEBB"

# PNG sizes to emit. 16/32 are browser tabs, 48 is Windows, 180 is
# apple-touch-icon, 192/512 are the PWA/manifest sizes.
SIZES = (16, 32, 48, 64, 180, 192, 512)
ICO_SIZES = (16, 24, 32, 48, 64)
SUPERSAMPLE = 8


@dataclass(frozen=True)
class Figure:
    """One of the three figures: an arc and the head that sits inside it."""

    color: str
    arc_center_deg: float
    head_center_deg: float


# Angles are in degrees, 0 = 3 o'clock, increasing clockwise (screen space).
# The three figures sit 120 degrees apart; each head leads its arc by 50 degrees.
GEOMETRY: Tuple[Figure, ...] = (
    Figure(CORAL, arc_center_deg=195.0, head_center_deg=238.0),
    Figure(AMBER, arc_center_deg=315.0, head_center_deg=358.0),
    Figure(TEAL, arc_center_deg=75.0, head_center_deg=118.0),
)

ARC_SPAN_DEG = 112.0     # each arc's sweep; the remainder is the gap
RING_RADIUS = 0.370      # centre-line of the stroke, as a fraction of the canvas
STROKE_WIDTH = 0.120
HEAD_RADIUS = 0.083
HEAD_ORBIT = 0.188


def _polar(cx: float, cy: float, radius: float, degrees: float) -> Tuple[float, float]:
    radians = math.radians(degrees)
    return cx + radius * math.cos(radians), cy + radius * math.sin(radians)


# --------------------------------------------------------------------------- #
# SVG
# --------------------------------------------------------------------------- #


def build_svg(size: int = 100, background: str | None = None) -> str:
    """The mark as a standalone SVG document."""
    cx = cy = size / 2
    ring = RING_RADIUS * size
    stroke = STROKE_WIDTH * size
    head_r = HEAD_RADIUS * size
    orbit = HEAD_ORBIT * size

    parts: List[str] = []
    if background:
        parts.append(f'<rect width="{size}" height="{size}" rx="{size * 0.22:.2f}" fill="{background}"/>')

    for figure in GEOMETRY:
        start = figure.arc_center_deg - ARC_SPAN_DEG / 2
        end = figure.arc_center_deg + ARC_SPAN_DEG / 2
        x1, y1 = _polar(cx, cy, ring, start)
        x2, y2 = _polar(cx, cy, ring, end)
        large = 1 if ARC_SPAN_DEG > 180 else 0
        parts.append(
            f'<path d="M {x1:.3f} {y1:.3f} A {ring:.3f} {ring:.3f} 0 {large} 1 '
            f'{x2:.3f} {y2:.3f}" fill="none" stroke="{figure.color}" '
            f'stroke-width="{stroke:.3f}" stroke-linecap="round"/>'
        )

    for figure in GEOMETRY:
        hx, hy = _polar(cx, cy, orbit, figure.head_center_deg)
        parts.append(
            f'<circle cx="{hx:.3f}" cy="{hy:.3f}" r="{head_r:.3f}" fill="{figure.color}"/>'
        )

    body = "\n  ".join(parts)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {size} {size}" '
        f'width="{size}" height="{size}" role="img" aria-label="TEN Capital Network">\n'
        f"  {body}\n</svg>\n"
    )


def build_inline_svg() -> str:
    """The mark for embedding in HTML, sized by CSS rather than attributes."""
    svg = build_svg(100)
    return svg.replace(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100" '
        'width="100" height="100" role="img"',
        '<svg class="tc-mark" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100" '
        'role="img"',
    )


# --------------------------------------------------------------------------- #
# Raster
# --------------------------------------------------------------------------- #


def _draw(size: int, padding: float = 0.0) -> Image.Image:
    """Render the mark at ``size`` px with anti-aliasing via supersampling."""
    big = size * SUPERSAMPLE
    image = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)

    scale = 1.0 - 2 * padding
    cx = cy = big / 2
    ring = RING_RADIUS * big * scale
    stroke = STROKE_WIDTH * big * scale
    head_r = HEAD_RADIUS * big * scale
    orbit = HEAD_ORBIT * big * scale

    for figure in GEOMETRY:
        start = figure.arc_center_deg - ARC_SPAN_DEG / 2
        end = figure.arc_center_deg + ARC_SPAN_DEG / 2
        box = (cx - ring, cy - ring, cx + ring, cy + ring)
        draw.arc(box, start=start, end=end, fill=figure.color, width=int(round(stroke)))
        # Pillow has no round line caps, so cap each end with a disc.
        for angle in (start, end):
            ex, ey = _polar(cx, cy, ring, angle)
            radius = stroke / 2
            draw.ellipse(
                (ex - radius, ey - radius, ex + radius, ey + radius), fill=figure.color
            )

    for figure in GEOMETRY:
        hx, hy = _polar(cx, cy, orbit, figure.head_center_deg)
        draw.ellipse(
            (hx - head_r, hy - head_r, hx + head_r, hy + head_r), fill=figure.color
        )

    return image.resize((size, size), Image.LANCZOS)


def _load_master(source: Path | None) -> Tuple[Image.Image, bool]:
    """The 1024px master: the supplied artwork if there is any, else the drawing."""
    candidate = source or (SOURCE if SOURCE.exists() else None)
    if candidate is None:
        return _draw(1024), False
    if not candidate.exists():
        raise SystemExit(f"Source image not found: {candidate}")

    image = Image.open(candidate).convert("RGBA")
    # Square it on a transparent canvas so a non-square export is not distorted.
    side = max(image.size)
    canvas = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    canvas.paste(image, ((side - image.width) // 2, (side - image.height) // 2), image)
    return canvas.resize((1024, 1024), Image.LANCZOS), True


def build(source: Path | None = None) -> List[Path]:
    """Write every asset and return the paths written."""
    STATIC.mkdir(parents=True, exist_ok=True)
    written: List[Path] = []

    master, from_artwork = _load_master(source)
    for size in SIZES:
        # Small sizes get a touch of padding so the ring does not clip. Supplied
        # artwork is downsampled as-is; only the drawn mark can be re-rendered.
        padding = 0.02 if (size <= 32 and not from_artwork) else 0.0
        image = _draw(size, padding=padding) if padding else master.resize(
            (size, size), Image.LANCZOS
        )
        target = STATIC / f"favicon-{size}.png"
        image.save(target, "PNG")
        written.append(target)

    primary = STATIC / "favicon.png"
    master.resize((512, 512), Image.LANCZOS).save(primary, "PNG")
    written.append(primary)

    ico = STATIC / "favicon.ico"
    master.save(ico, format="ICO", sizes=[(s, s) for s in ICO_SIZES])
    written.append(ico)

    if not from_artwork:
        # An SVG can only be emitted for the drawn mark; supplied raster artwork
        # has no vector form to derive.
        svg = STATIC / "favicon.svg"
        svg.write_text(build_svg(100), encoding="utf-8")
        written.append(svg)

    return written


def main() -> None:
    parser = argparse.ArgumentParser(description="Build the TEN Capital brand assets")
    parser.add_argument(
        "--source",
        type=Path,
        default=None,
        help=f"Original artwork to use instead of the drawn mark (default: {SOURCE})",
    )
    args = parser.parse_args()
    for path in build(args.source):
        print(f"{path.relative_to(ROOT)}  ({path.stat().st_size:,} bytes)")


if __name__ == "__main__":
    main()
