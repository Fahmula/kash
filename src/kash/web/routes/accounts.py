"""Accounts screen and account management."""

from decimal import Decimal
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, BackgroundTasks, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from kash.domain.models import Account, AccountCashFlow, AccountType
from kash.owner import OWNER_USER_ID
from kash.services import business
from kash.services.ai.categorize import run_after_sync
from kash.services.ledger import balances_after_pending
from kash.services.profiles import household_of, household_profile_ids
from kash.services.transfers import mark_debt_payments
from kash.web.deps import CurrentProfile, Provider, get_templates, in_profile, redirect_to

router = APIRouter()

BANKING_TYPES = (AccountType.CHECKING, AccountType.SAVINGS, AccountType.CASH)
LIABILITY_TYPES = (AccountType.CREDIT_CARD, AccountType.LOAN)


def _parse_account_type(value: str) -> AccountType | None:
    try:
        return AccountType(value.strip().lower())
    except ValueError:
        return None


@router.get("/accounts", response_class=HTMLResponse)
async def accounts(
    request: Request, provider: Provider, profile_id: CurrentProfile
) -> HTMLResponse:
    """Net worth, account groups, and bank connections."""
    user_id = profile_id
    account_list = await provider.accounts.list_accounts(user_id, include_inactive=True)
    # Bank connections are the household's: every set of books shows and syncs them
    household = await household_of(provider, profile_id)
    conns = await provider.bank_connections.list_connections(household)
    # Shown balances include pending transactions; the bank's own (posted) balance
    # is shown next to them
    pending = await provider.transactions.pending_totals(user_id)
    balances = balances_after_pending(account_list, pending)

    banking = [a for a in account_list if a.account_type in BANKING_TYPES]
    investments = [a for a in account_list if a.account_type == AccountType.INVESTMENT]
    liabilities = [a for a in account_list if a.account_type in LIABILITY_TYPES]

    def total(items: list[Account], absolute: bool = False) -> Decimal:
        return sum(
            (abs(balances[a.id]) if absolute else balances[a.id] for a in items if a.is_active),
            Decimal("0.00"),
        )

    total_banking = total(banking)
    total_investments = total(investments)
    total_liabilities = total(liabilities, absolute=True)
    # for the "replacing which account?" choice on a new bank account: any of the
    # household's (the one it replaces may be in other books), excluded ones too
    everyone = list(account_list)
    for books_id in await household_profile_ids(provider, household):
        if books_id != profile_id:
            everyone += await provider.accounts.list_accounts(books_id, include_inactive=True)
    by_name = sorted(everyone, key=lambda a: a.name.lower())
    books = list(getattr(request.state, "profiles", None) or [])

    return get_templates(request).TemplateResponse(
        request=request,
        name="pages/accounts.html",
        context={
            "active_page": "accounts",
            "accounts": account_list,
            "banking_accounts": banking,
            "investment_accounts": investments,
            "liability_accounts": liabilities,
            "balances": balances,
            "pending": pending,
            "total_net_worth": total_banking + total_investments - total_liabilities,
            "total_banking": total_banking,
            "total_investments": total_investments,
            "total_liabilities": total_liabilities,
            "connections": conns,
            "all_accounts": by_name,
            "accounts_by_id": {a.id: a for a in by_name},
            # "Move to other books" in the editor, and which books a new bank account
            # goes to: shown once there is more than one profile
            "book_list": books,
            "tx_counts": {
                str(a.id): await provider.accounts.count_transactions(a.id)
                for a in account_list
                if len(books) > 1
            },
        },
    )


@router.post("/accounts/new")
async def create_account(
    provider: Provider,
    profile_id: CurrentProfile,
    name: Annotated[str, Form()],
    account_type: Annotated[str, Form()],
    starting_balance: Annotated[Decimal, Form()] = Decimal("0.00"),
) -> RedirectResponse:
    """Create a manual (not bank-linked) account."""
    parsed_type = _parse_account_type(account_type)
    if parsed_type is None or not name.strip():
        return redirect_to("/accounts", error="Please enter a name and a valid account type.")
    await provider.accounts.create_account(
        Account(
            id=uuid4(),
            user_id=profile_id,
            name=name.strip(),
            account_type=parsed_type,
            current_balance=starting_balance,
        )
    )
    return redirect_to("/accounts")


