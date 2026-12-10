"""Reports → Profit and loss: a business's revenue, costs and operating profit by month,
quarter or year, with a CSV export (docs/BUSINESS_PROFILE.md, section 4)."""

import csv
import io
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any
from urllib.parse import urlencode

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from kash.domain.models import Profile
from kash.services import profit_and_loss as pl
from kash.services.dates import shift_months
from kash.services.profiles import is_business, owner_categories
from kash.web.deps import CurrentProfile, Provider, ShownProfile, get_templates

router = APIRouter()

PAGE = "/reports/profit-and-loss"
HISTORY_LIMIT = 200_000
RANGE_LABELS = {
    "this_year": "This year",
    "last_year": "Last year",
    "12m": "Last 12 months",
    "custom": "Custom range",
}
PERIOD_LABELS = {
    pl.Period.MONTH: "By month",
    pl.Period.QUARTER: "By quarter",
    pl.Period.YEAR: "By year",
}


def _parse(value: str | None) -> date | None:
    try:
        return date.fromisoformat(value) if value else None
    except ValueError:
        return None


@dataclass(frozen=True)
class Choice:
    """What the report covers, from the query string."""

    key: str
    start: date
    end: date
    period: pl.Period
    compare: bool

    def query(self) -> str:
        params: dict[str, Any] = {"range": self.key, "period": self.period.value}
        if self.key == "custom":
            params |= {"start": self.start.isoformat(), "end": self.end.isoformat()}
        if self.compare:
            params["compare"] = "1"
        return urlencode(params)


def choose(
    key: str | None,
    start: str | None,
    end: str | None,
    period: str | None,
    compare: str | None,
    today: date,
) -> Choice:
    """Resolve the query string; anything unknown falls back to this year by month."""
    key = key if key in RANGE_LABELS else ("custom" if start or end else "this_year")
    if key == "last_year":
        lo, hi = date(today.year - 1, 1, 1), date(today.year - 1, 12, 31)
    elif key == "12m":
        lo, hi = shift_months(today.replace(day=1), -11), today
    elif key == "custom":
        lo = _parse(start) or today.replace(month=1, day=1)
        hi = _parse(end) or today
        lo, hi = min(lo, hi), max(lo, hi)
    else:
        lo, hi = today.replace(month=1, day=1), today
    wanted = pl.Period(period) if period in {p.value for p in pl.Period} else pl.Period.MONTH
    return Choice(key, lo, hi, pl.fitting_period(lo, hi, wanted), compare in ("1", "on", "true"))


@dataclass
class Head:
    label: str
    start: date
    end: date
    note: str = ""


@dataclass
class Row:
    """A line of the table (and of the CSV). ``cells`` line up with the heads; each is
    an amount (a whole percentage for the margin) and the link to its transactions."""

    label: str
    style: str  # heading, line, total, profit, margin, owner
    cells: list[tuple[Decimal | int | None, str | None]] = field(default_factory=list)
    section: str = ""


def _link(query: str | None, head: Head) -> str | None:
    if query is None:
        return None
    return f"/transactions?{query}&start={head.start.isoformat()}&end={head.end.isoformat()}"


def _values(row: pl.Line | pl.Totals, wide: bool, compare: bool) -> list[Decimal]:
    values = list(row.amounts)
    if wide:
        values.append(row.total)
    if compare:
        values.append(row.previous)
    return values


def table(
    report: pl.ProfitAndLoss,
    choice: Choice,
    owner: tuple[Any, Any] = (None, None),
) -> tuple[list[Head], list[Row]]:
    """The heads (periods, then Total with more than one, then Previous) and rows.
    ``owner`` is the (draws, contributions) categories, for their links."""
    heads = [Head(c.label, c.start, c.end) for c in report.columns]
    wide = len(heads) > 1
    if wide:
        heads.append(Head("Total", choice.start, choice.end))
    if choice.compare and report.previous:
        lo, hi = report.previous
        heads.append(Head("Previous", lo, hi, pl.span_label(lo, hi)))
    compare = choice.compare and report.previous is not None

    def row(
        label: str, style: str, data: pl.Line | pl.Totals, query: str | None, section: str = ""
    ) -> Row:
        values = _values(data, wide, compare)
        return Row(
            label,
            style,
            [(v, _link(query, h)) for v, h in zip(values, heads, strict=True)],
            section,
        )

    def line_query(line: pl.Line) -> str:
        if line.category_id is not None:
            return f"category_id={line.category_id}"
        return (
            "type=other_income"
            if line.section is pl.Section.REVENUE
            else ("category_id=none&type=expense")
        )

    rows: list[Row] = [Row("Revenue", "heading")]
    for line in report.revenue:
        rows.append(row(line.name, "line", line, line_query(line), "Revenue"))
    revenue = report.total_revenue
    rows.append(row("Total revenue", "total", revenue, "type=income"))
    if report.has_cost_of_sales:
        rows.append(Row("Cost of goods sold", "heading"))
        for line in report.cost_of_sales:
            rows.append(row(line.name, "line", line, line_query(line), "Cost of goods sold"))
        rows.append(row("Total cost of goods sold", "total", report.total_cost_of_sales, None))
        rows.append(row("Gross profit", "profit", report.gross_profit, None))
    rows.append(Row("Operating expenses", "heading"))
    for line in report.expenses:
        rows.append(row(line.name, "line", line, line_query(line), "Operating expenses"))
    rows.append(row("Total operating expenses", "total", report.total_expenses, None))
    profit = report.operating_profit
    rows.append(row("Operating profit", "profit", profit, None))
    margins = [
        pl.margin(p, r)
        for p, r in zip(
            _values(profit, wide, compare), _values(revenue, wide, compare), strict=True
        )
    ]
    rows.append(Row("Operating margin", "margin", [(m, None) for m in margins]))
    draw, contribution = owner
    rows.append(row("Owner draws", "owner", report.draws, f"category_id={draw}" if draw else None))
    rows.append(
        row(
            "Owner contributions",
            "owner",
            report.contributions,
            f"category_id={contribution}" if contribution else None,
        )
    )
    return heads, rows


