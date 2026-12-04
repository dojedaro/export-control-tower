"""Rules that turn shipment, stock and item-master data into alerts.

Every rule is a plain function, so each one can be read, tested and tuned on its own.
Thresholds live in `Policy`, not in the rule bodies.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field, fields
from datetime import date, timedelta
from pathlib import Path

from .models import Alert, Item, Mode, Severity, Shipment, Stage, StockPosition

# Documents customs needs before a cosmetics import can be released.
REQUIRED_DOCUMENTS = frozenset({"commercial_invoice", "packing_list", "certificate_of_origin", "import_registration"})

# Normal number of days a shipment spends in each stage, by transport mode.
DEFAULT_STAGE_DAYS: dict[Mode, dict[Stage, int]] = {
    Mode.SEA: {Stage.BOOKED: 7, Stage.DEPARTED: 24, Stage.ARRIVED: 5, Stage.CLEARED: 3},
    Mode.AIR: {Stage.BOOKED: 3, Stage.DEPARTED: 4, Stage.ARRIVED: 3, Stage.CLEARED: 2},
}


@dataclass(frozen=True)
class Policy:
    stage_days: dict[Mode, dict[Stage, int]] = field(default_factory=lambda: DEFAULT_STAGE_DAYS)
    critical_overrun: float = 2.0  # time in stage above this multiple of normal is critical
    safety_days: int = 7  # stock cover we want on top of the replenishment lead time
    critical_cover_days: int = 3  # below this, a stock-out is imminent
    overstock_days: int = 120

    def __post_init__(self) -> None:
        for mode in Mode:
            norms = self.stage_days.get(mode)
            if norms is None:
                raise ValueError(f"policy has no stage days for mode '{mode.value}'")
            missing = [s.value for s in Stage if s is not Stage.RECEIVED and s not in norms]
            if missing:
                raise ValueError(f"policy for '{mode.value}' is missing stages: {', '.join(missing)}")
            if any(days < 0 for days in norms.values()):
                raise ValueError(f"policy for '{mode.value}' has negative stage days")
        if self.critical_overrun <= 1 or self.safety_days < 0 or self.critical_cover_days < 0 or self.overstock_days <= 0:
            raise ValueError("policy thresholds out of range")

    @classmethod
    def from_json(cls, path: str | Path) -> Policy:
        """Load thresholds from JSON; any key left out keeps its default."""
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        kwargs: dict[str, object] = {k: v for k, v in raw.items() if k != "stage_days"}
        if "stage_days" in raw:
            stage_days = {mode: dict(days) for mode, days in DEFAULT_STAGE_DAYS.items()}
            for mode, days in raw["stage_days"].items():
                for stage, n in days.items():
                    stage_days[Mode(mode)][Stage(stage)] = int(n)
            kwargs["stage_days"] = stage_days
        unknown = set(kwargs) - {f.name for f in fields(cls)}
        if unknown:
            raise ValueError(f"unknown policy keys: {', '.join(sorted(unknown))}")
        return cls(**kwargs)  # type: ignore[arg-type]


_STAGE_PHRASE = {
    Stage.BOOKED: "waiting to depart",
    Stage.DEPARTED: "in transit",
    Stage.ARRIVED: "waiting for customs",
    Stage.CLEARED: "on the way from customs to the warehouse",
}


def days_in_stage(shipment: Shipment, as_of: date) -> int:
    """Days since the shipment entered its stage (0 if the record is dated after the report date)."""
    return max((as_of - shipment.stage_entered_on).days, 0)


def projected_arrival(shipment: Shipment, as_of: date, policy: Policy) -> date:
    """Warehouse arrival if every remaining stage takes its normal time."""
    if shipment.stage is Stage.RECEIVED:
        return shipment.stage_entered_on
    norms = policy.stage_days[shipment.mode]
    remaining = max(norms[shipment.stage] - days_in_stage(shipment, as_of), 0)
    remaining += sum(days for stage, days in norms.items() if stage.order > shipment.stage.order)
    return as_of + timedelta(days=remaining)


def stage_overdue(shipments: list[Shipment], as_of: date, policy: Policy) -> list[Alert]:
    alerts = []
    for s in shipments:
        if s.stage is Stage.RECEIVED:
            continue
        normal = policy.stage_days[s.mode][s.stage]
        spent = days_in_stage(s, as_of)
        if spent <= normal:
            continue
        critical = spent >= normal * policy.critical_overrun
        at_customs = s.stage is Stage.ARRIVED
        alerts.append(
            Alert(
                code="customs_hold" if at_customs else "stage_overdue",
                severity=Severity.CRITICAL if critical else Severity.WARNING,
                subject=s.shipment_id,
                message=(
                    f"{s.shipment_id} has been held at customs in {s.destination} for {spent} days (normal: {normal})."
                    if at_customs
                    else f"{s.shipment_id} has been {_STAGE_PHRASE[s.stage]} for {spent} days (normal: {normal})."
                ),
                action=(
                    "Call the customs broker for the hold reason and send any missing document today."
                    if at_customs
                    else "Ask the forwarder for a status update and a new date."
                ),
                facts={"stage": s.stage.value, "days_in_stage": spent, "normal_days": normal},
            )
        )
    return alerts


def late_arrival(shipments: list[Shipment], as_of: date, policy: Policy) -> list[Alert]:
    alerts = []
    for s in shipments:
        if s.stage is Stage.RECEIVED:
            continue
        projected = projected_arrival(s, as_of, policy)
        slip = (projected - s.eta).days
        if slip <= 0:
            continue
        alerts.append(
            Alert(
                code="late_arrival",
                severity=Severity.CRITICAL if slip > policy.safety_days else Severity.WARNING,
                subject=s.shipment_id,
                message=f"{s.shipment_id} now reaches the warehouse around {projected}, {slip} days after its ETA {s.eta}.",
                action="Tell sales and marketing which SKUs arrive late and check stock cover for them.",
                facts={"eta": s.eta.isoformat(), "projected": projected.isoformat(), "slip_days": slip},
            )
        )
    return alerts


def missing_documents(shipments: list[Shipment], as_of: date, policy: Policy) -> list[Alert]:
    alerts = []
    for s in shipments:
        if s.stage.order >= Stage.CLEARED.order:
            continue
        missing = sorted(REQUIRED_DOCUMENTS - s.documents)
        if not missing:
            continue
        alerts.append(
            Alert(
                code="missing_documents",
                severity=Severity.CRITICAL if s.stage is Stage.ARRIVED else Severity.WARNING,
                subject=s.shipment_id,
                message=f"{s.shipment_id} is missing {', '.join(d.replace('_', ' ') for d in missing)}.",
                action="Get the documents from the brand or forwarder before the goods reach customs.",
                facts={"missing": missing, "stage": s.stage.value},
            )
        )
    return alerts


def unregistered_items(shipments: list[Shipment], items: dict[str, Item], as_of: date, policy: Policy) -> list[Alert]:
    alerts = []
    for s in shipments:
        if s.stage.order >= Stage.CLEARED.order:
            continue
        blocked = sorted(sku for sku, _ in s.lines if sku in items and not items[sku].regulatory_reg_no)
        if not blocked:
            continue
        alerts.append(
            Alert(
                code="unregistered_item",
                severity=Severity.CRITICAL,
                subject=s.shipment_id,
                message=(
                    f"{s.shipment_id} carries {len(blocked)} {'SKU' if len(blocked) == 1 else 'SKUs'} "
                    f"with no import registration: {', '.join(blocked)}."
                ),
                action="Pull these SKUs from the shipment or file the registration; customs will not release them.",
                facts={"skus": blocked},
            )
        )
    return alerts


def unknown_skus(shipments: list[Shipment], items: dict[str, Item], as_of: date, policy: Policy) -> list[Alert]:
    """SKUs on an open shipment that the item master does not know: customs cannot be filed for them."""
    alerts = []
    for s in shipments:
        if s.stage.order >= Stage.CLEARED.order:
            continue
        unknown = sorted({sku for sku, _ in s.lines if sku not in items})
        if unknown:
            alerts.append(
                Alert(
                    code="unknown_sku",
                    severity=Severity.CRITICAL,
                    subject=s.shipment_id,
                    message=f"{s.shipment_id} lists {len(unknown)} SKU(s) that are not in the item master: {', '.join(unknown)}.",
                    action="Add the SKUs to the item master (HS code, import registration) or correct the shipment lines.",
                    facts={"skus": unknown},
                )
            )
    return alerts


def stock_risk(stock: list[StockPosition], shipments: list[Shipment], as_of: date, policy: Policy) -> list[Alert]:
    """Flag SKUs that will sell out before replenishment arrives, and heavy overstock."""
    inbound: dict[str, list[tuple[date, int, str]]] = {}
    for s in shipments:
        if s.stage is Stage.RECEIVED:
            continue
        arrival = projected_arrival(s, as_of, policy)
        for sku, units in s.lines:
            inbound.setdefault(sku, []).append((arrival, units, s.shipment_id))

    air_lead = sum(policy.stage_days[Mode.AIR].values())
    alerts = []
    for pos in stock:
        if pos.daily_demand <= 0:
            continue
        cover = pos.on_hand / pos.daily_demand
        arrivals = sorted(inbound.get(pos.sku, []))
        next_arrival, _, next_shipment = arrivals[0] if arrivals else (None, 0, None)
        days_to_next = (next_arrival - as_of).days if next_arrival else math.inf
        inbound_units = sum(units for _, units, _ in arrivals)

        if cover < days_to_next and cover < air_lead + policy.safety_days:
            facts: dict[str, object] = {
                "cover_days": round(cover, 1),
                "days_to_next_arrival": None if next_arrival is None else days_to_next,
                "stockout_days": round(days_to_next - cover, 1) if next_arrival else None,
            }
            if next_arrival is not None and days_to_next <= air_lead:
                # A new air order cannot land before the shipment already on its way: speed that one up.
                action = f"Expedite {next_shipment} (due in {days_to_next} days); a new air order would not arrive sooner."
                facts["expedite_shipment"] = next_shipment
            else:
                order_units = max(math.ceil(pos.daily_demand * (air_lead + policy.safety_days)) - pos.on_hand, 1)
                action = f"Place an urgent air order of about {order_units} units."
                facts["suggested_air_order_units"] = order_units
            alerts.append(
                Alert(
                    code="stockout_risk",
                    severity=Severity.CRITICAL if cover <= policy.critical_cover_days else Severity.WARNING,
                    subject=pos.sku,
                    message=(
                        f"{pos.sku} has {cover:.1f} days of stock; "
                        + (f"the next delivery is {days_to_next} days away." if next_arrival else "nothing is on the way.")
                    ),
                    action=action,
                    facts=facts,
                )
            )
        elif cover + inbound_units / pos.daily_demand > policy.overstock_days:
            alerts.append(
                Alert(
                    code="overstock",
                    severity=Severity.INFO,
                    subject=pos.sku,
                    message=f"{pos.sku} has {cover:.0f} days of stock plus {inbound_units} units inbound.",
                    action="Pause reorders and consider a promotion or moving stock to another channel.",
                    facts={"cover_days": round(cover, 1), "inbound_units": inbound_units},
                )
            )
    return alerts


def run_all(
    items: list[Item],
    shipments: list[Shipment],
    stock: list[StockPosition],
    as_of: date,
    policy: Policy | None = None,
) -> list[Alert]:
    from .item_master import audit_item_master  # local import keeps modules independent

    policy = policy or Policy()
    by_sku = {item.sku: item for item in items}
    alerts = (
        stage_overdue(shipments, as_of, policy)
        + late_arrival(shipments, as_of, policy)
        + missing_documents(shipments, as_of, policy)
        + unregistered_items(shipments, by_sku, as_of, policy)
        + unknown_skus(shipments, by_sku, as_of, policy)
        + stock_risk(stock, shipments, as_of, policy)
        + audit_item_master(items)
    )
    return sorted(alerts, key=lambda a: (a.severity.rank, a.code, a.subject))
