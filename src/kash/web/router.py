import json
from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal
from functools import lru_cache
from typing import Annotated, Any, cast
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates

from kash.config import get_settings
from kash.domain.models import (
    Account,
    AccountType,
    BankConnection,
    BankConnectionStatus,
    Bill,
    BillFrequency,
    CandidateStatus,
    Category,
    CategoryBudgetProgress,
    CategoryGroup,
    Goal,
    Rule,
    RuleAction,
    RuleCondition,
    Transaction,
    TransactionType,
)
from kash.domain.protocols import DataProvider
from kash.services import DEMO_USER_ID, DemoDataProvider
from kash.services.bank import (
    BankProviderError,
    BankSyncService,
    MockBankProvider,
    SimpleFINProvider,
)
from kash.services.rules import preview_rule
from kash.services.security import encrypt_credentials

router = APIRouter()


@lru_cache
def get_data_provider() -> DataProvider:
    """Return configured data provider (DemoDataProvider or DatabaseDataProvider)."""
    settings = get_settings()
    if settings.data_provider == "database":
        from kash.db.repositories.provider import DatabaseDataProvider

        return DatabaseDataProvider()
    return DemoDataProvider()


def get_templates(request: Request) -> Jinja2Templates:
    """Helper to access Jinja2 templates from FastAPI app state."""
    return cast(Jinja2Templates, request.app.state.templates)


@router.get("/", response_class=HTMLResponse)
@router.get("/dashboard", response_class=HTMLResponse)
async def dashboard(
    request: Request,
    provider: Annotated[DataProvider, Depends(get_data_provider)],
) -> HTMLResponse:
    """Render main personal finance dashboard."""
    templates = get_templates(request)
    user_id = DEMO_USER_ID

    today = date.today()
    start_month = today.replace(day=1)
    if today.month == 12:
        next_m = today.replace(year=today.year + 1, month=1, day=1)
    else:
        next_m = today.replace(month=today.month + 1, day=1)
    end_month = next_m - timedelta(days=1)
    date_range_label = f"{start_month.strftime('%b %d, %Y')} - {end_month.strftime('%b %d, %Y')}"

    summary = await provider.dashboard.get_summary(user_id)
    recent_txs = await provider.transactions.list_transactions(user_id, limit=5)
    upcoming_bills = await provider.bills.list_upcoming_occurrences(user_id, days_ahead=7)

    # Current month category spending breakdown for dashboard donut chart
    current_month_str = today.strftime("%Y-%m")
    all_tx = await provider.transactions.list_transactions(user_id, limit=1000)
    all_cats = await provider.categories.list_categories(user_id)
    cat_map = {c.id: c for c in all_cats}
    all_accs = await provider.accounts.list_accounts(user_id)
    active_acc_ids = {
        a.id for a in all_accs if a.is_active and a.account_type != AccountType.INVESTMENT
    }

    spending_by_cat: dict[str, dict[str, Any]] = {}
    for t in all_tx:
        if (
            t.amount < 0
            and not t.is_transfer
            and not t.is_ignored
            and t.account_id in active_acc_ids
            and t.date.strftime("%Y-%m") == current_month_str
        ):
            c = cat_map.get(t.category_id)
            c_name = c.name if c else "Uncategorized"
            c_color = c.color if c else "#94a3b8"
            if c_name not in spending_by_cat:
                spending_by_cat[c_name] = {
                    "name": c_name,
                    "color": c_color,
                    "total": Decimal("0.00"),
                }
            spending_by_cat[c_name]["total"] += abs(t.amount)

    total_cat_spending = sum((d["total"] for d in spending_by_cat.values()), Decimal("0.00"))
    dashboard_categories: list[dict[str, Any]] = []

    accum_offset = Decimal("0.0")
    circumference = Decimal("238.76")

    if total_cat_spending > 0:
        top_cats = sorted(spending_by_cat.values(), key=lambda x: x["total"], reverse=True)[:6]
        for d in top_cats:
            pct = int((d["total"] / total_cat_spending * 100).quantize(Decimal("1")))
            stroke_len = (Decimal(pct) / Decimal("100") * circumference).quantize(Decimal("0.1"))
            dashboard_categories.append(
                {
                    **d,
                    "pct": pct,
                    "stroke_len": float(stroke_len),
                    "stroke_offset": float(accum_offset),
                }
            )
            accum_offset -= stroke_len
    else:
        default_slices = [
            {"name": "Housing", "color": "#059669", "pct": 40},
            {"name": "Food & Dining", "color": "#f59e0b", "pct": 14},
            {"name": "Transportation", "color": "#0d9488", "pct": 10},
            {"name": "Entertainment", "color": "#e11d48", "pct": 8},
            {"name": "Shopping", "color": "#9333ea", "pct": 6},
            {"name": "Other", "color": "#3b82f6", "pct": 22},
        ]
        for s in default_slices:
            stroke_len = (Decimal(s["pct"]) / Decimal("100") * circumference).quantize(
                Decimal("0.1")
            )
            dashboard_categories.append(
                {
                    **s,
                    "stroke_len": float(stroke_len),
                    "stroke_offset": float(accum_offset),
                }
            )
            accum_offset -= stroke_len

    return templates.TemplateResponse(
        request=request,
        name="pages/dashboard.html",
        context={
            "active_page": "dashboard",
            "summary": summary,
            "recent_transactions": recent_txs,
            "upcoming_bills": upcoming_bills,
            "date_range_label": date_range_label,
            "dashboard_categories": dashboard_categories,
        },
    )


@router.get("/accounts", response_class=HTMLResponse)
async def accounts(
    request: Request,
    provider: Annotated[DataProvider, Depends(get_data_provider)],
) -> HTMLResponse:
    """Render accounts screen with Net Worth, Assets breakdown, and connections."""
    templates = get_templates(request)
    user_id = DEMO_USER_ID

    account_list = await provider.accounts.list_accounts(user_id, include_inactive=True)
    conns = await provider.bank_connections.list_connections(user_id)

    # Financial metrics
    banking_types = (AccountType.CHECKING, AccountType.SAVINGS, AccountType.CASH)
    banking_accounts = [acc for acc in account_list if acc.account_type in banking_types]
    investment_accounts = [
        acc for acc in account_list if acc.account_type == AccountType.INVESTMENT
    ]
    liability_types = (AccountType.CREDIT_CARD, AccountType.LOAN)
    liability_accounts = [acc for acc in account_list if acc.account_type in liability_types]

    total_banking = sum(
        (acc.current_balance for acc in banking_accounts if acc.is_active), Decimal("0.00")
    )
    total_investments = sum(
        (acc.current_balance for acc in investment_accounts if acc.is_active), Decimal("0.00")
    )
    total_liabilities = sum(
        (abs(acc.current_balance) for acc in liability_accounts if acc.is_active), Decimal("0.00")
    )
    total_net_worth = (total_banking + total_investments) - total_liabilities

    return templates.TemplateResponse(
        request=request,
        name="pages/accounts.html",
        context={
            "active_page": "accounts",
            "accounts": account_list,
            "banking_accounts": banking_accounts,
            "investment_accounts": investment_accounts,
            "liability_accounts": liability_accounts,
            "total_net_worth": total_net_worth,
            "total_banking": total_banking,
            "total_investments": total_investments,
            "total_liabilities": total_liabilities,
            "connections": conns,
        },
    )


