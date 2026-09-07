"""Resend HTTP client.

Talks to the documented Resend REST API directly rather than through an SDK, so
the request shape is visible in one place and the transport can be swapped for a
fake in tests. Sending never raises: callers get a :class:`SendOutcome` that says
what happened, because a failed notification must not fail an analysis.
"""

from __future__ import annotations

import base64
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Protocol, Sequence

from .config import (
    RESEND_DOMAINS_ENDPOINT,
    RESEND_ENDPOINT,
    EmailSettings,
    load_email_settings,
)

logger = logging.getLogger(__name__)

# Resend rejects payloads above 40 MB; stay well under it.
MAX_ATTACHMENT_BYTES = 15 * 1024 * 1024


@dataclass
class Attachment:
    filename: str
    content: bytes

    def as_payload(self) -> Dict[str, str]:
        return {
            "filename": self.filename,
            "content": base64.b64encode(self.content).decode("ascii"),
        }


@dataclass
class EmailMessage:
    """A rendered email, independent of how it is transported."""

    subject: str
    html: str
    text: str
    attachments: List[Attachment] = field(default_factory=list)
    tags: Dict[str, str] = field(default_factory=dict)


@dataclass
class SendOutcome:
    sent: bool = False
    message_id: Optional[str] = None
    recipients: List[str] = field(default_factory=list)
    error: Optional[str] = None
    skipped_reason: Optional[str] = None
    attachments: List[str] = field(default_factory=list)

    def summary(self) -> str:
        if self.sent:
            return (
                f"Emailed {', '.join(self.recipients)}"
                + (f" with {', '.join(self.attachments)}" if self.attachments else "")
                + f" (id {self.message_id})."
            )
        if self.skipped_reason:
            return f"Email not sent: {self.skipped_reason}"
        return f"Email failed: {self.error}"

    def as_dict(self) -> Dict[str, Any]:
        return {
            "sent": self.sent,
            "message_id": self.message_id,
            "recipients": self.recipients,
            "attachments": self.attachments,
            "error": self.error,
            "skipped_reason": self.skipped_reason,
        }


class Transport(Protocol):
    """Minimal HTTP surface, so tests can inject a fake."""

    def post(self, url: str, headers: Dict[str, str], json: Dict[str, Any], timeout: float) -> Any:
        ...

    def get(self, url: str, headers: Dict[str, str], timeout: float) -> Any:
        ...


