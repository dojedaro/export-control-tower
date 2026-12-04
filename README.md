# Export Control Tower

**One daily run that tells a cross-border e-commerce operations team what needs attention today:** shipments stuck at customs or running late, documents customs will ask for, SKUs about to sell out before the next delivery, overstock, and item-master records that are duplicated, incomplete or unknown. Output: a Slack message that leads with what changed since yesterday, a static dashboard, and a morning brief (written by Claude when an API key is set, rule-based otherwise).

Built for the Korea → India cosmetics export flow (Busan / Incheon → Nhava Sheva / Delhi → warehouse), where a missing import registration or a duplicated SKU turns into a customs hold or a stock-out a few weeks later.

Reads your CSV exports (WMS, forwarder sheets) or runs on the bundled sample dataset.

**[Live dashboard](https://dojedaro.github.io/export-control-tower/)** · [![CI](https://github.com/dojedaro/export-control-tower/actions/workflows/ci.yml/badge.svg)](https://github.com/dojedaro/export-control-tower/actions/workflows/ci.yml)

![Dashboard](docs/screenshot.png)

## What it checks

| Check | Raises | Example |
|---|---|---|
| Time in stage vs. normal for the mode (sea / air) | `stage_overdue`, `customs_hold` | "SHP-2041 has been held at customs in Nhava Sheva for 9 days (normal: 5)." |
| Projected warehouse arrival vs. promised ETA | `late_arrival` | "SHP-2052 now reaches the warehouse around 2026-12-09, 4 days after its ETA." |
| Customs documents on file before clearance | `missing_documents` | missing import registration, certificate of origin, packing list or invoice |
| SKUs without an import registration on an inbound shipment | `unregistered_item` | customs will not release them: pull them or file the registration |
| Days of stock cover vs. the next projected delivery | `stockout_risk` | "SEO-SUN-50 has 2.0 days of stock; nothing is on the way. Place an urgent air order of about 312 units." If a shipment already on its way lands before any air order could, it says to expedite that shipment instead. |
| Cover plus inbound above 120 days | `overstock` | pause reorders, consider a promotion |
| Item master: same barcode, or same brand + normalized name | `duplicate_sku` | "Rice Toner 150ml" vs. "RICE TONER (150 mL)" |
| Item master: missing HS code or import registration | `incomplete_item` | fix before the next booking |
| SKUs on an open shipment that the item master does not know | `unknown_sku` | customs cannot be filed for them |

Every alert has a severity, the shipment or SKU it is about, one sentence an operator can act on, the suggested next step and the facts behind it (JSON).

## Self-test on planted problems

The repo ships with a sample dataset generator (`generate.py`): 42 SKUs from five brands, 27 shipments across every stage, 28-day demand per SKU, and **14 known problems planted** in an otherwise healthy background.

| Test | Result |
|---|---|
| Planted problems found | **14 / 14** |
| False alarms on healthy shipments and SKUs | **0** |
| Same result across random backgrounds (seeds 1, 7, 42, 2026) and a second report date | yes |

The scenario test (`tests/test_rules.py::test_planted_problems_are_found_exactly`) asserts the exact set of alerts, so a rule that becomes noisy or misses a case fails CI. This checks that the rules do what they claim; it is not an accuracy measure on a real operation. Messy-input cases are tested separately: blank barcodes, SKUs missing from the item master, bad dates and malformed rows in the CSVs (38 tests in total).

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
- **The morning brief** is written by Claude (default `claude-haiku-5-5`) from the alerts and KPIs only, with a prompt that forbids adding facts. Without credentials, or if the call fails or is refused, it falls back to a rule-based template, so the daily run never depends on the model. Numbers always come from the rules. The Claude path is covered by a test with a mocked client (request shape, refusal and error fallbacks); the published dashboard shows the rule-based brief.
- **Memory between runs** (`state.json`): each alert keeps its first-seen date, so Slack reports *new* problems and what was *resolved* since the last run instead of repeating the same list every morning.
- **Slack** delivery uses an incoming webhook (Block Kit): new problems first, then ongoing critical ones, then resolved. Text is escaped for Slack, only `https://hooks.slack.com/` URLs are accepted, and without `SLACK_WEBHOOK_URL` it does a dry run and saves the payload. A network failure is reported, not raised.
- **Dashboard** is one self-contained HTML file (no JavaScript), checked at desktop and phone widths.

## Run it

```bash
pip install -e ".[dev]"                          # core has no third-party dependencies
control-tower run --out out                       # bundled sample data (report date 2026-12-04)
control-tower run --data data/sample --as-of 2026-12-04 --out out   # same data, read from CSV
control-tower run --data exports/ --policy policy.json --fail-on critical   # your exports, today; exit 2 on critical
pytest -q
```

Inputs are three CSV files (`items.csv`, `shipments.csv`, `stock.csv`; formats in `loaders.py`, examples in `data/sample/`). A bad row stops the run with the file, row and column named. Thresholds can be tuned in a JSON file (`policy.example.json`); any key left out keeps its default.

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
  loaders.py       CSV input and output, row-level validation
  state.py         new / ongoing / resolved between runs
  cli.py           `control-tower run`, `control-tower export-sample`
data/sample/       the sample dataset as CSV files
tests/             38 tests: every rule, planted problems, messy inputs, state, Slack, CLI, mocked Claude call
```

## Next steps

- Map columns from a specific WMS or forwarder export to the three CSVs (a small mapping file per source).
- Learn the normal days per stage from each lane's history instead of fixed defaults.
- Add the regulatory and SOP documents to a retrieval index so the brief can cite the exact rule behind a customs hold.

MIT License.