@router.get("/bills", response_class=HTMLResponse)
async def bills(
    request: Request,
    provider: Annotated[DataProvider, Depends(get_data_provider)],
) -> HTMLResponse:
    """Render bills screen with upcoming countdowns and detection banner."""
    templates = get_templates(request)
    user_id = DEMO_USER_ID

    upcoming_bills = await provider.bills.list_upcoming_occurrences(user_id, days_ahead=14)
    all_bills = await provider.bills.list_bills(user_id)
    recurring_subs = [
        b
        for b in all_bills
        if b.name in ("Netflix", "Spotify") or b.frequency == BillFrequency.MONTHLY
    ]
    candidates = await provider.bills.list_detection_candidates(
        user_id, CandidateStatus.PENDING_REVIEW
    )

    total_upcoming = sum(bill.expected_amount for bill, _ in upcoming_bills)

    return templates.TemplateResponse(
        request=request,
        name="pages/bills.html",
        context={
            "active_page": "bills",
            "upcoming_bills": upcoming_bills,
            "recurring_subscriptions": recurring_subs,
            "candidates": candidates,
            "total_upcoming": total_upcoming,
        },
    )


@router.post("/bills/candidates/{candidate_id}/accept", response_class=HTMLResponse)
async def accept_bill_candidate(
    candidate_id: UUID,
    provider: Annotated[DataProvider, Depends(get_data_provider)],
) -> Response:
    """Accept auto-detected bill candidate via HTMX."""
    await provider.bills.update_candidate_status(candidate_id, CandidateStatus.ACCEPTED)
    msg = '<div class="alert alert-success text-xs py-2 rounded-xl">✓ Bill accepted & added</div>'
    return HTMLResponse(content=msg)


@router.post("/bills/candidates/{candidate_id}/dismiss", response_class=HTMLResponse)
async def dismiss_bill_candidate(
    candidate_id: UUID,
    provider: Annotated[DataProvider, Depends(get_data_provider)],
) -> Response:
    """Dismiss auto-detected bill candidate via HTMX."""
    await provider.bills.update_candidate_status(candidate_id, CandidateStatus.DISMISSED)
    return HTMLResponse(content="")


@router.get("/budget", response_class=HTMLResponse)
async def budget(
    request: Request,
    provider: Annotated[DataProvider, Depends(get_data_provider)],
    month: str | None = None,
) -> HTMLResponse:
    """Render monthly budget envelope and category progress."""
    templates = get_templates(request)
    user_id = DEMO_USER_ID

    today = date.today()
    period = month or today.strftime("%Y-%m")
    try:
        dt = datetime.strptime(period, "%Y-%m")
        period_label = dt.strftime("%B %Y")
        prev_month = (dt.replace(day=1) - timedelta(days=1)).strftime("%Y-%m")
        if dt.month == 12:
            next_month = dt.replace(year=dt.year + 1, month=1).strftime("%Y-%m")
        else:
            next_month = dt.replace(month=dt.month + 1).strftime("%Y-%m")
    except Exception:
        period = today.strftime("%Y-%m")
        period_label = today.strftime("%B %Y")
        prev_month = period
        next_month = period

    summary = await provider.dashboard.get_summary(user_id)
    category_progress = await provider.budgets.get_budget_progress(user_id, period)

    # If no explicit budget set for this period, generate dynamic progress
    # from transactions and active categories
    if not category_progress:
        categories = await provider.categories.list_categories(user_id)
        expense_cats = [
            c
            for c in categories
            if not c.is_transfer
            and not c.is_hidden
            and c.name not in ("Salary & Income", "Other Income", "Investments & Dividends")
        ]

        all_tx = await provider.transactions.list_transactions(user_id, limit=2000)
        spending_by_cat: dict[UUID, Decimal] = defaultdict(Decimal)
        for t in all_tx:
            if (
                t.amount < 0
                and not t.is_transfer
                and not t.is_ignored
                and t.date.strftime("%Y-%m") == period
            ):
                if t.category_id:
                    spending_by_cat[t.category_id] += abs(t.amount)

        category_progress = []
        for c in expense_cats:
            spent = spending_by_cat.get(c.id, Decimal("0.00"))
            if spent > 0:
                category_progress.append(
                    CategoryBudgetProgress(
                        category_id=c.id,
                        category_name=c.name,
                        category_icon=c.icon,
                        category_color=c.color,
                        budgeted=Decimal("0.00"),
                        spent=spent,
                        remaining=-spent,
                        pct_used=Decimal("100.0"),
                    )
                )

    total_spent = sum((p.spent for p in category_progress), Decimal("0.00"))
    total_budgeted = sum((p.budgeted for p in category_progress), Decimal("0.00"))
    budget_pct_used = (
        int((total_spent / total_budgeted * 100).quantize(Decimal("1")))
        if total_budgeted > 0
        else (100 if total_spent > 0 else 0)
    )
    available = (
        max(Decimal("0.00"), total_budgeted - total_spent)
        if total_budgeted > 0
        else summary.available_funds
    )

    all_categories = await provider.categories.list_categories(user_id)

    return templates.TemplateResponse(
        request=request,
        name="pages/budget.html",
        context={
            "active_page": "budget",
            "period": period,
            "period_label": period_label,
            "prev_month": prev_month,
            "next_month": next_month,
            "category_progress": category_progress,
            "total_budgeted": (
                total_budgeted if total_budgeted > 0 else summary.budget_total_budgeted
            ),
            "total_spent": total_spent if total_spent > 0 else summary.budget_total_spent,
            "available_funds": available,
            "budget_pct_used": budget_pct_used if total_budgeted > 0 else summary.budget_pct_used,
            "categories": all_categories,
        },
    )


@router.post("/budget/set", response_class=HTMLResponse)
async def set_budget(
    provider: Annotated[DataProvider, Depends(get_data_provider)],
    category_id: Annotated[UUID, Form()],
    amount: Annotated[Decimal, Form()],
    period: Annotated[str, Form()] = "",
) -> Response:
    """Set or update category budget limit."""
    today = date.today()
    p = period.strip() or today.strftime("%Y-%m")
    await provider.budgets.set_category_budget(
        user_id=DEMO_USER_ID,
        category_id=category_id,
        period=p,
        amount=amount,
    )
    if hasattr(provider, "save_state"):
        provider.save_state()
    redirect_url = f"/budget?month={p}" if period.strip() else "/budget"
    return RedirectResponse(url=redirect_url, status_code=303)


