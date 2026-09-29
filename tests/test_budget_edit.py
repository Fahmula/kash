"""Budgets: edit, remove, carry forward, refunds."""

from datetime import date
from decimal import Decimal

from kash.owner import OWNER_USER_ID
from kash.web.deps import month_window, shift_months
from tests.test_income_and_transfers import _category
from tests.test_ui import _account, _tx


def _progress(run, provider, period):
    return {
        p.category_name: p for p in run(provider.budgets.get_budget_progress, OWNER_USER_ID, period)
    }


def test_edit_and_remove_budget(client, run, provider) -> None:
    groceries = _category(run, provider, "Groceries")
    period = date.today().strftime("%Y-%m")
    client.post(
        "/budget/set", data={"category_id": str(groceries.id), "amount": "400", "period": period}
    )
    assert _progress(run, provider, period)["Groceries"].budgeted == Decimal("400")

    html = client.get("/budget").text
    assert "openBudgetModal(" in html and "Remove budget" in html

    client.post(
        "/budget/set", data={"category_id": str(groceries.id), "amount": "650.50", "period": period}
    )
    assert _progress(run, provider, period)["Groceries"].budgeted == Decimal("650.50")

    resp = client.post(
        "/budget/set",
        data={"category_id": str(groceries.id), "amount": "", "remove": "1", "period": period},
        follow_redirects=False,
    )
    assert resp.status_code == 303
    assert "Groceries" not in _progress(run, provider, period)

    bad = client.post(
        "/budget/set",
        data={"category_id": str(groceries.id), "amount": "abc", "period": period},
        follow_redirects=False,
    )
    assert "error=" in bad.headers["location"]


def test_budgets_carry_forward(client, run, provider) -> None:
    groceries = _category(run, provider, "Groceries")
    dining = _category(run, provider, "Dining & Takeout")
    this_month = month_window(None)
    earlier = shift_months(this_month.start, -2).strftime("%Y-%m")
    previous = this_month.prev_period

    run(provider.budgets.set_category_budget, OWNER_USER_ID, groceries.id, earlier, Decimal("300"))
    run(provider.budgets.set_category_budget, OWNER_USER_ID, dining.id, earlier, Decimal("100"))

    # Later months inherit both budgets.
    assert set(_progress(run, provider, this_month.period)) == {"Groceries", "Dining & Takeout"}

    # Editing one budget last month keeps the other one too, and flows forward.
    run(provider.budgets.set_category_budget, OWNER_USER_ID, dining.id, previous, Decimal("150"))
    now = _progress(run, provider, this_month.period)
    assert now["Groceries"].budgeted == Decimal("300")
    assert now["Dining & Takeout"].budgeted == Decimal("150")
    # The earlier month is unchanged.
    assert _progress(run, provider, earlier)["Dining & Takeout"].budgeted == Decimal("100")


def test_budget_spending_nets_refunds(client, run, provider) -> None:
    acc = _account(run, provider)
    groceries = _category(run, provider, "Groceries")
    period = date.today().strftime("%Y-%m")
    run(provider.budgets.set_category_budget, OWNER_USER_ID, groceries.id, period, Decimal("500"))
    _tx(run, provider, acc, "Grocery run", "-575.00", category_id=groceries.id)
    _tx(run, provider, acc, "Roommate payback", "300.00", category_id=groceries.id)
    assert _progress(run, provider, period)["Groceries"].spent == Decimal("275.00")


def test_ring_counts_only_budgeted_categories(client, run, provider) -> None:
    from datetime import date

    from tests.test_ui import _account, _tx

    cats = {c.name: c for c in run(provider.categories.list_categories, OWNER_USER_ID)}
    period = date.today().strftime("%Y-%m")
    run(
        provider.budgets.set_category_budget,
        OWNER_USER_ID,
        cats["Groceries"].id,
        period,
        Decimal("600"),
    )
    acc = _account(run, provider)
    _tx(run, provider, acc, "Market", "-300", category_id=cats["Groceries"].id)
    _tx(run, provider, acc, "Rent", "-1500", category_id=cats["Housing & Rent"].id)

    html = client.get("/budget").text
    assert "50%" in html  # 300 of 600, not (300 + 1500) of 600
    assert "$300.00" in html and "$600.00" in html
    assert "+ $1,500.00 in categories without a budget" in html
