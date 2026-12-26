"""Startup data model with per-field provenance.

Every startup attribute is stored as a :class:`DataPoint` carrying its value,
its source (slide/page reference where applicable), a confidence score and a
provenance label. Nothing in the pipeline is allowed to invent a value: a field
that was never found stays ``MISSING`` and lowers analysis confidence rather
than silently defaulting to zero.
"""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, Iterable, List, Optional, Tuple

from pydantic import BaseModel, ConfigDict, Field

from ..utils.normalization import (
    clean_text,
    format_money,
    normalize_business_model,
    normalize_geography,
    normalize_sector,
    normalize_sectors,
    normalize_stage,
    parse_money,
    parse_number,
    parse_percent,
    parse_year,
    token_set,
    tokenize,
)


class Provenance(str, Enum):
    """Where a value came from. Drives the auditability requirements."""

    EXTRACTED = "Extracted"      # parsed out of an uploaded deck
    PROVIDED = "Provided"        # typed in by a user or supplied via JSON
    CALCULATED = "Calculated"    # derived arithmetically from other fields
    INFERRED = "Inferred"        # analytical inference, explicitly flagged
    MISSING = "Missing"          # not available anywhere


class FieldType(str, Enum):
    TEXT = "text"
    MONEY = "money"
    PERCENT = "percent"
    NUMBER = "number"
    YEAR = "year"
    LIST = "list"


class FieldCategory(str, Enum):
    COMPANY = "Company Information"
    FUNDRAISE = "Fundraise"
    COMMERCIAL = "Commercial Metrics"
    MARKET = "Market"
    TEAM = "Team"
    TECHNOLOGY = "Technology"
    EXIT = "Exit Potential"


class FieldSpec(BaseModel):
    """Static description of a startup field."""

    model_config = ConfigDict(frozen=True)

    key: str
    label: str
    category: FieldCategory
    type: FieldType = FieldType.TEXT


def _spec(key: str, label: str, category: FieldCategory, type_: FieldType) -> FieldSpec:
    return FieldSpec(key=key, label=label, category=category, type=type_)


C, T = FieldCategory, FieldType

FIELD_REGISTRY: Dict[str, FieldSpec] = {
    spec.key: spec
    for spec in [
        # -- Company ------------------------------------------------------- #
        _spec("company_name", "Company name", C.COMPANY, T.TEXT),
        _spec("website", "Website", C.COMPANY, T.TEXT),
        _spec("headquarters", "Headquarters", C.COMPANY, T.TEXT),
        _spec("sector", "Sector", C.COMPANY, T.TEXT),
        _spec("subsector", "Subsector", C.COMPANY, T.TEXT),
        _spec("stage", "Stage", C.COMPANY, T.TEXT),
        _spec("business_model", "Business model", C.COMPANY, T.TEXT),
        _spec("founding_year", "Founding year", C.COMPANY, T.YEAR),
        _spec("description", "One-line description", C.COMPANY, T.TEXT),
        # -- Fundraise ----------------------------------------------------- #
        _spec("raise_amount", "Raise amount", C.FUNDRAISE, T.MONEY),
        _spec("amount_committed", "Amount committed", C.FUNDRAISE, T.MONEY),
        _spec("valuation", "Valuation / cap", C.FUNDRAISE, T.MONEY),
        _spec("valuation_basis", "Valuation basis", C.FUNDRAISE, T.TEXT),
        _spec("security_type", "Security type", C.FUNDRAISE, T.TEXT),
        _spec("minimum_investment", "Minimum investment", C.FUNDRAISE, T.MONEY),
        _spec("expected_close_date", "Expected closing date", C.FUNDRAISE, T.TEXT),
        _spec("use_of_funds", "Use of funds", C.FUNDRAISE, T.TEXT),
        # -- Commercial ---------------------------------------------------- #
        _spec("revenue", "Revenue", C.COMMERCIAL, T.MONEY),
        _spec("arr", "ARR", C.COMMERCIAL, T.MONEY),
        _spec("mrr", "MRR", C.COMMERCIAL, T.MONEY),
        _spec("revenue_growth_pct", "Revenue growth", C.COMMERCIAL, T.PERCENT),
        _spec("gross_margin_pct", "Gross margin", C.COMMERCIAL, T.PERCENT),
        _spec("customer_count", "Customer count", C.COMMERCIAL, T.NUMBER),
        _spec("user_count", "User count", C.COMMERCIAL, T.NUMBER),
        _spec("retention_pct", "Net revenue retention", C.COMMERCIAL, T.PERCENT),
        _spec("customer_concentration", "Customer concentration", C.COMMERCIAL, T.TEXT),
        _spec("contracts", "Contracts", C.COMMERCIAL, T.TEXT),
        _spec("pipeline", "Pipeline", C.COMMERCIAL, T.TEXT),
        _spec("pilots", "Pilots", C.COMMERCIAL, T.TEXT),
        _spec("partnerships", "Partnerships", C.COMMERCIAL, T.TEXT),
        # -- Market -------------------------------------------------------- #
        _spec("tam", "TAM", C.MARKET, T.MONEY),
        _spec("sam", "SAM", C.MARKET, T.MONEY),
        _spec("som", "SOM", C.MARKET, T.MONEY),
        _spec("target_customer", "Target customer", C.MARKET, T.TEXT),
        _spec("target_geography", "Target geography", C.MARKET, T.TEXT),
        _spec("market_growth", "Market growth assumptions", C.MARKET, T.TEXT),
        # -- Team ---------------------------------------------------------- #
        _spec("founders", "Founders", C.TEAM, T.LIST),
        _spec("executive_team", "Executive team", C.TEAM, T.LIST),
        _spec("relevant_experience", "Relevant experience", C.TEAM, T.TEXT),
        _spec("domain_expertise", "Domain expertise", C.TEAM, T.TEXT),
        _spec("prior_exits", "Prior exits", C.TEAM, T.TEXT),
        _spec("technical_expertise", "Technical expertise", C.TEAM, T.TEXT),
        # -- Technology ---------------------------------------------------- #
        _spec("product", "Product", C.TECHNOLOGY, T.TEXT),
        _spec("technology_category", "Technology category", C.TECHNOLOGY, T.TEXT),
        _spec("intellectual_property", "Intellectual property", C.TECHNOLOGY, T.TEXT),
        _spec("patents", "Patents", C.TECHNOLOGY, T.TEXT),
        _spec("proprietary_data", "Proprietary data", C.TECHNOLOGY, T.TEXT),
        _spec("regulatory_status", "Regulatory status", C.TECHNOLOGY, T.TEXT),
        _spec("clinical_status", "Clinical status", C.TECHNOLOGY, T.TEXT),
        # -- Exit ---------------------------------------------------------- #
        _spec("likely_acquirers", "Likely strategic buyers", C.EXIT, T.LIST),
        _spec("comparable_exits", "Comparable exits", C.EXIT, T.TEXT),
        _spec("comparable_exit_value", "Comparable exit value", C.EXIT, T.MONEY),
        _spec("ipo_potential", "IPO potential", C.EXIT, T.TEXT),
        _spec("exit_horizon_years", "Expected exit horizon (years)", C.EXIT, T.NUMBER),
    ]
}

