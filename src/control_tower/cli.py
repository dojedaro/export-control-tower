"""Command line.

    control-tower run                          # built-in sample data, report date 2026-12-04
    control-tower run --data exports/          # your CSV exports, report date today
    control-tower export-sample data/sample    # write the sample dataset as CSV files

`run` writes alerts.json, kpis.json, brief.md, index.html (dashboard), slack_payload.json and
state.json (memory between runs) to --out, and posts to Slack when SLACK_WEBHOOK_URL is set.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

from . import brief, dashboard, kpis, slack, state
from .generate import AS_OF, build
from .loaders import LoadError, load_folder, write_folder
from .models import Severity
from .rules import Policy, run_all


def run(
    out_dir: Path,
    as_of: date | None = None,
    use_llm: bool = True,
    seed: int = 7,
    data_dir: Path | None = None,
    policy: Policy | None = None,
    state_file: Path | None = None,
) -> dict[str, object]:
    policy = policy or Policy()
    if data_dir is not None:
        as_of = as_of or date.today()
        items, shipments, stock = load_folder(data_dir, as_of)
        source = str(data_dir)
    else:
        sample = build(seed=seed, as_of=as_of or AS_OF)
        items, shipments, stock, as_of = sample.items, sample.shipments, sample.stock, sample.as_of
        source = f"built-in sample (seed {seed})"

    alerts = run_all(items, shipments, stock, as_of, policy)
    diff = state.compare(alerts, state_file or out_dir / "state.json", as_of)
    numbers = kpis.compute(shipments, stock, alerts, as_of, policy)
    numbers["new_alerts"] = 0 if diff.first_run else len(diff.new)
    numbers["resolved_alerts"] = len(diff.resolved)
    text, brief_source = brief.write_brief(alerts, numbers, use_llm=use_llm)

    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "alerts.json").write_text(json.dumps([a.to_dict() for a in alerts], indent=2, default=str), encoding="utf-8")
    (out_dir / "kpis.json").write_text(json.dumps(numbers, indent=2), encoding="utf-8")
    (out_dir / "brief.md").write_text(text + "\n", encoding="utf-8")
    html = dashboard.render(alerts, numbers, text, brief_source, shipments, stock, as_of, policy)
    (out_dir / "index.html").write_text(html, encoding="utf-8")
    delivery = slack.deliver(slack.build_payload(alerts, numbers, text, diff), out_dir)
    return {
        "data": source,
        "as_of": as_of.isoformat(),
        "alerts": len(alerts),
        "critical": numbers["alerts"]["critical"],
        "new": numbers["new_alerts"],
        "resolved": numbers["resolved_alerts"],
        "brief_source": brief_source,
        "slack": delivery,
        "out_dir": str(out_dir),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="control-tower", description="Daily export control tower run.")
    sub = parser.add_subparsers(dest="command", required=True)

    run_cmd = sub.add_parser("run", help="build alerts, KPIs, brief, Slack message and dashboard")
    run_cmd.add_argument("--data", type=Path, help="folder with items.csv, shipments.csv, stock.csv (default: built-in sample)")
    run_cmd.add_argument("--out", type=Path, default=Path("out"))
    run_cmd.add_argument("--as-of", type=date.fromisoformat, help="report date YYYY-MM-DD (default: today with --data)")
    run_cmd.add_argument("--policy", type=Path, help="JSON file with thresholds (see policy.example.json)")
    run_cmd.add_argument("--state", type=Path, help="state file for new/resolved tracking (default: <out>/state.json)")
    run_cmd.add_argument("--seed", type=int, default=7, help="seed for the built-in sample")
    run_cmd.add_argument("--no-llm", action="store_true", help="use the rule-based brief even if Claude is configured")
    run_cmd.add_argument(
        "--fail-on", choices=["critical", "warning"], help="exit with code 2 if any alert is at least this severe (for cron/CI)"
    )

    export_cmd = sub.add_parser("export-sample", help="write the built-in sample dataset as CSV files")
    export_cmd.add_argument("folder", type=Path)
    export_cmd.add_argument("--seed", type=int, default=7)

    args = parser.parse_args(argv)
    try:
        if args.command == "export-sample":
            sample = build(seed=args.seed)
            write_folder(args.folder, sample.items, sample.shipments, sample.stock)
            print(f"wrote items.csv, shipments.csv, stock.csv to {args.folder} (report date {sample.as_of})")
            return 0
        policy = Policy.from_json(args.policy) if args.policy else Policy()
        summary = run(args.out, args.as_of, not args.no_llm, args.seed, args.data, policy, args.state)
    except (LoadError, ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    print(json.dumps(summary, indent=2))
    if args.fail_on:
        threshold = Severity(args.fail_on).rank
        alerts = json.loads((args.out / "alerts.json").read_text(encoding="utf-8"))
        if any(Severity(a["severity"]).rank <= threshold for a in alerts):
            return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())


def entry() -> None:
    """Console-script entry point: exit with main()'s status code."""
    sys.exit(main())
