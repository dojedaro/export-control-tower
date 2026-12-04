"""Core records: items, shipments, inventory positions and the alerts raised on them."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date
from enum import Enum


class Stage(str, Enum):
    """Where a shipment is on its way from the Korean factory to the Indian warehouse."""

    BOOKED = "booked"
    DEPARTED = "departed"  # left the Korean port or airport
    ARRIVED = "arrived"  # reached the Indian port or airport, waiting for customs
    CLEARED = "cleared"  # customs released it
    RECEIVED = "received"  # counted into the warehouse

    @property
    def order(self) -> int:
        return list(Stage).index(self)


class Mode(str, Enum):
    SEA = "sea"
    AIR = "air"


class Severity(str, Enum):
    CRITICAL = "critical"
    WARNING = "warning"
    INFO = "info"

    @property
    def rank(self) -> int:
        return {"critical": 0, "warning": 1, "info": 2}[self.value]


@dataclass(frozen=True)
class Item:
    """One row of the item master."""

    sku: str
    name: str
    brand: str
    barcode: str
    hs_code: str | None  # customs tariff code; required to file the import
    regulatory_reg_no: str | None  # import registration for cosmetics; required to clear customs
    unit_cost_usd: float


@dataclass(frozen=True)
class Shipment:
    shipment_id: str
    mode: Mode
    origin: str
    destination: str
    lines: tuple[tuple[str, int], ...]  # (sku, units)
    booked_on: date
    stage: Stage
    stage_entered_on: date  # when the shipment reached its current stage
    eta: date  # promised warehouse arrival
    documents: frozenset[str]  # documents on file for customs

    @property
    def units(self) -> int:
        return sum(units for _, units in self.lines)


@dataclass(frozen=True)
class StockPosition:
    """Warehouse stock for one SKU and its recent demand."""

    sku: str
    on_hand: int
    daily_demand: float  # average units sold per day across channels, last 28 days


@dataclass
class Alert:
    code: str  # stable machine-readable type, e.g. "customs_hold"
    severity: Severity
    subject: str  # shipment id or SKU the alert is about
    message: str  # one sentence a non-technical operator can act on
    action: str  # the suggested next step
    facts: dict[str, object] = field(default_factory=dict)

    def to_dict(self) -> dict[str, object]:
        data = asdict(self)
        data["severity"] = self.severity.value
        return data
