"""Command line: `control-tower run` builds alerts, KPIs, the brief, the Slack message and the dashboard."""

from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path

from . import brief, dashboard, kpis, slack
from .generate import build
from .rules import run_all


def run(out_dir: Path, as_of: date | None = None, use_llm: bool = True, seed: int = 7) -> dict[str, object]:
    data = build(seed=seed) if as_of is None else build(seed=seed, as_of=as_of)
    alerts = run_all(data.items, data.shipments, data.stock, data.as_of)
    numbers = kpis.compute(data.shipments, data.stock, alerts, data.as_of)
    text, source = brief.write_brief(alerts, numbers, use_llm=use_llm)

    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "alerts.json").write_text(json.dumps([a.to_dict() for a in alerts], indent=2, default=str), encoding="utf-8")
    (out_dir / "kpis.json").write_text(json.dumps(numbers, indent=2), encoding="utf-8")
    (out_dir / "brief.md").write_text(text + "\n", encoding="utf-8")
    html = dashboard.render(alerts, numbers, text, source, data.shipments, data.stock, data.as_of)
    (out_dir / "index.html").write_text(html, encoding="utf-8")
    delivery = slack.deliver(slack.build_payload(alerts, numbers, text), out_dir)
    return {"alerts": len(alerts), "brief_source": source, "slack": delivery, "out_dir": str(out_dir)}


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="control-tower", description="Daily export control tower run.")
    sub = parser.add_subparsers(dest="command", required=True)
    run_cmd = sub.add_parser("run", help="build alerts, KPIs, brief, Slack message and dashboard")
    run_cmd.add_argument("--out", type=Path, default=Path("out"))
    run_cmd.add_argument("--as-of", type=date.fromisoformat, default=None, help="report date (YYYY-MM-DD)")
    run_cmd.add_argument("--no-llm", action="store_true", help="use the rule-based brief even if Claude is configured")
    args = parser.parse_args(argv)
    summary = run(args.out, args.as_of, use_llm=not args.no_llm)
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
