"""Normalisation helpers: money, percentages, stages, sectors and geographies.

The matching engine never compares raw strings. Everything is funnelled through
this module so that "Series A", "series-a" and "A round" all collapse to the
same canonical token, and so that "$2.5M", "USD 2,500,000" and "2.5 million"
all collapse to the same float.

The taxonomies below are intentionally data-driven: adding a synonym is a
one-line edit and requires no change to the scoring logic.
"""

from __future__ import annotations

import math
import re
import unicodedata
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

# --------------------------------------------------------------------------- #
# Generic text helpers
# --------------------------------------------------------------------------- #

_WORD_RE = re.compile(r"[a-z0-9][a-z0-9+#.\-]*")

STOPWORDS: Set[str] = {
    "a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "has", "have",
    "in", "into", "is", "it", "its", "of", "on", "or", "our", "that", "the",
    "their", "them", "there", "these", "they", "this", "to", "was", "we", "were",
    "will", "with", "your", "company", "companies", "startup", "startups",
    "business", "solution", "solutions", "platform", "platforms", "technology",
    "technologies", "based", "using", "use", "new", "focus", "focused",
}


def clean_text(value: Optional[str]) -> str:
    """Collapse whitespace and normalise unicode punctuation to ASCII-ish."""
    if not value:
        return ""
    text = unicodedata.normalize("NFKC", str(value))
    text = (
        text.replace("’", "'")
        .replace("‘", "'")
        .replace("“", '"')
        .replace("”", '"')
        .replace("–", "-")
        .replace("—", "-")
        .replace(" ", " ")
    )
    return re.sub(r"\s+", " ", text).strip()


_MD_EMPHASIS = re.compile(r"(\*\*|__|\*|`)(?=\S)(.+?)(?<=\S)\1")
_MD_LEFTOVER = re.compile(r"\*\*|__|`|^#{1,6}\s+|^\s*[-*•]\s+", re.MULTILINE)


def strip_markdown(value: Optional[str]) -> str:
    """Plain text from model prose: drop emphasis markers, headings and bullets.

    Report text is rendered into HTML, PDF and Word by our own code, so stray
    ``**bold**`` from a model would otherwise print literally.
    """
    if not value:
        return ""
    text = _MD_EMPHASIS.sub(r"\2", str(value))
    return clean_text(_MD_LEFTOVER.sub("", text))


def slugify(value: Optional[str]) -> str:
    """Lower-case, punctuation-free key suitable for dictionary lookups."""
    text = clean_text(value).lower()
    text = re.sub(r"[^a-z0-9]+", "_", text)
    return text.strip("_")


def tokenize(value: Optional[str], drop_stopwords: bool = True) -> Set[str]:
    """Return the informative lower-case word tokens in ``value``."""
    text = clean_text(value).lower()
    tokens = set(_WORD_RE.findall(text))
    if drop_stopwords:
        tokens -= STOPWORDS
    return {t for t in tokens if len(t) > 2 or t in {"ai", "ip", "us", "uk", "eu"}}


def token_set(values: Iterable[Optional[str]]) -> Set[str]:
    """Union of tokens across an iterable of strings."""
    out: Set[str] = set()
    for value in values or []:
        out |= tokenize(value)
    return out


def jaccard(left: Set[str], right: Set[str]) -> float:
    """Jaccard similarity, 0.0 when either side is empty."""
    if not left or not right:
        return 0.0
    return len(left & right) / len(left | right)


def coverage(needles: Set[str], haystack: Set[str]) -> float:
    """Fraction of ``needles`` present in ``haystack`` (0.0 if no needles)."""
    if not needles:
        return 0.0
    return len(needles & haystack) / len(needles)


def truncate(value: str, limit: int, ellipsis: str = "...") -> str:
    """Hard-truncate a string for fixed-width report cells."""
    text = clean_text(value)
    if len(text) <= limit:
        return text
    if limit <= len(ellipsis):
        return text[:limit]
    return text[: limit - len(ellipsis)].rstrip() + ellipsis


# --------------------------------------------------------------------------- #
# Numbers, money and percentages
# --------------------------------------------------------------------------- #

