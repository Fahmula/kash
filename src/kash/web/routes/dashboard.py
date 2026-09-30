"""Dashboard screen."""

from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from kash.domain.models import AccountType
from kash.services.bills.service import refresh_bills
from kash.services.ledger import counts_as_cash_flow, income_category_ids, spending_by_category
from kash.services.reports import balance_series, line_chart, record_snapshots
from kash.web.deps import (
    OWNER_USER_ID,
    Provider,
    dashboard_range,
    get_templates,
    rule_choices,
    transfer_category_ids,
)
from kash.web.routes.bills import UPCOMING_DAYS
from kash.web.routes.transactions import UNCATEGORIZED

router = APIRouter()

DONUT_CIRCUMFERENCE = Decimal("238.76")  # 2 * pi * r for the r=38 SVG ring
DONUT_MAX_SLICES = 6
RECENT_COUNT = 5
BANKING_TYPES = (AccountType.CHECKING, AccountType.SAVINGS, AccountType.CASH)
HISTORY_LIMIT = 20_000


def greeting(now: datetime | None = None) -> str:
    hour = (now or datetime.now()).hour
    if hour < 12:
        return "Good morning"
    if hour < 18:
        return "Good afternoon"
    return "Good evening"


def donut_slices(spending: list[dict[str, Any]], total: Decimal) -> list[dict[str, Any]]:
    """Ring slices, largest first: the top categories plus one "Other" slice, so
    the ring is always complete. Lengths come from exact shares (not rounded %)."""
    if total <= 0:
        return []
    ranked = sorted(spending, key=lambda s: s["total"], reverse=True)
    top = ranked if len(ranked) <= DONUT_MAX_SLICES else ranked[: DONUT_MAX_SLICES - 1]
    rest = ranked[len(top) :]
    if rest:
        top = [
            *top,
            {
                "name": f"Other ({len(rest)})",
                "color": "#cbd5e1",
                "category_id": None,
                "total": sum((r["total"] for r in rest), Decimal("0")),
                "other": True,
            },
        ]
    slices, offset = [], Decimal("0")
    for slot in top:
        share = slot["total"] / total
        length = share * DONUT_CIRCUMFERENCE
        slices.append(
            {
                **slot,
                "pct": int((share * 100).quantize(Decimal("1"))),
                "stroke_len": float(length.quantize(Decimal("0.01"))),
                "stroke_offset": float(offset.quantize(Decimal("0.01"))),
            }
        )
        offset -= length
    return slices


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
    # Same refresh and window as the Bills page, so both list the same due dates
    await refresh_bills(provider, user_id, date.today())
    upcoming_bills = await provider.bills.list_upcoming_occurrences(
        user_id, days_ahead=UPCOMING_DAYS
    )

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
                "category_id": cat_id,
                "total": total,
            }
        )

    # Transactions this month that count as income/spending but have no category
    needs_category = [
        t for t in period_txs if t.category_id is None and counts_as_cash_flow(t, transfer_cats)
    ]
    uncategorized_deposits = sum(1 for t in needs_category if t.amount > 0)

    total_spending = sum((s["total"] for s in spending), Decimal("0"))
    donut = donut_slices(spending, total_spending)

    # Months with any data, newest first (for the month dropdown), always incl. this month
    history = await provider.transactions.list_transactions(user_id, limit=HISTORY_LIMIT)
    months = sorted(
        {t.date.replace(day=1) for t in history if t.account_id in spending_account_ids}
        | {date.today().replace(day=1), rng.month.start},
        reverse=True,
    )
    periods = [(m.strftime("%Y-%m"), m.strftime("%b %Y")) for m in months]

    # Banking balance each day of the month, from the end of the month before
    # (the "↑ $342.17 (2.8%) this month" line and trend on the balance card).
    today = date.today()
    baseline = rng.month.start - timedelta(days=1)
    last_day = min(rng.month.end, today)
    trend = balance_series(
        [a for a in accounts if a.is_active and a.account_type in BANKING_TYPES],
        [t for t in history if t.date > baseline],
        await provider.accounts.list_balance_snapshots(user_id),
        [baseline + timedelta(days=i) for i in range((last_day - baseline).days + 1)],
        today,
    )
    balance_change = trend[-1][1] - trend[0][1] if len(trend) > 1 else None
    start_balance = trend[0][1] if trend else Decimal("0")
    balance_change_pct = (
        balance_change / abs(start_balance) * 100
        if balance_change is not None and start_balance
        else None
    )

    return get_templates(request).TemplateResponse(
        request=request,
        name="pages/dashboard.html",
        context={
            "active_page": "dashboard",
            "greeting": greeting(),
            "summary": summary,
            "recent_transactions": recent_txs,
            "upcoming_bills": upcoming_bills,
            "upcoming_days": UPCOMING_DAYS,
            # Today's balance, or the month-end balance when looking at a past month
            "banking_balance": trend[-1][1] if trend else summary.total_banking_balance,
            "balance_as_of": trend[-1][0] if trend else today,
            "balance_change": balance_change,
            "balance_change_pct": balance_change_pct,
            "balance_chart": line_chart(trend),
            "range": rng,
            "month": rng.month,
            "available_periods": periods,
            "range_query": f"start={rng.start.isoformat()}&end={rng.end.isoformat()}",
            "compare_label": rng.compare_label,
            "period_phrase": "this month" if rng.is_current else f"in {rng.month.label}",
            "uncategorized_count": len(needs_category),
            "uncategorized_deposits": uncategorized_deposits,
            "dashboard_categories": donut,
            "donut_circumference": float(DONUT_CIRCUMFERENCE),
            "uncategorized_value": UNCATEGORIZED,
            "spending_total": total_spending,
            # For the transaction detail modal
            "categories": [c for c in all_categories if not c.is_hidden],
            "accounts": accounts,
            "account_names": {a.id: a.name for a in accounts},
            "rule_choices": await rule_choices(provider, all_categories),
        },
    )
