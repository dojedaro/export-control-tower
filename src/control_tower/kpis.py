"""Headline numbers for the dashboard and the daily brief."""

from __future__ import annotations

from collections import Counter
from datetime import date
from statistics import median

from .models import Alert, Shipment, Stage, StockPosition
from .rules import Policy, projected_arrival


def compute(
    shipments: list[Shipment], stock: list[StockPosition], alerts: list[Alert], as_of: date, policy: Policy | None = None
) -> dict[str, object]:
    policy = policy or Policy()
    open_shipments = [s for s in shipments if s.stage is not Stage.RECEIVED]
    on_time = [s for s in open_shipments if projected_arrival(s, as_of, policy) <= s.eta]
    at_customs = [s for s in open_shipments if s.stage is Stage.ARRIVED]
    severities = Counter(a.severity.value for a in alerts)
    codes = Counter(a.code for a in alerts)
    covers = sorted(p.on_hand / p.daily_demand for p in stock if p.daily_demand > 0)
    return {
        "as_of": as_of.isoformat(),
        "open_shipments": len(open_shipments),
        "units_in_pipeline": sum(s.units for s in open_shipments),
        "on_time_rate": round(len(on_time) / len(open_shipments), 3) if open_shipments else None,
        "at_customs": len(at_customs),
        "avg_days_at_customs": round(sum((as_of - s.stage_entered_on).days for s in at_customs) / len(at_customs), 1)
        if at_customs
        else None,
        "skus_tracked": len(stock),
        "skus_at_stockout_risk": codes.get("stockout_risk", 0),
        "median_cover_days": round(median(covers), 1) if covers else None,
        "item_master_issues": codes.get("duplicate_sku", 0) + codes.get("incomplete_item", 0) + codes.get("unknown_sku", 0),
        "alerts": {
            "critical": severities.get("critical", 0),
            "warning": severities.get("warning", 0),
            "info": severities.get("info", 0),
        },
        "shipments_by_stage": {stage.value: sum(1 for s in shipments if s.stage is stage) for stage in Stage},
    }
