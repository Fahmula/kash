"""Receivables: what customers owe a business, the deposits Kash thinks paid them, and
paying, undoing and voiding by hand (ADR-024, docs/BUSINESS_PROFILE.md section 5)."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Annotated
from urllib.parse import urlencode, urlsplit
from uuid import UUID

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from kash.domain.models import (
    Account,
    MatchStatus,
    PaidBy,
    Profile,
    Receivable,
    ReceivableMatch,
    ReceivableStatus,
    Transaction,
    VoidReason,
)
from kash.services import formatting
from kash.services import receivables as rs
from kash.services.profiles import is_business
from kash.web.deps import Provider, ShownProfile, get_templates, redirect_to

router = APIRouter()

PAGE = "/receivables"
SHOWN_SETTLED = 50  # paid and void ones listed without a search
LIKELY_SHOWN = 5
VOID_REASONS = {
    VoidReason.CANCELLED: "Cancelled",
    VoidReason.PAID_ELSEWHERE: "Paid some other way",
    VoidReason.WRITTEN_OFF: "Written off (won't be paid)",
}
PAID_BY = {
    PaidBy.AUTO: "matched automatically",
    PaidBy.CONFIRMED: "matched by you",
    PaidBy.MANUAL: "marked paid by hand",
}
NAME_LENGTH, REFERENCE_LENGTH, URL_LENGTH, HINT_LENGTH = 255, 100, 2048, 255


def _money(value: str) -> Decimal | None:
    try:
        amount = Decimal(value.strip().replace(",", "").replace("$", ""))
    except (InvalidOperation, ValueError, AttributeError):
        return None
    return amount.quantize(Decimal("0.01")) if amount.is_finite() and amount > 0 else None


def _date(value: str | None) -> date | None:
    try:
        return date.fromisoformat(value) if value else None
    except ValueError:
        return None


def _uuid(value: str | None) -> UUID | None:
    try:
        return UUID(value) if value else None
    except ValueError:
        return None


def _web_link(value: str) -> str | None:
    """Only http(s) links, so a saved link can't run script when clicked."""
    value = value.strip()
    parts = urlsplit(value)
    return value if parts.scheme in ("http", "https") and parts.netloc else None


def _ago(today: date, day: date) -> str:
    days = (today - day).days
    return f"{days} day{'s' if days != 1 else ''}"


@dataclass
class Review:
    match: ReceivableMatch
    tx: Transaction
    account: str
    receivables: list[Receivable]

    @property
    def total(self) -> Decimal:
        return sum((r.amount for r in self.receivables), Decimal("0"))


def _books(profile: Profile | None) -> Profile | None:
    return profile if is_business(profile) else None