_MULTIPLIERS: Dict[str, float] = {
    "k": 1e3,
    "thousand": 1e3,
    "m": 1e6,
    "mm": 1e6,
    "mn": 1e6,
    "million": 1e6,
    "b": 1e9,
    "bn": 1e9,
    "billion": 1e9,
    "t": 1e12,
    "tn": 1e12,
    "trillion": 1e12,
}

_CURRENCY_CHARS = "$€£¥₹"

_MONEY_RE = re.compile(
    r"(?P<cur>[" + _CURRENCY_CHARS + r"]|usd|eur|gbp|aud|cad|inr)?\s*"
    r"(?P<num>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)\s*"
    r"(?P<mult>k|mm|mn|m|bn|b|tn|t|thousand|million|billion|trillion)?\b",
    re.IGNORECASE,
)

_PERCENT_RE = re.compile(r"(?P<num>\d+(?:\.\d+)?)\s*%")
_MULTIPLE_RE = re.compile(r"(?P<num>\d+(?:\.\d+)?)\s*x\b", re.IGNORECASE)
_YEAR_RE = re.compile(r"\b(19[5-9]\d|20[0-4]\d)\b")


def parse_number(value) -> Optional[float]:
    """Parse a bare number that may carry thousands separators."""
    if value is None:
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value) if math.isfinite(float(value)) else None
    text = clean_text(str(value)).replace(",", "")
    match = re.search(r"-?\d+(?:\.\d+)?", text)
    return float(match.group()) if match else None


def parse_money(value, *, require_currency: bool = False) -> Optional[float]:
    """Parse a monetary amount into a float number of currency units.

    Handles ``$2.5M``, ``USD 2,500,000``, ``2.5 million``, ``£800k``. Currency
    is deliberately *not* converted -- TEN Capital mandates are USD-denominated
    and cross-currency conversion would silently fabricate precision.
    """
    if value is None:
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value) if math.isfinite(float(value)) else None
    text = clean_text(str(value))
    if not text:
        return None
    match = _MONEY_RE.search(text)
    if not match:
        return None
    if require_currency and not match.group("cur"):
        return None
    number = float(match.group("num").replace(",", ""))
    mult = (match.group("mult") or "").lower()
    if mult:
        number *= _MULTIPLIERS.get(mult, 1.0)
    return number


def parse_percent(value) -> Optional[float]:
    """Parse a percentage into a float in percent units (``12.5`` for 12.5%)."""
    if value is None:
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        number = float(value)
        # Tolerate fractional input such as 0.12 meaning 12%.
        return number * 100.0 if 0 < number <= 1 else number
    text = clean_text(str(value))
    match = _PERCENT_RE.search(text)
    if match:
        return float(match.group("num"))
    return parse_number(text)


def parse_multiple(value) -> Optional[float]:
    """Parse a return multiple such as ``10x`` or ``"10 x"``."""
    if value is None:
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    text = clean_text(str(value))
    match = _MULTIPLE_RE.search(text)
    if match:
        return float(match.group("num"))
    return parse_number(text)


def parse_year(value) -> Optional[int]:
    """Extract a plausible founding/vintage year."""
    if value is None:
        return None
    if isinstance(value, int) and 1950 <= value <= 2049:
        return value
    match = _YEAR_RE.search(clean_text(str(value)))
    return int(match.group()) if match else None


def format_money(value: Optional[float], *, currency: str = "$") -> str:
    """Render a float as a compact analyst-readable money string."""
    if value is None:
        return "n/a"
    magnitude = abs(value)
    if magnitude >= 1e9:
        return f"{currency}{value / 1e9:.2f}B".replace(".00B", "B")
    if magnitude >= 1e6:
        return f"{currency}{value / 1e6:.2f}M".replace(".00M", "M")
    if magnitude >= 1e3:
        return f"{currency}{value / 1e3:.0f}K"
    return f"{currency}{value:,.0f}"


def format_percent(value: Optional[float], decimals: int = 1) -> str:
    if value is None:
        return "n/a"
    return f"{value:.{decimals}f}%"


