"""Streamlit entry point.

Run with::

    streamlit run investment_thesis_matcher/app.py

A thin router over two surfaces: the branded one-click analyzer that most people
use, and the seven-tab console behind it for mandate setup, portfolio input and
batch work. Everything analytical lives in the engine, not here.
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path

# Streamlit's script runner puts *this file's* directory on sys.path, not the
# working directory, so `streamlit run investment_thesis_matcher/app.py` cannot
# import the package that contains it. Put the repo root on the path before any
# package import. Self-locating, so it holds under `streamlit run`,
# `python -m streamlit run`, and from any working directory.
_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

import streamlit as st  # noqa: E402
from PIL import Image  # noqa: E402

from investment_thesis_matcher.config import CONFIG, configure_logging  # noqa: E402
from investment_thesis_matcher.ui import analyze, console, theme  # noqa: E402

configure_logging()
logger = logging.getLogger(__name__)

ANALYZE, CONSOLE = "analyze", "console"


def _mode() -> str:
    return st.session_state.get("tc_mode", ANALYZE)


def _switch(mode: str) -> None:
    st.session_state["tc_mode"] = mode
    st.rerun()


def _page_icon():
    """The browser tab icon: the TEN Capital mark, with a glyph fallback.

    Read from the package rather than ./static so it resolves however the app is
    launched. Regenerate with ``python tools/build_brand_assets.py``.
    """
    try:
        if theme.BRAND_MARK_PNG.exists():
            return Image.open(theme.BRAND_MARK_PNG)
    except Exception:  # pragma: no cover - never block startup over an icon
        logger.warning("Could not load the brand mark; falling back to a glyph")
    return "◆"


def main() -> None:
    mode = _mode()
    st.set_page_config(
        page_title=CONFIG.app_name,
        page_icon=_page_icon(),
        layout="wide" if mode == CONSOLE else "centered",
        initial_sidebar_state="expanded" if mode == CONSOLE else "collapsed",
    )
    theme.inject(
        wide=mode == CONSOLE,
        # \\A is the CSS newline escape, so the hint renders on two lines.
        upload_hint=(
            "Click to choose a document\\A .pdf  ·  .pptx  ·  .docx  ·  up to "
            f"{CONFIG.max_upload_mb} MB"
        ),
    )

    if mode == CONSOLE:
        if st.button("← Back to the analyzer", key="tc_back"):
            _switch(ANALYZE)
        console.render()
        return

    analyze.render()
    # The console is deliberately understated: most runs never need it.
    _, middle, _ = st.columns([1, 2, 1])
    with middle:
        if st.button("Open the full console", key="tc_console"):
            _switch(CONSOLE)
    theme.footer()


if __name__ == "__main__":
    main()