@router.post("/accounts/{account_id}/toggle-sync")
async def toggle_account_sync(
    account_id: UUID, provider: Provider, profile_id: CurrentProfile
) -> RedirectResponse:
    """Include or exclude an account.

    Excluded accounts are skipped by bank sync and hidden from totals and lists.
    Their transaction history is kept, so re-enabling an account restores it.
    """
    acc = in_profile(await provider.accounts.get_account(account_id), profile_id)
    if acc:
        acc.is_active = not acc.is_active
        await provider.accounts.update_account(acc)
    return redirect_to("/accounts")


@router.post("/accounts/{account_id}/update")
async def update_account(
    account_id: UUID,
    provider: Provider,
    profile_id: CurrentProfile,
    name: Annotated[str, Form()],
    account_type: Annotated[str, Form()],
    balance_option: Annotated[str, Form()] = "",
    show_in_balance: Annotated[str, Form()] = "",
    cash_flow: Annotated[str, Form()] = "",
) -> RedirectResponse:
    """Rename an account, change its type, hide it from the dashboard balance, or set
    what it adds to income and spending."""
    acc = in_profile(await provider.accounts.get_account(account_id), profile_id)
    parsed_type = _parse_account_type(account_type)
    if acc and parsed_type is not None:
        became_debt = acc.account_type not in LIABILITY_TYPES and parsed_type in LIABILITY_TYPES
        acc.name = name.strip() or acc.name
        acc.account_type = parsed_type
        if balance_option:  # the checkbox was on the form (unticked sends nothing)
            acc.show_in_balance = bool(show_in_balance)
        if cash_flow in {mode.value for mode in AccountCashFlow}:
            acc.cash_flow = AccountCashFlow(cash_flow)
        await provider.accounts.update_account(acc)
        if became_debt:  # its payments were counted as income until now
            marked = await mark_debt_payments(provider, profile_id, acc.id)
            if marked:
                noun = "payment" if marked == 1 else "payments"
                return redirect_to(
                    "/accounts",
                    notice=f"{marked} {noun} into this account no longer count as income.",
                )
    return redirect_to("/accounts")


@router.post("/accounts/{account_id}/move")
async def move_account(
    account_id: UUID,
    provider: Provider,
    profile_id: CurrentProfile,
    background: BackgroundTasks,
    to_profile: Annotated[UUID, Form()],
) -> RedirectResponse:
    """Move an account and its whole history to other books (ADR-023)."""
    acc = in_profile(await provider.accounts.get_account(account_id), profile_id)
    target = await provider.profiles.get_profile(to_profile)
    if acc is None or target is None or target.owner_user_id != OWNER_USER_ID:
        return redirect_to("/accounts", error="That account or those books no longer exist.")
    if target.id == profile_id or target.archived_at is not None:
        return redirect_to("/accounts")
    result = await business.move_account(provider, acc, target)
    background.add_task(run_after_sync, provider, target.id)
    left = result.moved - result.categorized
    noun = "transaction" if result.moved == 1 else "transactions"
    notice = f"Moved {acc.name} and its {result.moved} {noun} to {target.name}."
    if result.moved:
        notice += f" {left} need a category there." if left > 0 else " Its rules filed all of them."
    return redirect_to("/accounts", notice=notice)


@router.post("/accounts/{account_id}/delete")
async def delete_account(
    account_id: UUID, provider: Provider, profile_id: CurrentProfile
) -> RedirectResponse:
    """Delete an account and its transactions."""
    if in_profile(await provider.accounts.get_account(account_id), profile_id):
        await provider.accounts.delete_account(account_id)
    return redirect_to("/accounts")
