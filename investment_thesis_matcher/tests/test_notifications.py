"""Tests for the Resend email notifications.

Hermetic: a fake transport captures the payload instead of calling Resend, so
the suite never sends mail, never needs a key and never costs anything. What is
under test is the payload shape, the rendering, the recipient handling and the
guarantee that a mail failure cannot break an analysis.
"""

from __future__ import annotations

import base64
import json
from typing import Any, Dict, List, Optional

import pytest

from investment_thesis_matcher.notifications.client import (
    Attachment,
    EmailMessage,
    ResendClient,
    SendOutcome,
)
from investment_thesis_matcher.notifications.config import (
    DEFAULT_TO,
    EmailSettings,
    load_email_settings,
)
from investment_thesis_matcher.notifications.sender import (
    build_attachments,
    notify_batch,
    notify_match,
    send_test_email,
)
from investment_thesis_matcher.notifications.templates import (
    build_batch_email,
    build_match_email,
    build_match_text,
)


class FakeResponse:
    def __init__(self, status_code: int, body: Optional[Dict[str, Any]] = None):
        self.status_code = status_code
        self._body = body or {}
        self.text = json.dumps(self._body)

    def json(self) -> Dict[str, Any]:
        return self._body


class FakeTransport:
    """Captures requests instead of making them."""

    def __init__(self, responses: Optional[List[FakeResponse]] = None):
        self.responses = list(responses or [FakeResponse(200, {"id": "msg_test_1"})])
        self.posts: List[Dict[str, Any]] = []
        self.gets: List[str] = []

    def post(self, url, headers, json, timeout):  # noqa: A002
        self.posts.append(
            {"url": url, "headers": headers, "payload": json, "timeout": timeout}
        )
        return self.responses.pop(0) if self.responses else FakeResponse(200, {"id": "x"})

    def get(self, url, headers, timeout):
        self.gets.append(url)
        return FakeResponse(
            200,
            {
                "data": [
                    {
                        "name": "tencapital.group",
                        "status": "verified",
                        "capabilities": {"sending": "enabled"},
                    }
                ]
            },
        )


@pytest.fixture()
def settings() -> EmailSettings:
    return EmailSettings(
        api_key="re_test_key_1234",
        enabled=True,
        sender="TEN Capital Matcher <matcher@tencapital.group>",
        to=["Info@tencapital.group"],
        attach_pdf=True,
        attach_json=True,
    )


@pytest.fixture()
def result(matcher, investor, startup):
    return matcher.match(investor, startup)


# --------------------------------------------------------------------------- #
# Settings
# --------------------------------------------------------------------------- #


class TestSettings:
    def test_defaults_target_the_ten_capital_inbox(self, monkeypatch):
        monkeypatch.delenv("ITM_EMAIL_TO", raising=False)
        assert EmailSettings().to == [DEFAULT_TO]

    def test_no_key_means_unavailable(self):
        assert EmailSettings(api_key=None).available is False

    def test_disabled_means_unavailable(self, settings):
        assert settings.with_overrides(enabled=False).available is False

    def test_no_recipients_means_unavailable(self):
        assert EmailSettings(api_key="re_x", to=[]).available is False

    def test_fingerprint_never_exposes_the_key(self):
        key = "re_" + "S" * 30 + "TAIL"
        assert key not in EmailSettings(api_key=key).key_fingerprint
        assert key not in EmailSettings(api_key=key).status_line()

    def test_recipients_parse_from_a_delimited_string(self, monkeypatch):
        monkeypatch.setenv("ITM_EMAIL_TO", "a@x.com, b@x.com; c@x.com")
        assert load_email_settings().to == ["a@x.com", "b@x.com", "c@x.com"]

    def test_status_line_is_actionable_without_a_key(self):
        assert "no RESEND_API_KEY" in EmailSettings(api_key=None).status_line()


# --------------------------------------------------------------------------- #
# Payload
# --------------------------------------------------------------------------- #


