"""A business's profit and loss by month, quarter or year (docs/BUSINESS_PROFILE.md,
sections 3 and 4).

Cash basis, counted exactly like the dashboard (ADR-011, ADR-023): posted transactions
on accounts whose "Income & spending" setting lets them count; transfers and
transfer categories left out. Revenue is money in an income group (a debit there
reduces it) plus uncategorized deposits; cost of goods sold is spending in a
``cost_of_sales`` group; every other spending is an operating expense, net of refunds.
Owner draws and contributions sit in transfer categories, so they're tallied apart,
below the profit.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from enum import StrEnum
from uuid import UUID

from kash.domain.models import Account, Category, CategoryGroup, Profile, Transaction
from kash.domain.protocols import DataProvider
from kash.services import formatting
from kash.services.dates import shift_months
from kash.services.ledger import (
    CashFlowKind,
    cash_flow_kind,
    cash_flow_transactions,
    cost_of_sales_category_ids,
    income_category_ids,
)
from kash.services.profiles import owner_categories

ZERO = Decimal("0")
MAX_COLUMNS = 24  # past this, months become quarters and quarters years
HISTORY_LIMIT = 200_000  # transactions read for one report


class Period(StrEnum):
    MONTH = "month"
    QUARTER = "quarter"
    YEAR = "year"


class Section(StrEnum):
    REVENUE = "revenue"
    COST_OF_SALES = "cost_of_sales"
    EXPENSES = "expenses"


MONTHS_IN = {Period.MONTH: 1, Period.QUARTER: 3, Period.YEAR: 12}


@dataclass(frozen=True)
class Column:
    """One period of the report, clipped to the report's dates."""

    label: str
    start: date
    end: date