@router.get("/goals", response_class=HTMLResponse)
async def goals(
    request: Request,
    provider: Annotated[DataProvider, Depends(get_data_provider)],
) -> HTMLResponse:
    """Render financial savings goals tracking screen."""
    templates = get_templates(request)
    user_id = DEMO_USER_ID

    goals_list = await provider.goals.list_goals(user_id)
    total_saved = sum(g.current_amount for g in goals_list)
    total_target = sum(g.target_amount for g in goals_list)
    overall_pct = (
        int((total_saved / total_target * 100).quantize(Decimal("1"))) if total_target > 0 else 0
    )

    return templates.TemplateResponse(
        request=request,
        name="pages/goals.html",
        context={
            "active_page": "goals",
            "goals": goals_list,
            "total_saved": total_saved,
            "total_target": total_target,
            "overall_pct": overall_pct,
        },
    )


@router.post("/goals/new", response_class=HTMLResponse)
async def create_goal(
    provider: Annotated[DataProvider, Depends(get_data_provider)],
    name: Annotated[str, Form()],
    target_amount: Annotated[Decimal, Form()],
    current_amount: Annotated[Decimal, Form()] = Decimal("0.00"),
    target_date: Annotated[str | None, Form()] = None,
    notes: Annotated[str | None, Form()] = None,
) -> Response:
    """Create a new savings goal."""
    parsed_date = datetime.strptime(target_date, "%Y-%m-%d").date() if target_date else None
    new_goal = Goal(
        id=uuid4(),
        user_id=DEMO_USER_ID,
        name=name,
        target_amount=target_amount,
        current_amount=current_amount,
        target_date=parsed_date,
        notes=notes,
    )
    await provider.goals.create_goal(new_goal)
    return RedirectResponse(url="/goals", status_code=303)


@router.get("/transactions", response_class=HTMLResponse)
async def transactions(
    request: Request,
    provider: Annotated[DataProvider, Depends(get_data_provider)],
    search: str | None = None,
    account_id: str | None = None,
    category_id: str | None = None,
    type: str | None = None,
    month: str | None = None,
    account_type: str | None = None,
) -> HTMLResponse:
    """Search, filter, and inspect financial transactions."""
    templates = get_templates(request)
    user_id = DEMO_USER_ID

    acc_uuid = UUID(account_id) if account_id else None
    cat_uuid = UUID(category_id) if category_id else None

    # Date range filtering if month specified
    start_date = None
    end_date = None
    if month == "current":
        today = date.today()
        start_date = today.replace(day=1)
    elif month and len(month) == 7:  # YYYY-MM
        try:
            year, m = map(int, month.split("-"))
            start_date = date(year, m, 1)
            if m == 12:
                end_date = date(year + 1, 1, 1) - timedelta(days=1)
            else:
                end_date = date(year, m + 1, 1) - timedelta(days=1)
        except Exception:
            pass

    tx_list = await provider.transactions.list_transactions(
        user_id,
        account_id=acc_uuid,
        category_id=cat_uuid,
        start_date=start_date,
        end_date=end_date,
        search=search,
        limit=500,
    )
    all_accounts = await provider.accounts.list_accounts(user_id, include_inactive=True)
    all_categories = await provider.categories.list_categories(user_id)

    # Active accounts map
    active_account_map = {acc.id: acc for acc in all_accounts if acc.is_active}

    # Filter out inactive account transactions
    tx_list = [tx for tx in tx_list if tx.account_id in active_account_map]

    # Filter by account_type if requested (e.g. 'banking' excludes investment accounts)
    if account_type == "banking":
        banking_types = (AccountType.CHECKING, AccountType.SAVINGS, AccountType.CASH)
        tx_list = [
            tx
            for tx in tx_list
            if active_account_map.get(tx.account_id)
            and active_account_map[tx.account_id].account_type in banking_types
        ]

    # Filter by type (income vs expense)
    filter_label = None
    if type == "income":
        tx_list = [
            tx for tx in tx_list if tx.amount > 0 and not tx.is_transfer and not tx.is_ignored
        ]
        filter_label = (
            f"Monthly Income ({len(tx_list)} transactions)"
            if month == "current"
            else f"Income ({len(tx_list)} transactions)"
        )
    elif type == "expense":
        tx_list = [
            tx for tx in tx_list if tx.amount < 0 and not tx.is_transfer and not tx.is_ignored
        ]
        filter_label = (
            f"Monthly Expenses ({len(tx_list)} transactions)"
            if month == "current"
            else f"Expenses ({len(tx_list)} transactions)"
        )
    elif month == "current":
        filter_label = f"Current Month ({len(tx_list)} transactions)"

    # If requested by HTMX search/filter, return only the partial table
    if request.headers.get("hx-request") and request.headers.get("hx-target") != "body":
        return templates.TemplateResponse(
            request=request,
            name="components/tx_table.html",
            context={
                "transactions": tx_list,
                "accounts": all_accounts,
                "categories": all_categories,
            },
        )

    return templates.TemplateResponse(
        request=request,
        name="pages/transactions.html",
        context={
            "active_page": "transactions",
            "transactions": tx_list,
            "accounts": all_accounts,
            "categories": all_categories,
            "search_query": search,
            "selected_account_id": account_id,
            "selected_category_id": category_id,
            "filter_label": filter_label,
            "current_type": type,
            "current_month": month,
            "current_account_type": account_type,
        },
    )


@router.post("/transactions/{transaction_id}/category")
async def update_transaction_category(
    transaction_id: UUID,
    provider: Annotated[DataProvider, Depends(get_data_provider)],
    category_id: Annotated[UUID, Form()],
) -> Response:
    """Manually update category for a specific transaction."""
    tx = await provider.transactions.get_transaction(transaction_id)
    if tx:
        tx.category_id = category_id
        await provider.transactions.update_transaction(tx)
        if hasattr(provider, "save_state"):
            provider.save_state()
    return RedirectResponse(url="/transactions", status_code=303)


@router.post("/transactions/{transaction_id}/create-rule")
async def create_rule_from_transaction(
    request: Request,
    transaction_id: UUID,
    provider: Annotated[DataProvider, Depends(get_data_provider)],
    name: Annotated[str, Form()],
    field: Annotated[str, Form()] = "description",
    op: Annotated[str, Form()] = "contains",
    value: Annotated[str, Form()] = "",
    category_id: Annotated[UUID, Form()] = None,
    apply_to_existing: Annotated[str, Form()] = "false",
) -> Response:
    """Create a categorization rule from a transaction and optionally apply to ledger."""
    user_id = DEMO_USER_ID
    actions = [RuleAction(op="set_category", value=str(category_id))]
    rule = Rule(
        id=uuid4(),
        user_id=user_id,
        name=name.strip() or f"Rule for {value}",
        priority=20,
        is_active=True,
        rule_type="categorization",
        conditions_op="and",
        conditions=[RuleCondition(field=field, op=op, value=value.strip())],
        actions=actions,
    )
    await provider.rules.create_rule(rule)
    if apply_to_existing in ("true", "1", "on"):
        await provider.rules.apply_all_rules(user_id)
    if hasattr(provider, "save_state"):
        provider.save_state()
    return RedirectResponse(url="/transactions", status_code=303)