def safe_ratio(numerator: Optional[float], denominator: Optional[float]) -> Optional[float]:
    if numerator is None or denominator in (None, 0):
        return None
    return numerator / denominator


def clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


# --------------------------------------------------------------------------- #
# Stage taxonomy
# --------------------------------------------------------------------------- #

STAGE_ORDER: List[str] = [
    "idea",
    "pre_seed",
    "seed",
    "series_a",
    "series_b",
    "series_c",
    "series_d_plus",
    "growth",
    "pre_ipo",
]

STAGE_LABELS: Dict[str, str] = {
    "idea": "Idea / Concept",
    "pre_seed": "Pre-Seed",
    "seed": "Seed",
    "series_a": "Series A",
    "series_b": "Series B",
    "series_c": "Series C",
    "series_d_plus": "Series D+",
    "growth": "Growth",
    "pre_ipo": "Pre-IPO",
}

_STAGE_SYNONYMS: Dict[str, str] = {
    "idea": "idea",
    "concept": "idea",
    "ideation": "idea",
    "formation": "idea",
    "friends_and_family": "pre_seed",
    "pre_seed": "pre_seed",
    "preseed": "pre_seed",
    "pre_seed_round": "pre_seed",
    "angel": "pre_seed",
    "angel_round": "pre_seed",
    "seed": "seed",
    "seed_round": "seed",
    "seed_stage": "seed",
    "seed_extension": "seed",
    "seed_plus": "seed",
    "post_seed": "seed",
    "pre_series_a": "seed",
    "series_a": "series_a",
    "series_a_round": "series_a",
    "a_round": "series_a",
    "a": "series_a",
    "series_a1": "series_a",
    "series_b": "series_b",
    "b_round": "series_b",
    "b": "series_b",
    "series_c": "series_c",
    "c_round": "series_c",
    "c": "series_c",
    "series_d": "series_d_plus",
    "series_e": "series_d_plus",
    "series_f": "series_d_plus",
    "late_stage": "growth",
    "growth": "growth",
    "growth_equity": "growth",
    "expansion": "growth",
    "pre_ipo": "pre_ipo",
    "preipo": "pre_ipo",
    "crossover": "pre_ipo",
    "early_stage": "seed",
    "early": "seed",
}


def normalize_stage(value: Optional[str]) -> Optional[str]:
    """Map a free-text financing stage onto a canonical stage key."""
    if not value:
        return None
    key = slugify(value)
    if key in _STAGE_SYNONYMS:
        return _STAGE_SYNONYMS[key]
    # Longest-synonym-first substring match, so "series_a_bridge" -> series_a.
    for synonym in sorted(_STAGE_SYNONYMS, key=len, reverse=True):
        if len(synonym) < 4:
            continue
        if synonym in key:
            return _STAGE_SYNONYMS[synonym]
    return None


def stage_label(stage: Optional[str]) -> str:
    if not stage:
        return "Unknown"
    return STAGE_LABELS.get(stage, stage.replace("_", " ").title())


def stage_distance(left: Optional[str], right: Optional[str]) -> Optional[int]:
    """Ordinal distance between two canonical stages."""
    if not left or not right:
        return None
    if left not in STAGE_ORDER or right not in STAGE_ORDER:
        return None
    return abs(STAGE_ORDER.index(left) - STAGE_ORDER.index(right))


# --------------------------------------------------------------------------- #
# Sector taxonomy
# --------------------------------------------------------------------------- #

