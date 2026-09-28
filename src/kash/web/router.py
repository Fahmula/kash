from functools import lru_cache
from typing import Annotated, cast
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, Response
from fastapi.templating import Jinja2Templates

from kash.config import get_settings
from kash.domain.models import BillFrequency, CandidateStatus
from kash.domain.protocols import DataProvider
from kash.services import DEMO_USER_ID, DemoDataProvider

router = APIRouter()


@lru_cache
def get_data_provider() -> DataProvider:
    """Return configured data provider (DemoDataProvider or DatabaseDataProvider)."""
    settings = get_settings()
    if settings.data_provider == "demo":
        return DemoDataProvider()
    # In Phase 3, this will return DatabaseDataProvider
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