async def _report(
    provider: Provider, profile: Profile, choice: Choice
) -> tuple[pl.ProfitAndLoss, list[Head], list[Row]]:
    owner = owner_categories(profile)
    compare = pl.previous_range(choice.start, choice.end, choice.key != "custom")
    earliest = min(choice.start, compare[0]) if choice.compare else choice.start
    report = pl.build(
        await provider.transactions.list_transactions(
            profile.id, start_date=earliest, end_date=choice.end, limit=HISTORY_LIMIT
        ),
        await provider.accounts.list_accounts(profile.id),
        await provider.categories.list_groups(profile.id),
        await provider.categories.list_categories(profile.id, include_hidden=True),
        choice.start,
        choice.end,
        choice.period,
        owner=owner,
        compare=compare if choice.compare else None,
    )
    heads, rows = table(report, choice, owner)
    return report, heads, rows


@router.get(PAGE, response_class=HTMLResponse, response_model=None)
async def profit_and_loss(
    request: Request,
    provider: Provider,
    profile_id: CurrentProfile,
    profile: ShownProfile,
    range: str | None = None,  # noqa: A002 - query parameter name
    start: str | None = None,
    end: str | None = None,
    period: str | None = None,
    compare: str | None = None,
) -> HTMLResponse | RedirectResponse:
    """The profit and loss for a range, one column per period. Personal books have
    income and spending on Reports instead."""
    if profile is None or not is_business(profile):
        return RedirectResponse("/reports", status_code=303)
    choice = choose(range, start, end, period, compare, date.today())
    report, heads, rows = await _report(provider, profile, choice)
    revenue, profit = report.total_revenue.total, report.operating_profit.total
    return get_templates(request).TemplateResponse(
        request=request,
        name="pages/profit_and_loss.html",
        context={
            "active_page": "reports",
            "choice": choice,
            "range_labels": RANGE_LABELS,
            "period_labels": PERIOD_LABELS,
            "heads": heads,
            "period_count": len(report.columns),
            "rows": rows,
            "empty": not (report.revenue or report.cost_of_sales or report.expenses),
            "revenue": revenue,
            "costs": report.total_cost_of_sales.total + report.total_expenses.total,
            "has_cost_of_sales": report.has_cost_of_sales,
            "profit": profit,
            "margin": pl.margin(profit, revenue),
            "draws": report.draws.total,
            "span": pl.span_label(choice.start, choice.end),
            "csv_query": choice.query(),
        },
    )


def _csv_amount(value: Decimal | int | None, style: str) -> str:
    if value is None:
        return ""
    if style == "margin":
        return f"{value}%"
    return f"{Decimal(value):.2f}"


def _csv_text(text: str) -> str:
    """A spreadsheet runs a cell starting with = + - @ as a formula: a category name
    is the user's own text, so it goes in as text."""
    return f"'{text}" if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


@router.get(PAGE + ".csv", response_model=None)
async def profit_and_loss_csv(
    provider: Provider,
    profile_id: CurrentProfile,
    profile: ShownProfile,
    range: str | None = None,  # noqa: A002 - query parameter name
    start: str | None = None,
    end: str | None = None,
    period: str | None = None,
    compare: str | None = None,
) -> Response:
    """The same table as CSV: one row per category and total, one column per period."""
    if profile is None or not is_business(profile):
        return RedirectResponse("/reports", status_code=303)
    choice = choose(range, start, end, period, compare, date.today())
    _, heads, rows = await _report(provider, profile, choice)
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(
        [
            "section",
            "line",
            *(f"{h.label} ({h.start.isoformat()} to {h.end.isoformat()})" for h in heads),
        ]
    )
    for row in rows:
        if row.style == "heading":
            continue
        writer.writerow(
            [row.section, _csv_text(row.label), *(_csv_amount(v, row.style) for v, _ in row.cells)]
        )
    name = f"profit-and-loss-{choice.start.isoformat()}-to-{choice.end.isoformat()}.csv"
    return Response(
        content=buffer.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )
