"""Bills: upcoming due dates, recurring bills, and detected-bill review."""

from datetime import date, timedelta
from decimal import Decimal
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from kash.domain.models import Bill, BillFrequency, BillStatus, CandidateStatus
from kash.web.deps import OWNER_USER_ID, Provider, get_templates, redirect_to

router = APIRouter()

UPCOMING_DAYS = 14


@router.get("/bills", response_class=HTMLResponse)
async def bills(request: Request, provider: Provider) -> HTMLResponse:
    """Upcoming bills, all recurring bills, and bill-detection candidates."""
    user_id = OWNER_USER_ID
    upcoming = await provider.bills.list_upcoming_occurrences(user_id, days_ahead=UPCOMING_DAYS)
    active_bills = sorted(
        await provider.bills.list_bills(user_id, status=BillStatus.ACTIVE),
        key=lambda b: b.next_due_date,
    )
    candidates = await provider.bills.list_detection_candidates(
        user_id, CandidateStatus.PENDING_REVIEW
    )
    categories = {c.id: c for c in await provider.categories.list_categories(user_id)}

    return get_templates(request).TemplateResponse(
        request=request,
        name="pages/bills.html",
        context={
            "active_page": "bills",
            "upcoming_bills": upcoming,
            "upcoming_days": UPCOMING_DAYS,
            "recurring_bills": active_bills,
            "candidates": candidates,
            "category_map": categories,
            "total_upcoming": sum((occ.expected_amount for _, occ in upcoming), Decimal("0")),
        },
    )


@router.post("/bills/candidates/{candidate_id}/accept", response_class=HTMLResponse)
async def accept_bill_candidate(candidate_id: UUID, provider: Provider) -> HTMLResponse:
    """Mark a detected bill as accepted (HTMX)."""
    await provider.bills.update_candidate_status(candidate_id, CandidateStatus.ACCEPTED)
    return HTMLResponse(
        '<div class="alert alert-success text-xs py-2 rounded-xl">Bill accepted</div>'
    )


@router.post("/bills/candidates/{candidate_id}/dismiss", response_class=HTMLResponse)
async def dismiss_bill_candidate(candidate_id: UUID, provider: Provider) -> HTMLResponse:
    """Dismiss a detected bill (HTMX)."""
    await provider.bills.update_candidate_status(candidate_id, CandidateStatus.DISMISSED)
    return HTMLResponse("")


@router.post("/bills/new")
async def create_bill(
    provider: Provider,
    name: Annotated[str, Form()],
    expected_amount: Annotated[Decimal, Form()],
    frequency: Annotated[str, Form()] = "monthly",
    next_due_date: Annotated[str, Form()] = "",
) -> RedirectResponse:
    """Add a bill manually."""
    try:
        parsed_frequency = BillFrequency(frequency.strip().lower())
    except ValueError:
        return redirect_to("/bills", error="Unknown bill frequency.")
    try:
        due = date.fromisoformat(next_due_date) if next_due_date else None
    except ValueError:
        due = None
    due = due or date.today() + timedelta(days=14)

    await provider.bills.create_bill(
        Bill(
            id=uuid4(),
            user_id=OWNER_USER_ID,
            name=name.strip(),
            merchant_name=name.strip(),
            expected_amount=abs(expected_amount),
            frequency=parsed_frequency,
            due_day=due.day,
            next_due_date=due,
        )
    )
    return redirect_to("/bills")