# Fields used by the confidence model, grouped by domain.
CORE_FIELDS: Tuple[str, ...] = (
    "company_name", "sector", "stage", "headquarters", "business_model",
    "description", "product", "target_customer",
)
FINANCIAL_FIELDS: Tuple[str, ...] = (
    "revenue", "arr", "revenue_growth_pct", "gross_margin_pct",
    "customer_count", "tam", "sam",
)
TERM_FIELDS: Tuple[str, ...] = (
    "raise_amount", "valuation", "security_type", "minimum_investment",
    "amount_committed", "use_of_funds",
)

TEXT_BLOB_FIELDS: Tuple[str, ...] = (
    "description", "sector", "subsector", "business_model", "product",
    "technology_category", "target_customer", "target_geography",
    "intellectual_property", "patents", "proprietary_data",
    "regulatory_status", "clinical_status", "use_of_funds", "partnerships",
    "pilots", "market_growth", "domain_expertise", "relevant_experience",
    "likely_acquirers", "comparable_exits",
)


class DataPoint(BaseModel):
    """A single startup attribute plus the metadata that makes it auditable."""

    model_config = ConfigDict(str_strip_whitespace=True)

    value: Any = None
    source: Optional[str] = Field(
        default=None, description="e.g. 'Slide 11', 'Investor form', 'Calculated'"
    )
    confidence: float = 0.0
    provenance: Provenance = Provenance.MISSING
    note: Optional[str] = None

    def __bool__(self) -> bool:
        return self.value not in (None, "", [], {})

    @property
    def is_present(self) -> bool:
        return bool(self)

    @classmethod
    def missing(cls, note: Optional[str] = None) -> "DataPoint":
        return cls(value=None, provenance=Provenance.MISSING, confidence=0.0, note=note)

    @classmethod
    def extracted(cls, value: Any, source: str, confidence: float = 0.8) -> "DataPoint":
        return cls(
            value=value,
            source=source,
            confidence=confidence,
            provenance=Provenance.EXTRACTED,
        )

    @classmethod
    def provided(cls, value: Any, source: str = "User input") -> "DataPoint":
        return cls(
            value=value, source=source, confidence=1.0, provenance=Provenance.PROVIDED
        )

    @classmethod
    def calculated(cls, value: Any, source: str, confidence: float = 0.9) -> "DataPoint":
        return cls(
            value=value,
            source=source,
            confidence=confidence,
            provenance=Provenance.CALCULATED,
        )

    @classmethod
    def inferred(cls, value: Any, source: str, confidence: float = 0.5) -> "DataPoint":
        return cls(
            value=value,
            source=source,
            confidence=confidence,
            provenance=Provenance.INFERRED,
        )