@router.post("/transactions/new", response_class=HTMLResponse)
async def create_transaction(
    request: Request,
    provider: Annotated[DataProvider, Depends(get_data_provider)],
    date: Annotated[str, Form()],
    description: Annotated[str, Form()],
    amount: Annotated[Decimal, Form()],
    account_id: Annotated[UUID, Form()],
    category_id: Annotated[UUID, Form()],
) -> Response:
    """Create a new manual transaction."""
    parsed_date = datetime.strptime(date, "%Y-%m-%d").date()
    tx_type = TransactionType.DEBIT if amount < 0 else TransactionType.CREDIT

    new_tx = Transaction(
        id=uuid4(),
        user_id=DEMO_USER_ID,
        account_id=account_id,
        category_id=category_id,
        date=parsed_date,
        amount=amount,
        type=tx_type,
        clean_description=description,
        original_description=description,
    )
    await provider.transactions.create_transaction(new_tx)

    if request.headers.get("hx-request"):
        templates = get_templates(request)
        tx_list = await provider.transactions.list_transactions(DEMO_USER_ID, limit=100)
        all_accounts = await provider.accounts.list_accounts(DEMO_USER_ID)
        all_categories = await provider.categories.list_categories(DEMO_USER_ID)
        return templates.TemplateResponse(
            request=request,
            name="components/tx_table.html",
            context={
                "transactions": tx_list,
                "accounts": all_accounts,
                "categories": all_categories,
            },
        )

    return RedirectResponse(url="/transactions", status_code=303)


@router.post("/accounts/new", response_class=HTMLResponse)
async def create_account(
    provider: Annotated[DataProvider, Depends(get_data_provider)],
    name: Annotated[str, Form()],
    account_type: Annotated[str, Form()],
    starting_balance: Annotated[Decimal, Form()] = Decimal("0.00"),
) -> Response:
    """Create a new account."""
    new_acc = Account(
        id=uuid4(),
        user_id=DEMO_USER_ID,
        name=name,
        account_type=AccountType(account_type.lower()),
        current_balance=starting_balance,
    )
    await provider.accounts.create_account(new_acc)
    if hasattr(provider, "save_state"):
        provider.save_state()
    return RedirectResponse(url="/accounts", status_code=303)


@router.post("/accounts/{account_id}/toggle-sync")
async def toggle_account_sync(
    account_id: UUID,
    provider: Annotated[DataProvider, Depends(get_data_provider)],
) -> RedirectResponse:
    """Toggle sync / active status for an account (allows disabling unwanted accounts from sync)."""
    acc = await provider.accounts.get_account(account_id)
    if acc:
        acc.is_active = not acc.is_active
        await provider.accounts.update_account(acc)
        # When an account is disabled from sync, remove all related transactions
        if not acc.is_active:
            if hasattr(provider.transactions, "delete_by_account"):
                await provider.transactions.delete_by_account(account_id)
        if hasattr(provider, "save_state"):
            provider.save_state()
    return RedirectResponse(url="/accounts", status_code=303)


@router.post("/accounts/{account_id}/update")
async def update_account_endpoint(
    account_id: UUID,
    provider: Annotated[DataProvider, Depends(get_data_provider)],
    name: Annotated[str, Form()],
    account_type: Annotated[str, Form()],
) -> RedirectResponse:
    """Update account name and classification type."""
    acc = await provider.accounts.get_account(account_id)
    if acc:
        acc.name = name.strip()
        acc.account_type = AccountType(account_type.lower())
        await provider.accounts.update_account(acc)
        if hasattr(provider, "save_state"):
            provider.save_state()
    return RedirectResponse(url="/accounts", status_code=303)


@router.post("/accounts/{account_id}/delete")
async def delete_account_endpoint(
    account_id: UUID,
    provider: Annotated[DataProvider, Depends(get_data_provider)],
) -> RedirectResponse:
    """Delete an account."""
    await provider.accounts.delete_account(account_id)
    if hasattr(provider, "save_state"):
        provider.save_state()
    return RedirectResponse(url="/accounts", status_code=303)


@router.post("/bills/new", response_class=HTMLResponse)
async def create_bill(
    provider: Annotated[DataProvider, Depends(get_data_provider)],
    name: Annotated[str, Form()],
    expected_amount: Annotated[Decimal, Form()],
    frequency: Annotated[str, Form()] = "monthly",
) -> Response:
    """Create a new recurring bill."""
    today = date.today()
    new_bill = Bill(
        id=uuid4(),
        user_id=DEMO_USER_ID,
        name=name,
        merchant_name=name,
        expected_amount=expected_amount,
        frequency=BillFrequency(frequency.lower()),
        due_day=today.day,
        next_due_date=today + timedelta(days=14),
    )
    await provider.bills.create_bill(new_bill)
    return RedirectResponse(url="/bills", status_code=303)


@router.get("/more", response_class=HTMLResponse)
async def more(request: Request) -> HTMLResponse:
    """Mobile navigation hub."""
    templates = get_templates(request)
    return templates.TemplateResponse(
        request=request,
        name="pages/more.html",
        context={"active_page": "more"},
    )


@router.get("/categories", response_class=HTMLResponse)
async def categories(
    request: Request,
    provider: Annotated[DataProvider, Depends(get_data_provider)],
) -> HTMLResponse:
    """Manage categories and groups."""
    templates = get_templates(request)
    user_id = DEMO_USER_ID

    groups = await provider.categories.list_groups(user_id)
    all_cats = await provider.categories.list_categories(user_id, include_hidden=True)

    return templates.TemplateResponse(
        request=request,
        name="pages/categories.html",
        context={
            "active_page": "categories",
            "groups": groups,
            "categories": all_cats,
        },
    )


@router.post("/categories/new", response_class=HTMLResponse)
async def create_category(
    request: Request,
    provider: Annotated[DataProvider, Depends(get_data_provider)],
    name: Annotated[str, Form()],
    group_id: Annotated[UUID, Form()],
    icon: Annotated[str, Form()] = "tag",
    color: Annotated[str, Form()] = "#64748b",
) -> Response:
    """Create a new category."""
    user_id = DEMO_USER_ID
    new_cat = Category(
        id=uuid4(),
        user_id=user_id,
        group_id=group_id,
        name=name.strip(),
        icon=icon.strip() or "tag",
        color=color.strip() or "#64748b",
    )
    await provider.categories.create_category(new_cat)
    return RedirectResponse(url="/categories", status_code=303)


