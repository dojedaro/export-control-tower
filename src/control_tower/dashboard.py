"""Static HTML dashboard: one self-contained file, no JavaScript, works on a phone."""

from __future__ import annotations

import re
from datetime import date
from html import escape

from .models import Alert, Mode, Shipment, Stage, StockPosition
from .rules import Policy, projected_arrival

CSS = """
:root{--bg:#f6f7f9;--card:#fff;--ink:#1d2433;--muted:#667085;--line:#e4e7ec;--crit:#c8102e;--warn:#b54708;--info:#175cd3;--ok:#067647}
*{box-sizing:border-box}body{margin:0;font:15px/1.45 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;background:var(--bg);color:var(--ink)}
main{max-width:1120px;margin:0 auto;padding:24px 16px 48px}h1{font-size:22px;margin:0}h2{font-size:16px;margin:28px 0 10px}
.sub{color:var(--muted);margin:4px 0 18px}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:12px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px}
.kpi b{display:block;font-size:26px;line-height:1.1}.kpi span{color:var(--muted);font-size:13px}
.brief{white-space:pre-line}.chip{display:inline-block;padding:1px 8px;border-radius:999px;font-size:12px;font-weight:600;color:#fff}
.critical{background:var(--crit)}.warning{background:var(--warn)}.info{background:var(--info)}
.wrap{overflow-x:auto}table{width:100%;border-collapse:collapse;background:var(--card);border:1px solid var(--line);border-radius:10px;overflow:hidden}
th,td{text-align:left;padding:8px 10px;border-bottom:1px solid var(--line);vertical-align:top}th{font-size:12px;color:var(--muted);text-transform:uppercase;letter-spacing:.03em;background:#fafbfc}
td.id{white-space:nowrap;font-weight:600}td.num{text-align:right;font-variant-numeric:tabular-nums}.muted{color:var(--muted)}
.bar{height:10px;border-radius:5px;background:var(--line);overflow:hidden;min-width:80px}.bar i{display:block;height:100%}
.funnel{display:flex;gap:8px;flex-wrap:wrap}.funnel .card{flex:1;min-width:120px;text-align:center}
footer{margin-top:32px;color:var(--muted);font-size:13px}
"""


def _mrkdwn(text: str) -> str:
    """Render the Slack-style *bold* used in the brief as HTML, after escaping."""
    return re.sub(r"\*([^*\n]+)\*", r"<b>\1</b>", escape(text))


def _kpi(value: object, label: str) -> str:
    return f'<div class="card kpi"><b>{escape(str(value))}</b><span>{escape(label)}</span></div>'


def render(
    alerts: list[Alert],
    kpis: dict[str, object],
    brief: str,
    brief_source: str,
    shipments: list[Shipment],
    stock: list[StockPosition],
    as_of: date,
    policy: Policy | None = None,
) -> str:
    policy = policy or Policy()
    counts = kpis["alerts"]
    on_time = kpis["on_time_rate"]
    cards = "".join(
        [
            _kpi(kpis["open_shipments"], "shipments in the pipeline"),
            _kpi(f"{on_time:.0%}" if on_time is not None else "n/a", "on track for ETA"),
            _kpi(kpis["at_customs"], "waiting at customs"),
            _kpi(kpis["skus_at_stockout_risk"], "SKUs at stock-out risk"),
            _kpi(kpis["item_master_issues"], "item master issues"),
            _kpi(f"{counts['critical']} / {counts['warning']}", "critical / warnings"),
        ]
    )
    funnel = "".join(
        f'<div class="card"><b>{n}</b><br><span class="muted">{escape(stage)}</span></div>'
        for stage, n in kpis["shipments_by_stage"].items()
    )
    alert_rows = "".join(
        f"<tr><td><span class='chip {a.severity.value}'>{a.severity.value}</span></td><td class='id'>{escape(a.subject)}</td>"
        f"<td>{escape(a.message)}</td><td>{escape(a.action)}</td></tr>"
        for a in alerts
    )

    lowest = sorted((p for p in stock if p.daily_demand > 0), key=lambda p: p.on_hand / p.daily_demand)[:12]
    target = sum(policy.stage_days[next(iter(policy.stage_days))].values())
    reorder_line = sum(policy.stage_days[Mode.AIR].values()) + policy.safety_days
    stock_rows = []
    for p in lowest:
        cover = p.on_hand / p.daily_demand
        width = min(cover / (target * 2), 1) * 100
        colour = "var(--crit)" if cover <= policy.critical_cover_days else "var(--warn)" if cover < reorder_line else "var(--ok)"
        stock_rows.append(
            f"<tr><td>{escape(p.sku)}</td><td class='num'>{p.on_hand:,}</td><td class='num'>{p.daily_demand:g}</td>"
            f"<td class='num'>{cover:.1f}</td><td><div class='bar'><i style='width:{width:.0f}%;background:{colour}'></i></div></td></tr>"
        )

    open_ship = sorted((s for s in shipments if s.stage is not Stage.RECEIVED), key=lambda s: s.eta)
    ship_rows = "".join(
        f"<tr><td>{escape(s.shipment_id)}</td><td>{s.mode.value}</td><td>{escape(s.origin)} → {escape(s.destination)}</td>"
        f"<td>{s.stage.value}</td><td class='num'>{s.units:,}</td><td>{s.eta}</td><td>{projected_arrival(s, as_of, policy)}</td></tr>"
        for s in open_ship
    )
    source = "written by Claude" if brief_source.startswith("claude") else "rule-based summary"

    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Export Control Tower · {as_of}</title><style>{CSS}</style></head>
<body><main>
<h1>Export Control Tower</h1>
<p class="sub">Korea → India cosmetics exports · status as of {as_of} · shipments, customs, stock and item master in one view</p>
<div class="grid">{cards}</div>
<h2>Morning brief <span class="muted">({source})</span></h2>
<div class="card brief">{_mrkdwn(brief)}</div>
<h2>Pipeline by stage</h2>
<div class="funnel">{funnel}</div>
<h2>Alerts ({len(alerts)})</h2>
<div class="wrap"><table><thead><tr><th>Severity</th><th>Subject</th><th>What happened</th><th>Next step</th></tr></thead><tbody>{alert_rows}</tbody></table></div>
<h2>Lowest stock cover</h2>
<div class="wrap"><table><thead><tr><th>SKU</th><th>On hand</th><th>Units/day</th><th>Days of cover</th><th></th></tr></thead><tbody>{"".join(stock_rows)}</tbody></table></div>
<h2>Open shipments</h2>
<div class="wrap"><table><thead><tr><th>Shipment</th><th>Mode</th><th>Lane</th><th>Stage</th><th>Units</th><th>ETA</th><th>Projected</th></tr></thead><tbody>{ship_rows}</tbody></table></div>
<footer>Generated by <a href="https://github.com/dojedaro/export-control-tower">export-control-tower</a>.</footer>
</main></body></html>
"""