class SlideRef(BaseModel):
    """Raw text of one deck page/slide, retained for traceability."""

    index: int
    label: str
    text: str = ""
    title: Optional[str] = None


def display_value(key: str, value: Any) -> str:
    """A field value as an analyst would write it: $3M, 121%, "A; B", 2021."""
    if value in (None, "", [], {}):
        return ""
    spec = FIELD_REGISTRY.get(key)
    kind = spec.type if spec else FieldType.TEXT
    if isinstance(value, (list, tuple, set)):
        return "; ".join(clean_text(str(item)) for item in value if clean_text(str(item)))
    if kind == FieldType.MONEY:
        amount = parse_money(value) if not isinstance(value, (int, float)) else float(value)
        return format_money(amount) if amount is not None else clean_text(str(value))
    if kind == FieldType.PERCENT:
        pct = parse_percent(value) if not isinstance(value, (int, float)) else float(value)
        return f"{pct:g}%" if pct is not None else clean_text(str(value))
    if isinstance(value, float):
        if kind == FieldType.YEAR or value.is_integer():
            return f"{int(value):,}" if kind != FieldType.YEAR else str(int(value))
        return f"{value:,.2f}".rstrip("0").rstrip(".")
    if isinstance(value, int) and kind != FieldType.YEAR:
        return f"{value:,}"
    return clean_text(str(value))


