"""Monthly income and spending reports."""

from datetime import date
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from kash.domain.models import AccountType, Category, Transaction
from kash.services.ledger import counts_as_cash_flow
from kash.web.deps import (
    OWNER_USER_ID,
    Provider,
    get_templates,
    month_window,
    transfer_category_ids,
)

router = APIRouter()

HISTORY_LIMIT = 20_000


def _group_by_category(
    txs: list[Transaction],
    categories: dict[Any, Category],
    fallback: tuple[str, str, str],
) -> list[dict[str, Any]]:
    """Sum absolute amounts per category, largest first, with percentage of total."""
    groups: dict[str, dict[str, Any]] = {}
    for tx in txs:
        cat = categories.get(tx.category_id) if tx.category_id else None
        name, color, icon = (cat.name, cat.color, cat.icon) if cat else fallback
        slot = groups.setdefault(
            name,
            {
                "id": str(cat.id) if cat else "",
                "name": name,
                "color": color,
                "icon": icon,
                "total": Decimal("0"),
            },
        )
        slot["total"] += abs(tx.amount)

    grand_total = sum((g["total"] for g in groups.values()), Decimal("0"))
    rows = sorted(groups.values(), key=lambda g: g["total"], reverse=True)
    for row in rows:
        row["pct"] = (
            int((row["total"] / grand_total * 100).quantize(Decimal("1"))) if grand_total else 0
        )
    return rows


@router.get("/reports", response_class=HTMLResponse)
async def reports(request: Request, provider: Provider, period: str | None = None) -> HTMLResponse:
    """Income, expenses, savings rate, and category breakdowns for one month."""
    user_id = OWNER_USER_ID
    window = month_window(period)

    accounts = await provider.accounts.list_accounts(user_id)
    spending_accounts = {
        a.id for a in accounts if a.is_active and a.account_type != AccountType.INVESTMENT
    }
    category_list = await provider.categories.list_categories(user_id, include_hidden=True)
    categories = {c.id: c for c in category_list}
    transfer_cats = transfer_category_ids(category_list)

    month_txs = [
        t
        for t in await provider.transactions.list_transactions(
            user_id, start_date=window.start, end_date=window.end, limit=HISTORY_LIMIT
        )
        if t.account_id in spending_accounts and counts_as_cash_flow(t, transfer_cats)
    ]
    income_txs = [t for t in month_txs if t.amount > 0]
    expense_txs = [t for t in month_txs if t.amount < 0]
    total_income = sum((t.amount for t in income_txs), Decimal("0.00"))
    total_expenses = sum((abs(t.amount) for t in expense_txs), Decimal("0.00"))
    savings_rate = (
        int(((total_income - total_expenses) / total_income * 100).quantize(Decimal("1")))
        if total_income > 0
        else 0
    )

    # Months that have any data, newest first (for the month picker)
    history = await provider.transactions.list_transactions(user_id, limit=HISTORY_LIMIT)
    periods = sorted(
        {t.date.strftime("%Y-%m") for t in history if t.account_id in spending_accounts},
        reverse=True,
    ) or [date.today().strftime("%Y-%m")]

    return get_templates(request).TemplateResponse(
        request=request,
        name="pages/reports.html",
        context={
            "active_page": "reports",
            "period": window.period,
            "period_label": window.label,
            "prev_month": window.prev_period,
            "next_month": window.next_period,
            "available_periods": periods,
            "category_spending": _group_by_category(
                expense_txs, categories, ("Uncategorized", "#94a3b8", "tag")
            ),
            "category_income": _group_by_category(
                income_txs, categories, ("Other Income", "#10b981", "wallet")
            ),
            "total_income": total_income,
            "total_expenses": total_expenses,
            "net_surplus": total_income - total_expenses,
            "savings_rate": savings_rate,
        },
    )
