"""Dashboard screen."""

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from kash.domain.models import AccountType
from kash.services.ledger import counts_as_cash_flow, income_category_ids, spending_by_category
from kash.services.reports import record_snapshots
from kash.web.deps import (
    OWNER_USER_ID,
    Provider,
    dashboard_range,
    get_templates,
    rule_choices,
    transfer_category_ids,
)

router = APIRouter()

DONUT_CIRCUMFERENCE = Decimal("238.76")  # 2 * pi * r for the r=38 SVG ring
DONUT_MAX_SLICES = 6
RECENT_COUNT = 5
HISTORY_LIMIT = 20_000


def greeting(now: datetime | None = None) -> str:
    hour = (now or datetime.now()).hour
    if hour < 12:
        return "Good morning"
    if hour < 18:
        return "Good afternoon"
    return "Good evening"


@router.get("/", response_class=HTMLResponse)
@router.get("/dashboard", response_class=HTMLResponse)
async def dashboard(
    request: Request, provider: Provider, period: str | None = None
) -> HTMLResponse:
    """Main dashboard for one month (``period`` = ``YYYY-MM``, default this month)."""
    user_id = OWNER_USER_ID
    rng = dashboard_range(period)
    await record_snapshots(provider, user_id)  # daily balances for net worth history

    summary = await provider.dashboard.get_summary(
        user_id,
        start=rng.start,
        end=rng.end,
        compare_start=rng.compare_start,
        compare_end=rng.compare_end,
    )
    recent_txs = await provider.transactions.list_transactions(user_id, limit=RECENT_COUNT)
    upcoming_bills = await provider.bills.list_upcoming_occurrences(user_id, days_ahead=7)

    groups = await provider.categories.list_groups(user_id)
    all_categories = await provider.categories.list_categories(user_id, include_hidden=True)
    categories = {c.id: c for c in all_categories}
    transfer_cats = transfer_category_ids(all_categories)
    income_cats = income_category_ids(groups, all_categories)
    accounts = await provider.accounts.list_accounts(user_id)
    spending_account_ids = {
        a.id for a in accounts if a.is_active and a.account_type != AccountType.INVESTMENT
    }

    # Net spending by category for the month (donut chart); refunds reduce a category.
    period_txs = [
        t
        for t in await provider.transactions.list_transactions(
            user_id, start_date=rng.start, end_date=rng.end, limit=100_000
        )
        if not t.is_pending and t.account_id in spending_account_ids
    ]
    spending: list[dict[str, Any]] = []
    for cat_id, total in spending_by_category(period_txs, transfer_cats, income_cats).items():
        if total <= 0:
            continue
        cat = categories.get(cat_id) if cat_id else None
        spending.append(
            {
                "name": cat.name if cat else "Uncategorized",
                "color": cat.color if cat else "#94a3b8",
                "total": total,
            }
        )

    # Transactions this month that count as income/spending but have no category
    needs_category = [
        t for t in period_txs if t.category_id is None and counts_as_cash_flow(t, transfer_cats)
    ]
    uncategorized_deposits = sum(1 for t in needs_category if t.amount > 0)

    total_spending = sum((s["total"] for s in spending), Decimal("0"))
    donut: list[dict[str, Any]] = []
    offset = Decimal("0")
    if total_spending > 0:
        top = sorted(spending, key=lambda s: s["total"], reverse=True)[:DONUT_MAX_SLICES]
        for slot in top:
            pct = int((slot["total"] / total_spending * 100).quantize(Decimal("1")))
            length = (Decimal(pct) / 100 * DONUT_CIRCUMFERENCE).quantize(Decimal("0.1"))
            donut.append(
                {**slot, "pct": pct, "stroke_len": float(length), "stroke_offset": float(offset)}
            )
            offset -= length

    # Months with any data, newest first (for the month dropdown), always incl. this month
    history = await provider.transactions.list_transactions(user_id, limit=HISTORY_LIMIT)
    months = sorted(
        {t.date.replace(day=1) for t in history if t.account_id in spending_account_ids}
        | {date.today().replace(day=1), rng.month.start},
        reverse=True,
    )
    periods = [(m.strftime("%Y-%m"), m.strftime("%b %Y")) for m in months]

    return get_templates(request).TemplateResponse(
        request=request,
        name="pages/dashboard.html",
        context={
            "active_page": "dashboard",
            "greeting": greeting(),
            "summary": summary,
            "recent_transactions": recent_txs,
            "upcoming_bills": upcoming_bills,
            "range": rng,
            "month": rng.month,
            "available_periods": periods,
            "range_query": f"start={rng.start.isoformat()}&end={rng.end.isoformat()}",
            "compare_label": rng.compare_label,
            "period_phrase": "this month" if rng.is_current else f"in {rng.month.label}",
            "uncategorized_count": len(needs_category),
            "uncategorized_deposits": uncategorized_deposits,
            "dashboard_categories": donut,
            "spending_total": total_spending,
            # For the transaction detail modal
            "categories": [c for c in all_categories if not c.is_hidden],
            "accounts": accounts,
            "account_names": {a.id: a.name for a in accounts},
            "rule_choices": await rule_choices(provider, all_categories),
        },
    )
