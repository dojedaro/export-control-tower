"""Inputs from CSV exports, messy records, memory between runs, CLI behaviour and the Claude path (mocked)."""

import json
import sys
import types
from datetime import date

import pytest

from control_tower import brief, cli, slack, state
from control_tower.generate import EXPECTED_ALERTS, build
from control_tower.item_master import find_duplicates
from control_tower.kpis import compute
from control_tower.loaders import LoadError, load_folder, write_folder
from control_tower.models import Alert, Item, Mode, Severity, Shipment, Stage, StockPosition
from control_tower.rules import REQUIRED_DOCUMENTS, Policy, run_all, stock_risk, unknown_skus

TODAY = date(2026, 12, 4)


def test_csv_round_trip_gives_the_same_alerts(tmp_path):
    data = build()
    write_folder(tmp_path, data.items, data.shipments, data.stock)
    items, shipments, stock = load_folder(tmp_path, data.as_of)
    alerts = run_all(items, shipments, stock, data.as_of)
    assert {(a.code, a.subject) for a in alerts} == EXPECTED_ALERTS


@pytest.mark.parametrize(
    ("file", "row", "expected"),
    [
        (
            "shipments.csv",
            ("S1", "boat", "Busan", "Mumbai", "2026-11-01", "departed", "2026-11-10", "2026-12-20", "", "A:5"),
            "mode",
        ),
        (
            "shipments.csv",
            ("S1", "sea", "Busan", "Mumbai", "2026-11-01", "departed", "2026-11-10", "20/12/2026", "", "A:5"),
            "eta",
        ),
        (
            "shipments.csv",
            ("S1", "sea", "Busan", "Mumbai", "2026-11-01", "departed", "2026-11-10", "2026-12-20", "", "A:zero"),
            "lines",
        ),
        (
            "shipments.csv",
            ("S1", "sea", "Busan", "Mumbai", "2026-11-01", "departed", "2026-12-30", "2027-01-20", "", "A:5"),
            "after the report date",
        ),
        ("stock.csv", ("A", "-3", "2"), ">= 0"),
    ],
)
def test_bad_rows_name_the_file_row_and_column(tmp_path, file, row, expected):
    data = build()
    write_folder(tmp_path, data.items, data.shipments, data.stock)
    with (tmp_path / file).open("a", encoding="utf-8") as f:
        f.write(",".join(row) + "\n")
    with pytest.raises(LoadError, match=expected) as err:
        load_folder(tmp_path, TODAY)
    assert file in str(err.value) and "row" in str(err.value)


def test_missing_column_is_reported(tmp_path):
    (tmp_path / "items.csv").write_text("sku,name\nA,x\n", encoding="utf-8")
    with pytest.raises(LoadError, match="missing column"):
        load_folder(tmp_path)


def _item(sku, name, barcode, brand="Mori Skin", reg="IMP-1", hs="3304.99"):
    return Item(sku, name, brand, barcode, hs, reg, 5.0)


def test_blank_barcodes_and_names_do_not_merge_items():
    items = [_item("A", "Toner", ""), _item("B", "Serum", "  "), _item("C", "", ""), _item("D", "", "")]
    assert find_duplicates(items) == []


def test_master_sku_is_the_most_complete_record():
    items = [_item("AA-1", "Toner 150ml", "1", reg=None), _item("AA-1-MARKET", "TONER 150 ML", "2")]
    group = find_duplicates(items)[0]
    alert = [a for a in run_all(items, [], [], TODAY) if a.code == "duplicate_sku"][0]
    assert len(group) == 2 and alert.subject == "AA-1-MARKET"  # the registered record wins over the shorter SKU


def _ship(sid="S1", stage=Stage.DEPARTED, days_in=0, lines=(("A", 10),), mode=Mode.SEA):
    from datetime import timedelta

    return Shipment(
        sid, mode, "Busan", "Nhava Sheva", lines, TODAY - timedelta(days=30), stage,
        TODAY - timedelta(days=days_in), TODAY + timedelta(days=60), REQUIRED_DOCUMENTS,
    )  # fmt: skip


def test_unknown_sku_on_open_shipment_is_critical():
    alerts = unknown_skus([_ship(lines=(("A", 1), ("ZZZ", 2)))], {"A": _item("A", "x", "1")}, TODAY, Policy())
    assert alerts[0].code == "unknown_sku" and alerts[0].severity is Severity.CRITICAL and alerts[0].facts["skus"] == ["ZZZ"]
    assert unknown_skus([_ship(stage=Stage.CLEARED, lines=(("ZZZ", 1),))], {}, TODAY, Policy()) == []


def test_stockout_expedites_when_inbound_beats_an_air_order():
    # 5 days of cover; the next shipment is at customs and lands in ~8 days, sooner than any new air order.
    in_customs = _ship(sid="SHP-9", stage=Stage.ARRIVED, days_in=0, lines=(("A", 500),))
    alert = stock_risk([StockPosition("A", 50, 10)], [in_customs], TODAY, Policy())[0]
    assert "Expedite SHP-9" in alert.action and alert.facts["expedite_shipment"] == "SHP-9"
    # Nothing inbound -> air order with a positive size.
    alert = stock_risk([StockPosition("A", 50, 10)], [], TODAY, Policy())[0]
    assert alert.facts["suggested_air_order_units"] >= 1 and "air order" in alert.action