SECTOR_KEYWORDS: Dict[str, Set[str]] = {
    "healthcare": {
        "health", "healthcare", "medical", "medicine", "clinic", "clinical",
        "patient", "hospital", "provider", "payor", "payer", "care",
        "telehealth", "digital health", "healthtech", "life science",
        "life sciences", "wellness", "behavioral health",
    },
    "biotech": {
        "biotech", "biotechnology", "therapeutic", "therapeutics", "drug",
        "pharma", "pharmaceutical", "preclinical", "fda", "molecule",
        "oncology", "clinical trial", "biopharma", "gene therapy", "vaccine",
        "orphan", "compound", "assay", "biomarker",
    },
    "medtech": {
        "medtech", "medical device", "device", "diagnostic", "diagnostics",
        "imaging", "implant", "surgical", "510k", "510(k)", "pma", "wearable",
    },
    "fintech": {
        "fintech", "payments", "payment", "lending", "banking", "bank",
        "credit", "insurance", "insurtech", "wealth", "wealthtech", "trading",
        "capital markets", "compliance", "regtech", "embedded finance",
    },
    "software": {
        "software", "saas", "b2b saas", "enterprise software", "application",
        "api", "developer tools", "devtools", "workflow", "productivity",
        "collaboration", "vertical saas", "cloud",
    },
    "ai": {
        "ai", "artificial intelligence", "machine learning", "ml", "llm",
        "deep learning", "generative", "nlp", "computer vision", "foundation model",
        "agentic", "predictive",
    },
    "data_infrastructure": {
        "data", "database", "data infrastructure", "analytics", "data warehouse",
        "etl", "observability", "streaming", "vector", "pipeline",
    },
    "cybersecurity": {
        "cybersecurity", "security", "infosec", "zero trust", "threat",
        "identity", "encryption", "soc", "endpoint", "vulnerability",
    },
    "climate": {
        "climate", "cleantech", "carbon", "decarbonization", "renewable",
        "solar", "wind", "battery", "energy storage", "grid", "emissions",
        "sustainability", "hydrogen", "geothermal", "energy",
    },
    "industrial": {
        "industrial", "manufacturing", "factory", "automation", "robotics",
        "robot", "robots", "supply chain", "logistics", "warehouse",
        "warehouse automation", "fulfillment", "material handling",
        "3d printing", "additive manufacturing", "materials",
    },
    "consumer": {
        "consumer", "d2c", "dtc", "ecommerce", "e-commerce", "retail", "brand",
        "marketplace", "subscription", "social", "creator", "gaming", "food",
        "beverage", "travel",
    },
    "proptech": {
        "proptech", "real estate", "construction", "contech", "property",
        "housing", "facilities",
    },
    "edtech": {
        "edtech", "education", "learning", "training", "upskilling",
        "workforce development", "curriculum", "school", "university",
    },
    "agtech": {
        "agtech", "agriculture", "farming", "crop", "soil", "food security",
        "aquaculture", "precision agriculture", "livestock",
    },
    "mobility": {
        "mobility", "transportation", "automotive", "ev", "electric vehicle",
        "fleet", "autonomous", "rail", "aviation", "maritime", "shipping",
    },
    "aerospace_defense": {
        "aerospace", "space", "satellite", "defense", "defence", "dual use",
        "govtech", "national security", "launch", "uav", "drone",
    },
    "semiconductors": {
        "semiconductor", "semiconductors", "chip", "chips", "silicon", "photonic",
        "photonics", "fab", "asic", "rf", "quantum",
    },
    "hr_tech": {
        "hr tech", "hrtech", "recruiting", "talent", "staffing", "payroll",
        "benefits", "future of work",
    },
    "legal_tech": {"legal tech", "legaltech", "legal", "contract", "litigation", "law"},
    "media": {
        "media", "entertainment", "content", "publishing", "streaming media",
        "advertising", "adtech", "marketing",
    },
    "web3": {
        "web3", "blockchain", "crypto", "token", "defi", "digital asset",
        "distributed ledger",
    },
}

SECTOR_LABELS: Dict[str, str] = {
    "healthcare": "Healthcare",
    "biotech": "Biotech / Therapeutics",
    "medtech": "Medical Devices / Diagnostics",
    "fintech": "Fintech",
    "software": "Software / SaaS",
    "ai": "Artificial Intelligence",
    "data_infrastructure": "Data Infrastructure",
    "cybersecurity": "Cybersecurity",
    "climate": "Climate / Energy",
    "industrial": "Industrial / Manufacturing",
    "consumer": "Consumer",
    "proptech": "Real Estate / Construction",
    "edtech": "Education",
    "agtech": "Agriculture / Food",
    "mobility": "Mobility / Transportation",
    "aerospace_defense": "Aerospace / Defense",
    "semiconductors": "Semiconductors / Deep Tech",
    "hr_tech": "HR / Future of Work",
    "legal_tech": "Legal Tech",
    "media": "Media / Marketing",
    "web3": "Web3 / Digital Assets",
}