@router.get(PAGE, response_class=HTMLResponse, response_model=None)
async def receivables_page(
    request: Request, provider: Provider, profile: ShownProfile, q: str | None = None
) -> HTMLResponse | RedirectResponse:
    """Needs review, then open (overdue first), then paid and void (collapsed)."""
    if not is_business(profile) or profile is None:
        return RedirectResponse("/", status_code=303)
    books = await rs.load_books(provider, profile)
    today = date.today()
    accounts: dict[UUID, Account] = books.accounts
    by_id = {r.id: r for r in books.receivables}
    deposits = {t.id: t for t in books.deposits}

    review: list[Review] = []
    for m in books.matches:
        if m.status != MatchStatus.SUGGESTED:
            continue
        tx = deposits.get(m.transaction_id) or await provider.transactions.get_transaction(
            m.transaction_id
        )
        members = [by_id[i] for i in m.receivable_ids if i in by_id]
        if tx is None or not members:
            continue
        account = accounts.get(tx.account_id)
        review.append(Review(m, tx, account.name if account else "", members))
    review.sort(key=lambda item: (-item.match.score, item.tx.date))

    open_list = sorted(
        (r for r in books.receivables if r.status == ReceivableStatus.OPEN),
        key=lambda r: (not rs.overdue(r, today), r.due_on, r.created_at or today),
    )
    unpaid = [r for r in books.receivables if r.is_unpaid]
    needle = (q or "").strip().lower()

    def found(r: Receivable) -> bool:
        return not needle or needle in f"{r.customer_name} {r.reference or ''}".lower()

    paid = sorted(
        (r for r in books.receivables if r.status == ReceivableStatus.PAID and found(r)),
        key=lambda r: (r.paid_on or today, r.updated_at or today),
        reverse=True,
    )
    void = sorted(
        (r for r in books.receivables if r.status == ReceivableStatus.VOID and found(r)),
        key=lambda r: r.voided_at or r.updated_at or today,
        reverse=True,
    )
    shown = None if needle else SHOWN_SETTLED
    return get_templates(request).TemplateResponse(
        request=request,
        name="pages/receivables.html",
        context={
            "active_page": "receivables",
            "profile": profile,
            "today": today,
            "review": review,
            "open_list": open_list,
            "paid": paid[:shown],
            "paid_count": len(paid),
            "void": void[:shown],
            "void_count": len(void),
            "q": q or "",
            "open_total": sum((r.amount for r in unpaid), Decimal("0")),
            "overdue_total": sum((r.amount for r in unpaid if rs.overdue(r, today)), Decimal("0")),
            "overdue_count": sum(1 for r in unpaid if rs.overdue(r, today)),
            "likely": {r.id: rs.likely_in(books, r, LIKELY_SHOWN) for r in open_list},
            "accounts": accounts,
            "app_names": {
                a.id: a.name for a in await provider.api_clients.list_clients(profile.id)
            },
            "void_reasons": VOID_REASONS,
            "paid_by": PAID_BY,
            "ago": lambda day: _ago(today, day),
            "is_overdue": lambda r: rs.overdue(r, today),
        },
    )


@dataclass
class _Fields:
    customer_name: str
    amount: Decimal
    issued_on: date
    due_on: date
    expected_on: date | None
    reference: str | None
    source_url: str | None
    payer_hints: list[str]
    notes: str | None


def _fields(
    customer_name: str,
    amount: str,
    issued_on: str,
    due_on: str,
    expected_on: str,
    reference: str,
    source_url: str,
    payer_hint: str,
    notes: str,
) -> _Fields | str:
    """The form's values, or what's wrong with them."""
    name = customer_name.strip()
    if not name or len(name) > NAME_LENGTH:
        return "Enter the customer's name."
    value = _money(amount)
    if value is None:
        return "Enter the amount owed."
    issued = _date(issued_on) or date.today()
    due = _date(due_on)
    if due is None:
        return "Enter the due date."
    if due < issued:
        return "The due date can't be before the invoice date."
    link = None
    if source_url.strip():
        link = _web_link(source_url)
        if link is None or len(link) > URL_LENGTH:
            return "The link must start with http:// or https://."
    hint = payer_hint.strip()[:HINT_LENGTH]
    return _Fields(
        customer_name=name,
        amount=value,
        issued_on=issued,
        due_on=due,
        expected_on=_date(expected_on),
        reference=reference.strip()[:REFERENCE_LENGTH] or None,
        source_url=link,
        payer_hints=[hint] if hint else [],
        notes=notes.strip() or None,
    )


def _after(result: rs.MatchRun, done: str) -> str:
    extra = []
    if result.applied:
        extra.append(f"{result.applied} paid by a matching deposit")
    if result.suggested:
        extra.append(f"{result.suggested} to review")
    return f"{done} ({', '.join(extra)})." if extra else f"{done}."