def _period_start(day: date, period: Period) -> date:
    if period is Period.YEAR:
        return day.replace(month=1, day=1)
    if period is Period.QUARTER:
        return day.replace(month=(day.month - 1) // 3 * 3 + 1, day=1)
    return day.replace(day=1)


def _label(start: date, period: Period, many_years: bool) -> str:
    if period is Period.YEAR:
        return str(start.year)
    if period is Period.QUARTER:
        return f"Q{(start.month - 1) // 3 + 1} {start.year}"
    return start.strftime("%b %Y") if many_years else start.strftime("%b")


def columns(start: date, end: date, period: Period) -> list[Column]:
    """The periods from ``start`` to ``end``, the first and last clipped to them."""
    many_years = start.year != end.year
    cols, cursor = [], _period_start(start, period)
    while cursor <= end:
        after = shift_months(cursor, MONTHS_IN[period])
        cols.append(
            Column(
                _label(cursor, period, many_years),
                max(cursor, start),
                min(after - timedelta(days=1), end),
            )
        )
        cursor = after
    return cols


def fitting_period(start: date, end: date, period: Period) -> Period:
    """``period``, or a longer one when it would make more than ``MAX_COLUMNS`` columns."""
    for candidate in (Period.MONTH, Period.QUARTER, Period.YEAR):
        if MONTHS_IN[candidate] < MONTHS_IN[period]:
            continue
        if candidate is Period.YEAR or len(columns(start, end, candidate)) <= MAX_COLUMNS:
            return candidate
    return Period.YEAR


def previous_range(start: date, end: date, whole_months: bool) -> tuple[date, date]:
    """The span to compare with: a year earlier for ranges of whole months (this year,
    last year, the last 12 months), else the same number of days just before."""
    if whole_months:
        return shift_months(start, -12), shift_months(end, -12)
    days = (end - start).days + 1
    return start - timedelta(days=days), start - timedelta(days=1)


@dataclass
class Line:
    """One row: a category (or the uncategorized) with an amount per column."""

    section: Section
    category_id: UUID | None
    name: str
    amounts: list[Decimal]
    previous: Decimal = ZERO

    @property
    def total(self) -> Decimal:
        return sum(self.amounts, ZERO)


@dataclass
class Totals:
    """A computed row: an amount per column, the whole range and the previous span."""

    amounts: list[Decimal]
    previous: Decimal = ZERO

    @property
    def total(self) -> Decimal:
        return sum(self.amounts, ZERO)


def _sum_lines(lines: Sequence[Line], width: int) -> Totals:
    return Totals(
        [sum((line.amounts[i] for line in lines), ZERO) for i in range(width)],
        sum((line.previous for line in lines), ZERO),
    )


def _minus(a: Totals, b: Totals) -> Totals:
    return Totals(
        [x - y for x, y in zip(a.amounts, b.amounts, strict=True)], a.previous - b.previous
    )


@dataclass
class ProfitAndLoss:
    columns: list[Column]
    period: Period
    revenue: list[Line] = field(default_factory=list)
    cost_of_sales: list[Line] = field(default_factory=list)
    expenses: list[Line] = field(default_factory=list)
    draws: Totals = field(default_factory=lambda: Totals([]))
    contributions: Totals = field(default_factory=lambda: Totals([]))
    previous: tuple[date, date] | None = None

    @property
    def width(self) -> int:
        return len(self.columns)

    @property
    def total_revenue(self) -> Totals:
        return _sum_lines(self.revenue, self.width)

    @property
    def total_cost_of_sales(self) -> Totals:
        return _sum_lines(self.cost_of_sales, self.width)

    @property
    def gross_profit(self) -> Totals:
        return _minus(self.total_revenue, self.total_cost_of_sales)

    @property
    def total_expenses(self) -> Totals:
        return _sum_lines(self.expenses, self.width)

    @property
    def operating_profit(self) -> Totals:
        return _minus(self.gross_profit, self.total_expenses)

    @property
    def has_cost_of_sales(self) -> bool:
        return bool(self.cost_of_sales)


def margin(profit: Decimal, revenue: Decimal) -> int | None:
    """Profit as a whole percentage of revenue (None without revenue)."""
    if revenue <= 0:
        return None
    return int((profit / revenue * 100).quantize(Decimal("1")))


UNCATEGORIZED_REVENUE = "Uncategorized deposits"
UNCATEGORIZED_EXPENSES = "Uncategorized"


def build(
    transactions: Iterable[Transaction],
    accounts: Sequence[Account],
    groups: Sequence[CategoryGroup],
    categories: Sequence[Category],
    start: date,
    end: date,
    period: Period,
    owner: tuple[UUID | None, UUID | None] = (None, None),
    compare: tuple[date, date] | None = None,
) -> ProfitAndLoss:
    """The profit and loss from ``start`` to ``end`` in ``period`` columns, with the
    ``compare`` span's totals when given. ``owner`` is the (draws, contributions)
    categories."""
    cols = columns(start, end, period)
    report = ProfitAndLoss(columns=cols, period=period, previous=compare)
    income = income_category_ids(groups, categories)
    cogs = cost_of_sales_category_ids(groups, categories)
    transfers = {c.id for c in categories if c.is_transfer}
    names = {c.id: c.name for c in categories}
    draw, contribution = owner

    spans = [(c.start, c.end) for c in cols]
    width = len(spans)
    if compare is not None:
        spans.append(compare)  # tallied in the last slot, not shown as a column

    def slot(day: date) -> int | None:
        for i, (lo, hi) in enumerate(spans):
            if lo <= day <= hi:
                return i
        return None

    tally: dict[tuple[Section, UUID | None], list[Decimal]] = {}
    draws = [ZERO] * len(spans)
    contributions = [ZERO] * len(spans)
    posted = (t for t in transactions if not t.is_pending)
    for tx in cash_flow_transactions(posted, accounts, income):
        i = slot(tx.date)
        if i is None or tx.is_ignored:
            continue
        if draw is not None and tx.category_id == draw:
            draws[i] -= tx.amount
            continue
        if contribution is not None and tx.category_id == contribution:
            contributions[i] += tx.amount
            continue
        kind = cash_flow_kind(tx, transfers, income)
        if kind in (CashFlowKind.EARNED, CashFlowKind.OTHER_INCOME):
            key, amount = (Section.REVENUE, tx.category_id), tx.amount
        elif kind in (CashFlowKind.EXPENSE, CashFlowKind.REFUND):
            section = Section.COST_OF_SALES if tx.category_id in cogs else Section.EXPENSES
            key, amount = (section, tx.category_id), -tx.amount
        else:
            continue
        tally.setdefault(key, [ZERO] * len(spans))[i] += amount

    for (section, category_id), amounts in tally.items():
        shown = amounts[:width]
        previous = amounts[width] if compare is not None else ZERO
        if not any(shown) and not previous:
            continue
        if category_id is None:
            name = UNCATEGORIZED_REVENUE if section is Section.REVENUE else UNCATEGORIZED_EXPENSES
        else:
            name = names.get(category_id, "Unknown category")
        line = Line(section, category_id, name, shown, previous)
        getattr(report, section.value).append(line)

    def order(line: Line) -> tuple[bool, Decimal, str]:
        return (line.category_id is None, -line.total, line.name.lower())

    for lines in (report.revenue, report.cost_of_sales, report.expenses):
        lines.sort(key=order)
    last = width if compare is not None else None
    report.draws = Totals(draws[:width], draws[last] if last is not None else ZERO)
    report.contributions = Totals(
        contributions[:width], contributions[last] if last is not None else ZERO
    )
    return report


async def for_profile(
    provider: DataProvider,
    profile: Profile,
    start: date,
    end: date,
    period: Period,
    compare: tuple[date, date] | None = None,
) -> ProfitAndLoss:
    """A business's profit and loss from its own books: what Reports → Profit and loss
    and the API's report show."""
    earliest = min(start, compare[0]) if compare else start
    return build(
        await provider.transactions.list_transactions(
            profile.id, start_date=earliest, end_date=end, limit=HISTORY_LIMIT
        ),
        await provider.accounts.list_accounts(profile.id),
        await provider.categories.list_groups(profile.id),
        await provider.categories.list_categories(profile.id, include_hidden=True),
        start,
        end,
        period,
        owner=owner_categories(profile),
        compare=compare,
    )


def span_label(start: date, end: date) -> str:
    return f"{formatting.day(start)} – {formatting.fulldate(end)}"