class TestPayload:
    def _send(self, settings, message=None, responses=None):
        transport = FakeTransport(responses)
        message = message or EmailMessage(subject="S", html="<p>H</p>", text="T")
        outcome = ResendClient(settings, transport).send(message)
        return outcome, transport

    def test_posts_to_the_resend_endpoint_with_bearer_auth(self, settings):
        outcome, transport = self._send(settings)
        assert outcome.sent is True
        request = transport.posts[0]
        assert request["url"] == "https://api.resend.com/emails"
        assert request["headers"]["Authorization"] == "Bearer re_test_key_1234"

    def test_payload_carries_sender_recipients_and_both_bodies(self, settings):
        _, transport = self._send(settings)
        payload = transport.posts[0]["payload"]
        assert payload["from"] == settings.sender
        assert payload["to"] == ["Info@tencapital.group"]
        assert payload["html"] and payload["text"]

    def test_optional_headers_are_omitted_when_unset(self, settings):
        _, transport = self._send(settings)
        payload = transport.posts[0]["payload"]
        assert "cc" not in payload and "bcc" not in payload and "reply_to" not in payload

    def test_cc_bcc_and_reply_to_are_included_when_set(self, settings):
        configured = settings.with_overrides(
            cc=["cc@x.com"], bcc=["bcc@x.com"], reply_to=["reply@x.com"]
        )
        _, transport = self._send(configured)
        payload = transport.posts[0]["payload"]
        assert payload["cc"] == ["cc@x.com"]
        assert payload["bcc"] == ["bcc@x.com"]
        assert payload["reply_to"] == ["reply@x.com"]

    def test_attachments_are_base64_encoded(self, settings):
        message = EmailMessage(
            subject="S", html="<p>H</p>", text="T",
            attachments=[Attachment(filename="r.pdf", content=b"%PDF-1.4 fake")],
        )
        _, transport = self._send(settings, message)
        attachment = transport.posts[0]["payload"]["attachments"][0]
        assert attachment["filename"] == "r.pdf"
        assert base64.b64decode(attachment["content"]) == b"%PDF-1.4 fake"

    def test_tags_are_sanitised_for_the_api(self, settings):
        message = EmailMessage(
            subject="S", html="<p>H</p>", text="T",
            tags={"type": "thesis_match", "recommendation": "DO NOT INTRODUCE"},
        )
        _, transport = self._send(settings, message)
        tags = {t["name"]: t["value"] for t in transport.posts[0]["payload"]["tags"]}
        assert tags["recommendation"] == "DO_NOT_INTRODUCE"

    def test_oversized_attachments_are_dropped_not_failed(self, settings):
        message = EmailMessage(
            subject="S", html="<p>H</p>", text="T",
            attachments=[Attachment(filename="huge.pdf", content=b"x" * (16 * 1024 * 1024))],
        )
        outcome, transport = self._send(settings, message)
        assert outcome.sent is True
        assert "attachments" not in transport.posts[0]["payload"]


# --------------------------------------------------------------------------- #
# Failure handling
# --------------------------------------------------------------------------- #


class TestFailures:
    def test_missing_key_is_skipped_not_failed(self):
        outcome = ResendClient(EmailSettings(api_key=None), FakeTransport()).send(
            EmailMessage(subject="S", html="H", text="T")
        )
        assert outcome.sent is False
        assert "no RESEND_API_KEY" in outcome.skipped_reason

    def test_401_advises_rotation(self, settings):
        transport = FakeTransport([FakeResponse(401, {"message": "invalid"})])
        outcome = ResendClient(settings, transport).send(
            EmailMessage(subject="S", html="H", text="T")
        )
        assert outcome.sent is False
        assert "rotate" in outcome.error

    def test_403_explains_the_sender_domain(self, settings):
        transport = FakeTransport([FakeResponse(403, {"message": "domain not verified"})])
        outcome = ResendClient(settings, transport).send(
            EmailMessage(subject="S", html="H", text="T")
        )
        assert "verified" in outcome.error

    def test_client_errors_are_not_retried(self, settings):
        transport = FakeTransport([FakeResponse(422, {"message": "bad address"})])
        ResendClient(settings, transport).send(EmailMessage(subject="S", html="H", text="T"))
        assert len(transport.posts) == 1

    def test_rate_limits_are_retried_then_succeed(self, settings):
        transport = FakeTransport(
            [FakeResponse(429, {}), FakeResponse(200, {"id": "msg_after_retry"})]
        )
        outcome = ResendClient(
            settings.with_overrides(max_retries=1), transport
        ).send(EmailMessage(subject="S", html="H", text="T"))
        assert outcome.sent is True
        assert outcome.message_id == "msg_after_retry"
        assert len(transport.posts) == 2

    def test_network_error_is_reported_not_raised(self, settings):
        class Broken:
            def post(self, *a, **k):
                raise ConnectionError("no route to host")

            def get(self, *a, **k):
                raise ConnectionError("no route to host")

        outcome = ResendClient(settings.with_overrides(max_retries=0), Broken()).send(
            EmailMessage(subject="S", html="H", text="T")
        )
        assert outcome.sent is False
        assert "could not reach Resend" in outcome.error


