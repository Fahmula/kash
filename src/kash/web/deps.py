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
    "MonthWindow",
    "Provider",
    "get_bank_providers",
    "get_data_provider",
    "get_templates",
    "income_category_ids",
    "month_window",
    "redirect_to",
    "safe_local_path",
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
