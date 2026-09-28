from datetime import date, datetime, timedelta
from decimal import Decimal
from functools import lru_cache
from typing import Annotated, cast
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates

from kash.config import get_settings
from kash.domain.models import (
    Account,
    AccountType,
    Bill,
    BillFrequency,
    CandidateStatus,
    Goal,
    Transaction,
    TransactionType,
)
from kash.domain.protocols import DataProvider
from kash.services import DEMO_USER_ID, DemoDataProvider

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

    summary = await provider.dashboard.get_summary(user_id)
    recent_txs = await provider.transactions.list_transactions(user_id, limit=5)
    upcoming_bills = await provider.bills.list_upcoming_occurrences(user_id, days_ahead=7)

    return templates.TemplateResponse(
        request=request,
        name="pages/dashboard.html",
        context={
            "active_page": "dashboard",
            "summary": summary,
            "recent_transactions": recent_txs,
            "upcoming_bills": upcoming_bills,
        },
    )


@router.get("/accounts", response_class=HTMLResponse)
async def accounts(
    request: Request,
    provider: Annotated[DataProvider, Depends(get_data_provider)],
) -> HTMLResponse:
    """Render accounts screen."""
    templates = get_templates(request)
    user_id = DEMO_USER_ID

    account_list = await provider.accounts.list_accounts(user_id)
    recent_txs = await provider.transactions.list_transactions(user_id, limit=5)
    total_balance = sum(acc.current_balance for acc in account_list)

    return templates.TemplateResponse(
        request=request,
        name="pages/accounts.html",
        context={
            "active_page": "accounts",
            "accounts": account_list,
            "total_balance": total_balance,
            "recent_transactions": recent_txs,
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
) -> HTMLResponse:
    """Render monthly budget envelope and category progress."""
    templates = get_templates(request)
    user_id = DEMO_USER_ID

    summary = await provider.dashboard.get_summary(user_id)
    category_progress = await provider.budgets.get_budget_progress(user_id, "2025-04")

    return templates.TemplateResponse(
        request=request,
        name="pages/budget.html",
        context={
            "active_page": "budget",
            "category_progress": category_progress,
            "total_budgeted": summary.budget_total_budgeted,
            "total_spent": summary.budget_total_spent,
            "available_funds": summary.available_funds,
            "budget_pct_used": summary.budget_pct_used,
        },
    )


@router.post("/budget/set", response_class=HTMLResponse)
async def set_budget(
    provider: Annotated[DataProvider, Depends(get_data_provider)],
    category_id: Annotated[UUID, Form()],
    amount: Annotated[Decimal, Form()],
) -> Response:
    """Set or update category budget limit."""
    await provider.budgets.set_category_budget(
        user_id=DEMO_USER_ID,
        category_id=category_id,
        period="2025-04",
        amount=amount,
    )
    return RedirectResponse(url="/budget", status_code=303)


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
) -> HTMLResponse:
    """Search, filter, and inspect financial transactions."""
    templates = get_templates(request)
    user_id = DEMO_USER_ID

    acc_uuid = UUID(account_id) if account_id else None
    cat_uuid = UUID(category_id) if category_id else None

    tx_list = await provider.transactions.list_transactions(
        user_id,
        account_id=acc_uuid,
        category_id=cat_uuid,
        search=search,
        limit=100,
    )
    all_accounts = await provider.accounts.list_accounts(user_id)
    all_categories = await provider.categories.list_categories(user_id)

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
        },
    )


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
    all_cats = await provider.categories.list_categories(user_id)

    return templates.TemplateResponse(
        request=request,
        name="pages/categories.html",
        context={
            "active_page": "categories",
            "groups": groups,
            "categories": all_cats,
        },
    )


@router.get("/rules", response_class=HTMLResponse)
async def rules(
    request: Request,
    provider: Annotated[DataProvider, Depends(get_data_provider)],
) -> HTMLResponse:
    """Manage categorization rules."""
    templates = get_templates(request)
    user_id = DEMO_USER_ID

    rules_list = await provider.rules.list_rules(user_id)

    return templates.TemplateResponse(
        request=request,
        name="pages/rules.html",
        context={
            "active_page": "rules",
            "rules": rules_list,
        },
    )


@router.get("/reports", response_class=HTMLResponse)
async def reports(
    request: Request,
    provider: Annotated[DataProvider, Depends(get_data_provider)],
) -> HTMLResponse:
    """Financial reports and insights."""
    templates = get_templates(request)
    user_id = DEMO_USER_ID

    summary = await provider.dashboard.get_summary(user_id)

    return templates.TemplateResponse(
        request=request,
        name="pages/reports.html",
        context={
            "active_page": "reports",
            "summary": summary,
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