# --------------------------------------------------------------------------- #
# Rendering
# --------------------------------------------------------------------------- #


class TestRendering:
    def test_subject_carries_the_headline_facts(self, result):
        subject = build_match_email(result).subject
        assert result.startup_name in subject
        assert f"{result.overall_score:.0f}" in subject
        assert result.recommendation.short_label in subject

    def test_html_mirrors_the_report_sections(self, result):
        html = build_match_email(result).html
        for heading in (
            "SCORECARD",
            "WHY IT FITS",
            "KEY CONCERNS",
            "OPPORTUNITY SNAPSHOT",
            "PORTFOLIO IMPACT",
            "LIKELY INVESTOR OBJECTIONS",
            "DILIGENCE PRIORITIES",
            "RECOMMENDED NEXT ACTION",
        ):
            assert heading in html.upper(), heading

    def test_html_uses_table_layout_not_modern_css(self, result):
        """Outlook renders tables, not flexbox."""
        html = build_match_email(result).html
        assert "<table" in html
        assert "display:flex" not in html
        assert "display:grid" not in html
        assert "<link" not in html  # no external stylesheet

    def test_html_carries_the_confidential_footer(self, result, config):
        assert "Confidential" in build_match_email(result, config).html

    def test_content_is_escaped(self, matcher, investor, startup):
        startup.set_value("company_name", '<script>alert("x")</script> Co')
        result = matcher.match(investor, startup)
        html = build_match_email(result).html
        assert "<script>" not in html
        assert "&lt;script&gt;" in html

    def test_plain_text_alternative_is_present_and_complete(self, result):
        text = build_match_text(result)
        assert result.startup_name in text
        assert "SCORECARD" in text
        assert "RECOMMENDED NEXT ACTION" in text
        assert "<" not in text.replace("<", "", 0) or "<table" not in text

    def test_degradation_note_appears_when_supplied(self, result):
        message = build_match_email(result, note="Ran on the fallback path.")
        assert "fallback path" in message.html
        assert "fallback path" in message.text

    def test_batch_email_lists_every_company(self, matcher, investor, batch):
        results = matcher.match_many_startups(investor, batch)
        message = build_batch_email(results)
        for item in results:
            assert item.startup_name in message.html
        assert str(len(results)) in message.subject

    def test_batch_email_requires_results(self):
        with pytest.raises(ValueError):
            build_batch_email([])


# --------------------------------------------------------------------------- #
# Sender
# --------------------------------------------------------------------------- #