# Sectors that are close cousins. Used for partial sector credit.
SECTOR_ADJACENCY: Dict[str, Set[str]] = {
    "healthcare": {"biotech", "medtech", "ai", "data_infrastructure"},
    "biotech": {"healthcare", "medtech", "agtech"},
    "medtech": {"healthcare", "biotech", "semiconductors"},
    "fintech": {"software", "ai", "data_infrastructure", "web3"},
    "software": {"ai", "data_infrastructure", "cybersecurity", "fintech", "hr_tech"},
    "ai": {"software", "data_infrastructure", "semiconductors", "healthcare"},
    "data_infrastructure": {"software", "ai", "cybersecurity"},
    "cybersecurity": {"software", "data_infrastructure", "aerospace_defense"},
    "climate": {"industrial", "mobility", "agtech", "semiconductors"},
    "industrial": {"climate", "mobility", "semiconductors", "software"},
    "consumer": {"media", "proptech", "edtech", "agtech"},
    "proptech": {"consumer", "industrial", "climate"},
    "edtech": {"consumer", "hr_tech", "software"},
    "agtech": {"climate", "biotech", "industrial"},
    "mobility": {"climate", "industrial", "aerospace_defense"},
    "aerospace_defense": {"mobility", "semiconductors", "cybersecurity"},
    "semiconductors": {"ai", "industrial", "aerospace_defense"},
    "hr_tech": {"software", "edtech"},
    "legal_tech": {"software", "ai"},
    "media": {"consumer", "ai", "software"},
    "web3": {"fintech", "data_infrastructure"},
}


def normalize_sector(value: Optional[str]) -> Optional[str]:
    """Map free text onto the single best-fitting canonical sector."""
    matches = normalize_sectors(value)
    return matches[0] if matches else None


def normalize_sectors(value: Optional[str], limit: int = 3) -> List[str]:
    """Map free text onto canonical sectors, ranked by keyword hit strength."""
    text = clean_text(value).lower()
    if not text:
        return []
    scores: Dict[str, float] = {}
    for sector, keywords in SECTOR_KEYWORDS.items():
        score = 0.0
        for keyword in keywords:
            if " " in keyword:
                if keyword in text:
                    score += 2.0 + 0.1 * len(keyword.split())
            elif re.search(rf"\b{re.escape(keyword)}\b", text):
                score += 1.0
        if score:
            scores[sector] = score
    ranked = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))
    return [sector for sector, _ in ranked[:limit]]


def sector_label(sector: Optional[str]) -> str:
    if not sector:
        return "Unclassified"
    return SECTOR_LABELS.get(sector, sector.replace("_", " ").title())


def sector_relationship(left: Optional[str], right: Optional[str]) -> str:
    """``exact``, ``adjacent`` or ``distinct`` for a pair of canonical sectors."""
    if not left or not right:
        return "unknown"
    if left == right:
        return "exact"
    if right in SECTOR_ADJACENCY.get(left, set()):
        return "adjacent"
    return "distinct"


# --------------------------------------------------------------------------- #
# Geography taxonomy
# --------------------------------------------------------------------------- #

_US_STATES: Dict[str, str] = {
    "alabama": "al", "alaska": "ak", "arizona": "az", "arkansas": "ar",
    "california": "ca", "colorado": "co", "connecticut": "ct", "delaware": "de",
    "florida": "fl", "georgia": "ga", "hawaii": "hi", "idaho": "id",
    "illinois": "il", "indiana": "in", "iowa": "ia", "kansas": "ks",
    "kentucky": "ky", "louisiana": "la", "maine": "me", "maryland": "md",
    "massachusetts": "ma", "michigan": "mi", "minnesota": "mn",
    "mississippi": "ms", "missouri": "mo", "montana": "mt", "nebraska": "ne",
    "nevada": "nv", "new hampshire": "nh", "new jersey": "nj",
    "new mexico": "nm", "new york": "ny", "north carolina": "nc",
    "north dakota": "nd", "ohio": "oh", "oklahoma": "ok", "oregon": "or",
    "pennsylvania": "pa", "rhode island": "ri", "south carolina": "sc",
    "south dakota": "sd", "tennessee": "tn", "texas": "tx", "utah": "ut",
    "vermont": "vt", "virginia": "va", "washington": "wa",
    "west virginia": "wv", "wisconsin": "wi", "wyoming": "wy",
    "district of columbia": "dc",
}

