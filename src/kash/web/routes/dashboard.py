"""Dashboard screen."""

from datetime import datetime
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from kash.domain.models import AccountType
from kash.services.ledger import counts_as_cash_flow
from kash.web.deps import (
    DATE_RANGES,
    OWNER_USER_ID,
    Provider,
    date_range,
    get_templates,
    transfer_category_ids,
)

router = APIRouter()

DONUT_CIRCUMFERENCE = Decimal("238.76")  # 2 * pi * r for the r=38 SVG ring
DONUT_MAX_SLICES = 6
RECENT_COUNT = 5

COMPARE_LABELS = {
    "this_month": "vs same days last month",
    "last_month": "vs the month before",
    "last_3_months": "vs previous 3 months",
}
PERIOD_PHRASES = {
    "this_month": "this month",
    "last_month": "last month",
    "last_3_months": "in the last 3 months",
}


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
    """Main dashboard. ``period`` is one of this_month, last_month, last_3_months."""
    user_id = OWNER_USER_ID
    rng = date_range(period)

    summary = await provider.dashboard.get_summary(
        user_id,
        start=rng.start,
        end=rng.end,
        compare_start=rng.compare_start,
        compare_end=rng.compare_end,
    )
    recent_txs = await provider.transactions.list_transactions(user_id, limit=RECENT_COUNT)
    upcoming_bills = await provider.bills.list_upcoming_occurrences(user_id, days_ahead=7)

    all_categories = await provider.categories.list_categories(user_id, include_hidden=True)
    categories = {c.id: c for c in all_categories}
    transfer_cats = transfer_category_ids(all_categories)
    accounts = await provider.accounts.list_accounts(user_id)
    spending_account_ids = {
        a.id for a in accounts if a.is_active and a.account_type != AccountType.INVESTMENT
    }

    # Spending by category for the selected period (donut chart)
    period_txs = await provider.transactions.list_transactions(
        user_id, start_date=rng.start, end_date=rng.end, limit=100_000
    )
    spending: dict[str, dict[str, Any]] = {}
    for tx in period_txs:
        if tx.amount >= 0 or tx.is_pending or tx.account_id not in spending_account_ids:
            continue
        if not counts_as_cash_flow(tx, transfer_cats):
            continue
        cat = categories.get(tx.category_id) if tx.category_id else None
        name = cat.name if cat else "Uncategorized"
        slot = spending.setdefault(
            name, {"name": name, "color": cat.color if cat else "#94a3b8", "total": Decimal("0")}
        )
        slot["total"] += abs(tx.amount)

    total_spending = sum((s["total"] for s in spending.values()), Decimal("0"))
    donut: list[dict[str, Any]] = []
    offset = Decimal("0")
    if total_spending > 0:
        top = sorted(spending.values(), key=lambda s: s["total"], reverse=True)[:DONUT_MAX_SLICES]
        for slot in top:
            pct = int((slot["total"] / total_spending * 100).quantize(Decimal("1")))
            length = (Decimal(pct) / 100 * DONUT_CIRCUMFERENCE).quantize(Decimal("0.1"))
            donut.append(
                {**slot, "pct": pct, "stroke_len": float(length), "stroke_offset": float(offset)}
            )
            offset -= length

    range_query = f"start={rng.start.isoformat()}&end={rng.end.isoformat()}"
    return get_templates(request).TemplateResponse(
        request=request,
        name="pages/dashboard.html",
        context={
            "active_page": "dashboard",
            "greeting": greeting(),
            "summary": summary,
            "recent_transactions": recent_txs,
            "upcoming_bills": upcoming_bills,
            "period": rng,
            "period_options": DATE_RANGES,
            "range_query": range_query,
            "compare_label": COMPARE_LABELS[rng.key],
            "period_phrase": PERIOD_PHRASES[rng.key],
            "dashboard_categories": donut,
            "spending_total": total_spending,
            # For the transaction detail modal
            "categories": [c for c in all_categories if not c.is_hidden],
            "accounts": accounts,
            "account_names": {a.id: a.name for a in accounts},
        },
    )
