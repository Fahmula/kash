"""Income/spending exclude transfers; dashboard period selector and transaction modal."""

from datetime import date, timedelta
from decimal import Decimal

from kash.domain.models import AccountType
from kash.owner import OWNER_USER_ID
from kash.services.ledger import calculate_cashflow, counts_as_cash_flow
from kash.services.transfers import link_transfers
from kash.web.deps import date_range
from tests.test_ui import _account, _tx


def _category(run, provider, name):
    cats = run(provider.categories.list_categories, OWNER_USER_ID, include_hidden=True)
    return next(c for c in cats if c.name == name)


def test_default_transfer_categories_are_flagged(client, run, provider) -> None:
    assert _category(run, provider, "Transfers").is_transfer
    assert _category(run, provider, "Credit Card Payment").is_transfer
    assert not _category(run, provider, "Groceries").is_transfer


def test_transfer_category_is_not_income(client, run, provider) -> None:
    acc = _account(run, provider)
    transfers = _category(run, provider, "Transfers")
    salary = _tx(run, provider, acc, "Payroll", "2000.00")
    moved = _tx(run, provider, acc, "Transfer from savings", "500.00", category_id=transfers.id)

    assert counts_as_cash_flow(salary, {transfers.id})
    assert not counts_as_cash_flow(moved, {transfers.id})
    flow = calculate_cashflow([salary, moved], transfer_category_ids={transfers.id})
    assert flow.income == Decimal("2000.00")

    summary = run(provider.dashboard.get_summary, OWNER_USER_ID)
    assert summary.monthly_income == Decimal("2000.00")


def test_link_transfers_pairs_legs_across_accounts(client, run, provider) -> None:
    checking = _account(run, provider, name="Checking")
    savings = _account(run, provider, name="Savings", account_type=AccountType.SAVINGS)
    out_leg = _tx(run, provider, checking, "Online transfer", "-500.00")
    in_leg = _tx(run, provider, savings, "Deposit", "500.00", when=date.today() - timedelta(days=1))
    other = _tx(run, provider, savings, "Interest", "1.25")

    assert run(link_transfers, provider, OWNER_USER_ID) == 1
    out_leg = run(provider.transactions.get_transaction, out_leg.id)
    in_leg = run(provider.transactions.get_transaction, in_leg.id)
    other = run(provider.transactions.get_transaction, other.id)
    assert out_leg.is_transfer and out_leg.matched_transfer_id == in_leg.id
    assert in_leg.is_transfer and in_leg.matched_transfer_id == out_leg.id
    assert not other.is_transfer

    summary = run(provider.dashboard.get_summary, OWNER_USER_ID)
    assert summary.monthly_income == Decimal("1.25")
    assert summary.monthly_expenses == Decimal("0")

    # Running it again links nothing new.
    assert run(link_transfers, provider, OWNER_USER_ID) == 0


def test_same_account_amounts_are_not_paired(client, run, provider) -> None:
    acc = _account(run, provider)
    _tx(run, provider, acc, "Refund", "20.00")
    _tx(run, provider, acc, "Purchase", "-20.00")
    assert run(link_transfers, provider, OWNER_USER_ID) == 0


def test_date_ranges() -> None:
    today = date(2026, 9, 28)
    this = date_range("this_month", today)
    assert (this.start, this.end) == (date(2026, 9, 1), today)
    assert (this.compare_start, this.compare_end) == (date(2026, 8, 1), date(2026, 8, 28))

    last = date_range("last_month", today)
    assert (last.start, last.end) == (date(2026, 8, 1), date(2026, 8, 31))
    assert (last.compare_start, last.compare_end) == (date(2026, 7, 1), date(2026, 7, 31))

    three = date_range("last_3_months", today)
    assert (three.start, three.end) == (date(2026, 7, 1), today)
    assert (three.compare_start, three.compare_end) == (date(2026, 4, 1), date(2026, 6, 28))

    assert date_range("bogus", today).key == "this_month"
    march = date_range("this_month", date(2026, 3, 31))
    assert march.compare_end == date(2026, 2, 28)


def test_dashboard_period_selector(client, run, provider) -> None:
    acc = _account(run, provider)
    older = date.today().replace(day=1) - timedelta(days=40)
    _tx(run, provider, acc, "Old paycheck", "900.00", when=older)

    html = client.get("/").text
    assert 'name="period"' in html
    assert "Last 3 months" in html
    assert 'href="/reports"' not in html.split("<main", 1)[-1].split("Total Balance", 1)[0]
    assert "Net Worth" not in html

    three = client.get("/?period=last_3_months")
    assert three.status_code == 200
    assert '<option value="last_3_months" selected' in three.text
    assert "$900.00" in three.text
    assert "start=" in three.text and "in the last 3 months" in three.text


def test_dashboard_recent_transactions_open_modal(client, run, provider) -> None:
    acc = _account(run, provider, name="Joe's Checking")
    _tx(run, provider, acc, "Trader Joe's", "-12.00")
    html = client.get("/").text
    assert 'id="tx-modal"' in html or "function openTxModal" in html
    assert "openTxModal(" in html
    assert "Trader Joe\\u0027s" in html
    assert "Joe\\u0027s Checking" in html
    assert 'id="tx_rule_section"' in html


def test_category_endpoint_sets_transfer_and_clears(client, run, provider) -> None:
    acc = _account(run, provider)
    groceries = _category(run, provider, "Groceries")
    tx = _tx(run, provider, acc, "Venmo from roommate", "300.00")

    resp = client.post(
        f"/transactions/{tx.id}/category",
        data={"category_id": str(groceries.id), "is_transfer": "on", "next": "/"},
        follow_redirects=False,
    )
    assert resp.status_code == 303 and resp.headers["location"] == "/"
    saved = run(provider.transactions.get_transaction, tx.id)
    assert saved.category_id == groceries.id and saved.is_transfer
    assert run(provider.dashboard.get_summary, OWNER_USER_ID).monthly_income == Decimal("0")

    client.post(f"/transactions/{tx.id}/category", data={"category_id": ""})
    saved = run(provider.transactions.get_transaction, tx.id)
    assert saved.category_id is None and not saved.is_transfer

    # External redirect targets are ignored.
    resp = client.post(
        f"/transactions/{tx.id}/category",
        data={"next": "https://evil.example"},
        follow_redirects=False,
    )
    assert resp.headers["location"] == "/transactions"


def test_create_rule_recategorizes_existing_matches(client, run, provider) -> None:
    acc = _account(run, provider)
    dining = _category(run, provider, "Groceries")
    first = _tx(run, provider, acc, "ZZ Local Cafe 123", "-8.00")
    second = _tx(run, provider, acc, "ZZ Local Cafe 456", "-9.00")
    unrelated = _tx(run, provider, acc, "Hardware", "-40.00")

    resp = client.post(
        f"/transactions/{first.id}/create-rule",
        data={
            "name": "Cafe",
            "category_id": str(dining.id),
            "field": "description",
            "op": "contains",
            "value": "ZZ Local Cafe",
            "apply_to_existing": "true",
            "next": "/",
        },
        follow_redirects=False,
    )
    assert resp.status_code == 303 and resp.headers["location"] == "/"
    assert run(provider.transactions.get_transaction, first.id).category_id == dining.id
    assert run(provider.transactions.get_transaction, second.id).category_id == dining.id
    assert run(provider.transactions.get_transaction, unrelated.id).category_id != dining.id
