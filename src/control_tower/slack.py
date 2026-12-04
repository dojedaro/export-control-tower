"""Slack delivery: one message per run, what changed first.

Sends through an incoming webhook when SLACK_WEBHOOK_URL is set; otherwise the payload is
written to a file (dry run), so the pipeline runs anywhere without credentials.
"""

from __future__ import annotations

import json
import os
import urllib.request
from pathlib import Path

from .models import Alert, Severity
from .state import RunDiff

ICON = {Severity.CRITICAL: ":red_circle:", Severity.WARNING: ":large_orange_circle:", Severity.INFO: ":large_blue_circle:"}
SECTION_LIMIT = 3000  # Slack's limit for one section's text
ALLOWED_WEBHOOK_PREFIX = "https://hooks.slack.com/"


def escape_mrkdwn(text: str) -> str:
    """Slack treats &, < and > as control characters in mrkdwn."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _clip(text: str, limit: int = SECTION_LIMIT) -> str:
    return text if len(text) <= limit else text[: limit - 1].rsplit("\n", 1)[0] + "…"


def _section(text: str) -> dict[str, object]:
    return {"type": "section", "text": {"type": "mrkdwn", "text": _clip(text)}}


def build_payload(
    alerts: list[Alert], kpis: dict[str, object], brief: str, diff: RunDiff | None = None, max_items: int = 10
) -> dict[str, object]:
    counts = kpis["alerts"]
    header = f"Export control tower, {kpis['as_of']}: {counts['critical']} critical, {counts['warning']} warnings"
    if diff is not None and not diff.first_run:
        header += f" ({len(diff.new)} new, {len(diff.resolved)} resolved)"
    blocks: list[dict[str, object]] = [
        {"type": "header", "text": {"type": "plain_text", "text": header[:150]}},
        _section(escape_mrkdwn(brief)),  # keeps the brief's *bold*; escapes &, < and >
        {"type": "divider"},
    ]

    actionable = [a for a in alerts if a.severity is not Severity.INFO]
    # New problems first, then ongoing critical ones; ongoing warnings stay on the dashboard.
    if diff is not None and not diff.first_run:
        new_keys = {id(a) for a in diff.new}
        shown = [a for a in actionable if id(a) in new_keys] + [
            a for a in actionable if id(a) not in new_keys and a.severity is Severity.CRITICAL
        ]
    else:
        shown = actionable
    for alert in shown[:max_items]:
        tag = " _(new)_" if alert.facts.get("is_new") and diff is not None and not diff.first_run else ""
        since = "" if tag else f" _(open since {alert.facts['first_seen']})_" if "first_seen" in alert.facts else ""
        blocks.append(
            _section(
                f"{ICON[alert.severity]} *{escape_mrkdwn(alert.subject)}*{tag}{since}: {escape_mrkdwn(alert.message)}\n"
                f"_Next:_ {escape_mrkdwn(alert.action)}"
            )
        )
    hidden = len(actionable) - min(len(shown), max_items)
    notes = []
    if hidden > 0:
        notes.append(f"+{hidden} more on the dashboard")
    if diff is not None and diff.resolved:
        notes.append("Resolved since last run: " + ", ".join(escape_mrkdwn(r["subject"]) for r in diff.resolved[:10]))
    if notes:
        blocks.append({"type": "context", "elements": [{"type": "mrkdwn", "text": _clip(" · ".join(notes), 2000)}]})
    return {"text": header, "blocks": blocks}


def deliver(payload: dict[str, object], out_dir: Path, webhook_url: str | None = None, timeout: float = 10.0) -> str:
    """Post to Slack if a webhook is configured; always keep a copy on disk. Returns what happened."""
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "slack_payload.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
    webhook_url = webhook_url or os.environ.get("SLACK_WEBHOOK_URL")
    if not webhook_url:
        return "dry run: no SLACK_WEBHOOK_URL, payload saved to slack_payload.json"
    if not webhook_url.startswith(ALLOWED_WEBHOOK_PREFIX):
        return f"not sent: webhook must start with {ALLOWED_WEBHOOK_PREFIX}; payload saved to slack_payload.json"
    request = urllib.request.Request(
        webhook_url, data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"}, method="POST"
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 (https Slack URL checked above)
            return f"sent to Slack (HTTP {response.status})"
    except OSError as exc:  # network errors must not stop the daily run
        return f"Slack send failed ({exc}); payload saved to slack_payload.json"
