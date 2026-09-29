"""Reports across date ranges: presets, monthly trend, net worth history."""

from datetime import date, timedelta
from decimal import Decimal

from kash.domain.models import AccountType, BalanceSnapshot
from kash.owner import OWNER_USER_ID
from kash.services.reports import (
    balance_on,
    line_chart,
    monthly_flows,
    net_worth_series,
    series_dates,
)
from kash.web.routes.reports import report_range
from tests.test_ui import _account, _tx

TODAY = date(2026, 9, 15)
EARLIEST = date(2026, 3, 4)


def _range(key=None, period=None, start=None, end=None):
    r = report_range(key, period, start, end, TODAY, EARLIEST)
    return r.key, r.start, r.end


def test_report_range_presets() -> None:
    assert _range() == ("this_month", date(2026, 9, 1), date(2026, 9, 30))
    assert _range("last_month") == ("last_month", date(2026, 8, 1), date(2026, 8, 31))
    assert _range(period="2026-05") == ("month", date(2026, 5, 1), date(2026, 5, 31))
    assert _range("3m") == ("3m", date(2026, 7, 1), TODAY)
    assert _range("12m") == ("12m", date(2025, 10, 1), TODAY)
    assert _range("ytd") == ("ytd", date(2026, 1, 1), TODAY)
    assert _range("all") == ("all", EARLIEST, TODAY)
    # Custom: reversed dates are swapped, a missing end is today, bad input is ignored.
    assert _range("custom", start="2026-08-20", end="2026-08-02") == (
        "custom",
        date(2026, 8, 2),
        date(2026, 8, 20),
    )
    assert _range(start="2026-06-01") == ("custom", date(2026, 6, 1), TODAY)
    assert _range("bogus", start="nope")[0] == "this_month"  # unusable input: the default
    assert report_range("3m", None, None, None, TODAY, EARLIEST).month is None


def test_monthly_flows(client, run, provider) -> None:
    acc = _account(run, provider)
    _tx(run, provider, acc, "Paycheck", "2000", when=date(2026, 7, 3))
    _tx(run, provider, acc, "Groceries", "-150", when=date(2026, 7, 9))
    _tx(run, provider, acc, "Rent", "-1200", when=date(2026, 9, 1))
    _tx(run, provider, acc, "Out of range", "-99", when=date(2026, 6, 30))
    txs = run(provider.transactions.list_transactions, OWNER_USER_ID)

    flows = monthly_flows(txs, date(2026, 7, 1), TODAY, set(), set())
    assert [(f.month.month, f.income, f.expenses, f.net) for f in flows] == [
        (7, Decimal("2000"), Decimal("150"), Decimal("1850")),
        (8, Decimal("0"), Decimal("0"), Decimal("0")),  # empty months still show
        (9, Decimal("0"), Decimal("1200"), Decimal("-1200")),
    ]


def test_series_dates() -> None:
    assert series_dates(date(2026, 9, 1), date(2026, 9, 30), TODAY) == [
        date(2026, 9, 1),
        date(2026, 9, 8),
        date(2026, 9, 15),  # capped at today
    ]
    assert series_dates(date(2026, 1, 1), TODAY, TODAY) == [
        date(2026, 1, 1),
        *[date(2026, m, d) for m, d in ((1, 31), (2, 28), (3, 31), (4, 30), (5, 31))],
        *[date(2026, m, d) for m, d in ((6, 30), (7, 31), (8, 31))],
        TODAY,
    ]
    assert series_dates(date(2026, 10, 1), date(2026, 10, 31), TODAY) == []


