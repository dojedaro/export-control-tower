"""Read items, shipments and stock from CSV exports (WMS, forwarder sheets, spreadsheets) and write them back.

Files in one folder:

- items.csv:      sku, name, brand, barcode, hs_code, import_registration, unit_cost_usd
- shipments.csv:  shipment_id, mode, origin, destination, booked_on, stage, stage_entered_on, eta, documents, lines
                  documents = names separated by ";"   lines = "SKU:units" separated by ";"
- stock.csv:      sku, on_hand, daily_demand

Dates are YYYY-MM-DD. Every error names the file, the row and the column, so a bad export is easy to fix.
"""

from __future__ import annotations

import csv
from datetime import date
from pathlib import Path

from .models import Item, Mode, Shipment, Stage, StockPosition

ITEM_COLUMNS = ["sku", "name", "brand", "barcode", "hs_code", "import_registration", "unit_cost_usd"]
SHIPMENT_COLUMNS = [
    "shipment_id", "mode", "origin", "destination", "booked_on", "stage", "stage_entered_on", "eta", "documents", "lines",
]  # fmt: skip
STOCK_COLUMNS = ["sku", "on_hand", "daily_demand"]


class LoadError(ValueError):
    """A row in an input file that cannot be used, with its location."""


def _rows(path: Path, columns: list[str]):
    if not path.is_file():
        raise LoadError(f"{path.name}: file not found in {path.parent}")
    with path.open(newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        missing = [c for c in columns if c not in (reader.fieldnames or [])]
        if missing:
            raise LoadError(f"{path.name}: missing column(s) {', '.join(missing)}")
        for n, row in enumerate(reader, start=2):  # row 1 is the header
            yield n, {k: (v or "").strip() for k, v in row.items() if k}


def _parse(path: Path, n: int, column: str, value: str, convert):
    try:
        return convert(value)
    except (ValueError, KeyError) as exc:
        raise LoadError(f"{path.name} row {n}, column '{column}': cannot read {value!r} ({exc})") from None


def load_items(path: Path) -> list[Item]:
    items, seen = [], set()
    for n, r in _rows(path, ITEM_COLUMNS):
        if not r["sku"]:
            raise LoadError(f"{path.name} row {n}: empty sku")
        if r["sku"] in seen:
            raise LoadError(f"{path.name} row {n}: sku {r['sku']} appears twice")
        seen.add(r["sku"])
        items.append(
            Item(
                sku=r["sku"],
                name=r["name"],
                brand=r["brand"],
                barcode=r["barcode"],
                hs_code=r["hs_code"] or None,
                regulatory_reg_no=r["import_registration"] or None,
                unit_cost_usd=_parse(path, n, "unit_cost_usd", r["unit_cost_usd"] or "0", float),
            )
        )
    return items


def _lines(value: str) -> tuple[tuple[str, int], ...]:
    out = []
    for part in filter(None, (p.strip() for p in value.split(";"))):
        sku, _, units = part.rpartition(":")
        if not sku or int(units) <= 0:
            raise ValueError("expected SKU:units with units > 0")
        out.append((sku.strip(), int(units)))
    if not out:
        raise ValueError("no lines")
    return tuple(out)


def load_shipments(path: Path, as_of: date | None = None) -> list[Shipment]:
    shipments, seen = [], set()
    for n, r in _rows(path, SHIPMENT_COLUMNS):
        sid = r["shipment_id"]
        if not sid or sid in seen:
            raise LoadError(f"{path.name} row {n}: shipment_id empty or repeated")
        seen.add(sid)
        entered = _parse(path, n, "stage_entered_on", r["stage_entered_on"], date.fromisoformat)
        if as_of and entered > as_of:
            raise LoadError(f"{path.name} row {n}: stage_entered_on {entered} is after the report date {as_of}")
        shipments.append(
            Shipment(
                shipment_id=sid,
                mode=_parse(path, n, "mode", r["mode"].lower(), Mode),
                origin=r["origin"],
                destination=r["destination"],
                lines=_parse(path, n, "lines", r["lines"], _lines),
                booked_on=_parse(path, n, "booked_on", r["booked_on"], date.fromisoformat),
                stage=_parse(path, n, "stage", r["stage"].lower(), Stage),
                stage_entered_on=entered,
                eta=_parse(path, n, "eta", r["eta"], date.fromisoformat),
                documents=frozenset(d.strip() for d in r["documents"].split(";") if d.strip()),
            )
        )
    return shipments


def load_stock(path: Path) -> list[StockPosition]:
    stock = []
    for n, r in _rows(path, STOCK_COLUMNS):
        on_hand = _parse(path, n, "on_hand", r["on_hand"], int)
        demand = _parse(path, n, "daily_demand", r["daily_demand"], float)
        if on_hand < 0 or demand < 0:
            raise LoadError(f"{path.name} row {n}: on_hand and daily_demand must be >= 0")
        stock.append(StockPosition(r["sku"], on_hand, demand))
    return stock


def load_folder(folder: Path, as_of: date | None = None) -> tuple[list[Item], list[Shipment], list[StockPosition]]:
    folder = Path(folder)
    return load_items(folder / "items.csv"), load_shipments(folder / "shipments.csv", as_of), load_stock(folder / "stock.csv")


def write_folder(folder: Path, items: list[Item], shipments: list[Shipment], stock: list[StockPosition]) -> None:
    """Write data in the same format `load_folder` reads (used to publish the sample dataset)."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / "items.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(ITEM_COLUMNS)
        for i in items:
            w.writerow([i.sku, i.name, i.brand, i.barcode, i.hs_code or "", i.regulatory_reg_no or "", i.unit_cost_usd])
    with (folder / "shipments.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(SHIPMENT_COLUMNS)
        for s in shipments:
            w.writerow(
                [
                    s.shipment_id, s.mode.value, s.origin, s.destination, s.booked_on.isoformat(), s.stage.value,
                    s.stage_entered_on.isoformat(), s.eta.isoformat(), ";".join(sorted(s.documents)),
                    ";".join(f"{sku}:{units}" for sku, units in s.lines),
                ]
            )  # fmt: skip
    with (folder / "stock.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(STOCK_COLUMNS)
        for p in stock:
            w.writerow([p.sku, p.on_hand, p.daily_demand])