@router.post(PAGE)
async def add_receivable(
    provider: Provider,
    profile: ShownProfile,
    customer_name: Annotated[str, Form()] = "",
    amount: Annotated[str, Form()] = "",
    issued_on: Annotated[str, Form()] = "",
    due_on: Annotated[str, Form()] = "",
    expected_on: Annotated[str, Form()] = "",
    reference: Annotated[str, Form()] = "",
    source_url: Annotated[str, Form()] = "",
    payer_hint: Annotated[str, Form()] = "",
    notes: Annotated[str, Form()] = "",
) -> RedirectResponse:
    """Add one by hand."""
    books = _books(profile)
    if books is None:
        return redirect_to("/")
    fields = _fields(
        customer_name,
        amount,
        issued_on,
        due_on,
        expected_on,
        reference,
        source_url,
        payer_hint,
        notes,
    )
    if isinstance(fields, str):
        return redirect_to(PAGE, error=fields)
    receivable = await provider.receivables.create_receivable(
        Receivable(user_id=books.id, **vars(fields))
    )
    result = await rs.run_matching(provider, books)
    what = receivable.reference or formatting.money(receivable.amount)
    return redirect_to(PAGE, notice=_after(result, f"Added {what} for {receivable.customer_name}"))


async def _mine(
    provider: Provider, profile: Profile | None, receivable_id: UUID
) -> Receivable | None:
    if not is_business(profile) or profile is None:
        return None
    found = await provider.receivables.get_receivable(receivable_id)
    return found if found is not None and found.user_id == profile.id else None


@router.post(PAGE + "/{receivable_id}/edit")
async def edit_receivable(
    receivable_id: UUID,
    provider: Provider,
    profile: ShownProfile,
    customer_name: Annotated[str, Form()] = "",
    amount: Annotated[str, Form()] = "",
    issued_on: Annotated[str, Form()] = "",
    due_on: Annotated[str, Form()] = "",
    expected_on: Annotated[str, Form()] = "",
    reference: Annotated[str, Form()] = "",
    source_url: Annotated[str, Form()] = "",
    payer_hint: Annotated[str, Form()] = "",
    notes: Annotated[str, Form()] = "",
) -> RedirectResponse:
    """Change one you added by hand that isn't paid or void (an app's own are the
    app's to change)."""
    receivable = await _mine(provider, profile, receivable_id)
    if receivable is None or profile is None:
        return redirect_to(PAGE, error="That receivable no longer exists.")
    if receivable.client_id is not None or not receivable.is_unpaid:
        return redirect_to(PAGE, error="Only an unpaid one you added here can be changed.")
    fields = _fields(
        customer_name,
        amount,
        issued_on,
        due_on,
        expected_on,
        reference,
        source_url,
        payer_hint,
        notes,
    )
    if isinstance(fields, str):
        return redirect_to(PAGE, error=fields)
    for name, value in vars(fields).items():
        setattr(receivable, name, value)
    await provider.receivables.update_receivable(receivable)
    result = await rs.run_matching(provider, profile)
    return redirect_to(PAGE, notice=_after(result, f"Saved {receivable.customer_name}"))


@router.post(PAGE + "/{receivable_id}/delete")
async def delete_receivable(
    receivable_id: UUID, provider: Provider, profile: ShownProfile
) -> RedirectResponse:
    """Delete one you added by hand by mistake (mark a paid one unpaid first)."""
    receivable = await _mine(provider, profile, receivable_id)
    if receivable is None or profile is None:
        return redirect_to(PAGE, error="That receivable no longer exists.")
    if receivable.client_id is not None or receivable.status == ReceivableStatus.PAID:
        return redirect_to(PAGE, error="Only an unpaid one you added here can be deleted.")
    await provider.receivables.delete_receivable(receivable.id)
    await rs.run_matching(provider, profile)
    return redirect_to(PAGE, notice=f"Deleted {receivable.reference or receivable.customer_name}.")


@router.post(PAGE + "/matches/{match_id}/confirm")
async def confirm_match(
    match_id: UUID, provider: Provider, profile: ShownProfile
) -> RedirectResponse:
    books = _books(profile)
    if books is None or not await rs.confirm(provider, books, match_id):
        return redirect_to(PAGE, error="That suggestion has changed. Look again below.")
    return redirect_to(PAGE, notice="Marked paid.")


