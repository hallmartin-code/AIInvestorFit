"""Anthropic client wrapper.

One place that knows how to talk to Claude: client construction, structured
output calls, error classification, retry policy and token accounting. Callers
get a validated pydantic object back or an :class:`LLMUnavailable` they can fall
back from — no partial states, no silent failures.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Type, TypeVar

from pydantic import BaseModel

from .config import LLMSettings, load_llm_settings

logger = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)


class LLMUnavailable(RuntimeError):
    """Raised when Claude cannot be reached or the SDK is not installed.

    Every caller treats this as "fall back to the deterministic path", never as
    a fatal error: an analysis without the LLM is degraded, not broken.
    """


class LLMRefusal(RuntimeError):
    """Raised when the model declined the request on safety grounds."""


@dataclass
class Usage:
    """Token and cost accounting across a run."""

    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    calls: int = 0
    seconds: float = 0.0
    model: str = ""

    def add(self, response: Any, elapsed: float, model: str) -> None:
        usage = getattr(response, "usage", None)
        if usage is not None:
            self.input_tokens += getattr(usage, "input_tokens", 0) or 0
            self.output_tokens += getattr(usage, "output_tokens", 0) or 0
            self.cache_read_tokens += getattr(usage, "cache_read_input_tokens", 0) or 0
            self.cache_write_tokens += getattr(usage, "cache_creation_input_tokens", 0) or 0
        self.calls += 1
        self.seconds += elapsed
        self.model = model or self.model

    def estimated_cost(self, settings: LLMSettings) -> float:
        """Rough USD estimate. Cached reads are billed at ~0.1x input."""
        input_rate, output_rate = settings.price_per_mtok()
        billable_input = self.input_tokens + self.cache_write_tokens * 1.25
        cached = self.cache_read_tokens * 0.1
        return (
            (billable_input + cached) / 1_000_000 * input_rate
            + self.output_tokens / 1_000_000 * output_rate
        )

    def summary(self, settings: LLMSettings) -> str:
        if not self.calls:
            return "No Claude API calls made."
        return (
            f"{self.calls} Claude call(s) on {self.model or settings.model}: "
            f"{self.input_tokens:,} in / {self.output_tokens:,} out"
            + (f", {self.cache_read_tokens:,} cached" if self.cache_read_tokens else "")
            + f", {self.seconds:.1f}s, ~${self.estimated_cost(settings):.3f}"
        )

    def as_dict(self, settings: LLMSettings) -> Dict[str, Any]:
        return {
            "calls": self.calls,
            "model": self.model or settings.model,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cache_read_tokens": self.cache_read_tokens,
            "cache_write_tokens": self.cache_write_tokens,
            "seconds": round(self.seconds, 2),
            "estimated_cost_usd": round(self.estimated_cost(settings), 4),
        }


class ClaudeClient:
    """Thin, explicit wrapper over ``anthropic.Anthropic``."""

    def __init__(self, settings: Optional[LLMSettings] = None) -> None:
        self.settings = settings or load_llm_settings()
        self.usage = Usage(model=self.settings.model)
        self._client: Any = None

    # ------------------------------------------------------------------ #
    # Construction
    # ------------------------------------------------------------------ #

    @property
    def available(self) -> bool:
        return self.settings.available

    def _ensure_client(self) -> Any:
        if self._client is not None:
            return self._client
        if not self.settings.api_key:
            raise LLMUnavailable(
                "No ANTHROPIC_API_KEY configured. Set it in .env locally, or as a "
                "Railway service variable in production."
            )
        try:
            import anthropic  # noqa: F401
        except ImportError as exc:  # pragma: no cover - dependency guard
            raise LLMUnavailable(
                "The 'anthropic' package is not installed; run "
                "'pip install -r requirements.txt'."
            ) from exc

        import anthropic

        self._client = anthropic.Anthropic(
            api_key=self.settings.api_key,
            timeout=self.settings.timeout_seconds,
            max_retries=self.settings.max_retries,
        )
        return self._client

    # ------------------------------------------------------------------ #
    # Calls
    # ------------------------------------------------------------------ #

    def _request_kwargs(self, system: str, user_content: str) -> Dict[str, Any]:
        return {
            "model": self.settings.model,
            "max_tokens": self.settings.max_tokens,
            # Adaptive thinking is the current API for every 4.6+ model; the old
            # budget_tokens form is rejected outright on Opus 5.
            "thinking": {"type": "adaptive"},
            "system": [
                {
                    "type": "text",
                    "text": system,
                    # The system prompt is byte-stable across every call, so it
                    # caches and each subsequent deck pays ~10% for this prefix.
                    "cache_control": {"type": "ephemeral"},
                }
            ],
            "messages": [{"role": "user", "content": user_content}],
        }

    def structured(
        self,
        system: str,
        user_content: str,
        schema: Type[T],
        *,
        effort: Optional[str] = None,
        label: str = "request",
    ) -> T:
        """Run one structured-output call and return the validated model."""
        client = self._ensure_client()
        kwargs = self._request_kwargs(system, user_content)
        kwargs["output_config"] = {"effort": effort or self.settings.effort}
        kwargs["output_format"] = schema

        logger.info(
            "Claude %s: %s, effort=%s, ~%d chars of input",
            label,
            self.settings.model,
            kwargs["output_config"]["effort"],
            len(user_content),
        )
        started = time.perf_counter()
        try:
            response = client.messages.parse(**kwargs)
        except Exception as exc:  # classified below
            raise self._classify(exc, label) from exc
        elapsed = time.perf_counter() - started
        self.usage.add(response, elapsed, self.settings.model)

        stop_reason = getattr(response, "stop_reason", None)
        if stop_reason == "refusal":
            details = getattr(response, "stop_details", None)
            category = getattr(details, "category", None) if details else None
            raise LLMRefusal(
                f"Claude declined the {label} request"
                + (f" (category: {category})" if category else "")
            )
        if stop_reason == "max_tokens":
            raise LLMUnavailable(
                f"The {label} response hit the {self.settings.max_tokens} token cap "
                "before completing. Raise ITM_LLM_MAX_TOKENS and retry."
            )

        parsed = getattr(response, "parsed_output", None)
        if parsed is None:
            raise LLMUnavailable(f"Claude returned no parsable {label} output.")
        logger.info("Claude %s completed in %.1fs", label, elapsed)
        return parsed

    # ------------------------------------------------------------------ #
    # Errors
    # ------------------------------------------------------------------ #

    @staticmethod
    def _classify(exc: Exception, label: str) -> Exception:
        """Map SDK exceptions onto an actionable LLMUnavailable message."""
        try:
            import anthropic
        except ImportError:  # pragma: no cover
            return LLMUnavailable(f"Claude {label} failed: {exc}")

        if isinstance(exc, anthropic.AuthenticationError):
            return LLMUnavailable(
                "Anthropic rejected the API key. Check ANTHROPIC_API_KEY - if the key "
                "was ever shared or committed, rotate it in the Anthropic Console."
            )
        if isinstance(exc, anthropic.PermissionDeniedError):
            return LLMUnavailable(
                "The API key lacks permission for this model. Check the key's "
                "workspace and model access in the Anthropic Console."
            )
        if isinstance(exc, anthropic.NotFoundError):
            return LLMUnavailable(
                f"Model '{load_llm_settings().model}' was not found. Check ITM_LLM_MODEL."
            )
        if isinstance(exc, anthropic.RateLimitError):
            retry_after = "60"
            response = getattr(exc, "response", None)
            if response is not None:
                retry_after = response.headers.get("retry-after", "60")
            return LLMUnavailable(
                f"Rate limited by the Anthropic API; retry in about {retry_after}s."
            )
        if isinstance(exc, anthropic.APIConnectionError):
            return LLMUnavailable(
                "Could not reach the Anthropic API. Check network egress from this host."
            )
        if isinstance(exc, anthropic.APIStatusError):
            status = getattr(exc, "status_code", "?")
            if isinstance(status, int) and status >= 500:
                return LLMUnavailable(
                    f"Anthropic API server error ({status}); the request was retried "
                    "and still failed."
                )
            return LLMUnavailable(
                f"Anthropic API rejected the {label} request ({status}): "
                f"{getattr(exc, 'message', exc)}"
            )
        return LLMUnavailable(f"Claude {label} failed: {exc}")

    # ------------------------------------------------------------------ #
    # Diagnostics
    # ------------------------------------------------------------------ #

    def health_check(self) -> Dict[str, Any]:
        """Cheap round-trip that proves the key, model and network all work."""
        if not self.available:
            return {"ok": False, "detail": self.settings.status_line()}
        try:
            client = self._ensure_client()
            started = time.perf_counter()
            response = client.messages.create(
                model=self.settings.model,
                max_tokens=16,
                messages=[{"role": "user", "content": "Reply with the word: ready"}],
            )
            elapsed = time.perf_counter() - started
            text = next(
                (b.text for b in response.content if getattr(b, "type", "") == "text"), ""
            )
            return {
                "ok": True,
                "model": self.settings.model,
                "latency_seconds": round(elapsed, 2),
                "reply": text.strip()[:40],
                "key": self.settings.key_fingerprint,
            }
        except Exception as exc:
            return {"ok": False, "detail": str(self._classify(exc, "health check"))}


_shared: Optional[ClaudeClient] = None


def get_client(settings: Optional[LLMSettings] = None) -> ClaudeClient:
    """Process-wide client. Pass ``settings`` to build an isolated one."""
    global _shared
    if settings is not None:
        return ClaudeClient(settings)
    if _shared is None:
        _shared = ClaudeClient()
    return _shared


def reset_client() -> None:
    """Drop the shared client (used after settings change, and by tests)."""
    global _shared
    _shared = None


__all__ = [
    "ClaudeClient",
    "LLMRefusal",
    "LLMUnavailable",
    "Usage",
    "get_client",
    "reset_client",
]