class ResendClient:
    """Sends rendered messages through the Resend API."""

    def __init__(
        self,
        settings: Optional[EmailSettings] = None,
        transport: Optional[Transport] = None,
    ) -> None:
        self.settings = settings or load_email_settings()
        self._transport = transport

    # ------------------------------------------------------------------ #
    # Transport
    # ------------------------------------------------------------------ #

    def _get_transport(self) -> Transport:
        if self._transport is not None:
            return self._transport
        import requests  # imported lazily so the package stays optional

        self._transport = requests  # type: ignore[assignment]
        return self._transport  # type: ignore[return-value]

    def _headers(self) -> Dict[str, str]:
        return {
            "Authorization": f"Bearer {self.settings.api_key}",
            "Content-Type": "application/json",
        }

    # ------------------------------------------------------------------ #
    # Payload
    # ------------------------------------------------------------------ #

    def build_payload(self, message: EmailMessage) -> Dict[str, Any]:
        settings = self.settings
        payload: Dict[str, Any] = {
            "from": settings.sender,
            "to": list(settings.to),
            "subject": message.subject,
            "html": message.html,
            "text": message.text,
        }
        if settings.cc:
            payload["cc"] = list(settings.cc)
        if settings.bcc:
            payload["bcc"] = list(settings.bcc)
        if settings.reply_to:
            payload["reply_to"] = list(settings.reply_to)
        if message.attachments:
            payload["attachments"] = [a.as_payload() for a in message.attachments]
        if message.tags:
            # Resend tag values must be ASCII letters, digits, underscores or dashes.
            payload["tags"] = [
                {"name": name, "value": _safe_tag(value)}
                for name, value in message.tags.items()
            ]
        return payload

    # ------------------------------------------------------------------ #
    # Send
    # ------------------------------------------------------------------ #

    def send(self, message: EmailMessage) -> SendOutcome:
        """Send one message. Returns an outcome; never raises."""
        settings = self.settings
        if not settings.api_key:
            return SendOutcome(skipped_reason="no RESEND_API_KEY configured")
        if not settings.enabled:
            return SendOutcome(skipped_reason="email notifications are disabled")
        if not settings.to:
            return SendOutcome(skipped_reason="no recipients configured")

        total = sum(len(a.content) for a in message.attachments)
        if total > MAX_ATTACHMENT_BYTES:
            dropped = [a.filename for a in message.attachments]
            message = EmailMessage(
                subject=message.subject,
                html=message.html,
                text=message.text,
                attachments=[],
                tags=message.tags,
            )
            logger.warning(
                "Attachments totalled %.1f MB; sending without them (%s)",
                total / 1e6,
                ", ".join(dropped),
            )

        payload = self.build_payload(message)
        transport = self._get_transport()
        last_error: Optional[str] = None

        for attempt in range(1, settings.max_retries + 2):
            try:
                response = transport.post(
                    RESEND_ENDPOINT,
                    headers=self._headers(),
                    json=payload,
                    timeout=settings.timeout_seconds,
                )
            except Exception as exc:  # network-level failure
                last_error = f"could not reach Resend ({exc})"
                logger.warning("Email attempt %d failed: %s", attempt, last_error)
                if attempt <= settings.max_retries:
                    time.sleep(min(2 ** attempt, 8))
                continue

            status = getattr(response, "status_code", 0)
            if 200 <= status < 300:
                body = _json_of(response)
                outcome = SendOutcome(
                    sent=True,
                    message_id=body.get("id") if isinstance(body, dict) else None,
                    recipients=list(settings.to),
                    attachments=[a.filename for a in message.attachments],
                )
                logger.info(outcome.summary())
                return outcome

            last_error = _error_text(response, status)
            # 4xx other than 429 will not succeed on a retry.
            if status != 429 and 400 <= status < 500:
                break
            if attempt <= settings.max_retries:
                time.sleep(min(2 ** attempt, 8))

        logger.warning("Email not sent: %s", last_error)
        return SendOutcome(error=last_error, recipients=list(settings.to))

    # ------------------------------------------------------------------ #
    # Diagnostics
    # ------------------------------------------------------------------ #

    def verified_domains(self) -> Dict[str, Any]:
        """List sending domains, so a bad ``from`` can be diagnosed early."""
        if not self.settings.api_key:
            return {"ok": False, "detail": "no RESEND_API_KEY configured"}
        try:
            response = self._get_transport().get(
                RESEND_DOMAINS_ENDPOINT,
                headers=self._headers(),
                timeout=self.settings.timeout_seconds,
            )
        except Exception as exc:
            return {"ok": False, "detail": f"could not reach Resend ({exc})"}

        status = getattr(response, "status_code", 0)
        if not 200 <= status < 300:
            return {"ok": False, "detail": _error_text(response, status)}

        body = _json_of(response)
        domains = [
            {
                "name": entry.get("name"),
                "status": entry.get("status"),
                "sending": (entry.get("capabilities") or {}).get("sending"),
            }
            for entry in (body.get("data") or [])
        ]
        sender_domain = self.settings.sender.split("@")[-1].strip(">").lower()
        matched = next(
            (d for d in domains if (d["name"] or "").lower() == sender_domain), None
        )
        return {
            "ok": True,
            "domains": domains,
            "sender_domain": sender_domain,
            "sender_domain_verified": bool(matched and matched["status"] == "verified"),
        }


def _json_of(response: Any) -> Dict[str, Any]:
    try:
        body = response.json()
        return body if isinstance(body, dict) else {"data": body}
    except Exception:
        return {}


def _error_text(response: Any, status: int) -> str:
    body = _json_of(response)
    detail = body.get("message") or body.get("error") or getattr(response, "text", "")
    if status == 401:
        return (
            "Resend rejected the API key (401). Check RESEND_API_KEY; if it was ever "
            "shared or committed, rotate it at resend.com/api-keys."
        )
    if status == 403:
        return (
            f"Resend refused the sender address (403): {detail}. The 'from' domain "
            "must be verified in the Resend dashboard."
        )
    if status == 422:
        return (
            f"Resend rejected the message (422): {detail}. Usually an unverified "
            "sender domain or a malformed address."
        )
    if status == 429:
        return "Resend rate limit hit (429)."
    return f"Resend returned {status}: {str(detail)[:300]}"


def _safe_tag(value: str) -> str:
    cleaned = "".join(ch if (ch.isalnum() or ch in "_-") else "_" for ch in str(value))
    return cleaned[:60] or "unknown"


__all__ = [
    "MAX_ATTACHMENT_BYTES",
    "Attachment",
    "EmailMessage",
    "ResendClient",
    "SendOutcome",
    "Transport",
]
