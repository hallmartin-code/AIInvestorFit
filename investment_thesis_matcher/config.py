"""Central configuration for the Investment Thesis Matcher.

Everything an analyst is likely to want to tune -- scoring weights, thresholds,
recommendation bands, PDF layout metrics and brand colours -- lives here and can
be overridden at runtime from a JSON/YAML file (``ITM_CONFIG_FILE``) without
touching application code.
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any, Dict, Mapping

logger = logging.getLogger(__name__)

# The environment is loaded by the package __init__, which runs before this
# module is imported, so every setting below reads a fully-populated os.environ.


PACKAGE_ROOT = Path(__file__).resolve().parent
PROJECT_ROOT = PACKAGE_ROOT.parent


def _env(name: str, default: str) -> str:
    return os.getenv(name, default)


def _env_path(name: str, default: Path) -> Path:
    raw = os.getenv(name)
    return Path(raw).expanduser() if raw else default


# --------------------------------------------------------------------------- #
# Scoring configuration
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class ScoringWeights:
    """Maximum points available for each scoring component (sums to 100)."""

    stage: float = 15.0
    sector: float = 20.0
    geography: float = 10.0
    check_size: float = 15.0
    ownership: float = 10.0
    return_potential: float = 10.0
    strategic: float = 10.0
    portfolio: float = 10.0

    @property
    def total(self) -> float:
        return (
            self.stage
            + self.sector
            + self.geography
            + self.check_size
            + self.ownership
            + self.return_potential
            + self.strategic
            + self.portfolio
        )

    def as_dict(self) -> Dict[str, float]:
        return asdict(self)


@dataclass(frozen=True)
class ScoringThresholds:
    """Tunable knobs used by the individual component scorers."""

    # Fraction of a component's points awarded when the underlying data is
    # missing. Missing data must not punish the startup -- it lowers confidence.
    neutral_award_ratio: float = 0.6

    # Stage scoring: credit multiplier per step of ordinal distance.
    stage_distance_credit: tuple = (1.0, 0.6, 0.25, 0.0)

    # Sector scoring: split of the sector component.
    sector_primary_ratio: float = 0.55
    sector_subsector_ratio: float = 0.25
    sector_theme_ratio: float = 0.20

    # Geography scoring split.
    geography_hq_ratio: float = 0.7
    geography_market_ratio: float = 0.3

    # Check size: fractional tolerance outside the mandate that still counts as
    # a "near miss" rather than an outright violation.
    check_tolerance: float = 0.25
    # A check consuming more than this share of the round is flagged.
    check_round_share_ceiling: float = 0.60

    # Ownership: achievable/target ratios for full and zero credit.
    ownership_full_credit_ratio: float = 1.0
    ownership_zero_credit_ratio: float = 0.25

    # Return potential: modelled/required ratios for full and zero credit.
    return_full_credit_ratio: float = 1.0
    return_zero_credit_ratio: float = 0.3
    # Exit-capacity proxy applied to SOM when no comparable exit value is given.
    # Deliberately conservative and always labelled as an inference in output.
    return_som_exit_multiple: float = 2.5
    # Share of ownership assumed to survive future dilution to exit.
    return_dilution_factor: float = 0.55
    # Credit multiplier when the startup's exit horizon overruns the investor's.
    return_horizon_penalty: float = 0.75

    # Portfolio overlap credit (fraction of portfolio points retained).
    portfolio_overlap_credit: Mapping[str, float] = field(
        default_factory=lambda: {
            "Complementary": 1.0,
            "Adjacent": 0.8,
            "Neutral": 0.7,
            "Competitive": 0.2,
            "Potential conflict": 0.35,
        }
    )
    portfolio_diversification_bonus_ratio: float = 0.25


@dataclass(frozen=True)
class RecommendationBands:
    """Score cut-offs used by the recommendation engine (post-constraints)."""

    high_priority: float = 80.0
    introduce: float = 65.0
    review_further: float = 50.0
    monitor: float = 35.0
    # Confidence below which a HIGH PRIORITY call is downgraded to INTRODUCE.
    high_priority_min_confidence: float = 60.0
    # A failed hard constraint caps the headline score so it cannot read as a fit.
    fail_score_cap: float = 45.0
    # A REVIEW constraint caps the headline score below the INTRODUCE band.
    review_score_cap: float = 72.0

    # Thesis-core gates. A component scoring below ``material_mismatch_ratio``
    # of its points (on real data, not a neutral award) is a material mismatch.
    # On the thesis-core dimensions that must govern the call: a weighted total
    # can otherwise read as a fit while the analysis reports an off-thesis
    # sector and no return path.
    material_mismatch_ratio: float = 0.35
    core_dimensions: tuple = ("sector", "return_potential")
    # The thesis core is held to a stricter line: a sector scoring 7.6/20
    # (0.38) next to a 0/10 return path is two core mismatches, not one.
    core_mismatch_ratio: float = 0.50
    # A sector this far off (or two core mismatches together) is off-thesis:
    # DO NOT INTRODUCE, and the score is capped so it cannot read as a fit.
    off_thesis_sector_ratio: float = 0.20
    off_thesis_score_cap: float = 45.0
    # A single core mismatch holds the call at REVIEW FURTHER, below INTRODUCE.
    core_mismatch_score_cap: float = 64.0


@dataclass(frozen=True)
class ConfidenceWeights:
    """Relative weight of each data domain in the analysis-confidence score."""

    investor_mandate: float = 0.25
    startup_core: float = 0.25
    financial_metrics: float = 0.20
    portfolio_data: float = 0.15
    investment_terms: float = 0.15


@dataclass(frozen=True)
class PDFLayout:
    """One-page PDF geometry. All values in points (1/72 inch)."""

    page_width: float = 612.0  # US Letter
    page_height: float = 792.0
    margin_left: float = 36.0
    margin_right: float = 36.0
    margin_top: float = 34.0
    margin_bottom: float = 28.0
    column_gap: float = 16.0
    base_font: str = "Helvetica"
    bold_font: str = "Helvetica-Bold"
    oblique_font: str = "Helvetica-Oblique"
    title_size: float = 17.0
    section_size: float = 8.6
    body_size: float = 8.0
    small_size: float = 6.6
    line_gap: float = 2.6
    # Caps that make the single-page guarantee structural, not accidental.
    max_bullets: int = 3
    max_bullet_lines: int = 3
    max_overlap_rows: int = 3


@dataclass(frozen=True)
class BrandColors:
    """RGB tuples in the 0-1 range used by the PDF generator."""

    primary: tuple = (0.05, 0.21, 0.36)
    accent: tuple = (0.85, 0.55, 0.13)
    text: tuple = (0.11, 0.13, 0.16)
    muted: tuple = (0.44, 0.47, 0.52)
    rule: tuple = (0.80, 0.82, 0.85)
    panel: tuple = (0.955, 0.965, 0.975)
    good: tuple = (0.13, 0.51, 0.30)
    warn: tuple = (0.80, 0.55, 0.05)
    bad: tuple = (0.70, 0.16, 0.16)


@dataclass(frozen=True)
class AppConfig:
    """Top-level application configuration."""

    app_name: str = "AI Investor Fit Score | TEN Capital"
    organization: str = "TEN Capital"
    pdf_footer: str = "TEN Capital — Confidential — For Authorized Recipients Only"
    report_title: str = "INVESTMENT THESIS MATCH"

    weights: ScoringWeights = field(default_factory=ScoringWeights)
    thresholds: ScoringThresholds = field(default_factory=ScoringThresholds)
    bands: RecommendationBands = field(default_factory=RecommendationBands)
    confidence: ConfidenceWeights = field(default_factory=ConfidenceWeights)
    layout: PDFLayout = field(default_factory=PDFLayout)
    colors: BrandColors = field(default_factory=BrandColors)

    database_path: Path = field(
        default_factory=lambda: _env_path(
            "ITM_DATABASE_PATH", PROJECT_ROOT / "data" / "ten_capital_matches.sqlite3"
        )
    )
    output_dir: Path = field(
        default_factory=lambda: _env_path("ITM_OUTPUT_DIR", PACKAGE_ROOT / "output")
    )
    logo_path: Path = field(
        default_factory=lambda: _env_path(
            "ITM_LOGO_PATH", PACKAGE_ROOT / "assets" / "TEN_Capital_logo_footer.png"
        )
    )
    log_level: str = field(default_factory=lambda: _env("ITM_LOG_LEVEL", "INFO"))
    max_upload_mb: int = field(default_factory=lambda: int(_env("ITM_MAX_UPLOAD_MB", "40")))

    def with_overrides(self, overrides: Mapping[str, Any]) -> "AppConfig":
        """Return a copy of this config with nested dataclass fields replaced."""
        nested = {
            "weights": ScoringWeights,
            "thresholds": ScoringThresholds,
            "bands": RecommendationBands,
            "confidence": ConfidenceWeights,
            "layout": PDFLayout,
            "colors": BrandColors,
        }
        kwargs: Dict[str, Any] = {}
        for key, value in overrides.items():
            if key in nested and isinstance(value, Mapping):
                kwargs[key] = replace(getattr(self, key), **dict(value))
            elif key in {"database_path", "output_dir", "logo_path"}:
                kwargs[key] = Path(str(value))
            elif hasattr(self, key):
                kwargs[key] = value
            else:
                logger.warning("Ignoring unknown config override: %s", key)
        return replace(self, **kwargs)


def _read_override_file(path: Path) -> Dict[str, Any]:
    text = path.read_text(encoding="utf-8")
    if path.suffix.lower() in {".yaml", ".yml"}:
        try:
            import yaml  # type: ignore

            return dict(yaml.safe_load(text) or {})
        except ImportError as exc:  # pragma: no cover
            raise RuntimeError("PyYAML is required to read YAML config files") from exc
    return dict(json.loads(text))


def load_config(override_file: str | os.PathLike[str] | None = None) -> AppConfig:
    """Build the application config, applying an optional override file."""
    config = AppConfig()
    candidate = override_file or os.getenv("ITM_CONFIG_FILE")
    if candidate:
        path = Path(candidate).expanduser()
        if path.exists():
            try:
                config = config.with_overrides(_read_override_file(path))
                logger.info("Loaded configuration overrides from %s", path)
            except Exception:
                logger.exception("Failed to load config overrides from %s", path)
        else:
            logger.warning("Config override file not found: %s", path)
    return config


def configure_logging(level: str | None = None) -> None:
    """Idempotently configure root logging for CLI and Streamlit entry points."""
    resolved = (level or os.getenv("ITM_LOG_LEVEL", "INFO")).upper()
    root = logging.getLogger()
    if not root.handlers:
        logging.basicConfig(
            level=resolved,
            format="%(asctime)s %(levelname)-8s %(name)s: %(message)s",
        )
    else:
        root.setLevel(resolved)


CONFIG = load_config()

__all__ = [
    "AppConfig",
    "BrandColors",
    "CONFIG",
    "ConfidenceWeights",
    "PACKAGE_ROOT",
    "PDFLayout",
    "PROJECT_ROOT",
    "RecommendationBands",
    "ScoringThresholds",
    "ScoringWeights",
    "configure_logging",
    "load_config",
]