def test_net_worth_is_rebuilt_from_transactions_and_snapshots(client, run, provider) -> None:
    checking = _account(run, provider, balance="1000")
    loan = _account(run, provider, "Car Loan", "-9000", account_type=AccountType.LOAN)
    brokerage = _account(run, provider, "Brokerage", "5000", account_type=AccountType.INVESTMENT)
    _account(run, provider, "Old", "777", include_in_net_worth=False)  # never counted

    _tx(run, provider, checking, "Paycheck", "2000", when=date(2026, 9, 5))
    _tx(run, provider, checking, "Loan payment", "-400", when=date(2026, 9, 10))
    _tx(run, provider, loan, "Loan payment", "400", when=date(2026, 9, 10))
    _tx(run, provider, checking, "Pending", "-50", when=date(2026, 9, 14), is_pending=True)
    # The brokerage grew without any transaction: only a snapshot knows it was 4,500.
    snaps = [BalanceSnapshot(account_id=brokerage.id, date=date(2026, 9, 7), balance=Decimal(4500))]

    txs = run(provider.transactions.list_transactions, OWNER_USER_ID)
    accounts = run(provider.accounts.list_accounts, OWNER_USER_ID, True)
    fresh = next(a for a in accounts if a.id == checking.id)
    assert balance_on(fresh, date(2026, 9, 4), [t for t in txs if t.account_id == checking.id],
                      [], TODAY) == Decimal("1000")  # fmt: skip

    days = [date(2026, 9, 1), date(2026, 9, 8), TODAY]
    series = net_worth_series(accounts, txs, snaps, days, TODAY)
    # Manual accounts keep a running balance: checking is now 2,600, the loan -8,600.
    # Sep 1: checking 1000, loan -9000, brokerage 4500 (snapshot)       → -3500
    # Sep 8: checking 3000, loan -9000, brokerage 5000 (no later snapshot) → -1000
    # Pending transactions and the excluded account never count.
    assert series == [
        (date(2026, 9, 1), Decimal("-3500.0000")),
        (date(2026, 9, 8), Decimal("-1000.0000")),
        (TODAY, Decimal("-1000.0000")),
    ]


def test_line_chart() -> None:
    chart = line_chart([(date(2026, 9, 1), Decimal(0)), (date(2026, 9, 8), Decimal(100))])
    assert chart and chart.low == 0 and chart.high == 100
    (x0, y0, _, _), (x1, y1, _, _) = chart.points
    assert (x0, x1) == (0, 100) and y0 > y1  # higher value, higher on screen
    assert chart.path.startswith("M0.0,") and chart.area.endswith("Z")
    assert line_chart([(TODAY, Decimal(1))]) is None


def test_reports_page_ranges(client, run, provider) -> None:
    today = date.today()
    acc = _account(run, provider, balance="500")
    _tx(run, provider, acc, "Paycheck", "1200", when=today.replace(day=1) - timedelta(days=20))
    _tx(run, provider, acc, "Coffee", "-4.50", when=today)

    html = client.get("/reports?range=3m").text
    assert "Last 3 months" in html and "Income vs. Expenses" in html and "Net Worth" in html
    start = today.replace(day=1)
    for _ in range(2):
        start = (start - timedelta(days=1)).replace(day=1)
    assert f"start={start.isoformat()}&amp;end={today.isoformat()}" in html  # links follow range

    # Visiting saves today's balances once per account per day.
    client.get("/reports")
    snaps = run(provider.accounts.list_balance_snapshots, OWNER_USER_ID)
    balance = run(provider.accounts.get_account, acc.id).current_balance
    assert [(s.account_id, s.date, s.balance) for s in snaps] == [(acc.id, today, balance)]

    custom = client.get("/reports?range=custom&start=2020-01-01&end=2020-01-31").text
    assert "Jan 1, 2020 – Jan 31, 2020" in custom

    # Single months keep the month arrows; one month has no trend chart.
    month = client.get(f"/reports?period={today:%Y-%m}").text
    assert 'title="Previous Month"' in month and "Income vs. Expenses" not in month


def test_balance_series_sums_accounts(client, run, provider) -> None:
    from kash.services.reports import balance_series

    checking = _account(run, provider, balance="1000")
    savings = _account(run, provider, "Savings", "500", account_type=AccountType.SAVINGS)
    _tx(run, provider, checking, "Paycheck", "2000", when=date(2026, 9, 5))
    _tx(run, provider, savings, "Interest", "1", when=date(2026, 9, 10))
    accounts = run(provider.accounts.list_accounts, OWNER_USER_ID)
    txs = run(provider.transactions.list_transactions, OWNER_USER_ID)
    series = balance_series(accounts, txs, [], [date(2026, 8, 31), TODAY], TODAY)
    assert series == [(date(2026, 8, 31), Decimal("1500")), (TODAY, Decimal("3501"))]