@router.post("/categories/groups/new", response_class=HTMLResponse)
async def create_category_group(
    request: Request,
    provider: Annotated[DataProvider, Depends(get_data_provider)],
    name: Annotated[str, Form()],
    icon: Annotated[str, Form()] = "folder",
    color: Annotated[str, Form()] = "#64748b",
) -> Response:
    """Create a new category group."""
    user_id = DEMO_USER_ID
    groups = await provider.categories.list_groups(user_id)
    next_sort = max([g.sort_order for g in groups] or [0]) + 1
    new_group = CategoryGroup(
        id=uuid4(),
        user_id=user_id,
        name=name.strip(),
        icon=icon.strip() or "folder",
        color=color.strip() or "#64748b",
        sort_order=next_sort,
    )
    await provider.categories.create_group(new_group)
    return RedirectResponse(url="/categories", status_code=303)


@router.post("/categories/{cat_id}/update", response_class=HTMLResponse)
async def update_category_endpoint(
    request: Request,
    cat_id: UUID,
    provider: Annotated[DataProvider, Depends(get_data_provider)],
) -> Response:
    """Update existing category details."""
    cat = await provider.categories.get_category(cat_id)
    if not cat:
        return RedirectResponse(url="/categories", status_code=303)

    form = await request.form()
    cat.name = str(form.get("name") or cat.name).strip()
    cat.icon = str(form.get("icon") or cat.icon).strip()
    cat.color = str(form.get("color") or cat.color).strip()
    if form.get("group_id"):
        try:
            cat.group_id = UUID(str(form.get("group_id")))
        except ValueError:
            pass
    cat.is_transfer = bool(form.get("is_transfer"))
    cat.is_hidden = bool(form.get("is_hidden"))

    await provider.categories.update_category(cat)
    return RedirectResponse(url="/categories", status_code=303)


@router.post("/categories/{cat_id}/hide", response_class=HTMLResponse)
async def toggle_hide_category(
    request: Request,
    cat_id: UUID,
    provider: Annotated[DataProvider, Depends(get_data_provider)],
) -> Response:
    """Toggle visibility (hidden/visible) of a category."""
    cat = await provider.categories.get_category(cat_id)
    if cat:
        cat.is_hidden = not cat.is_hidden
        await provider.categories.update_category(cat)
    return RedirectResponse(url="/categories", status_code=303)


@router.get("/rules", response_class=HTMLResponse)
async def rules(
    request: Request,
    provider: Annotated[DataProvider, Depends(get_data_provider)],
    cat_id: str | None = None,
    status: str | None = None,
    action: str | None = None,
    sort: str = "priority",
    q: str | None = None,
) -> HTMLResponse:
    """Manage categorization rules, transfer matching rules, and recurring matching rules."""
    templates = get_templates(request)
    user_id = DEMO_USER_ID

    all_rules = await provider.rules.list_rules(user_id)
    all_cats = await provider.categories.list_categories(user_id)
    all_accounts = await provider.accounts.list_accounts(user_id)

    cat_rules = [
        r for r in all_rules if getattr(r, "rule_type", "categorization") == "categorization"
    ]
    transfer_rules = [
        r for r in all_rules if getattr(r, "rule_type", "categorization") == "transfer"
    ]
    recurring_rules = [
        r for r in all_rules if getattr(r, "rule_type", "categorization") == "recurring"
    ]

    # Filter categorization rules
    if q:
        q_clean = q.lower().strip()
        cat_rules = [
            r
            for r in cat_rules
            if q_clean in r.name.lower()
            or any(
                q_clean
                in str(
                    c.get("value", "") if isinstance(c, dict) else getattr(c, "value", "")
                ).lower()
                for c in r.conditions
            )
        ]

    if status == "active":
        cat_rules = [r for r in cat_rules if r.is_active]
    elif status == "inactive":
        cat_rules = [r for r in cat_rules if not r.is_active]

    if cat_id and cat_id != "all":
        cat_rules = [
            r
            for r in cat_rules
            if any(
                str(getattr(a, "value", "") if hasattr(a, "value") else a.get("value", ""))
                == cat_id
                for a in r.actions
            )
        ]

    if action and action != "all":
        cat_rules = [
            r
            for r in cat_rules
            if any(
                str(getattr(a, "op", "") if hasattr(a, "op") else a.get("op", "")) == action
                for a in r.actions
            )
        ]

    # Sort categorization rules
    if sort == "name":
        cat_rules.sort(key=lambda r: r.name.lower())
    elif sort == "category":
        cat_map = {str(c.id): c.name for c in all_cats}
        cat_rules.sort(
            key=lambda r: cat_map.get(
                str(
                    r.actions[0].value
                    if hasattr(r.actions[0], "value")
                    else r.actions[0].get("value")
                )
                if r.actions
                else "",
                "",
            ).lower()
        )
    else:
        cat_rules.sort(key=lambda r: (r.priority, r.id))

    transfer_rules.sort(key=lambda r: (r.priority, r.id))
    recurring_rules.sort(key=lambda r: (r.priority, r.id))

    return templates.TemplateResponse(
        request=request,
        name="pages/rules.html",
        context={
            "active_page": "rules",
            "categorization_rules": cat_rules,
            "transfer_rules": transfer_rules,
            "recurring_rules": recurring_rules,
            "rules": all_rules,
            "categories": all_cats,
            "accounts": all_accounts,
            "current_sort": sort,
            "current_status": status or "all",
            "current_cat_id": cat_id or "all",
            "current_action": action or "all",
            "current_q": q or "",
        },
    )


@router.post("/rules/preview", response_class=HTMLResponse)
async def live_preview_rule(
    request: Request,
    provider: Annotated[DataProvider, Depends(get_data_provider)],
) -> HTMLResponse:
    """Live preview of rule matching and actions against existing transactions."""
    templates = get_templates(request)
    user_id = DEMO_USER_ID

    form = await request.form()
    conditions_op = str(form.get("conditions_op") or "and")
    fields = form.getlist("field[]") or [str(form.get("field") or "description")]
    ops = form.getlist("op[]") or [str(form.get("op") or "contains")]
    vals = form.getlist("val[]") or [str(form.get("val") or "")]

    conditions = []
    for f, o, v in zip(fields, ops, vals, strict=False):
        if str(v).strip():
            conditions.append({"field": f, "op": o, "value": v})

    action_ops = form.getlist("action_op[]") or [str(form.get("action_op") or "set_category")]
    action_vals = form.getlist("action_val[]") or [str(form.get("action_val") or "")]

    actions = []
    for ao, av in zip(action_ops, action_vals, strict=False):
        if str(av).strip():
            actions.append({"op": ao, "value": av})

    transactions = await provider.transactions.list_transactions(user_id, limit=200)
    all_categories = await provider.categories.list_categories(user_id)

    res = preview_rule(
        transactions=transactions,
        categories=all_categories,
        conditions_op=conditions_op,
        conditions=conditions,
        actions=actions,
        is_active=True,
        apply_to_existing=True,
        overwrite_existing_categories=bool(form.get("overwrite_existing")),
        limit=20,
    )

    return templates.TemplateResponse(
        request=request,
        name="components/rule_preview.html",
        context={"result": res},
    )


