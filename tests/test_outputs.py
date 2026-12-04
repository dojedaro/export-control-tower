import json

from control_tower import brief, cli, slack
from control_tower.generate import build
from control_tower.item_master import find_duplicates, normalize_name
from control_tower.kpis import compute
from control_tower.models import Item
from control_tower.rules import run_all


def _item(sku, name, barcode, brand="Mori Skin"):
    return Item(sku, name, brand, barcode, "3304.99", "IMP-1", 5.0)


def test_normalize_name_ignores_case_spacing_and_units():
    assert normalize_name("Low-pH Gel Cleanser 150 ml") == normalize_name("low pH gel cleanser 150ML")
    assert normalize_name("Toner 150ml") != normalize_name("Toner 50ml")


def test_find_duplicates_by_barcode_and_by_name():
    items = [
        _item("A", "Rice Toner 150ml", "111"),
        _item("B", "RICE TONER (150 mL)", "222"),
        _item("C", "Sheet Mask 10ea", "333"),
        _item("D", "Other name", "333"),
        _item("E", "Rice Toner 150ml", "444", brand="Seoul Dew"),  # same name, different brand: not a duplicate
    ]
    groups = sorted([sorted(i.sku for i in g) for g in find_duplicates(items)])
    assert groups == [["A", "B"], ["C", "D"]]


def _run():
    data = build()
    alerts = run_all(data.items, data.shipments, data.stock, data.as_of)
    return data, alerts, compute(data.shipments, data.stock, alerts, data.as_of)


def test_kpis_are_consistent_with_alerts():
    data, alerts, kpis = _run()
    assert sum(kpis["alerts"].values()) == len(alerts)
    assert sum(kpis["shipments_by_stage"].values()) == len(data.shipments)
    assert 0 <= kpis["on_time_rate"] <= 1
    assert kpis["skus_at_stockout_risk"] == 2 and kpis["item_master_issues"] == 4


def test_brief_falls_back_without_credentials(monkeypatch):
    for var in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE"):
        monkeypatch.delenv(var, raising=False)
    _, alerts, kpis = _run()
    text, source = brief.write_brief(alerts, kpis)
    assert source == "template"
    assert "SEO-SUN-50" in text and text.startswith("*3 critical")


def test_slack_dry_run_writes_payload(tmp_path, monkeypatch):
    monkeypatch.delenv("SLACK_WEBHOOK_URL", raising=False)
    _, alerts, kpis = _run()
    payload = slack.build_payload(alerts, kpis, "brief", max_items=5)
    assert payload["blocks"][0]["type"] == "header"
    assert any("more on the dashboard" in json.dumps(b) for b in payload["blocks"])
    assert slack.deliver(payload, tmp_path).startswith("dry run")
    assert json.loads((tmp_path / "slack_payload.json").read_text())["text"] == payload["text"]


def test_slack_failure_does_not_raise(tmp_path, monkeypatch):
    def down(*args, **kwargs):
        raise OSError("connection refused")

    monkeypatch.setattr(slack.urllib.request, "urlopen", down)
    result = slack.deliver({"text": "x", "blocks": []}, tmp_path, webhook_url="https://hooks.slack.com/services/T/B/x")
    assert result.startswith("Slack send failed")


def test_cli_end_to_end(tmp_path, monkeypatch):
    monkeypatch.delenv("SLACK_WEBHOOK_URL", raising=False)
    summary = cli.run(tmp_path, use_llm=False)
    assert summary["alerts"] == 14 and summary["brief_source"] == "template"
    html = (tmp_path / "index.html").read_text(encoding="utf-8")
    assert "Export Control Tower" in html and "SHP-2041" in html and "<script" not in html
    assert len(json.loads((tmp_path / "alerts.json").read_text())) == 14
