"""Shared dependencies and small helpers for the HTML routes."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from functools import lru_cache
from typing import Annotated, cast
from urllib.parse import urlencode
from uuid import UUID

from fastapi import Depends, Request
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates

from kash.domain.models import Category, CategoryGroup
from kash.domain.protocols import BankProvider, DataProvider
from kash.owner import OWNER_USER_ID
from kash.services.bank import SimpleFINProvider

__all__ = [
    "OWNER_USER_ID",
    "BankProviders",
    "DATE_RANGES",
    "DateRange",
    "MonthWindow",
    "Provider",
    "get_bank_providers",
    "get_data_provider",
    "get_templates",
    "income_category_ids",
    "date_range",
    "month_window",
    "redirect_to",
    "safe_local_path",
    "shift_months",
    "transfer_category_ids",
]


@lru_cache
def get_data_provider() -> DataProvider:
    """The application's data provider (SQLite / PostgreSQL)."""
    from kash.db.repositories.provider import DatabaseDataProvider

    return DatabaseDataProvider()


def get_bank_providers() -> dict[str, BankProvider]:
    """Bank sync providers available to the app, keyed by provider name."""
    return {"simplefin": SimpleFINProvider()}


Provider = Annotated[DataProvider, Depends(get_data_provider)]
BankProviders = Annotated[dict[str, BankProvider], Depends(get_bank_providers)]


def get_templates(request: Request) -> Jinja2Templates:
    """Jinja2 environment stored on the app at startup."""
    return cast(Jinja2Templates, request.app.state.templates)


def safe_local_path(url: str | None, default: str) -> str:
    """Only allow same-site relative paths as redirect targets (prevents open redirects)."""
    candidate = (url or "").strip()
    if not candidate.startswith("/") or candidate.startswith("//") or "\\" in candidate:
        return default
    return candidate


def redirect_to(path: str, **params: str) -> RedirectResponse:
    """303 redirect to ``path`` with properly URL-encoded query parameters."""
    if params:
        sep = "&" if "?" in path else "?"
        path = f"{path}{sep}{urlencode(params)}"
    return RedirectResponse(url=path, status_code=303)


@dataclass(frozen=True)
class MonthWindow:
    """A calendar month selected in the UI."""

    period: str  # "YYYY-MM"
    start: date
    end: date
    label: str  # "September 2026"
    prev_period: str
    next_period: str


def month_window(period: str | None, today: date | None = None) -> MonthWindow:
    """Parse ``YYYY-MM`` (falling back to the current month) into its date range."""
    today = today or date.today()
    start = today.replace(day=1)
    if period:
        try:
            year, month = (int(part) for part in period.split("-", 1))
            start = date(year, month, 1)
        except ValueError:
            pass
    next_start = (start + timedelta(days=32)).replace(day=1)
    end = next_start - timedelta(days=1)
    prev_start = (start - timedelta(days=1)).replace(day=1)
    return MonthWindow(
        period=start.strftime("%Y-%m"),
        start=start,
        end=end,
        label=start.strftime("%B %Y"),
        prev_period=prev_start.strftime("%Y-%m"),
        next_period=next_start.strftime("%Y-%m"),
    )


def income_category_ids(
    groups: Sequence[CategoryGroup], categories: Sequence[Category]
) -> set[UUID]:
    """Categories that belong to a group named "Income" (not treated as spending)."""
    income_groups = {g.id for g in groups if g.name.strip().lower() == "income"}
    return {c.id for c in categories if c.group_id in income_groups}


def transfer_category_ids(categories: Sequence[Category]) -> set[UUID]:
    """Categories flagged "treat as transfer" (never income or spending)."""
    return {c.id for c in categories if c.is_transfer}


def shift_months(day: date, months: int) -> date:
    """Move ``day`` by whole months, clamping to the last day of the target month."""
    index = day.year * 12 + day.month - 1 + months
    year, month = divmod(index, 12)
    first = date(year, month + 1, 1)
    last = (first + timedelta(days=32)).replace(day=1) - timedelta(days=1)
    return first.replace(day=min(day.day, last.day))


@dataclass(frozen=True)
class DateRange:
    """A reporting period plus the earlier period it is compared with."""

    key: str
    label: str
    start: date
    end: date
    compare_start: date
    compare_end: date

    @property
    def span_label(self) -> str:
        return f"{self.start.strftime('%b %d, %Y')} - {self.end.strftime('%b %d, %Y')}"


DATE_RANGES: dict[str, str] = {
    "this_month": "This month",
    "last_month": "Last month",
    "last_3_months": "Last 3 months",
}


def date_range(key: str | None, today: date | None = None) -> DateRange:
    """Resolve a period key from the dashboard selector (defaults to this month).

    - this_month: 1st of this month to today, vs. the same days last month.
    - last_month: all of last month, vs. the month before.
    - last_3_months: 1st of the month two months ago to today, vs. the same span
      three months earlier.
    """
    today = today or date.today()
    key = key if key in DATE_RANGES else "this_month"
    month_start = today.replace(day=1)

    if key == "last_month":
        start = shift_months(month_start, -1)
        end = month_start - timedelta(days=1)
        compare_start = shift_months(start, -1)
        compare_end = start - timedelta(days=1)
    elif key == "last_3_months":
        start = shift_months(month_start, -2)
        end = today
        compare_start = shift_months(start, -3)
        compare_end = shift_months(today, -3)
    else:
        start = month_start
        end = today
        compare_start = shift_months(month_start, -1)
        compare_end = shift_months(today, -1)

    return DateRange(key, DATE_RANGES[key], start, end, compare_start, compare_end)