@router.post("/rules/new", response_class=HTMLResponse)
async def create_rule(
    request: Request,
    provider: Annotated[DataProvider, Depends(get_data_provider)],
) -> Response:
    """Create a new categorization rule and optionally apply to existing ledger."""
    user_id = DEMO_USER_ID
    form = await request.form()

    name = str(form.get("name") or "New Rule").strip()
    priority = int(form.get("priority") or 10)
    conditions_op = str(form.get("conditions_op") or "and")

    fields = form.getlist("field[]") or [str(form.get("field") or "description")]
    ops = form.getlist("op[]") or [str(form.get("op") or "contains")]
    vals = form.getlist("val[]") or [str(form.get("val") or "")]

    conditions = []
    for f, o, v in zip(fields, ops, vals, strict=False):
        if str(v).strip():
            conditions.append(RuleCondition(field=f, op=o, value=v))

    action_ops = form.getlist("action_op[]") or [str(form.get("action_op") or "set_category")]
    action_vals = form.getlist("action_val[]") or [str(form.get("action_val") or "")]

    actions = []
    for ao, av in zip(action_ops, action_vals, strict=False):
        if str(av).strip():
            actions.append(RuleAction(op=ao, value=av))

    if not conditions:
        return RedirectResponse(url="/rules", status_code=303)

    new_rule = Rule(
        id=uuid4(),
        user_id=user_id,
        name=name,
        priority=priority,
        is_active=True,
        rule_type="categorization",
        action_mode="links",
        conditions_op=conditions_op if conditions_op in ("and", "or") else "and",
        conditions=conditions,
        actions=actions,
    )
    await provider.rules.create_rule(new_rule)

    if form.get("apply_to_existing"):
        await provider.rules.apply_all_rules(user_id)

    return RedirectResponse(url="/rules", status_code=303)


@router.post("/rules/matching/new", response_class=HTMLResponse)
async def create_matching_rule(
    request: Request,
    provider: Annotated[DataProvider, Depends(get_data_provider)],
) -> Response:
    """Create a new Transfer or Recurring matching rule."""
    user_id = DEMO_USER_ID
    form = await request.form()

    rule_type = str(form.get("rule_type") or "transfer")
    name = str(form.get("name") or "New Matching Rule").strip()
    action_mode = str(form.get("action_mode") or "links")

    different_accounts = bool(form.get("different_accounts") or rule_type == "transfer")
    desc_names_account = bool(form.get("desc_names_account"))
    closest_date_wins = bool(form.get("closest_date_wins"))
    unique_candidate = bool(form.get("unique_candidate"))
    amount_match_mode = str(form.get("amount_match_mode") or "exact")

    try:
        days_early = int(form.get("days_early") or (2 if rule_type == "transfer" else 3))
    except (ValueError, TypeError):
        days_early = 2

    try:
        days_late = int(form.get("days_late") or (2 if rule_type == "transfer" else 5))
    except (ValueError, TypeError):
        days_late = 2

    desc_sim = str(form.get("description_similarity") or "off")
    account_types = form.getlist("account_types[]")

    existing = await provider.rules.list_rules(user_id, rule_type=rule_type)
    next_p = max([r.priority for r in existing] or [0]) + 1

    config = {
        "direction": str(form.get("direction") or "either"),
        "currencies": [
            c.strip() for c in str(form.get("currencies") or "").split(",") if c.strip()
        ],
        "different_accounts": different_accounts,
        "description_names_other_account": desc_names_account,
        "closest_date_wins": closest_date_wins,
        "unique_candidate": unique_candidate,
        "amount_match_mode": amount_match_mode,
        "days_early": days_early,
        "days_late": days_late,
        "description_similarity": desc_sim,
        "account_types": account_types,
    }

    new_rule = Rule(
        id=uuid4(),
        user_id=user_id,
        name=name,
        priority=next_p,
        is_active=True,
        rule_type=rule_type,
        action_mode=action_mode,
        config=config,
    )
    await provider.rules.create_rule(new_rule)
    return RedirectResponse(url="/rules", status_code=303)


@router.post("/rules/{rule_id}/update", response_class=HTMLResponse)
async def update_rule_endpoint(
    request: Request,
    rule_id: UUID,
    provider: Annotated[DataProvider, Depends(get_data_provider)],
) -> Response:
    """Update an existing categorization rule."""
    user_id = DEMO_USER_ID
    rule = await provider.rules.get_rule(rule_id)
    if not rule:
        return RedirectResponse(url="/rules", status_code=303)

    form = await request.form()
    rule.name = str(form.get("name") or rule.name).strip()
    try:
        rule.priority = int(form.get("priority") or rule.priority)
    except (ValueError, TypeError):
        pass

    conditions_op = str(form.get("conditions_op") or rule.conditions_op)
    if conditions_op in ("and", "or"):
        rule.conditions_op = conditions_op

    fields = form.getlist("field[]") or [str(form.get("field") or "description")]
    ops = form.getlist("op[]") or [str(form.get("op") or "contains")]
    vals = form.getlist("val[]") or [str(form.get("val") or "")]

    conditions = []
    for f, o, v in zip(fields, ops, vals, strict=False):
        if str(v).strip():
            conditions.append(RuleCondition(field=f, op=o, value=v))
    if conditions:
        rule.conditions = conditions

    action_ops = form.getlist("action_op[]") or [str(form.get("action_op") or "set_category")]
    action_vals = form.getlist("action_val[]") or [str(form.get("action_val") or "")]

    actions = []
    for ao, av in zip(action_ops, action_vals, strict=False):
        if str(av).strip():
            actions.append(RuleAction(op=ao, value=av))
    if actions:
        rule.actions = actions

    await provider.rules.update_rule(rule)

    if form.get("apply_to_existing"):
        await provider.rules.apply_all_rules(user_id)

    return RedirectResponse(url="/rules", status_code=303)


@router.post("/rules/{rule_id}/matching/update", response_class=HTMLResponse)
async def update_matching_rule_endpoint(
    request: Request,
    rule_id: UUID,
    provider: Annotated[DataProvider, Depends(get_data_provider)],
) -> Response:
    """Update an existing transfer or recurring matching rule."""
    rule = await provider.rules.get_rule(rule_id)
    if not rule:
        return RedirectResponse(url="/rules", status_code=303)

    form = await request.form()
    rule.name = str(form.get("name") or rule.name).strip()
    rule.action_mode = str(form.get("action_mode") or rule.action_mode)

    try:
        days_early = int(form.get("days_early") or rule.config.get("days_early", 2))
    except (ValueError, TypeError):
        days_early = 2

    try:
        days_late = int(form.get("days_late") or rule.config.get("days_late", 2))
    except (ValueError, TypeError):
        days_late = 2

    config = dict(rule.config)
    config.update(
        {
            "direction": str(form.get("direction") or config.get("direction", "either")),
            "amount_match_mode": str(
                form.get("amount_match_mode") or config.get("amount_match_mode", "exact")
            ),
            "days_early": days_early,
            "days_late": days_late,
            "text_must_contain": str(form.get("text_must_contain") or "").strip(),
            "description_names_other_account": bool(form.get("desc_names_account")),
            "closest_date_wins": bool(form.get("closest_date_wins")),
            "unique_candidate": bool(form.get("unique_candidate")),
        }
    )
    rule.config = config

    await provider.rules.update_rule(rule)
    return RedirectResponse(url="/rules", status_code=303)


