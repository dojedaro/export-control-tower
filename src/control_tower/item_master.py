"""Item-master checks: duplicate SKUs and records customs cannot use."""

from __future__ import annotations

import re
from collections import defaultdict

from .models import Alert, Item, Severity

_UNIT = re.compile(r"(\d+(?:\.\d+)?)\s*(ml|g|ea|pcs)\b")
_NON_ALNUM = re.compile(r"[^a-z0-9]+")


def normalize_name(name: str) -> str:
    """Name key that ignores case, spacing, punctuation and '100 ml' vs '100ml'."""
    text = name.lower()
    text = _UNIT.sub(lambda m: f"{float(m.group(1)):g}{m.group(2)}", text)
    return _NON_ALNUM.sub("", text)


def find_duplicates(items: list[Item]) -> list[list[Item]]:
    """Groups of SKUs that describe the same product: same barcode, or same brand + normalized name."""
    parent = {item.sku: item.sku for item in items}

    def find(sku: str) -> str:
        while parent[sku] != sku:
            parent[sku] = parent[parent[sku]]
            sku = parent[sku]
        return sku

    def union(a: str, b: str) -> None:
        parent[find(a)] = find(b)

    def barcode_key(item: Item) -> str | None:
        return item.barcode.strip() or None if item.barcode else None

    def name_key(item: Item) -> tuple[str, str] | None:
        name = normalize_name(item.name)
        return (item.brand.strip().lower(), name) if name else None

    for key in (barcode_key, name_key):
        first: dict[object, str] = {}
        for item in items:
            k = key(item)
            if k is None:  # a blank barcode or name says nothing about identity
                continue
            if k in first:
                union(item.sku, first[k])
            else:
                first[k] = item.sku

    groups: dict[str, list[Item]] = defaultdict(list)
    for item in items:
        groups[find(item.sku)].append(item)
    return [sorted(g, key=lambda i: i.sku) for g in groups.values() if len(g) > 1]


def audit_item_master(items: list[Item]) -> list[Alert]:
    alerts = []
    for group in find_duplicates(items):
        # The master is the most complete record (registration, then HS code), then the shortest SKU.
        group = sorted(group, key=lambda i: (not i.regulatory_reg_no, not i.hs_code, len(i.sku), i.sku))
        skus = [i.sku for i in group]
        alerts.append(
            Alert(
                code="duplicate_sku",
                severity=Severity.WARNING,
                subject=skus[0],
                message=f"{len(skus)} SKUs look like the same product: {', '.join(skus)} ('{group[0].name}').",
                action=f"Keep {skus[0]} as the master SKU and map the others to it in every channel.",
                facts={"skus": skus, "names": [i.name for i in group]},
            )
        )
    for item in items:
        missing = [
            label for label, value in (("HS code", item.hs_code), ("import registration", item.regulatory_reg_no)) if not value
        ]
        if missing:
            alerts.append(
                Alert(
                    code="incomplete_item",
                    severity=Severity.WARNING,
                    subject=item.sku,
                    message=f"{item.sku} ({item.name}) has no {' or '.join(missing)}.",
                    action="Complete the item record before the next shipment is booked.",
                    facts={"missing": missing},
                )
            )
    return alerts
