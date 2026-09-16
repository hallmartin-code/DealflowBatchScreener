"""Automated results email via Resend.

After each screen (and after each re-generation with new analyst overrides) a summary of the
batch, with the one-page PDF, the ranked XLSX and — when it fits — the JSON audit attached, is
emailed to TEN Capital's inbox (``DBS_NOTIFY_TO``, default Info@tencapital.group). This is internal
distribution of results: recipients come only from configuration, never from the UI.

* Off unless ``DBS_NOTIFY_ENABLED=true`` and ``RESEND_API_KEY`` are set.
* Sending never raises and never fails a screen; the outcome is recorded on the run.
* The API key travels only in the Authorization header and is never logged.
* A retried request can never deliver a second copy (Resend idempotency key per report state).

Uses Resend's REST API through the standard library, so tests can swap the transport.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from datetime import UTC, datetime
from html import escape
from typing import Any

from app.config import Settings
from app.models.enums import Priority
from app.models.screening import NotificationOutcome, ScreeningRun
from app.reports.template import load_template
from app.utils.logging import get_logger
from app.utils.text import slugify

LOGGER = get_logger(__name__)

PROVIDER = "Resend"
RESEND_EMAILS_URL = "https://api.resend.com/emails"
#: Resend sits behind Cloudflare, which rejects the default Python-urllib user agent.
USER_AGENT = "ten-capital-dealflow-screener/1.0"
#: Resend rejects messages above 40 MB after base64 encoding; stay well below.
MAX_ATTACHMENT_BYTES = 20 * 1024 * 1024
MAX_RETRIES = 2
TOP_ROWS = 10

#: (method, url, headers, body, timeout) -> (status, response body)
Transport = Callable[[str, str, dict[str, str], bytes | None, float], tuple[int, bytes]]


def urllib_transport(method: str, url: str, headers: dict[str, str], body: bytes | None,
                     timeout: float) -> tuple[int, bytes]:
    request = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - fixed https URL
            return response.status, response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


# --------------------------------------------------------------------------- render

_NAVY = "#1F3864"
_GREY = "#4A5360"
_CELL = "padding:5px 7px;border-bottom:1px solid #D9DDE3;vertical-align:top;font-size:13px;"
_HEAD = f"padding:5px 7px;background:{_NAVY};color:#FFFFFF;text-align:left;font-size:12px;"
_TAGS = re.compile(r"<[^>]+>")


def _section(title: str) -> str:
    return (f'<h3 style="color:{_NAVY};font-size:15px;margin:22px 0 6px;border-bottom:1px solid {_NAVY};'
            f'padding-bottom:3px">{escape(title)}</h3>')


def _plain(html_text: str) -> str:
    from html import unescape

    return unescape(_TAGS.sub("", html_text))


def generation_key(run: ScreeningRun) -> str:
    """Identifies one generated state of a run: the screen plus its analyst overrides."""
    overrides = "|".join(f"{o.override_id}:{o.timestamp.isoformat()}" for o in run.overrides)
    digest = hashlib.sha256(overrides.encode()).hexdigest()[:10]
    return f"{run.manifest.run_id}-{len(run.overrides)}-{digest}"


def render_email(run: ScreeningRun, *, subject_prefix: str, app_url: str | None = None) -> tuple[str, str, str]:
    """(subject, html, text) for a results email, using the report template's section titles."""
    from app.reports.pdf_report import diligence_flag_lines

    template = load_template()
    titles = {s.id: s.title.title() for s in template.sections}
    s = run.summary
    m = run.manifest
    investor = run.investor.name or "Investor"
    counts = {p: s.count(p) for p in Priority}
    updated = " · updated with analyst overrides" if run.overrides else ""
    subject = (f"{subject_prefix} {template.document_title} — {investor} · {s.total_companies} companies · "
               f"{counts[Priority.A]} A / {counts[Priority.B]} B / {counts[Priority.C]} C{updated}")
    when = m.created_at.astimezone(UTC)
    screened = f"{when:%B} {when.day}, {when.year} {when:%H:%M} UTC"
    sources = ", ".join(f["name"] for f in m.input_files) or "uploaded files"
    analysis = (f"Claude ({m.llm_model}): {'; '.join(m.llm_stages)}" if m.llm_used
                else "Rule-based analysis only (Claude not used)")
    c = run.investor.criteria
    ranked = [r for r in run.results if r.rank is not None
              and r.final_classification in (Priority.A, Priority.B, Priority.C)][:TOP_ROWS]
    flags = diligence_flag_lines(run)
    action = s.final_recommended_action

    html_parts = [
        '<div style="font-family:Arial,Helvetica,sans-serif;color:#1F2328;max-width:860px">',
        f'<h2 style="color:{_NAVY};margin:0 0 4px;font-size:20px">{escape(template.title)}</h2>',
        f'<p style="color:{_GREY};margin:0 0 6px">{escape(investor)} · screened {escape(screened)} · '
        f'run {escape(m.run_id)}{escape(updated)}</p>',
        f'<p style="color:{_GREY};font-size:12px;margin:0">Sources: {escape(sources)}<br>{escape(analysis)}</p>',
        _section(titles["batch_summary"]),
        '<table style="border-collapse:collapse"><tr>' + "".join(
            f'<td style="{_CELL}text-align:center"><b style="font-size:18px">{value}</b><br>'
            f'<span style="color:{_GREY};font-size:11px">{escape(label)}</span></td>'
            for value, label in (
                (s.total_companies, "Companies screened"), (counts[Priority.A], "Priority A"),
                (counts[Priority.B], "Priority B"), (counts[Priority.C], "Priority C"),
                (counts[Priority.HOLD], "Hold"), (counts[Priority.PASS], "Pass"),
                ("–" if s.median_fit is None else f"{s.median_fit:.0f}", "Median fit"))) + "</tr></table>",
        f'<p style="color:{_GREY};font-size:12px">Passed hard filters: {s.passing_hard_filters} · failed: '
        f'{s.failing_hard_filters} · duplicates flagged: {s.duplicates_flagged} · average data confidence: '
        f'{"–" if s.average_confidence is None else f"{s.average_confidence:.0%}"}</p>',
        _section(titles["investor_profile"]),
        f'<p style="font-size:13px;margin:0">{escape(run.investor.mandate_summary or "")}</p>',
        f'<p style="color:{_GREY};font-size:12px">Sectors: {escape(", ".join(c.preferred_sectors) or "Any")} · '
        f'Stages: {escape(", ".join(c.preferred_stages) or "Any")} · Geography: '
        f'{escape(", ".join(c.geographic_focus) or "Any")} · Hard filters: '
        f'{escape(", ".join(h.value for h in c.hard_filters) or "None")}</p>',
        _section(titles["top_matches"]),
    ]
    if ranked:
        html_parts.append('<table style="border-collapse:collapse;width:100%"><tr>' + "".join(
            f'<th style="{_HEAD}">{h}</th>' for h in
            ("#", "Company", "Sector", "Stage", "Raise", "Fit", "Confidence", "Priority", "Why / next step")) + "</tr>")
        for r in ranked:
            why = r.ai_headline or (r.reasons_fit[0] if r.reasons_fit else "")
            summary = f'<br><span style="color:{_GREY};font-size:11px">{escape(r.ai_summary)}</span>' \
                if r.ai_summary else ""
            html_parts.append(
                f'<tr><td style="{_CELL}">{r.rank}</td><td style="{_CELL}"><b>{escape(r.company_name)}</b>{summary}</td>'
                f'<td style="{_CELL}">{escape(r.sector)}</td><td style="{_CELL}">{escape(r.stage)}</td>'
                f'<td style="{_CELL}">{escape(r.raise_display)}</td><td style="{_CELL}"><b>{r.final_score:.0f}</b></td>'
                f'<td style="{_CELL}">{r.data_confidence.score:.0%}{" †" if r.low_evidence else ""}</td>'
                f'<td style="{_CELL}">{escape(r.final_classification.value.title())}</td>'
                f'<td style="{_CELL}">{escape(why)}<br><span style="color:{_GREY};font-size:11px">'
                f'{escape(r.primary_action)}</span></td></tr>')
        html_parts.append("</table>")
    else:
        html_parts.append("<p>No company reached Priority A, B or C.</p>")
    html_parts.append(_section(titles["screen_out_analysis"]))
    html_parts.append("<ul>" + "".join(f"<li>{escape(x.reason)}: {x.pct:.0f}% ({x.count})</li>"
                                       for x in s.exclusion_reasons[:6]) + "</ul>"
                      if s.exclusion_reasons else "<p>No company was screened out.</p>")
    html_parts.append(_section(titles["diligence_flags"]))
    html_parts.append("<ul>" + "".join(f"<li>{flag}</li>" for flag in flags) + "</ul>")
    html_parts.append(_section(titles["recommended_next_action"]))
    html_parts.append(f'<p style="background:#EEF3FA;border-left:3px solid {_NAVY};padding:8px 10px">'
                      f'{escape(action)}</p>')
    link = f' Open the app: <a href="{escape(app_url)}">{escape(app_url)}</a>.' if app_url else ""
    html_parts.append(
        f'<p style="color:{_GREY};font-size:12px;margin-top:22px">Attached: the one-page PDF, the ranked XLSX and, '
        f'when it fits, the full JSON audit.{link} Scores, filters and rankings are computed by the app; '
        'no company or founder has been contacted.</p>'
        f'<p style="color:{_GREY};font-size:12px">Compiled on {when:%B} {when.day}, {when.year} by TEN Capital '
        'Network · Confidential – for recipients only.</p></div>')

    text_lines = [template.title, f"{investor} · screened {screened} · run {m.run_id}{updated}",
                  f"Sources: {sources}", analysis, "", titles["batch_summary"].upper(),
                  f"  Companies {s.total_companies} · A {counts[Priority.A]} · B {counts[Priority.B]} · "
                  f"C {counts[Priority.C]} · Hold {counts[Priority.HOLD]} · Pass {counts[Priority.PASS]} · "
                  f"median fit {'–' if s.median_fit is None else f'{s.median_fit:.0f}'}", "",
                  titles["top_matches"].upper()]
    for r in ranked:
        why = r.ai_headline or (r.reasons_fit[0] if r.reasons_fit else "")
        text_lines.append(f"  {r.rank}. {r.company_name} — {r.sector} · {r.stage} · {r.raise_display} · fit "
                          f"{r.final_score:.0f} · {r.data_confidence.score:.0%} · "
                          f"{r.final_classification.value.title()}")
        text_lines.append(f"     {why} · next: {r.primary_action}")
    text_lines += ["", titles["screen_out_analysis"].upper()]
    text_lines += [f"  - {x.reason}: {x.pct:.0f}% ({x.count})" for x in s.exclusion_reasons[:6]]
    text_lines += ["", titles["diligence_flags"].upper()] + [f"  - {_plain(f)}" for f in flags]
    text_lines += ["", titles["recommended_next_action"].upper(), f"  {action}", "",
                   "Attached: one-page PDF, ranked XLSX and (when it fits) the JSON audit."
                   + (f" App: {app_url}" if app_url else ""), "Confidential – for recipients only."]
    return subject, "".join(html_parts), "\n".join(text_lines)


