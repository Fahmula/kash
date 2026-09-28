"""Dashboard screen."""

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from kash.domain.models import AccountType
from kash.web.deps import OWNER_USER_ID, Provider, get_templates, month_window

router = APIRouter()

DONUT_CIRCUMFERENCE = Decimal("238.76")  # 2 * pi * r for the r=38 SVG ring
DONUT_MAX_SLICES = 6


def greeting(now: datetime | None = None) -> str:
    hour = (now or datetime.now()).hour
    if hour < 12:
        return "Good morning"
    if hour < 18:
        return "Good afternoon"
    return "Good evening"


@router.get("/", response_class=HTMLResponse)
@router.get("/dashboard", response_class=HTMLResponse)
async def dashboard(request: Request, provider: Provider) -> HTMLResponse:
    """Main personal finance dashboard."""
    user_id = OWNER_USER_ID
    month = month_window(None, date.today())

    summary = await provider.dashboard.get_summary(user_id)
    recent_txs = await provider.transactions.list_transactions(user_id, limit=5)
    upcoming_bills = await provider.bills.list_upcoming_occurrences(user_id, days_ahead=7)

    # Spending by category for this month (donut chart)
    month_txs = await provider.transactions.list_transactions(
        user_id, start_date=month.start, end_date=month.end, limit=10_000
    )
    categories = {c.id: c for c in await provider.categories.list_categories(user_id)}
    accounts = await provider.accounts.list_accounts(user_id)
    spending_account_ids = {
        a.id for a in accounts if a.is_active and a.account_type != AccountType.INVESTMENT
    }

    spending: dict[str, dict[str, Any]] = {}
    for tx in month_txs:
        if tx.amount >= 0 or tx.is_transfer or tx.is_ignored:
            continue
        if tx.account_id not in spending_account_ids:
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

    return get_templates(request).TemplateResponse(
        request=request,
        name="pages/dashboard.html",
        context={
            "active_page": "dashboard",
            "greeting": greeting(),
            "summary": summary,
            "recent_transactions": recent_txs,
            "upcoming_bills": upcoming_bills,
            "date_range_label": (
                f"{month.start.strftime('%b %d, %Y')} - {month.end.strftime('%b %d, %Y')}"
            ),
            "dashboard_categories": donut,
            "spending_total": total_spending,
        },
    )
