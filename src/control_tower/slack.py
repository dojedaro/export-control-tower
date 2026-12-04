"""Slack delivery: one message per run, critical items first.

Sends through an incoming webhook when SLACK_WEBHOOK_URL is set; otherwise the payload is
written to a file (dry run), so the pipeline runs anywhere without credentials.
"""

from __future__ import annotations

import json
import os
import urllib.request
from pathlib import Path

from .models import Alert, Severity

ICON = {Severity.CRITICAL: ":red_circle:", Severity.WARNING: ":large_orange_circle:", Severity.INFO: ":large_blue_circle:"}


def build_payload(alerts: list[Alert], kpis: dict[str, object], brief: str, max_items: int = 10) -> dict[str, object]:
    counts = kpis["alerts"]
    header = f"Export control tower, {kpis['as_of']}: {counts['critical']} critical, {counts['warning']} warnings"
    blocks: list[dict[str, object]] = [
        {"type": "header", "text": {"type": "plain_text", "text": header[:150]}},
        {"type": "section", "text": {"type": "mrkdwn", "text": brief[:2900]}},
        {"type": "divider"},
    ]
    actionable = [a for a in alerts if a.severity is not Severity.INFO]
    for alert in actionable[:max_items]:
        blocks.append(
            {
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": f"{ICON[alert.severity]} *{alert.subject}*: {alert.message}\n_Next:_ {alert.action}",
                },
            }
        )
    if len(actionable) > max_items:
        blocks.append(
            {"type": "context", "elements": [{"type": "mrkdwn", "text": f"+{len(actionable) - max_items} more on the dashboard"}]}
        )
    return {"text": header, "blocks": blocks}


def deliver(payload: dict[str, object], out_dir: Path, webhook_url: str | None = None, timeout: float = 10.0) -> str:
    """Post to Slack if a webhook is configured; always keep a copy on disk. Returns what happened."""
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "slack_payload.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
    webhook_url = webhook_url or os.environ.get("SLACK_WEBHOOK_URL")
    if not webhook_url:
        return "dry run: no SLACK_WEBHOOK_URL, payload saved to slack_payload.json"
    request = urllib.request.Request(
        webhook_url, data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"}, method="POST"
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 (URL comes from config)
            return f"sent to Slack (HTTP {response.status})"
    except OSError as exc:  # network errors must not stop the daily run
        return f"Slack send failed ({exc}); payload saved to slack_payload.json"
