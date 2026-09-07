"""High-level notification entry points.

Builds the message, attaches the one-page PDF and the structured record, and
hands it to the Resend client. Nothing here raises: a notification failure is
reported, logged and moved past, because an email problem must never cost an
analyst their analysis.
"""

from __future__ import annotations

import json
import logging
import re
from typing import List, Optional, Sequence

from ..config import CONFIG, AppConfig
from ..models.investor import InvestorProfile
from ..models.match_result import MatchResult, Recommendation
from ..models.startup import StartupProfile
from .client import Attachment, EmailMessage, ResendClient, SendOutcome, Transport
from .config import EmailSettings, load_email_settings
from .templates import build_batch_email, build_match_email

logger = logging.getLogger(__name__)

NON_ACTIONABLE = {Recommendation.DO_NOT_INTRODUCE}


def _safe(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", (value or "").strip()).strip("_")
    return cleaned or "report"


def _stem(result: MatchResult) -> str:
    return (
        f"{_safe(result.startup_name)}__"
        f"{_safe(result.investor_firm or result.investor_name)}__thesis_match"
    )


def build_attachments(
    result: MatchResult,
    investor: Optional[InvestorProfile],
    startup: Optional[StartupProfile],
    settings: EmailSettings,
    config: AppConfig = CONFIG,
) -> List[Attachment]:
    """The one-page PDF and the TEN Capital record, as configured."""
    attachments: List[Attachment] = []
    stem = _stem(result)

    if settings.attach_pdf:
        try:
            from ..reports.pdf_generator import generate_pdf_bytes

            attachments.append(
                Attachment(filename=f"{stem}.pdf", content=generate_pdf_bytes(result, config))
            )
        except Exception:
            logger.exception("Could not render the PDF attachment; sending without it")

    if settings.attach_json:
        try:
            from ..reports.json_export import build_record

            record = build_record(result, investor, startup)
            attachments.append(
                Attachment(
                    filename=f"{stem}.json",
                    content=json.dumps(record, indent=2, default=str).encode("utf-8"),
                )
            )
        except Exception:
            logger.exception("Could not build the JSON attachment; sending without it")

    return attachments


def notify_match(
    result: MatchResult,
    investor: Optional[InvestorProfile] = None,
    startup: Optional[StartupProfile] = None,
    settings: Optional[EmailSettings] = None,
    transport: Optional[Transport] = None,
    config: AppConfig = CONFIG,
    note: Optional[str] = None,
) -> SendOutcome:
    """Email one completed analysis. Never raises."""
    settings = settings or load_email_settings()
    if not settings.available:
        return SendOutcome(skipped_reason=_unavailable_reason(settings))
    if settings.only_actionable and result.recommendation in NON_ACTIONABLE:
        return SendOutcome(
            skipped_reason=(
                f"{result.startup_name} is {result.recommendation.value} and "
                "ITM_EMAIL_ONLY_ACTIONABLE is on"
            )
        )

    try:
        message = build_match_email(result, config, note=note)
        message.attachments = build_attachments(result, investor, startup, settings, config)
    except Exception as exc:
        logger.exception("Could not build the notification email")
        return SendOutcome(error=f"could not build the email ({exc})")

    return ResendClient(settings, transport).send(message)


def notify_batch(
    results: Sequence[MatchResult],
    investor: Optional[InvestorProfile] = None,
    settings: Optional[EmailSettings] = None,
    transport: Optional[Transport] = None,
    config: AppConfig = CONFIG,
) -> List[SendOutcome]:
    """Email a ranking summary, plus per-company emails when configured."""
    settings = settings or load_email_settings()
    if not results:
        return [SendOutcome(skipped_reason="no results to report")]
    if not settings.available:
        return [SendOutcome(skipped_reason=_unavailable_reason(settings))]

    outcomes: List[SendOutcome] = []
    client = ResendClient(settings, transport)

    try:
        summary = build_batch_email(results, config)
        top = results[0]
        summary.attachments = build_attachments(top, investor, None, settings, config)
        outcomes.append(client.send(summary))
    except Exception as exc:
        logger.exception("Could not build the batch summary email")
        outcomes.append(SendOutcome(error=f"could not build the summary email ({exc})"))

    if settings.per_company_in_batch:
        for result in results:
            outcomes.append(
                notify_match(result, investor, None, settings, transport, config)
            )
    return outcomes


def send_test_email(
    settings: Optional[EmailSettings] = None,
    transport: Optional[Transport] = None,
    config: AppConfig = CONFIG,
) -> SendOutcome:
    """Prove the key, sender domain and recipients work, without an analysis."""
    settings = settings or load_email_settings()
    if not settings.available:
        return SendOutcome(skipped_reason=_unavailable_reason(settings))

    message = EmailMessage(
        subject=f"{settings.subject_prefix} Notification test",
        html=(
            '<div style="font:400 14px/1.6 Arial,Helvetica,sans-serif;color:#1C2126;">'
            "<p>This is a test from the TEN Capital Investment Thesis Matcher.</p>"
            f"<p>Sender: {settings.sender}<br>Recipients: {', '.join(settings.to)}</p>"
            "<p>If you received this, analysis notifications will be delivered here.</p>"
            "</div>"
        ),
        text=(
            "Test from the TEN Capital Investment Thesis Matcher.\n"
            f"Sender: {settings.sender}\nRecipients: {', '.join(settings.to)}\n"
            "If you received this, analysis notifications will be delivered here."
        ),
        tags={"type": "test"},
    )
    return ResendClient(settings, transport).send(message)


def _unavailable_reason(settings: EmailSettings) -> str:
    if not settings.api_key:
        return "no RESEND_API_KEY configured"
    if not settings.enabled:
        return "email notifications are disabled"
    if not settings.to:
        return "no recipients configured"
    return "email is unavailable"


__all__ = [
    "build_attachments",
    "notify_batch",
    "notify_match",
    "send_test_email",
]