@router.post("/rules/{rule_id}/reorder", response_class=HTMLResponse)
async def reorder_rule(
    request: Request,
    rule_id: UUID,
    provider: Annotated[DataProvider, Depends(get_data_provider)],
) -> Response:
    """Move a rule up or down within its section."""
    user_id = DEMO_USER_ID
    form = await request.form()
    direction = str(form.get("direction") or "up")

    rule = await provider.rules.get_rule(rule_id)
    if not rule:
        return RedirectResponse(url="/rules", status_code=303)

    section_rules = await provider.rules.list_rules(user_id, rule_type=rule.rule_type)
    section_rules.sort(key=lambda r: (r.priority, r.id))

    idx = next((i for i, r in enumerate(section_rules) if r.id == rule.id), -1)
    if idx != -1:
        target_idx = idx - 1 if direction == "up" else idx + 1
        if 0 <= target_idx < len(section_rules):
            other = section_rules[target_idx]
            rule.priority, other.priority = other.priority, rule.priority
            await provider.rules.update_rule(rule)
            await provider.rules.update_rule(other)

    return RedirectResponse(url="/rules", status_code=303)


@router.get("/rules/export")
async def export_rules(
    provider: Annotated[DataProvider, Depends(get_data_provider)],
) -> Response:
    """Export all user rules as a JSON file."""
    user_id = DEMO_USER_ID
    rules_list = await provider.rules.list_rules(user_id)
    data = [r.model_dump(mode="json") for r in rules_list]
    return Response(
        content=json.dumps(data, indent=2),
        media_type="application/json",
        headers={"Content-Disposition": 'attachment; filename="kash_rules.json"'},
    )


@router.post("/rules/reset-defaults", response_class=HTMLResponse)
async def reset_rules_to_defaults(
    request: Request,
    provider: Annotated[DataProvider, Depends(get_data_provider)],
) -> Response:
    """Reset rules to default curated presets and reapply."""
    user_id = DEMO_USER_ID
    await provider.rules.apply_all_rules(user_id)
    return RedirectResponse(url="/rules", status_code=303)


@router.post("/rules/{rule_id}/toggle", response_class=HTMLResponse)
async def toggle_rule_status(
    request: Request,
    rule_id: UUID,
    provider: Annotated[DataProvider, Depends(get_data_provider)],
) -> Response:
    """Toggle rule between active and paused status."""
    rule = await provider.rules.get_rule(rule_id)
    if rule:
        rule.is_active = not rule.is_active
        await provider.rules.update_rule(rule)
    return RedirectResponse(url="/rules", status_code=303)


@router.post("/rules/{rule_id}/delete", response_class=HTMLResponse)
async def delete_rule(
    request: Request,
    rule_id: UUID,
    provider: Annotated[DataProvider, Depends(get_data_provider)],
) -> Response:
    """Delete a rule."""
    await provider.rules.delete_rule(rule_id)
    if request.headers.get("hx-request"):
        return Response(content="", status_code=200)
    return RedirectResponse(url="/rules", status_code=303)


@router.post("/rules/apply-all", response_class=HTMLResponse)
async def run_all_rules(
    request: Request,
    provider: Annotated[DataProvider, Depends(get_data_provider)],
) -> Response:
    """Manually trigger application of all active rules across existing transactions."""
    user_id = DEMO_USER_ID
    changed = await provider.rules.apply_all_rules(user_id)
    if request.headers.get("hx-request"):
        alert_html = (
            '<div class="alert alert-success bg-emerald-500/10 text-emerald-700 '
            "text-xs py-2 px-3 border border-emerald-500/20 rounded-xl flex items-center "
            'justify-between">'
            f"<span>Successfully evaluated rules: <strong>{changed}</strong> "
            "transactions updated!</span>"
            "</div>"
        )
        return HTMLResponse(alert_html)
    return RedirectResponse(url="/rules", status_code=303)


@router.get("/reports", response_class=HTMLResponse)
async def reports(
    request: Request,
    provider: Annotated[DataProvider, Depends(get_data_provider)],
    period: str | None = None,
) -> HTMLResponse:
    """Financial reports and insights."""
    templates = get_templates(request)
    user_id = DEMO_USER_ID

    today = date.today()
    selected_period = period or today.strftime("%Y-%m")
    try:
        dt = datetime.strptime(selected_period, "%Y-%m")
        period_label = dt.strftime("%B %Y")
        prev_month = (dt.replace(day=1) - timedelta(days=1)).strftime("%Y-%m")
        if dt.month == 12:
            next_month = dt.replace(year=dt.year + 1, month=1).strftime("%Y-%m")
        else:
            next_month = dt.replace(month=dt.month + 1).strftime("%Y-%m")
    except Exception:
        selected_period = today.strftime("%Y-%m")
        period_label = today.strftime("%B %Y")
        prev_month = selected_period
        next_month = selected_period

    summary = await provider.dashboard.get_summary(user_id)
    all_categories = await provider.categories.list_categories(user_id)
    cat_map = {c.id: c for c in all_categories}

    # Fetch transactions and group by category
    all_tx = await provider.transactions.list_transactions(user_id, limit=2000)
    all_accounts = await provider.accounts.list_accounts(user_id)
    active_acc_ids = {
        a.id for a in all_accounts if a.is_active and a.account_type != AccountType.INVESTMENT
    }

    # Available periods from active ledger
    unique_periods = sorted(
        {t.date.strftime("%Y-%m") for t in all_tx if t.date and t.account_id in active_acc_ids},
        reverse=True,
    )
    if not unique_periods:
        unique_periods = [today.strftime("%Y-%m")]

    # Filter transactions for this period
    period_txs = [
        t
        for t in all_tx
        if t.account_id in active_acc_ids
        and not t.is_transfer
        and not t.is_ignored
        and t.date.strftime("%Y-%m") == selected_period
    ]

    total_income = sum((t.amount for t in period_txs if t.amount > 0), Decimal("0.00"))
    total_expenses = sum((abs(t.amount) for t in period_txs if t.amount < 0), Decimal("0.00"))
    net_surplus = total_income - total_expenses
    has_data = total_income > 0 or total_expenses > 0
    display_income = total_income if has_data else summary.monthly_income
    display_expenses = total_expenses if has_data else summary.monthly_expenses
    display_surplus = net_surplus if has_data else summary.monthly_surplus

    savings_rate = (
        int(((display_income - display_expenses) / display_income * 100).quantize(Decimal("1")))
        if display_income > 0
        else 0
    )

    # Group expenses by category
    cat_spending_raw: dict[str, dict[str, Any]] = {}
    cat_income_raw: dict[str, dict[str, Any]] = {}
    for t in period_txs:
        if t.amount < 0:
            c = cat_map.get(t.category_id)
            c_name = c.name if c else "Uncategorized"
            c_color = c.color if c else "#94a3b8"
            c_icon = c.icon if c else "tag"
            if c_name not in cat_spending_raw:
                cat_spending_raw[c_name] = {
                    "id": str(c.id) if c else "",
                    "name": c_name,
                    "color": c_color,
                    "icon": c_icon,
                    "total": Decimal("0.00"),
                }
            cat_spending_raw[c_name]["total"] += abs(t.amount)
        elif t.amount > 0:
            c = cat_map.get(t.category_id)
            c_name = c.name if c else "Other Income"
            c_color = c.color if c else "#10b981"
            c_icon = c.icon if c else "wallet"
            if c_name not in cat_income_raw:
                cat_income_raw[c_name] = {
                    "id": str(c.id) if c else "",
                    "name": c_name,
                    "color": c_color,
                    "icon": c_icon,
                    "total": Decimal("0.00"),
                }
            cat_income_raw[c_name]["total"] += t.amount

    category_spending = []
    for c_data in sorted(cat_spending_raw.values(), key=lambda x: x["total"], reverse=True):
        pct = (
            int((c_data["total"] / display_expenses * 100).quantize(Decimal("1")))
            if display_expenses > 0
            else 0
        )
        category_spending.append({**c_data, "pct": pct})

    category_income = []
    for c_data in sorted(cat_income_raw.values(), key=lambda x: x["total"], reverse=True):
        pct = (
            int((c_data["total"] / display_income * 100).quantize(Decimal("1")))
            if display_income > 0
            else 0
        )
        category_income.append({**c_data, "pct": pct})

    return templates.TemplateResponse(
        request=request,
        name="pages/reports.html",
        context={
            "active_page": "reports",
            "summary": summary,
            "period": selected_period,
            "period_label": period_label,
            "prev_month": prev_month,
            "next_month": next_month,
            "available_periods": unique_periods,
            "category_spending": category_spending,
            "category_income": category_income,
            "total_income": display_income,
            "total_expenses": display_expenses,
            "net_surplus": display_surplus,
            "savings_rate": savings_rate,
        },
    )


