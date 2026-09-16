"""Results email via Resend (fake transport; nothing is sent)."""

from __future__ import annotations

import base64
import json

from app.config import Settings
from app.models.enums import OverrideType
from app.models.screening import AnalystOverride
from app.pipeline import deliver_results, refresh_run
from app.services import notifications as mail


class FakeTransport:
    def __init__(self, *responses):
        self.responses = list(responses) or [(200, b'{"id": "msg_123"}')]
        self.calls: list[dict] = []

    def __call__(self, method, url, headers, body, timeout):
        self.calls.append({"method": method, "url": url, "headers": headers, "body": json.loads(body)})
        response = self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]
        if isinstance(response, Exception):
            raise response
        return response


def settings(**changes) -> Settings:
    base = dict(notify_enabled=True, resend_api_key="re_test_key", notify_to="Info@tencapital.group",
                public_url="web.example.app")
    base.update(changes)
    return Settings(**base)


FILES = {"pdf": b"%PDF-1.4 test", "xlsx": b"PK\x03\x04 xlsx", "json": b"{}"}


def test_email_is_sent_with_summary_and_attachments(sample_run):
    run = sample_run.model_copy(deep=True)
    transport = FakeTransport()
    outcome = mail.send_results_email(run, FILES, settings=settings(), transport=transport)
    assert outcome.sent and outcome.message_id == "msg_123"
    call = transport.calls[0]
    assert call["url"] == "https://api.resend.com/emails"
    assert call["headers"]["Authorization"] == "Bearer re_test_key"
    assert call["headers"]["Idempotency-Key"].startswith("dealflow-batch-screen/")
    payload = call["body"]
    assert payload["to"] == ["Info@tencapital.group"]
    assert payload["from"].endswith("<reports@tencapital.group>")
    assert "Dealflow Batch Screen" in payload["subject"] and "26 companies" in payload["subject"]
    names = [a["filename"] for a in payload["attachments"]]
    assert [n.rsplit(".", 1)[1] for n in names] == ["pdf", "xlsx", "json"]
    assert base64.b64decode(payload["attachments"][0]["content"]) == FILES["pdf"]
    for section in ("Batch Summary", "Top Matches", "Screen-Out Analysis", "Diligence Flags",
                    "Recommended Next Action"):
        assert section in payload["html"], section
    assert "VendorShield" in payload["html"] and "VendorShield" in payload["text"]
    assert "https://web.example.app" in payload["html"]
    assert "<b>" not in payload["text"]
    assert run.notifications[-1] is outcome


def test_disabled_or_unconfigured_is_skipped(sample_run):
    run = sample_run.model_copy(deep=True)
    transport = FakeTransport()
    assert "disabled" in mail.send_results_email(run, FILES, settings=settings(notify_enabled=False),
                                                 transport=transport).skipped_reason
    assert "RESEND_API_KEY" in mail.send_results_email(run, FILES, settings=settings(resend_api_key=""),
                                                       transport=transport).skipped_reason
    assert "recipients" in mail.send_results_email(run, FILES, settings=settings(notify_to=" "),
                                                   transport=transport).skipped_reason
    assert not transport.calls


def test_client_errors_are_reported_without_retry(sample_run):
    run = sample_run.model_copy(deep=True)
    transport = FakeTransport((403, b'{"message": "domain is not verified"}'))
    outcome = mail.send_results_email(run, FILES, settings=settings(), transport=transport, sleep=lambda s: None)
    assert not outcome.sent and "verified" in outcome.error and len(transport.calls) == 1


def test_server_errors_and_network_failures_are_retried(sample_run):
    run = sample_run.model_copy(deep=True)
    transport = FakeTransport((500, b"oops"), OSError("reset"), (200, b'{"id": "m2"}'))
    outcome = mail.send_results_email(run, FILES, settings=settings(), transport=transport, sleep=lambda s: None)
    assert outcome.sent and len(transport.calls) == 3
    keys = {c["headers"]["Idempotency-Key"] for c in transport.calls}
    assert len(keys) == 1  # retries can never create a second email


def test_oversized_attachments_are_omitted(sample_run, monkeypatch):
    monkeypatch.setattr(mail, "MAX_ATTACHMENT_BYTES", 20)
    run = sample_run.model_copy(deep=True)
    transport = FakeTransport()
    outcome = mail.send_results_email(run, {"pdf": b"x" * 15, "xlsx": b"y" * 10, "json": b"z" * 4},
                                      settings=settings(), transport=transport)
    assert [a.rsplit(".", 1)[1] for a in outcome.attachments] == ["pdf", "json"]
    assert "Not attached (size limit)" in transport.calls[0]["body"]["text"]


def test_each_generation_is_emailed_once(sample_run, cfg, monkeypatch):
    run = sample_run.model_copy(deep=True)
    transport = FakeTransport()
    monkeypatch.setattr(mail, "urllib_transport", transport)
    first = deliver_results(run, cfg, settings(), files=FILES)
    again = deliver_results(run, cfg, settings(), files=FILES)
    assert first.sent and again is run.notifications[-1] and len(transport.calls) == 1
    run.overrides.append(AnalystOverride(record_id=run.results[0].record_id, override_type=OverrideType.NOTE,
                                         new_value="Call Tuesday", reason="note"))
    refresh_run(run, cfg)
    updated = deliver_results(run, cfg, settings(), files=FILES)
    assert updated.sent and len(transport.calls) == 2
    assert "updated with analyst overrides" in transport.calls[1]["body"]["subject"]
    assert transport.calls[0]["headers"]["Idempotency-Key"] != transport.calls[1]["headers"]["Idempotency-Key"]


def test_deliver_renders_documents_when_not_given(sample_run, cfg, monkeypatch):
    run = sample_run.model_copy(deep=True)
    transport = FakeTransport()
    monkeypatch.setattr(mail, "urllib_transport", transport)
    outcome = deliver_results(run, cfg, settings())
    assert outcome.sent
    attachment = transport.calls[0]["body"]["attachments"][0]
    assert base64.b64decode(attachment["content"]).startswith(b"%PDF")


def test_api_keys_never_logged_or_exported(sample_run, cfg, caplog, monkeypatch):
    from app.reports.json_report import render_json

    run = sample_run.model_copy(deep=True)
    monkeypatch.setattr(mail, "urllib_transport", FakeTransport((401, b"{}")))
    outcome = deliver_results(run, cfg, settings(), files=FILES)
    assert "401" in outcome.error
    assert "re_test_key" not in caplog.text
    assert "re_test_key" not in render_json(run, cfg).decode()