class TestSender:
    def test_attaches_the_pdf_and_the_record(self, result, investor, startup, settings):
        attachments = build_attachments(result, investor, startup, settings)
        names = [a.filename for a in attachments]
        assert any(n.endswith(".pdf") for n in names)
        assert any(n.endswith(".json") for n in names)
        pdf = next(a for a in attachments if a.filename.endswith(".pdf"))
        assert pdf.content.startswith(b"%PDF")
        record = json.loads(
            next(a for a in attachments if a.filename.endswith(".json")).content
        )
        assert record["record_type"] == "investor_thesis_match"

    def test_attachment_toggles_are_respected(self, result, investor, startup, settings):
        only_pdf = settings.with_overrides(attach_json=False)
        assert [a.filename.split(".")[-1] for a in build_attachments(
            result, investor, startup, only_pdf
        )] == ["pdf"]

    def test_notify_match_sends_with_attachments(self, result, investor, startup, settings):
        transport = FakeTransport()
        outcome = notify_match(result, investor, startup, settings, transport)
        assert outcome.sent is True
        assert outcome.recipients == ["Info@tencapital.group"]
        assert len(transport.posts[0]["payload"]["attachments"]) == 2

    def test_only_actionable_filter_skips_a_pass(self, matcher, investor, startup, settings):
        investor.exclusions.excluded_geographies = ["Texas"]
        failed = matcher.match(investor, startup)
        transport = FakeTransport()
        outcome = notify_match(
            failed, investor, startup, settings.with_overrides(only_actionable=True), transport
        )
        assert outcome.sent is False
        assert "ONLY_ACTIONABLE" in outcome.skipped_reason
        assert transport.posts == []

    def test_batch_sends_one_summary_by_default(self, matcher, investor, batch, settings):
        results = matcher.match_many_startups(investor, batch)
        transport = FakeTransport([FakeResponse(200, {"id": "b1"})])
        outcomes = notify_batch(results, investor, settings, transport)
        assert len(outcomes) == 1
        assert len(transport.posts) == 1

    def test_batch_can_also_send_per_company(self, matcher, investor, batch, settings):
        results = matcher.match_many_startups(investor, batch)
        transport = FakeTransport(
            [FakeResponse(200, {"id": f"m{i}"}) for i in range(len(results) + 1)]
        )
        outcomes = notify_batch(
            results, investor, settings.with_overrides(per_company_in_batch=True), transport
        )
        assert len(outcomes) == len(results) + 1

    def test_test_email_sends_without_an_analysis(self, settings):
        transport = FakeTransport()
        outcome = send_test_email(settings, transport)
        assert outcome.sent is True
        assert "test" in transport.posts[0]["payload"]["subject"].lower()

    def test_verified_domains_reports_the_sender_domain(self, settings):
        check = ResendClient(settings, FakeTransport()).verified_domains()
        assert check["ok"] is True
        assert check["sender_domain"] == "tencapital.group"
        assert check["sender_domain_verified"] is True


# --------------------------------------------------------------------------- #
# Pipeline integration
# --------------------------------------------------------------------------- #


class TestPipelineIntegration:
    def test_analysis_completes_when_email_is_unconfigured(self, investor, startup, config):
        from investment_thesis_matcher.llm.config import LLMSettings
        from investment_thesis_matcher.pipeline import analyze

        result, _, report = analyze(
            investor, startup, config, LLMSettings(api_key=None), EmailSettings(api_key=None)
        )
        assert result.overall_score > 0
        assert report.emails[0].sent is False
        assert "no RESEND_API_KEY" in report.emails[0].skipped_reason

    def test_notify_false_sends_nothing(self, investor, startup, config, settings):
        from investment_thesis_matcher.llm.config import LLMSettings
        from investment_thesis_matcher.pipeline import analyze

        _, _, report = analyze(
            investor, startup, config, LLMSettings(api_key=None), settings, notify=False
        )
        assert report.emails == []

    def test_email_failure_does_not_degrade_the_analysis(
        self, investor, startup, config, settings, monkeypatch
    ):
        from investment_thesis_matcher.llm.config import LLMSettings
        from investment_thesis_matcher import pipeline

        monkeypatch.setattr(
            pipeline,
            "notify_match",
            lambda *a, **k: SendOutcome(error="Resend returned 500"),
        )
        result, _, report = pipeline.analyze(
            investor, startup, config, LLMSettings(api_key=None), settings
        )
        assert result.overall_score > 0
        assert report.degraded is True
        assert "Resend returned 500" in " ".join(report.lines())