class StartupProfile(BaseModel):
    """Normalised startup record, independent of the source file format."""

    model_config = ConfigDict(str_strip_whitespace=True)

    name: str = Field(default="Unnamed Company")
    data: Dict[str, DataPoint] = Field(default_factory=dict)
    slides: List[SlideRef] = Field(default_factory=list)
    source_file: Optional[str] = None
    source_type: Optional[str] = None
    parsed_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    extraction_warnings: List[str] = Field(default_factory=list)

    # -- field access ------------------------------------------------------ #

    def point(self, key: str) -> DataPoint:
        """Always returns a DataPoint; MISSING when absent."""
        return self.data.get(key) or DataPoint.missing()

    def get(self, key: str, default: Any = None) -> Any:
        point = self.data.get(key)
        return point.value if point and point.is_present else default

    def set(self, key: str, point: DataPoint) -> None:
        if key not in FIELD_REGISTRY:
            raise KeyError(f"Unknown startup field: {key}")
        if point.is_present:
            self.data[key] = point

    def set_value(
        self,
        key: str,
        value: Any,
        *,
        source: str = "User input",
        provenance: Provenance = Provenance.PROVIDED,
        confidence: float = 1.0,
    ) -> None:
        if value in (None, "", [], {}):
            return
        self.set(
            key,
            DataPoint(
                value=value, source=source, confidence=confidence, provenance=provenance
            ),
        )

    def source_of(self, key: str) -> str:
        point = self.data.get(key)
        if not point or not point.is_present:
            return "Missing"
        return point.source or point.provenance.value

    def present_fields(self) -> List[str]:
        return [key for key, point in self.data.items() if point.is_present]

    def missing_fields(self, keys: Optional[Iterable[str]] = None) -> List[str]:
        candidates = list(keys) if keys is not None else list(FIELD_REGISTRY)
        return [key for key in candidates if not self.point(key).is_present]

    def completeness(self, keys: Optional[Iterable[str]] = None) -> float:
        candidates = list(keys) if keys is not None else list(FIELD_REGISTRY)
        if not candidates:
            return 0.0
        present = sum(1 for key in candidates if self.point(key).is_present)
        return present / len(candidates)

    # -- typed convenience accessors --------------------------------------- #

    @property
    def company_name(self) -> str:
        return clean_text(self.get("company_name") or self.name) or "Unnamed Company"

    @property
    def normalized_stage(self) -> Optional[str]:
        return normalize_stage(self.get("stage"))

    @property
    def normalized_sector(self) -> Optional[str]:
        sectors = self.normalized_sectors
        return sectors[0] if sectors else None

    @property
    def normalized_sectors(self) -> List[str]:
        """Canonical sectors, with an explicit statement outranking inference.

        A company that says "Healthcare" is healthcare even if its deck talks at
        length about manufacturing; the wider text only fills in behind it.
        """
        ranked: List[str] = []
        # The stated sector outranks the stated subsector, which outranks
        # anything only implied by the surrounding narrative.
        for part in (self.get("sector"), self.get("subsector")):
            if not part:
                continue
            for sector in normalize_sectors(clean_text(str(part)), limit=2):
                if sector not in ranked:
                    ranked.append(sector)
        for sector in normalize_sectors(self._sector_text()):
            if sector not in ranked:
                ranked.append(sector)
        return ranked[:3]

    def _sector_text(self) -> str:
        parts = [
            self.get("sector"),
            self.get("subsector"),
            self.get("technology_category"),
            self.get("description"),
            self.get("product"),
        ]
        return " ".join(clean_text(p) for p in parts if p)

    @property
    def normalized_business_model(self) -> Optional[str]:
        return normalize_business_model(
            " ".join(
                clean_text(p)
                for p in [self.get("business_model"), self.get("description")]
                if p
            )
        )

    @property
    def hq_geography_tokens(self) -> set:
        return normalize_geography(self.get("headquarters"))

    @property
    def target_geography_tokens(self) -> set:
        return normalize_geography(self.get("target_geography"))

    def money(self, key: str) -> Optional[float]:
        return parse_money(self.get(key))

    def percent(self, key: str) -> Optional[float]:
        return parse_percent(self.get(key))

    def number(self, key: str) -> Optional[float]:
        return parse_number(self.get(key))

    def year(self, key: str) -> Optional[int]:
        return parse_year(self.get(key))

    @property
    def best_revenue(self) -> Optional[float]:
        """Revenue, ARR or annualised MRR -- whichever is available."""
        for key in ("revenue", "arr"):
            value = self.money(key)
            if value:
                return value
        mrr = self.money("mrr")
        return mrr * 12 if mrr else None

    @property
    def remaining_allocation(self) -> Optional[float]:
        raise_amount = self.money("raise_amount")
        if raise_amount is None:
            return None
        committed = self.money("amount_committed") or 0.0
        return max(0.0, raise_amount - committed)

    @property
    def subsector_tokens(self) -> set:
        return token_set([self.get("subsector"), self.get("technology_category")])

    def text_blob(self, include_deck: bool = True) -> str:
        """Concatenated searchable text, used for thematic keyword matching."""
        parts: List[str] = [self.company_name]
        for key in TEXT_BLOB_FIELDS:
            value = self.get(key)
            if isinstance(value, list):
                parts.extend(clean_text(str(item)) for item in value)
            elif value:
                parts.append(clean_text(str(value)))
        if include_deck and self.slides:
            parts.extend(slide.text for slide in self.slides)
        return " ".join(part for part in parts if part)

    def theme_tokens(self, include_deck: bool = True) -> set:
        return tokenize(self.text_blob(include_deck=include_deck))

    def descriptor_tokens(self) -> set:
        """Tokens describing what the company does (no deck noise)."""
        return tokenize(self.text_blob(include_deck=False))

    # -- provenance report -------------------------------------------------- #

    def provenance_table(self) -> List[Dict[str, Any]]:
        """One row per field. ``value`` is raw; ``display`` is formatted for people."""
        rows: List[Dict[str, Any]] = []
        for key, spec in FIELD_REGISTRY.items():
            point = self.point(key)
            rows.append(
                {
                    "field": spec.label,
                    "key": key,
                    "category": spec.category.value,
                    "value": point.value,
                    "display": display_value(key, point.value),
                    "provenance": point.provenance.value,
                    "source": point.source or "",
                    "confidence": round(point.confidence, 2),
                }
            )
        return rows

    @classmethod
    def from_dict(cls, payload: Dict[str, Any]) -> "StartupProfile":
        """Build a profile from a plain dict.

        Accepts either the full serialised form (``{"data": {...}}``) or a flat
        mapping of field keys to raw values, which are labelled ``PROVIDED``.
        """
        if "data" in payload and isinstance(payload.get("data"), dict):
            sample = next(iter(payload["data"].values()), None)
            if sample is None or isinstance(sample, dict):
                return cls.model_validate(payload)
        profile = cls(name=clean_text(payload.get("name") or payload.get("company_name") or "Unnamed Company"))
        source = payload.get("_source", "Manual entry")
        for key, value in payload.items():
            if key.startswith("_") or key == "name":
                continue
            if key in FIELD_REGISTRY:
                profile.set_value(key, value, source=source)
        if not profile.get("company_name"):
            profile.set_value("company_name", profile.name, source=source)
        profile.name = profile.company_name
        return profile

    def to_dict(self) -> Dict[str, Any]:
        return self.model_dump(mode="json")


__all__ = [
    "CORE_FIELDS",
    "FIELD_REGISTRY",
    "display_value",
    "FINANCIAL_FIELDS",
    "FieldCategory",
    "FieldSpec",
    "FieldType",
    "DataPoint",
    "Provenance",
    "SlideRef",
    "StartupProfile",
    "TERM_FIELDS",
]
