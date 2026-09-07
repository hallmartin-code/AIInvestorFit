"""Configuration for outbound email notifications via Resend.

Named ``notifications`` rather than ``email`` so it cannot shadow the standard
library package.

As with the Claude integration, no key is ever written into source: it comes
from ``RESEND_API_KEY`` in a git-ignored ``.env`` locally and from a Railway
service variable in production. Email is always optional — a failure to send
never fails an analysis.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field, replace
from typing import List, Optional

DEFAULT_FROM = "TEN Capital Matcher <matcher@tencapital.group>"
DEFAULT_TO = "Info@tencapital.group"
DEFAULT_SUBJECT_PREFIX = "[TEN Capital]"

RESEND_ENDPOINT = "https://api.resend.com/emails"
RESEND_DOMAINS_ENDPOINT = "https://api.resend.com/domains"


def _flag(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _recipients(name: str, default: str = "") -> List[str]:
    raw = os.getenv(name, default) or ""
    return [part.strip() for part in raw.replace(";", ",").split(",") if part.strip()]


@dataclass(frozen=True)
class EmailSettings:
    """Everything the notifier needs, resolved from the environment."""

    api_key: Optional[str] = field(
        default_factory=lambda: (os.getenv("RESEND_API_KEY") or "").strip() or None
    )
    enabled: bool = field(default_factory=lambda: _flag("ITM_EMAIL_ENABLED", True))

    sender: str = field(default_factory=lambda: os.getenv("ITM_EMAIL_FROM", DEFAULT_FROM))
    to: List[str] = field(default_factory=lambda: _recipients("ITM_EMAIL_TO", DEFAULT_TO))
    cc: List[str] = field(default_factory=lambda: _recipients("ITM_EMAIL_CC"))
    bcc: List[str] = field(default_factory=lambda: _recipients("ITM_EMAIL_BCC"))
    reply_to: List[str] = field(default_factory=lambda: _recipients("ITM_EMAIL_REPLY_TO"))

    subject_prefix: str = field(
        default_factory=lambda: os.getenv("ITM_EMAIL_SUBJECT_PREFIX", DEFAULT_SUBJECT_PREFIX)
    )
    attach_pdf: bool = field(default_factory=lambda: _flag("ITM_EMAIL_ATTACH_PDF", True))
    attach_json: bool = field(default_factory=lambda: _flag("ITM_EMAIL_ATTACH_JSON", True))

    # Send one email per company in a batch run, on top of the ranking summary.
    per_company_in_batch: bool = field(
        default_factory=lambda: _flag("ITM_EMAIL_PER_COMPANY", False)
    )
    # Skip companies the engine says not to introduce, to keep the inbox useful.
    only_actionable: bool = field(
        default_factory=lambda: _flag("ITM_EMAIL_ONLY_ACTIONABLE", False)
    )

    timeout_seconds: float = field(
        default_factory=lambda: float(os.getenv("ITM_EMAIL_TIMEOUT_SECONDS", "30"))
    )
    max_retries: int = field(
        default_factory=lambda: int(os.getenv("ITM_EMAIL_MAX_RETRIES", "2"))
    )

    @property
    def available(self) -> bool:
        return bool(self.api_key) and self.enabled and bool(self.to)

    @property
    def key_fingerprint(self) -> str:
        """Safe for logs and the UI. Never the key itself."""
        if not self.api_key:
            return "not set"
        return f"{self.api_key[:6]}...{self.api_key[-4:]}"

    def status_line(self) -> str:
        if not self.api_key:
            return "Email: no RESEND_API_KEY configured - notifications are off."
        if not self.enabled:
            return "Email: key present but disabled (ITM_EMAIL_ENABLED=false)."
        if not self.to:
            return "Email: no recipients configured (ITM_EMAIL_TO is empty)."
        attachments = [
            name
            for name, on in (("PDF", self.attach_pdf), ("JSON", self.attach_json))
            if on
        ]
        return (
            f"Email: {self.sender} -> {', '.join(self.to)} "
            f"(key {self.key_fingerprint}"
            + (f", attaching {' + '.join(attachments)}" if attachments else "")
            + ")"
        )

    def with_overrides(self, **kwargs) -> "EmailSettings":
        return replace(self, **{k: v for k, v in kwargs.items() if v is not None})


def load_email_settings() -> EmailSettings:
    """Read settings from the current environment."""
    return EmailSettings()


__all__ = [
    "DEFAULT_FROM",
    "DEFAULT_SUBJECT_PREFIX",
    "DEFAULT_TO",
    "EmailSettings",
    "RESEND_DOMAINS_ENDPOINT",
    "RESEND_ENDPOINT",
    "load_email_settings",
]
