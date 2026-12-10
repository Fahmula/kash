"""/api/v1/reports: a business's profit and loss, for apps given the reports scope
(ADR-025, docs/API.md).

The same numbers as Reports → Profit and loss in Kash, on a cash basis. Only totals by
category and period leave Kash: category names, never transactions, bank text or
accounts.
"""

from datetime import date
from typing import Annotated, cast

from fastapi import APIRouter, Depends, Query

from kash.api import schemas
from kash.api.errors import invalid
from kash.api.routes import ERRORS, Caller, money, needs
from kash.domain.models import ApiScope
from kash.services import formatting
from kash.services import profit_and_loss as pl
from kash.web.deps import Provider

router = APIRouter(responses=ERRORS)
Reports = Annotated[Caller, Depends(needs(ApiScope.REPORTS))]
MAX_PERIODS = 60  # five years by month
SECTION: dict[pl.Section, schemas.SectionName] = {
    pl.Section.REVENUE: "revenue",
    pl.Section.COST_OF_SALES: "cost_of_goods_sold",
    pl.Section.EXPENSES: "operating_expenses",
}


def _day(field: str, value: str) -> date:
    try:
        if schemas.DATE.match(value):
            return date.fromisoformat(value)
    except ValueError:
        pass
    raise invalid(field, f"{field} must be a date like 2026-01-31.")


def _totals(report: pl.ProfitAndLoss, i: int | None) -> dict[str, str]:
    """Column ``i``'s totals, or the whole range's when ``i`` is None."""
    rows = {
        "revenue": report.total_revenue,
        "cost_of_goods_sold": report.total_cost_of_sales,
        "gross_profit": report.gross_profit,
        "operating_expenses": report.total_expenses,
        "operating_profit": report.operating_profit,
        "owner_draws": report.draws,
        "owner_contributions": report.contributions,
    }
    return {name: money(row.total if i is None else row.amounts[i]) for name, row in rows.items()}


def _line(line: pl.Line) -> schemas.ReportLine:
    return schemas.ReportLine(
        section=SECTION[line.section],
        name=line.name,
        uncategorized=line.category_id is None,
        amounts=[money(amount) for amount in line.amounts],
        total=money(line.total),
    )


@router.get("/reports/profit-and-loss", tags=["reports"], summary="Profit and loss")
async def profit_and_loss(
    who: Reports,
    provider: Provider,
    start: Annotated[str, Query(description="The first day, like 2026-01-01.")],
    end: Annotated[str, Query(description="The last day, like 2026-12-31. Inclusive.")],
    period: Annotated[str, Query(description="month, quarter or year.")] = "month",
) -> schemas.ProfitAndLossOut:
    """The business's profit and loss from start to end, one column per period: the same
    numbers as Reports → Profit and loss in Kash.

    Cash basis: money counts on the day it moved in the business's bank accounts. Periods
    are calendar months, quarters or years; the first and last are clipped to start and
    end. Owner draws and contributions are shown apart and aren't in the profit. At most
    60 periods: for a longer range, ask by quarter or year."""
    first, last = _day("start", start), _day("end", end)
    if last < first:
        raise invalid("end", "end is before start.")
    if period not in schemas.PERIODS:
        raise invalid("period", "period must be month, quarter or year.")
    columns = pl.columns(first, last, pl.Period(period))
    if len(columns) > MAX_PERIODS:
        raise invalid(
            "period",
            f"That's {len(columns)} periods; ask for at most {MAX_PERIODS}, with a shorter"
            " range or a longer period.",
        )
    report = await pl.for_profile(provider, who.profile, first, last, pl.Period(period))
    lines = report.revenue + report.cost_of_sales + report.expenses
    return schemas.ProfitAndLossOut(
        basis="cash",
        currency=formatting.current().currency,
        start=first,
        end=last,
        period=cast(schemas.PeriodName, period),
        periods=[
            schemas.ReportPeriod(start=column.start, end=column.end, **_totals(report, i))
            for i, column in enumerate(report.columns)
        ],
        total=schemas.ReportTotals(**_totals(report, None)),
        lines=[_line(line) for line in lines],
    )
