"""Streamlit presentation layer.

Two surfaces over one engine:

* :mod:`analyze` — the front door. Upload a document, pick a mandate, get the
  one-pager. This is the TEN Capital brand design.
* :mod:`console` — the workbench. Mandate editing, portfolio input, provenance
  review, multi-company ranking and the JSON record.

:mod:`theme` holds the design system both share.
"""

from . import analyze, console, theme

__all__ = ["analyze", "console", "theme"]
