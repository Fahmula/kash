"""Customizable dashboard (TASK-P7-04): layouts, the new cards, the Sankey diagram."""

from decimal import Decimal

from kash.owner import OWNER_USER_ID
from kash.services import dashboard_layout as dl
from kash.services import sankey
from tests.test_ui import _account, _tx


def _ids(placed):
    return [p.id for p in placed]


def test_defaults_are_the_dashboards_as_they_were() -> None:
    assert _ids(dl.layout({}, "mobile")) == [
        "balance", "income_expenses", "net_flow", "budget", "recent",
    ]  # fmt: skip
    desktop = dl.layout(["net_worth", "cash_flow"], "desktop")  # old list value = default
    assert [(p.id, p.span) for p in desktop] == [
        ("stats", 12), ("categories", 5), ("recent", 7), ("bills", 4), ("budget", 4),
        ("cash_flow", 4),
    ]  # fmt: skip


def test_clean_drops_unknown_duplicate_and_other_device_cards() -> None:
    placed = dl.clean(
        "mobile",
        [{"id": "sankey"}, {"id": "stats"}, {"id": "nope"}, {"id": "sankey"}, "recent", 42],
    )
    assert _ids(placed) == ["sankey", "recent"]
    wide = dl.clean("desktop", [{"id": "recent", "span": 99}, {"id": "bills", "span": 6}])
    assert [(p.id, p.span) for p in wide] == [("recent", 7), ("bills", 6)]
    assert dl.clean("mobile", "not a list") is None
    assert dl.clean("mobile", []) == []  # an empty dashboard is allowed


def test_each_device_is_stored_separately_and_can_be_reset() -> None:
    stored = dl.to_stored({}, "mobile", dl.clean("mobile", ["categories", "balance"]))
    stored = dl.to_stored(stored, "desktop", dl.clean("desktop", [{"id": "sankey", "span": 12}]))
    assert stored == {
        "mobile": [{"id": "categories"}, {"id": "balance"}],
        "desktop": [{"id": "sankey", "span": 12}],
    }
    reset = dl.to_stored(stored, "mobile", None)
    assert "mobile" not in reset and _ids(dl.layout(reset, "mobile"))[0] == "balance"


def test_sankey_balances_and_draws_every_flow() -> None:
    flows_in = [
        sankey.Flow("Salary", Decimal("3000"), "#0f0"),
        sankey.Flow("Other", Decimal("0"), ""),
    ]
    flows_out = [
        sankey.Flow("Rent", Decimal("1000"), "#f00"),
        sankey.Flow("Saved", Decimal("2000"), "#00f"),
    ]
    chart = sankey.build(flows_in, flows_out)
    assert chart is not None and chart.total == Decimal("3000")
    assert len(chart.sources) == 1 and len(chart.targets) == 2  # zero flows are left out
    assert len(chart.links) == 3 and all(link.d.endswith("Z") for link in chart.links)
    assert chart.middle is not None and 0 < chart.middle.h <= chart.height
    labels = [n.label_y for n in chart.targets]
    assert labels[1] - labels[0] >= sankey.LABEL_SPACING
    assert sankey.build([], flows_out) is None


def test_save_layout_endpoint(client, run, provider) -> None:
    resp = client.post(
        "/dashboard/layout",
        json={"device": "mobile", "cards": [{"id": "sankey"}, {"id": "balance"}]},
    )
    assert resp.json() == {"ok": True, "cards": 2}
    saved = run(provider.settings.get_settings, OWNER_USER_ID).dashboard_layout
    assert saved == {"mobile": [{"id": "sankey"}, {"id": "balance"}]}
    assert client.post("/dashboard/layout", json={"device": "tv", "cards": []}).status_code == 400
    assert client.post("/dashboard/layout", json={"device": "mobile"}).status_code == 400
    assert client.post("/dashboard/layout", json={"device": "mobile", "reset": True}).json()["ok"]
    assert run(provider.settings.get_settings, OWNER_USER_ID).dashboard_layout == {}


def test_other_settings_keep_the_layout(client, run, provider) -> None:
    client.post(
        "/dashboard/layout", json={"device": "desktop", "cards": [{"id": "bills", "span": 6}]}
    )
    client.post("/settings/sync", data={"interval": "4", "timezone": "UTC", "enabled": "1"})
    saved = run(provider.settings.get_settings, OWNER_USER_ID).dashboard_layout
    assert saved["desktop"] == [{"id": "bills", "span": 6}]


def test_dashboard_renders_saved_order_and_new_cards(client, run, provider) -> None:
    acc = _account(run, provider)
    _tx(run, provider, acc, "PAYROLL", "3000")
    _tx(run, provider, acc, "RENT", "-1200")
    client.post(
        "/dashboard/layout",
        json={
            "device": "mobile",
            "cards": [{"id": "sankey"}, {"id": "categories"}, {"id": "bills"}],
        },
    )
    html = client.get("/").text
    mobile = html[html.index("MOBILE VIEW") : html.index("DESKTOP VIEW")]
    assert (
        mobile.index("Money Flow")
        < mobile.index("Spending by Category")
        < mobile.index("Upcoming Bills")
    )
    assert "Recent Transactions" not in mobile  # removed from the phone only
    assert 'class="w-full h-auto kash-sankey"' in mobile and ">Saved<" in mobile
    desktop = html[html.index("DESKTOP VIEW") :]
    assert "Recent Transactions" in desktop and "Money Flow" not in desktop
    assert "kashCustomize" in html and '"sankey"' in html  # the Customize panel's data


def test_empty_dashboard_offers_customize(client) -> None:
    client.post("/dashboard/layout", json={"device": "desktop", "cards": []})
    assert "Your dashboard has no cards." in client.get("/").text
