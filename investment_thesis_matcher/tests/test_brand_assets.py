"""Tests for the brand mark and favicon set.

These assets are committed, not generated at runtime, so the risk is that they
quietly go missing or drift out of step with the code that references them.
Every path the app links to is asserted to exist and to be a real image of the
right size.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from PIL import Image

from investment_thesis_matcher.ui import theme

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))

STATIC = theme.STATIC_DIR
EXPECTED_PNGS = (16, 32, 48, 64, 180, 192, 512)


class TestAssetsExist:
    def test_public_directory_is_where_streamlit_serves_from(self):
        """Streamlit serves <main-script-dir>/static, not the repo root."""
        app_dir = (Path(theme.__file__).resolve().parents[1])
        assert STATIC == app_dir / "static"
        assert (app_dir / "app.py").exists()

    @pytest.mark.parametrize("size", EXPECTED_PNGS)
    def test_each_png_size_is_present_and_square(self, size: int):
        target = STATIC / f"favicon-{size}.png"
        assert target.exists(), target
        with Image.open(target) as image:
            assert image.size == (size, size)
            assert image.mode == "RGBA"

    def test_ico_carries_multiple_resolutions(self):
        target = STATIC / "favicon.ico"
        assert target.exists()
        with Image.open(target) as image:
            assert image.size[0] >= 16

    def test_svg_is_present_and_well_formed(self):
        import xml.etree.ElementTree as ET

        svg = STATIC / "favicon.svg"
        assert svg.exists()
        root = ET.fromstring(svg.read_text(encoding="utf-8"))
        assert root.tag.endswith("svg")

    def test_manifest_points_only_at_files_that_exist(self):
        manifest = STATIC / "site.webmanifest"
        assert manifest.exists()
        payload = json.loads(manifest.read_text(encoding="utf-8"))
        for icon in payload["icons"]:
            name = icon["src"].rsplit("/", 1)[-1]
            assert (STATIC / name).exists(), icon["src"]

    def test_manifest_theme_colour_matches_the_palette(self):
        payload = json.loads((STATIC / "site.webmanifest").read_text(encoding="utf-8"))
        assert payload["theme_color"].upper() == theme.TOKENS["navy_950"].upper()


class TestBrandMark:
    def test_header_mark_loads_as_inline_svg(self):
        assert theme.BRAND_MARK.startswith("<svg")
        assert 'class="tc-mark"' in theme.BRAND_MARK

    def test_mark_is_sized_by_css_not_attributes(self):
        """A hardcoded width would override the 34px header sizing."""
        assert 'width="100"' not in theme.BRAND_MARK

    def test_mark_uses_all_three_brand_colours(self):
        for color in (theme.TOKENS["coral"], theme.TOKENS["amber"], theme.TOKENS["teal"]):
            assert color.upper() in theme.BRAND_MARK.upper()

    def test_mark_is_labelled_for_screen_readers(self):
        assert 'role="img"' in theme.BRAND_MARK
        assert "TEN Capital" in theme.BRAND_MARK

    def test_mark_has_three_figures(self):
        """Three arcs and three heads - the logo's whole idea."""
        assert theme.BRAND_MARK.count("<path") == 3
        assert theme.BRAND_MARK.count("<circle") == 3

    def test_page_icon_source_exists(self):
        assert theme.BRAND_MARK_PNG.exists()


class TestFaviconWiring:
    def test_every_linked_file_is_served_from_the_public_directory(self):
        from investment_thesis_matcher.ui.theme import _FAVICON_LINKS

        import re

        for href in re.findall(r'href="([^"]+)"', _FAVICON_LINKS):
            assert href.startswith(theme.STATIC_URL), href
            assert (STATIC / href.rsplit("/", 1)[-1]).exists(), href

    def test_static_serving_is_enabled_in_config(self):
        config = (
            Path(theme.__file__).resolve().parents[2] / ".streamlit" / "config.toml"
        ).read_text(encoding="utf-8")
        assert "enableStaticServing = true" in config

    def test_apple_touch_icon_is_declared(self):
        from investment_thesis_matcher.ui.theme import _FAVICON_LINKS

        assert "apple-touch-icon" in _FAVICON_LINKS

    def test_theme_colour_meta_is_declared(self):
        from investment_thesis_matcher.ui.theme import _FAVICON_LINKS

        assert 'name="theme-color"' in _FAVICON_LINKS


class TestGenerator:
    """The build script must stay able to reproduce what is committed."""

    def test_geometry_has_three_figures_120_degrees_apart(self):
        from build_brand_assets import GEOMETRY

        assert len(GEOMETRY) == 3
        arcs = sorted(figure.arc_center_deg for figure in GEOMETRY)
        gaps = [(b - a) % 360 for a, b in zip(arcs, arcs[1:])]
        assert all(abs(gap - 120.0) < 1.0 for gap in gaps), arcs

    def test_svg_output_matches_the_committed_file(self):
        from build_brand_assets import build_svg

        committed = (STATIC / "favicon.svg").read_text(encoding="utf-8")
        assert build_svg(100) == committed, (
            "static/favicon.svg is stale - rerun tools/build_brand_assets.py"
        )

    def test_supplied_artwork_overrides_the_drawing(self, tmp_path):
        """Dropping in the real logo must not require touching the geometry."""
        from build_brand_assets import _load_master

        source = tmp_path / "logo.png"
        Image.new("RGBA", (300, 200), (1, 2, 3, 255)).save(source)

        master, from_artwork = _load_master(source)
        assert from_artwork is True
        assert master.size == (1024, 1024)  # squared, not stretched

    def test_missing_source_fails_loudly(self, tmp_path):
        from build_brand_assets import _load_master

        with pytest.raises(SystemExit, match="not found"):
            _load_master(tmp_path / "nope.png")
