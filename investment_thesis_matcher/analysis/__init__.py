"""Analysis layer: scoring, constraints, portfolio, objections, diligence."""

from .diligence import generate_diligence
from .objections import generate_objections
from .portfolio_analysis import analyze_portfolio
from .scoring import COMPONENT_LABELS, score_all, total_score
from .thesis_matcher import ENGINE_VERSION, ThesisMatcher, match

__all__ = [
    "COMPONENT_LABELS",
    "ENGINE_VERSION",
    "ThesisMatcher",
    "analyze_portfolio",
    "generate_diligence",
    "generate_objections",
    "match",
    "score_all",
    "total_score",
]
