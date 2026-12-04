# Export Control Tower

**One daily run that tells a cross-border e-commerce operations team what needs attention today:** shipments stuck at customs or running late, documents customs will ask for, SKUs about to sell out before the next delivery, overstock, and item-master records that are duplicated or incomplete. Results go to Slack, a static dashboard and a short morning brief written by Claude.

Built for the Korea → India cosmetics export flow (Busan / Incheon → Nhava Sheva / Delhi → warehouse), where a missing import registration or a duplicated SKU turns into a customs hold or a stock-out a few weeks later.

**[Live dashboard](https://dojedaro.github.io/export-control-tower/)** · [![CI](https://github.com/dojedaro/export-control-tower/actions/workflows/ci.yml/badge.svg)](https://github.com/dojedaro/export-control-tower/actions/workflows/ci.yml)

![Dashboard](docs/screenshot.png)

## What it checks

| Check | Raises | Example |
|---|---|---|
| Time in stage vs. normal for the mode (sea / air) | `stage_overdue`, `customs_hold` | "SHP-2041 has been held at customs in Nhava Sheva for 9 days (normal: 5)." |
| Projected warehouse arrival vs. promised ETA | `late_arrival` | "SHP-2052 now reaches the warehouse around 2026-12-09, 4 days after its ETA." |
| Customs documents on file before clearance | `missing_documents` | missing import registration, certificate of origin, packing list or invoice |
| SKUs without an import registration on an inbound shipment | `unregistered_item` | customs will not release them: pull them or file the registration |
| Days of stock cover vs. the next projected delivery | `stockout_risk` | "SEO-SUN-50 has 2.0 days of stock; nothing is on the way. Place an urgent air order of about 312 units." |
| Cover plus inbound above 120 days | `overstock` | pause reorders, consider a promotion |
| Item master: same barcode, or same brand + normalized name | `duplicate_sku` | "Rice Toner 150ml" vs. "RICE TONER (150 mL)" |
| Item master: missing HS code or import registration | `incomplete_item` | fix before the next booking |

Every alert has a severity, the shipment or SKU it is about, one sentence an operator can act on, the suggested next step and the facts behind it (JSON).

## How well it works

The repo ships with a sample dataset generator (`generate.py`): 42 SKUs from five brands, 27 shipments across every stage, 28-day demand per SKU, and **14 known problems planted** in an otherwise healthy background.

| Test | Result |
|---|---|
| Planted problems found | **14 / 14** |
| False alarms on healthy shipments and SKUs | **0** |
| Same result across random backgrounds (seeds 1, 7, 42, 2026) and a second report date | yes |

The scenario test (`tests/test_rules.py::test_planted_problems_are_found_exactly`) asserts the exact set of alerts, so a rule that becomes noisy or misses a case fails CI. Each rule also has its own threshold tests (20 tests in total).

**What this does not show:** the thresholds (normal days per stage, 7 safety days, 120-day overstock line) are reasonable defaults, not values fitted to a real operation; they live in one `Policy` object so a team can tune them to its own lanes and forwarders.

## How it works

```mermaid
flowchart LR
  A[Shipments, stock, item master] --> R[Rules: one function per check]
  R --> K[KPIs]
  R --> B[Morning brief: Claude, or template fallback]
  R --> S[Slack message]
  K --> D[Static dashboard]
  B --> D
  B --> S
```

- **Rules are plain functions** (`rules.py`, `item_master.py`), each testable on its own; thresholds live in `Policy`.
- **Projected arrival** = remaining normal time in the current stage + normal time of every later stage, so a shipment that is still on schedule never alerts, and one that slipped is flagged before its ETA passes.
- **Stock-out risk** compares days of cover with the next projected delivery of that SKU and suggests an air order sized to cover the air lead time plus safety days, net of stock already inbound.
- **Duplicate SKUs** use union-find over two keys (barcode; brand + normalized name that ignores case, punctuation and "150 ml" vs "150ml"), so chains of near-duplicates end up in one group.
- **The morning brief** is written by Claude (default `claude-haiku-5-5`) from the alerts and KPIs only, with a prompt that forbids adding facts. Without credentials, or if the call fails or is refused, it falls back to a rule-based template, so the daily run never depends on the model. Numbers always come from the rules.
- **Slack** delivery uses an incoming webhook (Block Kit, critical items first). Without `SLACK_WEBHOOK_URL` it does a dry run and saves the payload; a network failure is reported, not raised.
- **Dashboard** is one self-contained HTML file (no JavaScript), checked at desktop and phone widths.

## Run it

```bash
pip install -e ".[dev]"            # core has no third-party dependencies
control-tower run --out out         # alerts.json, kpis.json, brief.md, index.html, slack_payload.json
pytest -q
```

Optional:

```bash
pip install -e ".[llm]"                         # Claude-written brief
ant auth login        # or set ANTHROPIC_API_KEY
export SLACK_WEBHOOK_URL=https://hooks.slack.com/services/...   # post to a channel
control-tower run --out out --as-of 2026-12-04
```

The committed `docs/` folder is the output of `control-tower run --out docs --no-llm` and is served by GitHub Pages.

## Project layout

```
src/control_tower/
  models.py        Item, Shipment, StockPosition, Alert
  rules.py         shipment and stock rules, Policy thresholds, projected arrival
  item_master.py   duplicate and incomplete item records
  kpis.py          headline numbers
  brief.py         Claude morning brief with template fallback
  slack.py         Block Kit payload, webhook delivery, dry run
  dashboard.py     static HTML dashboard
  generate.py      sample dataset with planted problems
  cli.py           `control-tower run`
tests/             20 tests: every rule, planted-problem scenario, outputs, CLI
```

## Next steps

- Read shipments from a forwarder or WMS export (CSV / API) instead of the generator; the rules only need the fields in `models.py`.
- Learn the normal days per stage from each lane's history instead of fixed defaults.
- Add the regulatory and SOP documents to a retrieval index so the brief can cite the exact rule behind a customs hold.

MIT License.