@router.get("/settings", response_class=HTMLResponse)
async def settings(request: Request) -> HTMLResponse:
    """Application preferences and connections."""
    templates = get_templates(request)
    return templates.TemplateResponse(
        request=request,
        name="pages/settings.html",
        context={"active_page": "settings"},
    )


@router.get("/connections", response_class=HTMLResponse)
async def connections_page(
    request: Request,
    provider: Annotated[DataProvider, Depends(get_data_provider)],
) -> HTMLResponse:
    """Bank connections management page."""
    templates = get_templates(request)
    conns = await provider.bank_connections.list_connections(DEMO_USER_ID)
    accounts = await provider.accounts.list_accounts(DEMO_USER_ID)

    return templates.TemplateResponse(
        request=request,
        name="pages/connections.html",
        context={
            "active_page": "connections",
            "connections": conns,
            "accounts": accounts,
        },
    )


@router.post("/connections/create")
async def create_connection(
    request: Request,
    provider: Annotated[DataProvider, Depends(get_data_provider)],
    token: Annotated[str, Form()] = "",
    provider_type: Annotated[str, Form()] = "auto",
    redirect_url: Annotated[str, Form()] = "/connections",
) -> RedirectResponse:
    """Exchange setup token, store encrypted credentials, and trigger initial sync."""
    target_url = redirect_url.strip() or "/connections"
    sep = "&" if "?" in target_url else "?"
    token_clean = token.strip()
    if not token_clean:
        return RedirectResponse(
            url=f"{target_url}{sep}error=Token+cannot+be+empty", status_code=303
        )

    # Determine provider
    is_mock = provider_type == "mock" or token_clean.lower().startswith("mock_")
    provider_name = "mock" if is_mock else "simplefin"
    bank_provider = MockBankProvider() if is_mock else SimpleFINProvider()

    try:
        institution_name, credentials = await bank_provider.exchange_token(token_clean)
        encrypted_creds = encrypt_credentials(credentials)

        connection = BankConnection(
            id=uuid4(),
            user_id=DEMO_USER_ID,
            provider_name=provider_name,
            institution_name=institution_name,
            encrypted_credentials=encrypted_creds,
            status=BankConnectionStatus.ACTIVE,
        )

        saved_conn = await provider.bank_connections.create_connection(connection)

        # Trigger initial sync
        sync_service = BankSyncService(provider)
        sync_result = await sync_service.sync_connection(saved_conn.id, DEMO_USER_ID)

        # Automatically clear pre-seeded demo accounts when a real bank provider is connected
        if provider_name != "mock" and hasattr(provider, "clear_demo_data"):
            provider.clear_demo_data()

        if hasattr(provider, "save_state"):
            provider.save_state()

        if sync_result.errors:
            err_msg = "; ".join(sync_result.errors)
            return RedirectResponse(url=f"{target_url}{sep}error={err_msg}", status_code=303)

        return RedirectResponse(url=f"{target_url}{sep}synced=1", status_code=303)

    except BankProviderError as e:
        return RedirectResponse(url=f"{target_url}{sep}error={str(e)}", status_code=303)
    except Exception as e:
        return RedirectResponse(
            url=f"{target_url}{sep}error=Connection+failed:+{str(e)}", status_code=303
        )


@router.post("/demo/clear")
async def clear_demo_endpoint(
    provider: Annotated[DataProvider, Depends(get_data_provider)],
) -> RedirectResponse:
    """Clear pre-seeded demo data leaving only real linked accounts and transactions."""
    if hasattr(provider, "clear_demo_data"):
        provider.clear_demo_data()
    return RedirectResponse(url="/accounts", status_code=303)


@router.post("/connections/{connection_id}/sync")
async def sync_connection_endpoint(
    connection_id: UUID,
    provider: Annotated[DataProvider, Depends(get_data_provider)],
    redirect_url: Annotated[str, Form()] = "/connections",
) -> RedirectResponse:
    """Manually trigger synchronization for a specific bank connection."""
    target_url = redirect_url.strip() or "/connections"
    sep = "&" if "?" in target_url else "?"
    sync_service = BankSyncService(provider)
    result = await sync_service.sync_connection(connection_id, DEMO_USER_ID)

    if result.errors:
        err_msg = "; ".join(result.errors)
        return RedirectResponse(url=f"{target_url}{sep}error={err_msg}", status_code=303)

    return RedirectResponse(url=f"{target_url}{sep}synced=1", status_code=303)


@router.post("/connections/{connection_id}/delete")
async def delete_connection_endpoint(
    connection_id: UUID,
    provider: Annotated[DataProvider, Depends(get_data_provider)],
) -> RedirectResponse:
    """Delete a bank connection and preserve transaction history."""
    await provider.bank_connections.delete_connection(connection_id)
    if hasattr(provider, "save_state"):
        provider.save_state()
    return RedirectResponse(url="/connections", status_code=303)
