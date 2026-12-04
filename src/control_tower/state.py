"""Memory between daily runs, so Slack reports what changed instead of repeating yesterday.

Each alert is keyed by (code, subject). Compared with the previous run's state file:
new alerts are flagged, ongoing ones keep their first-seen date, and alerts that disappeared
are reported once as resolved.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from .models import Alert


@dataclass
class RunDiff:
    new: list[Alert] = field(default_factory=list)
    ongoing: list[Alert] = field(default_factory=list)
    resolved: list[dict[str, str]] = field(default_factory=list)  # {"code", "subject", "first_seen"}
    first_run: bool = False


def _key(alert: Alert) -> str:
    return f"{alert.code}|{alert.subject}"


def compare(alerts: list[Alert], state_file: Path, as_of: date) -> RunDiff:
    """Tag each alert with first_seen / is_new, write the new state, and return what changed."""
    previous: dict[str, dict[str, str]] = {}
    first_run = not state_file.is_file()
    if not first_run:
        try:
            previous = json.loads(state_file.read_text(encoding="utf-8")).get("open", {})
        except (json.JSONDecodeError, AttributeError):
            previous, first_run = {}, True  # a corrupt state file is treated as a fresh start

    diff = RunDiff(first_run=first_run)
    current: dict[str, dict[str, str]] = {}
    for alert in alerts:
        key = _key(alert)
        first_seen = previous.get(key, {}).get("first_seen", as_of.isoformat())
        alert.facts["first_seen"] = first_seen
        alert.facts["is_new"] = key not in previous
        (diff.new if key not in previous else diff.ongoing).append(alert)
        current[key] = {"code": alert.code, "subject": alert.subject, "first_seen": first_seen}
    diff.resolved = [v for k, v in sorted(previous.items()) if k not in current]

    state_file.parent.mkdir(parents=True, exist_ok=True)
    state_file.write_text(json.dumps({"as_of": as_of.isoformat(), "open": current}, indent=2), encoding="utf-8")
    return diff