_US_CITIES: Dict[str, str] = {
    "austin": "texas", "dallas": "texas", "houston": "texas",
    "san antonio": "texas", "fort worth": "texas",
    "san francisco": "california", "bay area": "california",
    "silicon valley": "california", "palo alto": "california",
    "los angeles": "california", "san diego": "california",
    "menlo park": "california", "oakland": "california",
    "new york city": "new york", "nyc": "new york", "brooklyn": "new york",
    "boston": "massachusetts", "cambridge": "massachusetts",
    "seattle": "washington", "chicago": "illinois", "denver": "colorado",
    "boulder": "colorado", "miami": "florida", "atlanta": "georgia",
    "nashville": "tennessee", "raleigh": "north carolina",
    "durham": "north carolina", "philadelphia": "pennsylvania",
    "pittsburgh": "pennsylvania", "phoenix": "arizona",
    "salt lake city": "utah", "minneapolis": "minnesota",
    "washington dc": "district of columbia", "san jose": "california",
}

# country -> parent regions (transitively expanded at lookup time)
_COUNTRY_REGIONS: Dict[str, Set[str]] = {
    "united states": {"north america", "us", "usa", "americas"},
    "canada": {"north america", "americas"},
    "mexico": {"north america", "latin america", "americas"},
    "united kingdom": {"europe", "uk", "emea"},
    "ireland": {"europe", "emea"},
    "germany": {"europe", "dach", "emea"},
    "austria": {"europe", "dach", "emea"},
    "switzerland": {"europe", "dach", "emea"},
    "france": {"europe", "emea"},
    "spain": {"europe", "emea"},
    "portugal": {"europe", "emea"},
    "italy": {"europe", "emea"},
    "netherlands": {"europe", "benelux", "emea"},
    "belgium": {"europe", "benelux", "emea"},
    "sweden": {"europe", "nordics", "emea"},
    "norway": {"europe", "nordics", "emea"},
    "denmark": {"europe", "nordics", "emea"},
    "finland": {"europe", "nordics", "emea"},
    "poland": {"europe", "cee", "emea"},
    "israel": {"middle east", "emea"},
    "united arab emirates": {"middle east", "gcc", "mena", "emea"},
    "saudi arabia": {"middle east", "gcc", "mena", "emea"},
    "qatar": {"middle east", "gcc", "mena", "emea"},
    "egypt": {"middle east", "africa", "mena", "emea"},
    "nigeria": {"africa", "emea"},
    "kenya": {"africa", "emea"},
    "south africa": {"africa", "emea"},
    "india": {"asia", "south asia", "apac"},
    "singapore": {"asia", "southeast asia", "apac"},
    "indonesia": {"asia", "southeast asia", "apac"},
    "japan": {"asia", "apac"},
    "south korea": {"asia", "apac"},
    "china": {"asia", "apac", "greater china"},
    "hong kong": {"asia", "apac", "greater china"},
    "taiwan": {"asia", "apac", "greater china"},
    "australia": {"oceania", "apac", "anz"},
    "new zealand": {"oceania", "apac", "anz"},
    "brazil": {"latin america", "americas"},
    "argentina": {"latin america", "americas"},
    "chile": {"latin america", "americas"},
    "colombia": {"latin america", "americas"},
}

