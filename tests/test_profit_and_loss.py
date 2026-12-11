"""Reports → Profit and loss for a business (docs/BUSINESS_PROFILE.md, sections 3 and 4)."""

import csv
import io
from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID

import pytest

from kash.domain.models import Account, AccountCashFlow, AccountType, Transaction, TransactionType
from kash.owner import OWNER_USER_ID
from kash.services import profit_and_loss as pl
from kash.services.profiles import owner_categories
from tests.test_business_profile import _add_business, _business, _categories

PAGE = "/reports/profit-and-loss"
FIRST_HALF = {"range": "custom", "start": "2026-01-01", "end": "2026-06-30"}


# --- periods --------------------------------------------------------------------------


def test_columns_are_clipped_to_the_range() -> None:
    months = pl.columns(date(2026, 1, 15), date(2026, 3, 10), pl.Period.MONTH)
    assert [(c.label, c.start, c.end) for c in months] == [
        ("Jan", date(2026, 1, 15), date(2026, 1, 31)),
        ("Feb", date(2026, 2, 1), date(2026, 2, 28)),
        ("Mar", date(2026, 3, 1), date(2026, 3, 10)),
    ]
    quarters = pl.columns(date(2025, 11, 1), date(2026, 4, 30), pl.Period.QUARTER)
    assert [(c.label, c.start, c.end) for c in quarters] == [
        ("Q4 2025", date(2025, 11, 1), date(2025, 12, 31)),
        ("Q1 2026", date(2026, 1, 1), date(2026, 3, 31)),
        ("Q2 2026", date(2026, 4, 1), date(2026, 4, 30)),
    ]
    # Months spanning two years carry the year
    assert [c.label for c in pl.columns(date(2025, 12, 1), date(2026, 1, 31), pl.Period.MONTH)] == [
        "Dec 2025",
        "Jan 2026",
    ]
    years = pl.columns(date(2024, 6, 1), date(2026, 2, 1), pl.Period.YEAR)
    assert [c.label for c in years] == ["2024", "2025", "2026"]


def test_too_many_columns_become_longer_periods() -> None:
    assert pl.fitting_period(date(2026, 1, 1), date(2026, 12, 31), pl.Period.MONTH) is (
        pl.Period.MONTH
    )
    assert pl.fitting_period(date(2022, 1, 1), date(2026, 12, 31), pl.Period.MONTH) is (
        pl.Period.QUARTER
    )
    assert pl.fitting_period(date(2000, 1, 1), date(2026, 12, 31), pl.Period.MONTH) is (
        pl.Period.YEAR
    )
    # A longer period than asked for is never shortened
    assert pl.fitting_period(date(2026, 1, 1), date(2026, 3, 31), pl.Period.YEAR) is (
        pl.Period.YEAR
    )


def test_the_previous_span_is_a_year_back_or_the_days_before() -> None:
    assert pl.previous_range(date(2026, 1, 1), date(2026, 12, 10), whole_months=True) == (
        date(2025, 1, 1),
        date(2025, 12, 10),
    )
    assert pl.previous_range(date(2024, 1, 1), date(2024, 2, 29), whole_months=True) == (
        date(2023, 1, 1),
        date(2023, 2, 28),
    )
    assert pl.previous_range(date(2026, 3, 11), date(2026, 3, 20), whole_months=False) == (
        date(2026, 3, 1),
        date(2026, 3, 10),
    )


# --- the books ------------------------------------------------------------------------


async def _tx(
    provider: Any, acc: Account, day: date, amount: str, category: UUID | None = None, **extra: Any
) -> None:
    value = Decimal(amount)
    await provider.transactions.create_transaction(
        Transaction(
            user_id=acc.user_id,
            account_id=acc.id,
            date=day,
            amount=value,
            type=TransactionType.DEBIT if value < 0 else TransactionType.CREDIT,
            original_description=f"TX {amount}",
            clean_description=f"Tx {amount}",
            category_id=category,
            **extra,
        )
    )