# ----------------------------------------------------------------------------- send


def _json(raw: bytes) -> dict[str, Any]:
    try:
        data = json.loads(raw.decode("utf-8") or "{}")
        return data if isinstance(data, dict) else {}
    except (UnicodeDecodeError, json.JSONDecodeError):
        return {}


def _error_text(status: int, raw: bytes) -> str:
    detail = str(_json(raw).get("message") or raw[:200].decode("utf-8", "replace")).strip()
    if status == 401:
        return "Resend rejected the API key (401). Check RESEND_API_KEY."
    if status == 403:
        return f"Resend refused the request (403): {detail}. The sender domain must be verified in Resend."
    if status == 422:
        return f"Resend rejected the message (422): {detail}."
    if status == 429:
        return "Resend rate limit reached (429)."
    return f"Resend returned {status}: {detail[:200]}"


def _tag(value: str) -> str:
    return ("".join(ch if (ch.isalnum() or ch in "_-") else "_" for ch in value))[:60] or "unknown"


def send_results_email(
    run: ScreeningRun,
    files: dict[str, bytes],
    *,
    settings: Settings,
    transport: Transport | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> NotificationOutcome:
    """Email the results to the configured inbox and record the outcome on the run. Never raises."""
    key_state = generation_key(run)
    recipients = settings.notify_recipients()
    base = NotificationOutcome(provider=PROVIDER, to=recipients, sender=settings.notify_from,
                               generation=key_state, overrides=len(run.overrides))
    key = settings.resend_api_key.get_secret_value().strip() if settings.resend_api_key else ""
    outcome: NotificationOutcome
    if not settings.notify_enabled:
        outcome = base.model_copy(update={"skipped_reason": "email notifications are disabled (DBS_NOTIFY_ENABLED)"})
    elif not key:
        outcome = base.model_copy(update={"skipped_reason": "no RESEND_API_KEY configured"})
    elif not recipients:
        outcome = base.model_copy(update={"skipped_reason": "no recipients configured (DBS_NOTIFY_TO)"})
    else:
        outcome = _send(run, files, settings, key, base, transport or urllib_transport, sleep)
    run.notifications.append(outcome)
    return outcome


def _send(run: ScreeningRun, files: dict[str, bytes], settings: Settings, key: str, base: NotificationOutcome,
          send: Transport, sleep: Callable[[float], None]) -> NotificationOutcome:
    try:
        subject, html_body, text_body = render_email(run, subject_prefix=settings.notify_subject_prefix,
                                                     app_url=settings.public_url)
    except Exception as exc:  # noqa: BLE001 - a rendering bug must not fail the screen
        LOGGER.exception("Results email could not be rendered")
        return base.model_copy(update={"error": f"email could not be rendered ({exc.__class__.__name__})"})
    stem = f"dealflow_batch_screen_{slugify(run.investor.name, max_length=30)}_{run.manifest.run_id}"
    ordered = [(ext, files[ext]) for ext in ("pdf", "xlsx", "json") if files.get(ext)]
    attachments: list[tuple[str, bytes]] = []
    total = 0
    omitted: list[str] = []
    for ext, data in ordered:
        if total + len(data) > MAX_ATTACHMENT_BYTES:
            omitted.append(f"{stem}.{ext}")
            continue
        attachments.append((f"{stem}.{ext}", data))
        total += len(data)
    if omitted:
        text_body += f"\n\nNot attached (size limit): {', '.join(omitted)}. Download them from the app."
        html_body += (f'<p style="color:#8C1D18;font-size:12px">Not attached (size limit): '
                      f'{escape(", ".join(omitted))}. Download them from the app.</p>')

    payload: dict[str, Any] = {
        "from": settings.notify_from,
        "to": base.to,
        "subject": subject,
        "html": html_body,
        "text": text_body,
        "tags": [{"name": "app", "value": "dealflow-batch-screener"},
                 {"name": "run", "value": _tag(run.manifest.run_id)}],
        "attachments": [{"filename": name, "content": base64.b64encode(data).decode("ascii")}
                        for name, data in attachments],
    }
    reply_to = [p.strip() for p in settings.notify_reply_to.split(",") if p.strip()]
    if reply_to:
        payload["reply_to"] = reply_to
    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
        "User-Agent": USER_AGENT,
        "Idempotency-Key": f"dealflow-batch-screen/{base.generation}",
    }
    body = json.dumps(payload).encode("utf-8")
    attempted = base.model_copy(update={"attempted": True, "subject": subject,
                                        "attachments": [n for n, _d in attachments],
                                        "attempted_at": datetime.now(UTC)})
    last_error = "unknown error"
    for attempt in range(MAX_RETRIES + 1):
        try:
            status, raw = send("POST", RESEND_EMAILS_URL, headers, body, settings.notify_timeout_seconds)
        except Exception as exc:  # noqa: BLE001 - network failures must not fail a screen
            last_error = f"could not reach Resend ({exc.__class__.__name__})"
        else:
            if 200 <= status < 300:
                LOGGER.info("Results email sent for run %s to %d recipient(s)", run.manifest.run_id, len(base.to))
                return attempted.model_copy(update={"sent": True, "message_id": _json(raw).get("id")})
            last_error = _error_text(status, raw)
            if status != 429 and 400 <= status < 500:
                break  # a client error will not succeed on retry
        if attempt < MAX_RETRIES:
            sleep(1.5 * (attempt + 1))
    LOGGER.warning("Results email not sent for run %s: %s", run.manifest.run_id, last_error)
    return attempted.model_copy(update={"error": last_error})


def already_sent(run: ScreeningRun) -> bool:
    key = generation_key(run)
    return any(n.sent and n.generation == key for n in run.notifications)
