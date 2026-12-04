from datetime import date, timedelta

import pytest

from control_tower.generate import EXPECTED_ALERTS, build
from control_tower.models import Item, Mode, Severity, Shipment, Stage, StockPosition
from control_tower.rules import (
    REQUIRED_DOCUMENTS,
    Policy,
    late_arrival,
    missing_documents,
    projected_arrival,
    run_all,
    stage_overdue,
    stock_risk,
    unregistered_items,
)

TODAY = date(2026, 12, 4)
POLICY = Policy()


def ship(stage=Stage.DEPARTED, days_in=0, mode=Mode.SEA, eta_days=60, docs=REQUIRED_DOCUMENTS, lines=(("A", 100),)):
    return Shipment(
        "S1",
        mode,
        "Busan",
        "Nhava Sheva",
        tuple(lines),
        TODAY - timedelta(days=30),
        stage,
        TODAY - timedelta(days=days_in),
        TODAY + timedelta(days=eta_days),
        frozenset(docs),
    )


@pytest.mark.parametrize("seed", [1, 7, 42, 2026])
def test_planted_problems_are_found_exactly(seed):
    """Every planted problem is caught and nothing healthy is flagged, for several random backgrounds."""
    data = build(seed=seed)
    alerts = run_all(data.items, data.shipments, data.stock, data.as_of)
    assert {(a.code, a.subject) for a in alerts} == EXPECTED_ALERTS


def test_planted_problems_hold_on_other_dates():
    data = build(as_of=date(2027, 3, 15))
    alerts = run_all(data.items, data.shipments, data.stock, data.as_of)
    assert {(a.code, a.subject) for a in alerts} == EXPECTED_ALERTS


def test_alerts_sorted_most_severe_first():
    data = build()
    ranks = [a.severity.rank for a in run_all(data.items, data.shipments, data.stock, data.as_of)]
    assert ranks == sorted(ranks)


def test_projected_arrival_adds_remaining_stage_time():
    # 10 of 24 transit days done, then 5 customs + 3 to warehouse.
    assert projected_arrival(ship(days_in=10), TODAY, POLICY) == TODAY + timedelta(days=14 + 5 + 3)
    # Already over the normal time: only later stages remain.
    assert projected_arrival(ship(days_in=30), TODAY, POLICY) == TODAY + timedelta(days=8)


def test_stage_overdue_thresholds():
    assert stage_overdue([ship(days_in=24)], TODAY, POLICY) == []
    warn = stage_overdue([ship(days_in=25)], TODAY, POLICY)
    assert warn[0].severity is Severity.WARNING and warn[0].code == "stage_overdue"
    crit = stage_overdue([ship(stage=Stage.ARRIVED, days_in=10)], TODAY, POLICY)
    assert crit[0].code == "customs_hold" and crit[0].severity is Severity.CRITICAL


def test_received_shipments_never_alert():
    done = ship(stage=Stage.RECEIVED, days_in=90, eta_days=-60, docs=())
    assert stage_overdue([done], TODAY, POLICY) == late_arrival([done], TODAY, POLICY) == []
    assert missing_documents([done], TODAY, POLICY) == []


def test_late_arrival_severity_by_slip():
    assert late_arrival([ship(days_in=10, eta_days=22)], TODAY, POLICY) == []
    assert late_arrival([ship(days_in=10, eta_days=20)], TODAY, POLICY)[0].severity is Severity.WARNING
    assert late_arrival([ship(days_in=10, eta_days=10)], TODAY, POLICY)[0].severity is Severity.CRITICAL


def test_missing_documents_critical_only_at_customs():
    docs = REQUIRED_DOCUMENTS - {"packing_list"}
    assert missing_documents([ship(docs=docs)], TODAY, POLICY)[0].severity is Severity.WARNING
    at_customs = missing_documents([ship(stage=Stage.ARRIVED, days_in=1, docs=docs)], TODAY, POLICY)
    assert at_customs[0].severity is Severity.CRITICAL and at_customs[0].facts["missing"] == ["packing_list"]
    assert missing_documents([ship(stage=Stage.CLEARED, docs=docs)], TODAY, POLICY) == []


def test_unregistered_items_flagged_before_customs():
    items = {"A": Item("A", "x", "b", "1", "3304.99", None, 1.0)}
    assert unregistered_items([ship()], items, TODAY, POLICY)[0].facts["skus"] == ["A"]
    assert unregistered_items([ship(stage=Stage.CLEARED)], items, TODAY, POLICY) == []


def test_stock_risk_cases():
    # 2 days of cover, nothing inbound -> critical, with an air order suggestion.
    crit = stock_risk([StockPosition("A", 20, 10)], [], TODAY, POLICY)
    assert crit[0].severity is Severity.CRITICAL and crit[0].facts["suggested_air_order_units"] > 0
    # 40 days of cover -> fine.
    assert stock_risk([StockPosition("A", 400, 10)], [], TODAY, POLICY) == []
    # 10 days of cover but a delivery lands in 8 days -> fine.
    soon = ship(stage=Stage.CLEARED, days_in=0, lines=(("A", 500),))
    assert stock_risk([StockPosition("A", 100, 10)], [soon], TODAY, POLICY) == []
    # Zero demand is ignored rather than dividing by zero.
    assert stock_risk([StockPosition("A", 0, 0)], [], TODAY, POLICY) == []
    # Overstock counts inbound units.
    over = stock_risk([StockPosition("A", 1000, 10)], [ship(lines=(("A", 500),))], TODAY, POLICY)
    assert over[0].code == "overstock"
