"""Sample dataset: Korean beauty brands exporting to an Indian warehouse.

It is deterministic (seeded) and has a known set of problems planted in it, so the rules can be
scored: `EXPECTED_ALERTS` lists every alert a correct run must raise, and nothing else.
Everything else in the data is generated to be healthy.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import date, timedelta

from .models import Item, Mode, Shipment, Stage, StockPosition
from .rules import REQUIRED_DOCUMENTS, Policy, projected_arrival

AS_OF = date(2026, 12, 4)

BRANDS = ["Haneul Lab", "Mori Skin", "Seoul Dew", "Jeju Leaf", "Bomi Beauty"]
PRODUCTS = [  # (name, size, SKU code, HS code)
    ("Rice Toner", "150ml", "TON", 3304.99),
    ("Snail Mucin Essence", "100ml", "ESS", 3304.99),
    ("Vitamin C Serum", "30ml", "SER", 3304.99),
    ("Daily Sunscreen SPF50+", "50ml", "SUN", 3304.99),
    ("Low pH Gel Cleanser", "150ml", "CLE", 3401.30),
    ("Centella Sheet Mask", "10ea", "MAS", 3307.90),
    ("Ceramide Barrier Cream", "50ml", "CRE", 3304.99),
    ("Velvet Lip Tint", "4g", "TIN", 3304.10),
]
LANES = {Mode.SEA: ("Busan", "Nhava Sheva"), Mode.AIR: ("Incheon", "Delhi")}


@dataclass(frozen=True)
class Dataset:
    items: list[Item]
    shipments: list[Shipment]
    stock: list[StockPosition]
    as_of: date


# (alert code, subject) pairs the planted problems must produce.
EXPECTED_ALERTS = {
    ("customs_hold", "SHP-2041"),
    ("late_arrival", "SHP-2041"),
    ("missing_documents", "SHP-2041"),
    ("stage_overdue", "SHP-2052"),
    ("late_arrival", "SHP-2052"),
    ("missing_documents", "SHP-2063"),
    ("unregistered_item", "SHP-2074"),
    ("incomplete_item", "JEJ-SER-30"),
    ("incomplete_item", "BOM-TIN-4"),
    ("stockout_risk", "SEO-SUN-50"),
    ("stockout_risk", "MOR-ESS-100"),
    ("overstock", "HAN-MAS-10"),
    ("duplicate_sku", "HAN-TON-150"),
    ("duplicate_sku", "SEO-CLE-150"),
}


def _sku(brand: str, code: str, size: str) -> str:
    return f"{brand[:3].upper()}-{code}-{''.join(c for c in size if c.isdigit())}"


def build_items() -> list[Item]:
    items = []
    for b, brand in enumerate(BRANDS):
        for p, (product, size, code, hs) in enumerate(PRODUCTS):
            sku = _sku(brand, code, size)
            items.append(
                Item(
                    sku=sku,
                    name=f"{brand} {product} {size}",
                    brand=brand,
                    barcode=f"880{b:02d}{p:02d}{(b * 7 + p) % 10}000{b}{p}",
                    hs_code=f"{hs:.2f}",
                    regulatory_reg_no=f"IMP-COS-{2400 + b * 10 + p}",
                    unit_cost_usd=round(4 + (b + p) % 9 * 1.5, 2),
                )
            )
    by_sku = {i.sku: i for i in items}

    def patch(sku: str, **changes: object) -> None:
        old = by_sku[sku]
        by_sku[sku] = Item(**{**old.__dict__, **changes})

    # Planted item-master problems.
    patch("JEJ-SER-30", regulatory_reg_no=None)  # unregistered SKU, sits on an inbound shipment
    patch("BOM-TIN-4", hs_code=None)  # no customs tariff code
    items = list(by_sku.values())
    # Same product listed twice by a marketplace team: same barcode, different name.
    ton = by_sku["HAN-TON-150"]
    items.append(Item(**{**ton.__dict__, "sku": "HAN-TON-150-MP", "name": "HANEUL LAB Rice Toner (150 mL)"}))
    # Same product, new barcode on a repackaged run, name differs only in spacing.
    cle = by_sku["SEO-CLE-150"]
    items.append(
        Item(
            **{**cle.__dict__, "sku": "SEO-CLE-150B", "name": "Seoul Dew Low-pH Gel Cleanser 150 ml", "barcode": "8809999150001"}
        )
    )
    return items


def build(seed: int = 7, as_of: date = AS_OF) -> Dataset:
    rng = random.Random(seed)
    policy = Policy()
    items = build_items()
    base = [i for i in items if not i.sku.endswith(("-MP", "B"))]
    demand = {i.sku: round(rng.uniform(4, 40), 1) for i in items}

    planted_skus = {"SEO-SUN-50", "MOR-ESS-100", "HAN-MAS-10", "JEJ-SER-30"}
    healthy_pool = [i.sku for i in base if i.sku not in planted_skus]
    all_docs = frozenset(REQUIRED_DOCUMENTS)

    shipments: list[Shipment] = []

    def add(sid: str, mode: Mode, stage: Stage, days_in: int, lines, docs=all_docs, eta_buffer: int = 3, eta=None):
        origin, dest = LANES[mode]
        entered = as_of - timedelta(days=days_in)
        draft = Shipment(sid, mode, origin, dest, tuple(lines), entered - timedelta(days=10), stage, entered, as_of, docs)
        if eta is None:
            # A healthy plan: ETA a few days after the normal-pace arrival.
            on_time = projected_arrival(draft, as_of, policy) if days_in <= policy.stage_days[mode].get(stage, 0) else as_of
            eta = on_time + timedelta(days=eta_buffer)
        shipments.append(Shipment(**{**draft.__dict__, "eta": eta}))

    # Healthy background shipments in every stage.
    stages = [Stage.BOOKED, Stage.DEPARTED, Stage.ARRIVED, Stage.CLEARED, Stage.RECEIVED]
    for n in range(22):
        mode = Mode.SEA if n % 3 else Mode.AIR
        stage = stages[n % len(stages)]
        normal = policy.stage_days[mode].get(stage, 3)
        lines = [(sku, int(demand[sku] * rng.uniform(8, 14))) for sku in rng.sample(healthy_pool, rng.randint(2, 4))]
        add(f"SHP-{1900 + n}", mode, stage, rng.randint(0, normal), lines)

    # Planted shipment problems.
    sea_norms = policy.stage_days[Mode.SEA]
    # Held 9 days at customs (normal 5) because the import registration document is missing; ETA already passed.
    add(
        "SHP-2041",
        Mode.SEA,
        Stage.ARRIVED,
        9,
        [(sku, int(demand[sku] * 12)) for sku in ("HAN-SER-30", "MOR-CRE-50")],
        docs=all_docs - {"import_registration"},
        eta=as_of - timedelta(days=1),
    )
    # Air freight still in the air after 7 days (normal 4); ETA was tomorrow.
    add(
        "SHP-2052", Mode.AIR, Stage.DEPARTED, 7, [("BOM-TON-150", int(demand["BOM-TON-150"] * 10))], eta=as_of + timedelta(days=1)
    )
    # Booked two days ago, certificate of origin not yet received.
    add(
        "SHP-2063",
        Mode.SEA,
        Stage.BOOKED,
        2,
        [("JEJ-CLE-150", int(demand["JEJ-CLE-150"] * 14))],
        docs=all_docs - {"certificate_of_origin"},
    )
    # On the water with an unregistered SKU on board.
    add("SHP-2074", Mode.SEA, Stage.DEPARTED, 10, [(sku, int(demand[sku] * 12)) for sku in ("JEJ-SER-30", "SEO-TON-150")])
    # The only inbound for MOR-ESS-100 arrives in about 20 days.
    add("SHP-2085", Mode.SEA, Stage.DEPARTED, sea_norms[Stage.DEPARTED] - 12, [("MOR-ESS-100", int(demand["MOR-ESS-100"] * 30))])

    inbound = {}
    for s in shipments:
        if s.stage is not Stage.RECEIVED:
            for sku, units in s.lines:
                inbound[sku] = inbound.get(sku, 0) + units

    stock = []
    for item in items:
        d = demand[item.sku]
        # Healthy: 30-60 days of cover, with inbound keeping the total under the overstock line.
        cover = rng.uniform(30, 60)
        if (cover * d + inbound.get(item.sku, 0)) / d > policy.overstock_days:
            cover = max(policy.overstock_days - inbound[item.sku] / d - 10, 25)
        stock.append(StockPosition(item.sku, int(cover * d), d))

    def set_cover(sku: str, days: float) -> None:
        for k, pos in enumerate(stock):
            if pos.sku == sku:
                stock[k] = StockPosition(sku, int(days * pos.daily_demand), pos.daily_demand)

    set_cover("SEO-SUN-50", 2)  # bestselling sunscreen, 2 days left, nothing inbound
    set_cover("MOR-ESS-100", 8)  # 8 days left, next delivery ~20 days out
    set_cover("HAN-MAS-10", 200)  # sheet masks: 200 days of stock
    return Dataset(items=items, shipments=shipments, stock=stock, as_of=as_of)
