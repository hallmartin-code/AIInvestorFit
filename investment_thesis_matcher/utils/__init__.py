"""Shared utilities.

Only :mod:`normalization` is re-exported here. :mod:`validation` depends on the
model layer, which itself depends on this package, so it must be imported
directly (``from investment_thesis_matcher.utils.validation import ...``) to
keep the import graph acyclic.
"""

from .normalization import (
    clean_text,
    format_money,
    format_percent,
    geography_match,
    normalize_business_model,
    normalize_geography,
    normalize_list,
    normalize_sector,
    normalize_sectors,
    normalize_stage,
    parse_money,
    parse_number,
    parse_percent,
    parse_year,
    sector_label,
    slugify,
    stage_label,
    tokenize,
    truncate,
)

__all__ = [
    "clean_text",
    "format_money",
    "format_percent",
    "geography_match",
    "normalize_business_model",
    "normalize_geography",
    "normalize_list",
    "normalize_sector",
    "normalize_sectors",
    "normalize_stage",
    "parse_money",
    "parse_number",
    "parse_percent",
    "parse_year",
    "sector_label",
    "slugify",
    "stage_label",
    "tokenize",
    "truncate",
]