_COUNTRY_ALIASES: Dict[str, str] = {
    "us": "united states", "u s": "united states", "usa": "united states",
    "u s a": "united states", "america": "united states",
    "united states of america": "united states", "stateside": "united states",
    "uk": "united kingdom", "u k": "united kingdom",
    "great britain": "united kingdom", "britain": "united kingdom",
    "england": "united kingdom", "scotland": "united kingdom",
    "wales": "united kingdom", "northern ireland": "united kingdom",
    "uae": "united arab emirates", "dubai": "united arab emirates",
    "abu dhabi": "united arab emirates", "ksa": "saudi arabia",
    "riyadh": "saudi arabia", "korea": "south korea", "prc": "china",
    "tel aviv": "israel", "london": "united kingdom", "berlin": "germany",
    "paris": "france", "amsterdam": "netherlands", "toronto": "canada",
    "vancouver": "canada", "montreal": "canada", "bangalore": "india",
    "bengaluru": "india", "mumbai": "india", "delhi": "india",
    "sydney": "australia", "melbourne": "australia", "tokyo": "japan",
    "sao paulo": "brazil", "nairobi": "kenya", "lagos": "nigeria",
    "zurich": "switzerland", "stockholm": "sweden", "copenhagen": "denmark",
    "dublin": "ireland", "madrid": "spain", "lisbon": "portugal",
    "milan": "italy", "seoul": "south korea", "shanghai": "china",
    "beijing": "china", "jakarta": "indonesia",
}

_REGION_ALIASES: Dict[str, str] = {
    "north america": "north america", "na": "north america",
    "latam": "latin america", "latin america": "latin america",
    "south america": "latin america", "americas": "americas",
    "europe": "europe", "eu": "europe", "european union": "europe",
    "western europe": "europe", "eastern europe": "cee", "cee": "cee",
    "nordics": "nordics", "nordic": "nordics", "scandinavia": "nordics",
    "dach": "dach", "benelux": "benelux", "emea": "emea",
    "middle east": "middle east", "mena": "mena", "gcc": "gcc",
    "africa": "africa", "sub saharan africa": "africa",
    "asia": "asia", "apac": "apac", "asia pacific": "apac",
    "southeast asia": "southeast asia", "sea": "southeast asia",
    "south asia": "south asia", "greater china": "greater china",
    "oceania": "oceania", "anz": "anz", "australia new zealand": "anz",
    "global": "global", "worldwide": "global", "international": "global",
    "any": "global", "anywhere": "global", "no preference": "global",
}


def _expand_us_terms(term: str) -> Optional[Set[str]]:
    """Expand a US city/state term into its full geography token set."""
    state = None
    if term in _US_STATES:
        state = term
    elif term in _US_CITIES:
        state = _US_CITIES[term]
    elif len(term) == 2 and term in set(_US_STATES.values()):
        state = next(name for name, code in _US_STATES.items() if code == term)
    if state is None:
        return None
    tokens = {state, _US_STATES[state], "united states"}
    tokens |= _COUNTRY_REGIONS["united states"]
    return tokens


def normalize_geography(value: Optional[str]) -> Set[str]:
    """Expand a location string into a hierarchical set of geography tokens.

    ``"Austin, TX"`` -> ``{austin, texas, tx, united states, us, usa,
    north america, americas, global}`` so that a mandate expressed at any level
    of the hierarchy can be matched by simple set intersection.
    """
    text = clean_text(value).lower()
    if not text:
        return set()
    tokens: Set[str] = set()
    parts = [p.strip() for p in re.split(r"[,/;|]| and | & ", text) if p.strip()]
    parts.append(text)
    for part in parts:
        part = re.sub(r"[^a-z0-9 ]+", " ", part).strip()
        part = re.sub(r"\s+", " ", part)
        if not part:
            continue
        tokens.add(part)
        if part in _COUNTRY_ALIASES:
            part = _COUNTRY_ALIASES[part]
            tokens.add(part)
        if part in _REGION_ALIASES:
            tokens.add(_REGION_ALIASES[part])
        if part in _COUNTRY_REGIONS:
            tokens.add(part)
            tokens |= _COUNTRY_REGIONS[part]
        expanded = _expand_us_terms(part)
        if expanded:
            tokens |= expanded
    return {t for t in tokens if t}


def geography_label(value: Optional[str]) -> str:
    return clean_text(value).title() if value else "Unknown"