@router.post(PAGE + "/matches/{match_id}/reject")
async def reject_match(
    match_id: UUID, provider: Provider, profile: ShownProfile
) -> RedirectResponse:
    books = _books(profile)
    if books is None or not await rs.reject(provider, books, match_id):
        return redirect_to(PAGE, error="That suggestion has changed. Look again below.")
    return redirect_to(PAGE, notice="Got it: that deposit won't be suggested for it again.")


@router.post(PAGE + "/{receivable_id}/paid")
async def mark_paid(
    receivable_id: UUID,
    provider: Provider,
    profile: ShownProfile,
    transaction_id: Annotated[str, Form()] = "",
    paid_on: Annotated[str, Form()] = "",
) -> RedirectResponse:
    """Paid by a deposit you chose, or with none (cash, or an account Kash doesn't see)."""
    receivable = await _mine(provider, profile, receivable_id)
    if receivable is None or profile is None:
        return redirect_to(PAGE, error="That receivable no longer exists.")
    chosen = _uuid(transaction_id)
    if transaction_id != "none" and chosen is None:
        return redirect_to(PAGE, error="Choose a deposit, or none.")
    if not await rs.mark_paid(provider, profile, receivable.id, chosen, _date(paid_on)):
        return redirect_to(
            PAGE, error="It couldn't be marked paid: the deposit is taken, or it's paid already."
        )
    return redirect_to(
        PAGE, notice=f"Marked {receivable.reference or receivable.customer_name} paid."
    )


@router.post(PAGE + "/{receivable_id}/unpaid")
async def mark_unpaid(
    receivable_id: UUID, provider: Provider, profile: ShownProfile
) -> RedirectResponse:
    """Undo: back to open; a matched deposit gets its old category back."""
    receivable = await _mine(provider, profile, receivable_id)
    if (
        receivable is None
        or profile is None
        or not await rs.mark_unpaid(provider, profile, receivable.id)
    ):
        return redirect_to(PAGE, error="That receivable isn't paid.")
    return redirect_to(
        PAGE, notice=f"Marked {receivable.reference or receivable.customer_name} unpaid."
    )


@router.post(PAGE + "/{receivable_id}/void")
async def void_receivable(
    receivable_id: UUID,
    provider: Provider,
    profile: ShownProfile,
    reason: Annotated[str, Form()] = "",
) -> RedirectResponse:
    receivable = await _mine(provider, profile, receivable_id)
    if receivable is None or profile is None:
        return redirect_to(PAGE, error="That receivable no longer exists.")
    try:
        why = VoidReason(reason)
    except ValueError:
        return redirect_to(PAGE, error="Choose why it won't be paid.")
    if not await rs.void(provider, profile, receivable.id, why):
        return redirect_to(PAGE, error="Only an unpaid receivable can be voided.")
    return redirect_to(PAGE, notice=f"Voided {receivable.reference or receivable.customer_name}.")


@router.post(PAGE + "/check")
async def check_now(provider: Provider, profile: ShownProfile) -> RedirectResponse:
    books = _books(profile)
    if books is None:
        return redirect_to("/")
    result = await rs.run_matching(provider, books)
    if not (result.applied or result.suggested):
        return redirect_to(PAGE, notice="Checked: no new payments found.")
    return redirect_to(PAGE, notice=_after(result, "Checked"))


async def receivable_links(
    provider: Provider, profile_id: UUID, transaction_ids: list[UUID]
) -> dict[UUID, dict[str, str]]:
    """For the transaction pop-up: "Pays INV-1013 · Customer", linked to it on the
    Receivables page (searched for, so a paid one that's no longer recent shows)."""
    links = await rs.paid_by_transactions(provider, profile_id, transaction_ids)
    found: dict[UUID, dict[str, str]] = {}
    for tx_id, (text, receivable) in links.items():
        search = receivable.reference or receivable.customer_name
        found[tx_id] = {
            "label": text,
            "href": f"{PAGE}?{urlencode({'q': search})}#r-{receivable.id}",
        }
    return found
