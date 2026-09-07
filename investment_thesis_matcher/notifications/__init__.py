"""Outbound email notifications via Resend.

Every completed analysis can be emailed to the TEN Capital inbox with the
one-page PDF and the structured record attached. The email mirrors the report's
section order, so the inbox and the document read the same way.

Notifications are optional and never fatal: with no key, a disabled flag, or an
API failure, the analysis completes exactly as before and the run report says
why nothing was sent.
"""

from .client import Attachment, EmailMessage, ResendClient, SendOutcome
from .config import EmailSettings, load_email_settings
from .sender import notify_batch, notify_match, send_test_email
from .templates import build_batch_email, build_match_email

__all__ = [
    "Attachment",
    "EmailMessage",
    "EmailSettings",
    "ResendClient",
    "SendOutcome",
    "build_batch_email",
    "build_match_email",
    "load_email_settings",
    "notify_batch",
    "notify_match",
    "send_test_email",
]