async def _seed(provider: Any, biz_id: UUID) -> dict[str, UUID]:
    """Six months of a small business, with everything the P&L must leave out."""
    cats = await _categories(provider, biz_id)
    checking = await provider.accounts.create_account(
        Account(user_id=biz_id, name="Studio Checking", account_type=AccountType.CHECKING)
    )
    brokerage = await provider.accounts.create_account(
        Account(
            user_id=biz_id,
            name="Studio Brokerage",
            account_type=AccountType.INVESTMENT,
            cash_flow=AccountCashFlow.NONE,
        )
    )
    sales, software = cats["Sales & services"], cats["Software & subscriptions"]
    rows = [
        (date(2026, 1, 15), "1000.00", sales, {}),
        (date(2026, 2, 10), "500.00", sales, {}),
        (date(2026, 2, 12), "-100.00", sales, {}),  # a customer refund reduces revenue
        (date(2026, 4, 3), "50.00", None, {}),  # nothing claimed it
        (date(2026, 1, 20), "-200.00", cats["Inventory & materials"], {}),
        (date(2026, 1, 21), "-30.00", software, {}),
        (date(2026, 2, 21), "10.00", software, {}),  # a vendor refund reduces the expense
        (date(2026, 4, 9), "-40.00", None, {}),
        (date(2026, 2, 28), "-300.00", cats["Owner draws"], {}),
        (date(2026, 4, 1), "100.00", cats["Owner contributions"], {}),
        # Left out: transfers, pending, ignored, outside the range, a "don't count" account
        (date(2026, 1, 5), "-999.00", cats["Transfers"], {}),
        (date(2026, 3, 1), "777.00", sales, {"is_pending": True}),
        (date(2026, 3, 2), "-555.00", software, {"is_ignored": True}),
        (date(2026, 7, 1), "4444.00", sales, {}),
    ]
    for day, amount, category, extra in rows:
        await _tx(provider, checking, day, amount, category, **extra)
    await _tx(provider, brokerage, date(2026, 3, 3), "-888.00", software)
    return cats


@pytest.fixture
def biz(client: Any, run: Any, provider: Any) -> tuple[Any, dict[str, UUID]]:
    """A business with six months of books; the client is switched to it."""
    _add_business(client)
    profile = _business(run, provider)
    return profile, run(_seed, provider, profile.id)


def _report(run: Any, provider: Any, profile: Any, **kwargs: Any) -> pl.ProfitAndLoss:
    async def build() -> pl.ProfitAndLoss:
        return pl.build(
            await provider.transactions.list_transactions(profile.id, limit=1000),
            await provider.accounts.list_accounts(profile.id),
            await provider.categories.list_groups(profile.id),
            await provider.categories.list_categories(profile.id, include_hidden=True),
            owner=owner_categories(profile),
            **kwargs,
        )

    return run(build)


def test_revenue_costs_and_profit_by_month(biz, run, provider) -> None:
    profile, _ = biz
    report = _report(
        run,
        provider,
        profile,
        start=date(2026, 1, 1),
        end=date(2026, 6, 30),
        period=pl.Period.MONTH,
    )
    assert [c.label for c in report.columns] == ["Jan", "Feb", "Mar", "Apr", "May", "Jun"]

    revenue = {line.name: line.amounts for line in report.revenue}
    d = Decimal
    assert revenue == {
        "Sales & services": [d(1000), d(400), 0, 0, 0, 0],
        "Uncategorized deposits": [0, 0, 0, d(50), 0, 0],  # last, whatever its size
    }
    assert [line.name for line in report.cost_of_sales] == ["Inventory & materials"]
    expenses = {line.name: line.amounts for line in report.expenses}
    assert expenses == {
        "Software & subscriptions": [d(30), d(-10), 0, 0, 0, 0],
        "Uncategorized": [0, 0, 0, d(40), 0, 0],
    }
    assert report.total_revenue.total == d(1450)
    assert report.gross_profit.amounts[0] == d(800)  # 1000 - 200
    assert report.operating_profit.amounts == [d(770), d(410), 0, d(10), 0, 0]
    assert report.operating_profit.total == d(1190)  # 1450 - 200 - 60
    assert report.draws.amounts[1] == d(300) and report.draws.total == d(300)
    assert report.contributions.total == d(100)
    assert pl.margin(report.operating_profit.total, report.total_revenue.total) == 82


def test_quarters_and_the_previous_span(biz, run, provider) -> None:
    profile, cats = biz
    checking = next(
        a for a in run(provider.accounts.list_accounts, profile.id) if a.name == "Studio Checking"
    )
    run(_tx, provider, checking, date(2025, 2, 1), "250.00", cats["Sales & services"])
    report = _report(
        run,
        provider,
        profile,
        start=date(2026, 1, 1),
        end=date(2026, 6, 30),
        period=pl.Period.QUARTER,
        compare=pl.previous_range(date(2026, 1, 1), date(2026, 6, 30), whole_months=True),
    )
    assert [c.label for c in report.columns] == ["Q1 2026", "Q2 2026"]
    sales = report.revenue[0]
    assert sales.amounts == [Decimal(1400), 0] and sales.previous == Decimal(250)
    assert report.total_revenue.previous == Decimal(250)
    assert report.operating_profit.previous == Decimal(250)


# --- the page -------------------------------------------------------------------------