def geography_match(
    candidate: Optional[str], mandate: Sequence[str]
) -> Tuple[bool, Optional[str]]:
    """Does ``candidate`` fall inside any mandate geography? Returns (hit, which)."""
    if not candidate or not mandate:
        return False, None
    candidate_tokens = normalize_geography(candidate)
    # "Global" is only ever produced by an explicit global/worldwide term, never
    # by the country hierarchy, so it is safe to treat as a wildcard on either
    # side: a global mandate accepts any company, and a globally-targeted
    # company satisfies any mandate geography.
    candidate_is_global = "global" in candidate_tokens
    for entry in mandate:
        entry_tokens = normalize_geography(entry)
        if not entry_tokens:
            continue
        if "global" in entry_tokens or candidate_is_global:
            return True, entry
        if candidate_tokens & entry_tokens:
            return True, entry
    return False, None


# --------------------------------------------------------------------------- #
# Business model taxonomy
# --------------------------------------------------------------------------- #

BUSINESS_MODEL_KEYWORDS: Dict[str, Set[str]] = {
    "b2b_saas": {"b2b saas", "saas", "software as a service", "subscription software"},
    "b2b": {"b2b", "enterprise", "business to business"},
    "b2c": {"b2c", "consumer", "direct to consumer", "d2c", "dtc"},
    "b2b2c": {"b2b2c"},
    "marketplace": {"marketplace", "two sided", "network"},
    "hardware": {"hardware", "device", "equipment", "instrument"},
    "licensing": {"licensing", "license", "royalty", "royalties", "out-license"},
    "services": {"services", "consulting", "managed service", "agency"},
    "usage_based": {"usage based", "transaction fee", "take rate", "per seat"},
    "government": {"government", "public sector", "sbir", "grant funded", "govtech"},
    "pharma_partnership": {"pharma partnership", "co-development", "milestone payments"},
}

BUSINESS_MODEL_LABELS: Dict[str, str] = {
    "b2b_saas": "B2B SaaS",
    "b2b": "B2B",
    "b2c": "B2C",
    "b2b2c": "B2B2C",
    "marketplace": "Marketplace",
    "hardware": "Hardware",
    "licensing": "Licensing / Royalty",
    "services": "Services",
    "usage_based": "Usage-Based",
    "government": "Government / Public Sector",
    "pharma_partnership": "Pharma Partnership",
}


def normalize_business_model(value: Optional[str]) -> Optional[str]:
    text = clean_text(value).lower()
    if not text:
        return None
    best: Optional[str] = None
    best_score = 0.0
    for model, keywords in BUSINESS_MODEL_KEYWORDS.items():
        for keyword in keywords:
            if keyword in text:
                score = len(keyword)
                if score > best_score:
                    best, best_score = model, score
    return best


def business_model_label(model: Optional[str]) -> str:
    if not model:
        return "Unspecified"
    return BUSINESS_MODEL_LABELS.get(model, model.replace("_", " ").title())


def normalize_list(values: Optional[Iterable[Optional[str]]]) -> List[str]:
    """Clean, de-duplicate and drop empties from a list of free-text values."""
    out: List[str] = []
    seen: Set[str] = set()
    for value in values or []:
        text = clean_text(value)
        if not text:
            continue
        key = text.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(text)
    return out


__all__ = [
    "BUSINESS_MODEL_LABELS",
    "SECTOR_ADJACENCY",
    "SECTOR_KEYWORDS",
    "SECTOR_LABELS",
    "STAGE_LABELS",
    "STAGE_ORDER",
    "business_model_label",
    "clamp",
    "clean_text",
    "coverage",
    "format_money",
    "format_percent",
    "geography_label",
    "geography_match",
    "jaccard",
    "normalize_business_model",
    "normalize_geography",
    "normalize_list",
    "normalize_sector",
    "normalize_sectors",
    "normalize_stage",
    "parse_money",
    "parse_multiple",
    "parse_number",
    "parse_percent",
    "parse_year",
    "safe_ratio",
    "sector_label",
    "sector_relationship",
    "slugify",
    "stage_distance",
    "stage_label",
    "token_set",
    "tokenize",
    "truncate",
]