def test_policy_from_json_and_validation(tmp_path):
    path = tmp_path / "p.json"
    path.write_text(json.dumps({"safety_days": 10, "stage_days": {"sea": {"arrived": 8}}}), encoding="utf-8")
    policy = Policy.from_json(path)
    assert policy.safety_days == 10 and policy.stage_days[Mode.SEA][Stage.ARRIVED] == 8
    assert policy.stage_days[Mode.AIR][Stage.ARRIVED] == 3  # untouched defaults stay
    path.write_text(json.dumps({"safety_dayz": 1}), encoding="utf-8")
    with pytest.raises(ValueError, match="unknown policy keys"):
        Policy.from_json(path)
    with pytest.raises(ValueError, match="missing stages"):
        Policy(stage_days={Mode.SEA: {Stage.BOOKED: 1}, Mode.AIR: {}})


def test_state_tracks_new_ongoing_and_resolved(tmp_path):
    f = tmp_path / "state.json"
    a1, a2 = Alert("customs_hold", Severity.WARNING, "S1", "m", "a"), Alert("overstock", Severity.INFO, "X", "m", "a")
    first = state.compare([a1, a2], f, TODAY)
    assert first.first_run and len(first.new) == 2
    b1 = Alert("customs_hold", Severity.CRITICAL, "S1", "m", "a")
    b3 = Alert("stockout_risk", Severity.WARNING, "Y", "m", "a")
    second = state.compare([b1, b3], f, date(2026, 12, 5))
    assert [a.subject for a in second.new] == ["Y"] and [a.subject for a in second.ongoing] == ["S1"]
    assert b1.facts["first_seen"] == "2026-12-04" and second.resolved == [
        {"code": "overstock", "subject": "X", "first_seen": "2026-12-04"}
    ]
    f.write_text("{not json", encoding="utf-8")
    assert state.compare([a1], f, TODAY).first_run  # a corrupt state file is a fresh start, not a crash


def test_slack_escapes_and_reports_changes(tmp_path):
    data = build()
    alerts = run_all(data.items, data.shipments, data.stock, data.as_of)
    alerts[0].message = "Brand <A&B> shipment"
    numbers = compute(data.shipments, data.stock, alerts, data.as_of)
    diff = state.RunDiff(new=[alerts[0]], ongoing=alerts[1:], resolved=[{"code": "c", "subject": "OLD-1", "first_seen": "x"}])
    alerts[0].facts["is_new"] = True
    payload = json.dumps(slack.build_payload(alerts, numbers, "brief", diff))
    assert "&lt;A&amp;B&gt;" in payload and "(new)" in payload and "OLD-1" in payload and "1 new, 1 resolved" in payload


def test_slack_only_posts_to_slack_webhooks(tmp_path):
    assert slack.deliver({"text": "x", "blocks": []}, tmp_path, webhook_url="http://evil.example/x").startswith("not sent")


def test_cli_fail_on_and_errors(tmp_path, capsys):
    out = tmp_path / "out"
    assert cli.main(["run", "--out", str(out), "--no-llm", "--fail-on", "critical"]) == 2
    assert cli.main(["run", "--out", str(out), "--no-llm"]) == 0
    capsys.readouterr()
    assert cli.main(["run", "--out", str(out), "--data", str(tmp_path / "nowhere")]) == 1
    assert "error:" in capsys.readouterr().err


def test_second_run_reports_no_new_alerts(tmp_path, monkeypatch):
    monkeypatch.delenv("SLACK_WEBHOOK_URL", raising=False)
    first = cli.run(tmp_path, use_llm=False)
    second = cli.run(tmp_path, use_llm=False)
    assert first["new"] == 0 and second["new"] == 0 and second["resolved"] == 0  # first run sets the baseline


def test_claude_brief_path_with_a_mocked_client(monkeypatch):
    calls = {}

    class FakeMessages:
        def create(self, **kwargs):
            calls.update(kwargs)
            block = types.SimpleNamespace(type="text", text="• SHP-2041 held at customs: call the broker.")
            return types.SimpleNamespace(stop_reason="end_turn", content=[block])

    class FakeClient:
        def __init__(self):
            self.messages = FakeMessages()

    fake = types.SimpleNamespace(
        Anthropic=FakeClient, APIConnectionError=type("E1", (Exception,), {}), APIStatusError=type("E2", (Exception,), {})
    )
    monkeypatch.setitem(sys.modules, "anthropic", fake)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    data = build()
    alerts = run_all(data.items, data.shipments, data.stock, data.as_of)
    text, source = brief.write_brief(alerts, compute(data.shipments, data.stock, alerts, data.as_of))
    assert source == "claude:claude-haiku-5-5" and text.startswith("• SHP-2041")
    assert calls["model"] == "claude-haiku-5-5" and "Use only facts in the JSON" in calls["system"]
    sent = json.loads(calls["messages"][0]["content"])
    assert all(a["severity"] != "info" for a in sent["alerts"])  # info items are not sent to the model

    # A refusal or an API error falls back to the template.
    FakeMessages.create = lambda self, **kw: types.SimpleNamespace(stop_reason="refusal", content=[])
    assert brief.write_brief(alerts, compute(data.shipments, data.stock, alerts, data.as_of))[1] == "template"

    def boom(self, **kw):
        raise fake.APIConnectionError()

    FakeMessages.create = boom
    assert brief.write_brief(alerts, compute(data.shipments, data.stock, alerts, data.as_of))[1] == "template"