def test_the_page_shows_the_table_with_links(client, biz) -> None:
    _, cats = biz
    page = client.get(PAGE, params=FIRST_HALF)
    assert page.status_code == 200
    html = page.text
    for text in (
        "Profit and loss",
        "Total revenue",
        "Cost of goods sold",
        "Gross profit",
        "Total operating expenses",
        "Operating profit",
        "Operating margin",
        "Not part of profit",
        "Owner draws",
        "Uncategorized deposits",
        "$1,190.00",  # the range's operating profit
        "82% of revenue",
    ):
        assert text in html, text
    sales = cats["Sales & services"]
    assert f"/transactions?category_id={sales}&amp;start=2026-01-01&amp;end=2026-01-31" in html
    assert "/transactions?type=other_income&amp;start=2026-04-01&amp;end=2026-04-30" in html
    assert "/transactions?category_id=none&amp;type=expense&amp;start=2026-04-01" in html
    assert f"category_id={cats['Owner draws']}&amp;start=2026-02-01&amp;end=2026-02-28" in html
    # With the cents: a bare "888" can turn up inside a random category id in a link
    for amount in ("4,444.00", "777.00", "999.00", "888.00"):
        assert amount not in html, amount
    assert "Previous" not in html  # until asked

    compared = client.get(PAGE, params={**FIRST_HALF, "compare": "1", "period": "quarter"}).text
    assert "Q1 2026" in compared and "Previous" in compared
    assert "Jul 4 – Dec 31, 2025" in compared  # a custom range: the same 181 days before


def test_ranges_default_to_this_year_by_month(client, biz) -> None:
    html = client.get(PAGE).text
    today = date.today()
    assert '<option value="this_year" selected>' in html
    assert '<option value="month" selected>' in html
    assert today.strftime("%b") in html
    last = client.get(PAGE, params={"range": "last_year", "period": "year"}).text
    assert f"Jan 1 – Dec 31, {today.year - 1}" in last
    # Nonsense falls back instead of failing
    assert client.get(PAGE, params={"range": "x", "period": "y", "start": "z"}).status_code == 200


def test_the_csv_has_a_row_per_category_and_total(client, biz, run, provider) -> None:
    profile, _ = biz
    run(
        provider.categories.update_category,
        next(
            c
            for c in run(provider.categories.list_categories, profile.id)
            if c.name == "Software & subscriptions"
        ).model_copy(update={"name": "=HYPERLINK(1)"}),
    )
    response = client.get(PAGE + ".csv", params=FIRST_HALF)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert "profit-and-loss-2026-01-01-to-2026-06-30.csv" in response.headers["content-disposition"]
    rows = list(csv.reader(io.StringIO(response.text)))
    assert rows[0][:3] == ["section", "line", "Jan (2026-01-01 to 2026-01-31)"]
    assert rows[0][-1] == "Total (2026-01-01 to 2026-06-30)"
    by_line = {row[1]: row for row in rows[1:]}
    assert by_line["Sales & services"][0] == "Revenue"
    assert by_line["Sales & services"][2:4] == ["1000.00", "400.00"]
    assert by_line["Operating profit"][-1] == "1190.00"
    assert by_line["Operating margin"][-1] == "82%"
    assert by_line["Owner draws"][-1] == "300.00"
    assert "'=HYPERLINK(1)" in by_line  # a name can't run as a formula
    assert "=HYPERLINK(1)" not in by_line


def test_personal_books_keep_their_reports(client) -> None:
    page = client.get(PAGE, follow_redirects=False)
    assert page.status_code == 303 and page.headers["location"] == "/reports"
    assert client.get(PAGE + ".csv", follow_redirects=False).status_code == 303
    reports = client.get("/reports").text
    assert "Profit and loss" not in reports
    assert 'href="/reports/profit-and-loss"' not in client.get("/").text


def test_a_business_opens_reports_on_its_profit_and_loss(client, biz) -> None:
    home = client.get("/").text
    assert 'href="/reports/profit-and-loss"' in home
    overview = client.get("/reports").text
    assert 'href="/reports/profit-and-loss"' in overview and "Cash flow &amp; net worth" in overview


def test_only_this_business_counts(client, biz, run, provider) -> None:
    personal = run(
        provider.accounts.create_account,
        Account(user_id=OWNER_USER_ID, name="Home Checking", account_type=AccountType.CHECKING),
    )
    run(_tx, provider, personal, date(2026, 2, 1), "3210.00")
    html = client.get(PAGE, params=FIRST_HALF).text
    assert "3,210" not in html


def test_an_empty_range_says_so(client, biz) -> None:
    html = client.get(PAGE, params={"range": "custom", "start": "2020-01-01", "end": "2020-01-31"})
    assert "Nothing counted from" in html.text
    assert 'id="pl-table"' not in html.text
