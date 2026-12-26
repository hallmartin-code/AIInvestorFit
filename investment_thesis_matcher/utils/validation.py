"""Input validation for investor profiles, startup profiles and uploads.

Validation is advisory rather than fatal wherever possible: an incomplete
mandate should still produce an analysis, just with lower confidence and an
explicit warning. Only structurally broken input raises.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from ..models.investor import ConsentStatus, InvestorProfile
from ..models.startup import CORE_FIELDS, StartupProfile
from .normalization import normalize_sector, normalize_stage

logger = logging.getLogger(__name__)

SUPPORTED_DECK_SUFFIXES = {".pdf", ".ppt", ".pptx", ".doc", ".docx"}
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$")
URL_RE = re.compile(r"^(https?://)?[\w.-]+\.[A-Za-z]{2,}(/\S*)?$")


class ValidationError(ValueError):
    """Raised when input is structurally unusable."""


@dataclass
class ValidationReport:
    """Collected errors (blocking) and warnings (advisory)."""

    errors: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors

    def add_error(self, message: str) -> None:
        self.errors.append(message)

    def add_warning(self, message: str) -> None:
        self.warnings.append(message)

    def extend(self, other: "ValidationReport") -> "ValidationReport":
        self.errors.extend(other.errors)
        self.warnings.extend(other.warnings)
        return self

    def raise_if_invalid(self) -> None:
        if self.errors:
            raise ValidationError("; ".join(self.errors))

    def as_dict(self) -> Dict[str, List[str]]:
        return {"errors": list(self.errors), "warnings": list(self.warnings)}


def validate_email(value: Optional[str]) -> bool:
    return bool(value and EMAIL_RE.match(value.strip()))


def validate_url(value: Optional[str]) -> bool:
    return bool(value and URL_RE.match(value.strip()))


def validate_investor(profile: InvestorProfile) -> ValidationReport:
    """Check an investor profile for structural and mandate-quality issues."""
    report = ValidationReport()

    if not profile.identity.name.strip():
        report.add_error("Investor name is required.")
    if profile.identity.email and not validate_email(profile.identity.email):
        report.add_warning(f"Investor email looks malformed: {profile.identity.email}")
    if profile.identity.website and not validate_url(profile.identity.website):
        report.add_warning(f"Investor website looks malformed: {profile.identity.website}")

    mandate = profile.mandate
    if not mandate.stages:
        report.add_warning("No preferred stages set - stage fit will score neutrally.")
    else:
        unknown = [s for s in mandate.stages if normalize_stage(s) is None]
        if unknown:
            report.add_warning(
                "Unrecognised stage labels (treated as free text): " + ", ".join(unknown)
            )
    if not mandate.sectors:
        report.add_warning("No preferred sectors set - sector fit will score neutrally.")
    else:
        unknown = [s for s in mandate.sectors if normalize_sector(s) is None]
        if unknown:
            report.add_warning(
                "Sectors not mapped to the taxonomy (keyword matching only): "
                + ", ".join(unknown)
            )
    if not mandate.geographies:
        report.add_warning("No preferred geographies set - geography fit will score neutrally.")

    if mandate.check_min is not None and mandate.check_max is not None:
        if mandate.check_min > mandate.check_max:
            report.add_error("Minimum check size exceeds maximum check size.")
    if mandate.check_typical is not None:
        if mandate.check_min is not None and mandate.check_typical < mandate.check_min * 0.5:
            report.add_warning("Typical check is far below the stated minimum check.")
        if mandate.check_max is not None and mandate.check_typical > mandate.check_max * 1.5:
            report.add_warning("Typical check is far above the stated maximum check.")
    if mandate.check_min is None and mandate.check_max is None and mandate.check_typical is None:
        report.add_warning("No check size information - check size fit will score neutrally.")

    if mandate.target_ownership_pct is not None and not 0 < mandate.target_ownership_pct <= 100:
        report.add_error("Target ownership must be a percentage between 0 and 100.")

    returns = profile.return_profile
    if returns.target_multiple is not None and returns.target_multiple <= 0:
        report.add_error("Target return multiple must be positive.")
    if returns.target_irr_pct is not None and not 0 < returns.target_irr_pct < 500:
        report.add_warning("Target IRR looks out of range; check the units.")
    if returns.investment_horizon_years is not None and not 0 < returns.investment_horizon_years <= 30:
        report.add_warning("Investment horizon looks out of range; check the units.")

    for company in profile.portfolio:
        if not company.company.strip():
            report.add_error("Portfolio entries must have a company name.")
    if not profile.portfolio:
        report.add_warning("No portfolio supplied - portfolio fit will score neutrally.")

    consent = profile.consent
    if consent.consent_status == ConsentStatus.UNKNOWN:
        report.add_warning(
            "Consent status is Unknown - the record will be stored as Unknown, not inferred."
        )
    if consent.consent_status == ConsentStatus.DECLINED:
        report.add_warning(
            "Investor has DECLINED consent - do not use this profile for outreach."
        )
    if consent.consent_status == ConsentStatus.EXPLICIT and consent.consent_timestamp is None:
        report.add_warning("Explicit consent recorded without a consent timestamp.")

    return report


def validate_startup(profile: StartupProfile) -> ValidationReport:
    """Check a startup profile for the data needed to produce a credible score."""
    report = ValidationReport()

    if not profile.company_name or profile.company_name == "Unnamed Company":
        report.add_warning("Startup name could not be determined from the source.")

    missing_core = [
        key for key in CORE_FIELDS if not profile.point(key).is_present
    ]
    if missing_core:
        report.add_warning(
            "Missing core fields (confidence reduced, score not penalised): "
            + ", ".join(missing_core)
        )

    if not profile.point("raise_amount").is_present:
        report.add_warning("No raise amount found - check size fit will score neutrally.")
    if not profile.point("valuation").is_present:
        report.add_warning("No valuation found - ownership fit will score neutrally.")

    raise_amount = profile.money("raise_amount")
    committed = profile.money("amount_committed")
    if raise_amount is not None and committed is not None and committed > raise_amount:
        report.add_warning("Amount committed exceeds the stated raise amount.")

    valuation = profile.money("valuation")
    if raise_amount is not None and valuation is not None and raise_amount > valuation:
        report.add_warning(
            "Raise amount exceeds stated valuation - verify pre- vs post-money basis."
        )

    minimum = profile.money("minimum_investment")
    if minimum is not None and raise_amount is not None and minimum > raise_amount:
        report.add_warning("Minimum investment exceeds the total round size.")

    # Gross margin cannot pass 100%; net revenue retention routinely does
    # (121% NRR means existing customers grew their spend), so it only warns
    # when it is negative or implausibly high.
    plausible = {
        "gross_margin_pct": ("Gross margin", 0.0, 100.0),
        "retention_pct": ("Net revenue retention", 0.0, 300.0),
    }
    for key, (label, low, high) in plausible.items():
        value = profile.percent(key)
        if value is not None and not low <= value <= high:
            report.add_warning(
                f"{label} of {value:g}% looks unlikely (expected {low:g}% to "
                f"{high:g}%); check the figure on the deck."
            )

    tam, sam, som = (profile.money("tam"), profile.money("sam"), profile.money("som"))
    if tam is not None and sam is not None and sam > tam:
        report.add_warning("SAM exceeds TAM - market sizing is internally inconsistent.")
    if sam is not None and som is not None and som > sam:
        report.add_warning("SOM exceeds SAM - market sizing is internally inconsistent.")

    report.warnings.extend(profile.extraction_warnings)
    return report


def validate_deck_path(path: str | Path, max_mb: int = 40) -> ValidationReport:
    """Validate an uploaded deck path before handing it to a parser."""
    report = ValidationReport()
    target = Path(path)
    if not target.exists():
        report.add_error(f"File not found: {target}")
        return report
    if not target.is_file():
        report.add_error(f"Not a file: {target}")
        return report
    suffix = target.suffix.lower()
    if suffix not in SUPPORTED_DECK_SUFFIXES:
        report.add_error(
            f"Unsupported deck format '{suffix}'. Supported: "
            + ", ".join(sorted(SUPPORTED_DECK_SUFFIXES))
        )
    size_mb = target.stat().st_size / (1024 * 1024)
    if size_mb > max_mb:
        report.add_error(f"File is {size_mb:.1f} MB; the limit is {max_mb} MB.")
    if target.stat().st_size == 0:
        report.add_error("File is empty.")
    return report


def validate_payload_keys(
    payload: Dict[str, Any], allowed: Sequence[str], context: str
) -> ValidationReport:
    """Warn about unknown keys in a JSON import instead of silently dropping them."""
    report = ValidationReport()
    unknown = [key for key in payload if key not in allowed and not key.startswith("_")]
    if unknown:
        report.add_warning(f"Unknown {context} keys ignored: " + ", ".join(sorted(unknown)))
    return report


__all__ = [
    "SUPPORTED_DECK_SUFFIXES",
    "ValidationError",
    "ValidationReport",
    "validate_deck_path",
    "validate_email",
    "validate_investor",
    "validate_payload_keys",
    "validate_startup",
    "validate_url",
]
