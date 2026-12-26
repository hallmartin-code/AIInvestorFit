"""Configuration for the Claude API integration.

The matcher works with or without an API key. When a key is present the two
LLM stages are enabled by default; when it is absent every stage degrades to the
deterministic rule-based path and the app keeps working.

Nothing here ever holds a literal key: the key is read from the environment
(``ANTHROPIC_API_KEY``), which is set from a git-ignored ``.env`` locally and
from the Railway dashboard in production.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field, replace
from typing import Optional

# Model IDs are complete as-is; never append a date suffix.
DEFAULT_MODEL = "claude-opus-5-5"
# Set explicitly on every call: claude-opus-5-5 defaults to "medium" otherwise.
DEFAULT_EFFORT = "high"
VALID_EFFORTS = ("low", "medium", "high", "xhigh", "max")

# Published rates, USD per million tokens. Used only for the cost estimate
# shown in the UI; billing is whatever Anthropic invoices.
PRICE_PER_MTOK = {
    "claude-opus-5-5": (4.00, 20.00),
    "claude-opus-5": (5.00, 25.00),
    "claude-opus-4-8": (5.00, 25.00),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-sonnet-5": (2.00, 10.00),
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-haiku-4-5": (1.00, 5.00),
}


def _flag(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, "").strip() or default)
    except ValueError:
        return default


@dataclass(frozen=True)
class LLMSettings:
    """Everything the Claude integration needs, resolved from the environment."""

    api_key: Optional[str] = field(
        default_factory=lambda: (os.getenv("ANTHROPIC_API_KEY") or "").strip() or None
    )
    model: str = field(default_factory=lambda: os.getenv("ITM_LLM_MODEL", DEFAULT_MODEL))
    effort: str = field(default_factory=lambda: os.getenv("ITM_LLM_EFFORT", DEFAULT_EFFORT))

    # Stage toggles. Both default on, but neither can run without a key.
    enabled: bool = field(default_factory=lambda: _flag("ITM_LLM_ENABLED", True))
    use_for_extraction: bool = field(
        default_factory=lambda: _flag("ITM_LLM_EXTRACTION", True)
    )
    use_for_narrative: bool = field(
        default_factory=lambda: _flag("ITM_LLM_NARRATIVE", True)
    )

    max_tokens: int = field(default_factory=lambda: _int("ITM_LLM_MAX_TOKENS", 16000))
    timeout_seconds: float = field(
        default_factory=lambda: float(_int("ITM_LLM_TIMEOUT_SECONDS", 600))
    )
    max_retries: int = field(default_factory=lambda: _int("ITM_LLM_MAX_RETRIES", 3))

    # Decks larger than this are sent in several slide batches rather than
    # truncated -- silently dropping half a deck would be worse than a slow call.
    batch_char_limit: int = field(
        default_factory=lambda: _int("ITM_LLM_BATCH_CHAR_LIMIT", 120_000)
    )

    def __post_init__(self) -> None:
        if self.effort not in VALID_EFFORTS:
            object.__setattr__(self, "effort", DEFAULT_EFFORT)

    @property
    def available(self) -> bool:
        """True when a key is configured and the integration is switched on."""
        return bool(self.api_key) and self.enabled

    @property
    def extraction_enabled(self) -> bool:
        return self.available and self.use_for_extraction

    @property
    def narrative_enabled(self) -> bool:
        return self.available and self.use_for_narrative

    @property
    def key_fingerprint(self) -> str:
        """A safe identifier for logs and the UI. Never the key itself."""
        if not self.api_key:
            return "not set"
        return f"{self.api_key[:11]}...{self.api_key[-4:]}"

    def status_line(self) -> str:
        if not self.api_key:
            return "Claude API: no key configured - using the deterministic engine only."
        if not self.enabled:
            return "Claude API: key present but disabled (ITM_LLM_ENABLED=false)."
        stages = []
        if self.use_for_extraction:
            stages.append("deck extraction")
        if self.use_for_narrative:
            stages.append("written analysis")
        return (
            f"Claude API: {self.model} at {self.effort} effort, "
            f"key {self.key_fingerprint} - "
            + (", ".join(stages) if stages else "no stages enabled")
        )

    def with_overrides(self, **kwargs) -> "LLMSettings":
        return replace(self, **{k: v for k, v in kwargs.items() if v is not None})

    def price_per_mtok(self) -> tuple:
        return PRICE_PER_MTOK.get(self.model, PRICE_PER_MTOK[DEFAULT_MODEL])


def load_llm_settings() -> LLMSettings:
    """Read settings from the current environment."""
    return LLMSettings()


__all__ = [
    "DEFAULT_EFFORT",
    "DEFAULT_MODEL",
    "LLMSettings",
    "PRICE_PER_MTOK",
    "VALID_EFFORTS",
    "load_llm_settings",
]
