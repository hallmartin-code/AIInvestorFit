"""Investor profile data model.

The investor side of the match is fully investor-provided data. Every mandate
dimension carries a *constraint level* so that the engine can tell the
difference between "I like B2B SaaS" and "I cannot invest in tobacco".
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

from ..utils.normalization import (
    clean_text,
    normalize_business_model,
    normalize_geography,
    normalize_list,
    normalize_sector,
    normalize_stage,
    parse_money,
    token_set,
)


class InvestorType(str, Enum):
    ANGEL = "Angel"
    ANGEL_GROUP = "Angel group"
    VENTURE_CAPITAL = "Venture capital fund"
    CORPORATE_VC = "Corporate VC"
    FAMILY_OFFICE = "Family office"
    STRATEGIC = "Strategic investor"
    PRIVATE_EQUITY = "Private equity"
    OTHER = "Other"


class ConstraintLevel(str, Enum):
    """How binding a mandate dimension is.

    ``PREFERENCE`` and ``STRONG_PREFERENCE`` only move the score.
    ``REQUIREMENT`` can trigger REVIEW or FAIL. ``EXCLUSION`` always fails.
    """

    PREFERENCE = "Preference"
    STRONG_PREFERENCE = "Strong preference"
    REQUIREMENT = "Requirement"
    EXCLUSION = "Exclusion"

    @property
    def is_binding(self) -> bool:
        return self in (ConstraintLevel.REQUIREMENT, ConstraintLevel.EXCLUSION)


class RiskTolerance(str, Enum):
    LOW = "Low"
    MODERATE = "Moderate"
    HIGH = "High"
    VERY_HIGH = "Very high"
    UNKNOWN = "Unknown"


class ConsentStatus(str, Enum):
    EXPLICIT = "Explicit"
    IMPLIED = "Implied"
    UNKNOWN = "Unknown"
    DECLINED = "Declined"


class PortfolioStatus(str, Enum):
    ACTIVE = "Active"
    EXITED = "Exited"
    WRITTEN_OFF = "Written off"
    PENDING = "Pending"
    UNKNOWN = "Unknown"


# Mandate dimensions that can carry a constraint level.
MANDATE_DIMENSIONS = (
    "stage",
    "sector",
    "geography",
    "check_size",
    "business_model",
    "revenue",
    "traction",
    "ownership",
)


class InvestorIdentity(BaseModel):
    """Who the investor is."""

    model_config = ConfigDict(str_strip_whitespace=True)

    name: str = Field(..., min_length=1, description="Individual contact name")
    firm: str = Field(default="", description="Firm or entity name")
    investor_type: InvestorType = InvestorType.OTHER
    website: Optional[str] = None
    email: Optional[str] = None
    linkedin_url: Optional[str] = None
    location: Optional[str] = None

    @property
    def display_firm(self) -> str:
        return self.firm or self.name

    @property
    def geography_tokens(self) -> set:
        return normalize_geography(self.location)


class InvestmentMandate(BaseModel):
    """What the investor says they will invest in."""

    model_config = ConfigDict(str_strip_whitespace=True)

    stages: List[str] = Field(default_factory=list)
    sectors: List[str] = Field(default_factory=list)
    subsectors: List[str] = Field(default_factory=list)
    geographies: List[str] = Field(default_factory=list)

    check_min: Optional[float] = None
    check_max: Optional[float] = None
    check_typical: Optional[float] = None

    target_ownership_pct: Optional[float] = Field(
        default=None, description="Target ownership in percent, e.g. 5.0"
    )
    will_lead: Optional[bool] = None
    follow_on_capacity: Optional[bool] = None

    business_models: List[str] = Field(default_factory=list)
    minimum_traction: Optional[str] = None
    minimum_revenue: Optional[float] = None
    target_company_maturity: Optional[str] = None

    constraint_levels: Dict[str, ConstraintLevel] = Field(
        default_factory=dict,
        description="Per-dimension bindingness; keys from MANDATE_DIMENSIONS.",
    )

    @field_validator("check_min", "check_max", "check_typical", "minimum_revenue", mode="before")
    @classmethod
    def _coerce_money(cls, value: Any) -> Optional[float]:
        return parse_money(value)

    @field_validator("stages", "sectors", "subsectors", "geographies", "business_models", mode="before")
    @classmethod
    def _coerce_list(cls, value: Any) -> List[str]:
        if value is None:
            return []
        if isinstance(value, str):
            value = [part for part in value.replace(";", ",").split(",")]
        return normalize_list(value)

    def level(self, dimension: str) -> ConstraintLevel:
        """Constraint level for a dimension, defaulting to a soft preference."""
        return self.constraint_levels.get(dimension, ConstraintLevel.PREFERENCE)

    @property
    def normalized_stages(self) -> List[str]:
        out = [normalize_stage(s) for s in self.stages]
        return [s for s in out if s]

    @property
    def normalized_sectors(self) -> List[str]:
        out = [normalize_sector(s) for s in self.sectors]
        return [s for s in out if s]

    @property
    def normalized_business_models(self) -> List[str]:
        out = [normalize_business_model(m) for m in self.business_models]
        return [m for m in out if m]

    @property
    def subsector_tokens(self) -> set:
        return token_set(self.subsectors)

    def likely_check(self) -> Optional[float]:
        """Best estimate of the cheque this investor would actually write."""
        if self.check_typical:
            return self.check_typical
        if self.check_min and self.check_max:
            return (self.check_min + self.check_max) / 2.0
        return self.check_max or self.check_min


class ReturnProfile(BaseModel):
    """Return expectations that a candidate must plausibly satisfy."""

    model_config = ConfigDict(str_strip_whitespace=True)

    target_multiple: Optional[float] = None
    target_irr_pct: Optional[float] = None
    investment_horizon_years: Optional[float] = None
    exit_expectations: Optional[str] = None
    preferred_exit_paths: List[str] = Field(default_factory=list)
    risk_tolerance: RiskTolerance = RiskTolerance.UNKNOWN

    @field_validator("preferred_exit_paths", mode="before")
    @classmethod
    def _coerce_list(cls, value: Any) -> List[str]:
        if value is None:
            return []
        if isinstance(value, str):
            value = value.replace(";", ",").split(",")
        return normalize_list(value)


class StrategicInterests(BaseModel):
    """Thematic and corporate-strategic interests used for strategic fit."""

    model_config = ConfigDict(str_strip_whitespace=True)

    technology_themes: List[str] = Field(default_factory=list)
    market_themes: List[str] = Field(default_factory=list)
    corporate_priorities: List[str] = Field(default_factory=list)
    distribution_opportunities: List[str] = Field(default_factory=list)
    partnership_interests: List[str] = Field(default_factory=list)
    geographic_expansion: List[str] = Field(default_factory=list)
    intellectual_property_interests: List[str] = Field(default_factory=list)
    data_asset_interests: List[str] = Field(default_factory=list)
    platform_opportunities: List[str] = Field(default_factory=list)
    impact_goals: List[str] = Field(default_factory=list)

    @field_validator("*", mode="before")
    @classmethod
    def _coerce_list(cls, value: Any) -> List[str]:
        if value is None:
            return []
        if isinstance(value, str):
            value = value.replace(";", ",").split(",")
        return normalize_list(value)

    def all_interests(self) -> List[str]:
        out: List[str] = []
        for field_name in type(self).model_fields:
            out.extend(getattr(self, field_name) or [])
        return normalize_list(out)

    @property
    def interest_tokens(self) -> set:
        return token_set(self.all_interests())

    def is_empty(self) -> bool:
        return not self.all_interests()


class Exclusions(BaseModel):
    """Hard restrictions. Anything matched here is a thesis violation."""

    model_config = ConfigDict(str_strip_whitespace=True)

    excluded_sectors: List[str] = Field(default_factory=list)
    excluded_geographies: List[str] = Field(default_factory=list)
    excluded_stages: List[str] = Field(default_factory=list)
    excluded_business_models: List[str] = Field(default_factory=list)
    minimum_revenue_required: Optional[float] = None
    regulatory_restrictions: List[str] = Field(default_factory=list)
    conflict_restrictions: List[str] = Field(default_factory=list)
    esg_restrictions: List[str] = Field(default_factory=list)
    competitive_conflicts: List[str] = Field(default_factory=list)
    notes: Optional[str] = None

    @field_validator(
        "excluded_sectors",
        "excluded_geographies",
        "excluded_stages",
        "excluded_business_models",
        "regulatory_restrictions",
        "conflict_restrictions",
        "esg_restrictions",
        "competitive_conflicts",
        mode="before",
    )
    @classmethod
    def _coerce_list(cls, value: Any) -> List[str]:
        if value is None:
            return []
        if isinstance(value, str):
            value = value.replace(";", ",").split(",")
        return normalize_list(value)

    @field_validator("minimum_revenue_required", mode="before")
    @classmethod
    def _coerce_money(cls, value: Any) -> Optional[float]:
        return parse_money(value)

    @property
    def normalized_excluded_sectors(self) -> List[str]:
        out = [normalize_sector(s) for s in self.excluded_sectors]
        return [s for s in out if s]

    @property
    def normalized_excluded_stages(self) -> List[str]:
        out = [normalize_stage(s) for s in self.excluded_stages]
        return [s for s in out if s]

    def summary(self) -> List[str]:
        parts: List[str] = []
        if self.excluded_sectors:
            parts.append("Sectors: " + ", ".join(self.excluded_sectors))
        if self.excluded_geographies:
            parts.append("Geographies: " + ", ".join(self.excluded_geographies))
        if self.excluded_stages:
            parts.append("Stages: " + ", ".join(self.excluded_stages))
        if self.excluded_business_models:
            parts.append("Models: " + ", ".join(self.excluded_business_models))
        if self.minimum_revenue_required:
            parts.append(f"Min revenue: {self.minimum_revenue_required:,.0f}")
        for label, values in (
            ("Regulatory", self.regulatory_restrictions),
            ("Conflicts", self.conflict_restrictions),
            ("ESG", self.esg_restrictions),
            ("Competitive", self.competitive_conflicts),
        ):
            if values:
                parts.append(f"{label}: " + ", ".join(values))
        return parts


class PortfolioCompany(BaseModel):
    """An existing holding, used for overlap and diversification analysis."""

    model_config = ConfigDict(str_strip_whitespace=True)

    company: str = Field(..., min_length=1)
    sector: Optional[str] = None
    subsector: Optional[str] = None
    geography: Optional[str] = None
    stage: Optional[str] = None
    business_model: Optional[str] = None
    investment_date: Optional[date] = None
    status: PortfolioStatus = PortfolioStatus.UNKNOWN
    relationship: Optional[str] = Field(
        default=None, description="e.g. 'Board seat', 'Passive', 'Lead investor'"
    )
    strategic_notes: Optional[str] = None
    description: Optional[str] = None

    @field_validator("investment_date", mode="before")
    @classmethod
    def _coerce_date(cls, value: Any) -> Optional[date]:
        if value in (None, "", "n/a"):
            return None
        if isinstance(value, date):
            return value
        if isinstance(value, datetime):
            return value.date()
        text = clean_text(str(value))
        for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y", "%Y/%m/%d", "%b %Y", "%Y"):
            try:
                return datetime.strptime(text, fmt).date()
            except ValueError:
                continue
        return None

    @property
    def normalized_sector(self) -> Optional[str]:
        return normalize_sector(" ".join(filter(None, [self.sector, self.subsector])))

    @property
    def normalized_stage(self) -> Optional[str]:
        return normalize_stage(self.stage)

    @property
    def normalized_business_model(self) -> Optional[str]:
        return normalize_business_model(self.business_model)

    @property
    def geography_tokens(self) -> set:
        return normalize_geography(self.geography)

    @property
    def descriptor_tokens(self) -> set:
        return token_set(
            [
                self.company,
                self.sector,
                self.subsector,
                self.business_model,
                self.strategic_notes,
                self.description,
            ]
        )


class ConsentRecord(BaseModel):
    """Consent and provenance metadata. Consent is never inferred."""

    model_config = ConfigDict(str_strip_whitespace=True)

    data_source: Optional[str] = Field(
        default=None, description="Where the investor data came from"
    )
    consent_status: ConsentStatus = ConsentStatus.UNKNOWN
    consent_timestamp: Optional[datetime] = None
    permission_store_profile: Optional[bool] = None
    permission_use_for_matching: Optional[bool] = None
    permission_to_contact: Optional[bool] = None
    notes: Optional[str] = None

    @field_validator("consent_timestamp", mode="before")
    @classmethod
    def _coerce_dt(cls, value: Any) -> Optional[datetime]:
        if value in (None, ""):
            return None
        if isinstance(value, datetime):
            return value
        try:
            return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError:
            return None

    def is_actionable(self) -> bool:
        """True only when the investor has affirmatively allowed matching."""
        return (
            self.consent_status == ConsentStatus.EXPLICIT
            and self.permission_use_for_matching is True
        )


class InvestorProfile(BaseModel):
    """Complete investor record: identity, mandate, returns, exclusions."""

    model_config = ConfigDict(str_strip_whitespace=True)

    identity: InvestorIdentity
    mandate: InvestmentMandate = Field(default_factory=InvestmentMandate)
    return_profile: ReturnProfile = Field(default_factory=ReturnProfile)
    strategic_interests: StrategicInterests = Field(default_factory=StrategicInterests)
    exclusions: Exclusions = Field(default_factory=Exclusions)
    portfolio: List[PortfolioCompany] = Field(default_factory=list)
    consent: ConsentRecord = Field(default_factory=ConsentRecord)
    profile_id: Optional[str] = None
    updated_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc)
    )

    # -- convenience ------------------------------------------------------- #

    @property
    def name(self) -> str:
        return self.identity.name

    @property
    def firm(self) -> str:
        return self.identity.display_firm

    def active_portfolio(self) -> List[PortfolioCompany]:
        return [
            company
            for company in self.portfolio
            if company.status
            in (PortfolioStatus.ACTIVE, PortfolioStatus.PENDING, PortfolioStatus.UNKNOWN)
        ]

    def mandate_completeness(self) -> float:
        """0.0-1.0 completeness of the mandate, used for confidence scoring."""
        mandate = self.mandate
        checks = [
            bool(mandate.stages),
            bool(mandate.sectors),
            bool(mandate.geographies),
            mandate.check_min is not None or mandate.check_max is not None,
            mandate.check_typical is not None,
            mandate.target_ownership_pct is not None,
            bool(mandate.business_models),
            self.return_profile.target_multiple is not None,
            self.return_profile.investment_horizon_years is not None,
            not self.strategic_interests.is_empty(),
            bool(self.exclusions.summary()),
        ]
        return sum(1 for check in checks if check) / len(checks)

    def portfolio_completeness(self) -> float:
        if not self.portfolio:
            return 0.0
        fields = ("sector", "geography", "stage", "business_model")
        filled = 0
        for company in self.portfolio:
            filled += sum(1 for name in fields if getattr(company, name))
        return min(1.0, filled / (len(self.portfolio) * len(fields)))

    @classmethod
    def from_dict(cls, payload: Dict[str, Any]) -> "InvestorProfile":
        return cls.model_validate(payload)

    def to_dict(self) -> Dict[str, Any]:
        return self.model_dump(mode="json")


__all__ = [
    "MANDATE_DIMENSIONS",
    "ConsentRecord",
    "ConsentStatus",
    "ConstraintLevel",
    "Exclusions",
    "InvestmentMandate",
    "InvestorIdentity",
    "InvestorProfile",
    "InvestorType",
    "PortfolioCompany",
    "PortfolioStatus",
    "ReturnProfile",
    "RiskTolerance",
    "StrategicInterests",
]
