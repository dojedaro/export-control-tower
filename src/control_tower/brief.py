"""Daily operations brief: a short summary an operator reads before opening the dashboard.

With an Anthropic API key (or an `ant auth login` profile) it asks Claude to write the brief
from the alerts and KPIs only; without one, or if the call fails, it falls back to a template.
Either way the numbers come from the rules, never from the model.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from .models import Alert, Severity

DEFAULT_MODEL = "claude-haiku-5-5"

SYSTEM_PROMPT = (
    "You write the morning brief for an export operations team that ships Korean cosmetics to a "
    "warehouse in India. You are given today's KPIs and alerts as JSON. Write at most 6 short "
    "bullet points in plain English: the most urgent problems first, each with the shipment or "
    "SKU and the next step. Use only facts in the JSON; do not invent numbers, causes or names. "
    "No preamble and no closing line."
)


def template_brief(alerts: list[Alert], kpis: dict[str, object], max_items: int = 5) -> str:
    counts = kpis["alerts"]
    on_time = kpis.get("on_time_rate")
    lines = [
        f"*{counts['critical']} critical, {counts['warning']} warnings.* "
        f"{kpis['open_shipments']} shipments open"
        + (f", {on_time:.0%} on track" if on_time is not None else "")
        + f"; {kpis['skus_at_stockout_risk']} SKUs at stock-out risk."
    ]
    urgent = [a for a in alerts if a.severity is not Severity.INFO][:max_items]
    lines += [f"• {a.message} {a.action}" for a in urgent]
    return "\n".join(lines)


def _has_credentials() -> bool:
    """An API key, an auth token, or a profile saved by `ant auth login`."""
    env = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE")
    return any(os.environ.get(v) for v in env) or (Path.home() / ".config" / "anthropic").is_dir()


def write_brief(alerts: list[Alert], kpis: dict[str, object], use_llm: bool = True) -> tuple[str, str]:
    """Return (brief, source) where source is 'claude:<model>' or 'template'."""
    fallback = template_brief(alerts, kpis)
    if not use_llm or not _has_credentials():
        return fallback, "template"
    try:
        import anthropic
    except ImportError:
        return fallback, "template"

    model = os.environ.get("CONTROL_TOWER_MODEL", DEFAULT_MODEL)
    payload = {"kpis": kpis, "alerts": [a.to_dict() for a in alerts if a.severity is not Severity.INFO]}
    try:
        client = anthropic.Anthropic()
        response = client.messages.create(
            model=model,
            max_tokens=2000,
            system=SYSTEM_PROMPT,
            output_config={"effort": "low"},
            messages=[{"role": "user", "content": json.dumps(payload, default=str)}],
        )
    except anthropic.APIConnectionError:
        return fallback, "template"
    except anthropic.APIStatusError:
        return fallback, "template"

    if response.stop_reason == "refusal":
        return fallback, "template"
    text = "".join(block.text for block in response.content if block.type == "text").strip()
    return (text, f"claude:{model}") if text else (fallback, "template")
