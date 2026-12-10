"""Receivables and the deposits that pay them (ADR-024, docs/BUSINESS_PROFILE.md
section 5): scoring, batches, doubt, review, undo, and what moving an account does."""

import re
from datetime import date, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

import pytest

from kash.domain.models import (
    Account,
    AccountType,
    ExternalAccountSet,
    MatchStatus,
    PaidBy,
    Profile,
    Receivable,
    ReceivableStatus,
    Transaction,
    TransactionType,
    VoidReason,
)
from kash.owner import OWNER_USER_ID
from kash.services import business
from kash.services import profiles as profile_service
from kash.services import receivables as rs
from kash.services.bills.merchant import normalize_merchant
from kash.services.notifications import prefs as notification_prefs
from kash.services.notifications import rules
from tests.test_business_profile import _add_business, _business, _categories
from tests.test_sync_reliability import account, env, tx  # noqa: F401 (env: a fixture)

DUE = date(2026, 3, 2)
CUSTOMER = "Northwind Client"


# --- helpers ---------------------------------------------------------------------------


@pytest.fixture
def books(client: Any, run: Any, provider: Any) -> tuple[Profile, Account]:
    """A business with a checking account; the client is switched to it."""
    _add_business(client)
    profile = _business(run, provider)
    account = run(
        provider.accounts.create_account,
        Account(user_id=profile.id, name="Studio Checking", account_type=AccountType.CHECKING),
    )
    return profile, account


def _owed(
    run: Any,
    provider: Any,
    profile: Profile,
    amount: str,
    reference: str = "INV-1013",
    customer: str = CUSTOMER,
    due: date = DUE,
    **extra: Any,
) -> Receivable:
    return run(
        provider.receivables.create_receivable,
        Receivable(
            user_id=profile.id,
            customer_name=customer,
            reference=reference,
            amount=Decimal(amount),
            issued_on=due - timedelta(days=30),
            due_on=due,
            **extra,
        ),
    )


def _deposit(
    run: Any,
    provider: Any,
    account: Account,
    amount: str,
    day: date = DUE + timedelta(days=1),
    text: str = "ACH CREDIT NORTHWIND CLIENT CO",
    **extra: Any,
) -> Transaction:
    value = Decimal(amount)
    return run(
        provider.transactions.create_transaction,
        Transaction(
            user_id=account.user_id,
            account_id=account.id,
            date=day,
            amount=value,
            type=TransactionType.CREDIT if value > 0 else TransactionType.DEBIT,
            original_description=text,
            clean_description=text.title(),
            **extra,
        ),
    )


def _learn(run: Any, provider: Any, profile: Profile, payer: str = "NORTHWIND CLIENT") -> None:
    run(provider.receivables.add_payer_name, profile.id, normalize_merchant(CUSTOMER), payer)


def _match(run: Any, provider: Any, profile: Profile) -> rs.MatchRun:
    fresh = run(provider.profiles.get_profile, profile.id)
    return run(rs.run_matching, provider, fresh)


def _get(run: Any, provider: Any, receivable: Receivable) -> Receivable:
    found = run(provider.receivables.get_receivable, receivable.id)
    assert found is not None
    return found


def _live(run: Any, provider: Any, profile: Profile) -> list[Any]:
    return run(
        provider.receivables.list_matches,
        profile.id,
        [MatchStatus.SUGGESTED, MatchStatus.APPLIED],
    )


# --- the scoring table ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("amount", "text", "days", "learned", "points", "status"),
    [
        ("3350.00", "ACH CREDIT NORTHWIND CLIENT CO", 1, True, 100, ReceivableStatus.PAID),
        ("3350.00", "ACH CREDIT NORTHWIND CLIENT CO", 1, False, 90, ReceivableStatus.PAID),
        ("3350.00", "ACH CREDIT NORTHWIND CLIENT CO", -12, False, 85, "review"),
        ("3334.50", "ACH CREDIT NORTHWIND CLIENT CO", 0, True, 70, "review"),
        ("3350.00", "DEPOSIT 88213", 0, False, 70, "review"),
        ("3015.00", "DEPOSIT 88213", 0, False, 20, ReceivableStatus.OPEN),  # a short pay alone
    ],
)
def test_the_scoring_table(books, run, provider, amount, text, days, learned, points, status):
    profile, account = books
    owed = _owed(run, provider, profile, "3350.00")
    tx = _deposit(run, provider, account, amount, DUE + timedelta(days=days), text)
    if learned:
        _learn(run, provider, profile)

    books_now = run(rs.load_books, provider, run(provider.profiles.get_profile, profile.id))
    (found,) = rs.candidates(books_now)
    assert found.score == points and found.tx.id == tx.id

    _match(run, provider, profile)
    after = _get(run, provider, owed)
    if status == "review":
        assert after.status == ReceivableStatus.NEEDS_REVIEW
        (suggestion,) = _live(run, provider, profile)
        assert suggestion.status == MatchStatus.SUGGESTED and suggestion.score == points
    else:
        assert after.status == status


def test_a_sure_match_pays_files_the_deposit_and_learns_the_payer(books, run, provider) -> None:
    profile, account = books
    owed = _owed(run, provider, profile, "3350.00")
    tx = _deposit(run, provider, account, "3350.00")
    result = _match(run, provider, profile)
    assert result.applied == 1 and result.paid == [owed.id]

    paid = _get(run, provider, owed)
    assert paid.status == ReceivableStatus.PAID and paid.paid_by == PaidBy.AUTO
    assert paid.paid_on == tx.date and paid.paid_amount == Decimal("3350.00")
    (match,) = _live(run, provider, profile)
    assert match.status == MatchStatus.APPLIED and paid.match_id == match.id
    assert match.reasons == [
        "Exactly the invoice amount",
        f"The bank text names {CUSTOMER}",
        "Arrived 1 day after the expected date",
    ]
    filed = run(provider.transactions.get_transaction, tx.id)
    assert filed.category_id == run(_categories, provider, profile.id)["Sales & services"]
    names = run(provider.receivables.list_payer_names, profile.id)
    assert names == {"NORTHWIND CLIENT": {"NORTHWIND CLIENT"}}


def test_one_deposit_for_several_invoices(books, run, provider) -> None:
    profile, account = books
    first = _owed(run, provider, profile, "3350.00", "INV-1013")
    second = _owed(run, provider, profile, "2450.00", "INV-1019")
    _owed(run, provider, profile, "999.00", "INV-1020")
    _learn(run, provider, profile)
    _deposit(run, provider, account, "5800.00")
    assert _match(run, provider, profile).applied == 1
    (match,) = _live(run, provider, profile)
    assert set(match.receivable_ids) == {first.id, second.id}
    assert match.reasons[0] == "Exactly the invoices' total: INV-1013, INV-1019"
    for r in (first, second):
        paid = _get(run, provider, r)
        assert paid.status == ReceivableStatus.PAID and paid.paid_amount == r.amount


def test_a_short_batch_is_left_for_you(books, run, provider) -> None:
    profile, account = books
    _owed(run, provider, profile, "3350.00", "INV-1013")
    _owed(run, provider, profile, "2450.00", "INV-1019")
    _deposit(run, provider, account, "5700.00")
    assert _live(run, provider, profile) == [] and _match(run, provider, profile).applied == 0


def test_two_likely_deposits_wait_for_review_and_each_is_used_once(books, run, provider) -> None:
    profile, account = books
    owed = _owed(run, provider, profile, "2450.00")
    _learn(run, provider, profile)
    near = _deposit(run, provider, account, "2450.00", DUE)
    _deposit(run, provider, account, "2450.00", DUE + timedelta(days=3))
    result = _match(run, provider, profile)
    assert result.applied == 0 and result.suggested == 1
    (suggestion,) = _live(run, provider, profile)
    assert suggestion.score == rs.DOUBTFUL_CAP and suggestion.transaction_id == near.id
    assert "Another deposit or invoice fits almost as well" in suggestion.reasons
    assert _get(run, provider, owed).status == ReceivableStatus.NEEDS_REVIEW


def test_each_deposit_pays_one_invoice(books, run, provider) -> None:
    profile, account = books
    a = _owed(run, provider, profile, "500.00", "INV-1", due=DUE)
    b = _owed(run, provider, profile, "500.00", "INV-2", due=DUE + timedelta(days=20))
    _deposit(run, provider, account, "500.00", DUE)
    _match(run, provider, profile)
    statuses = {_get(run, provider, r).status for r in (a, b)}
    assert statuses == {ReceivableStatus.NEEDS_REVIEW, ReceivableStatus.OPEN}
    assert len(_live(run, provider, profile)) == 1


# --- what counts as a candidate --------------------------------------------------------


def test_only_real_deposits_are_candidates(books, run, provider) -> None:
    profile, account = books
    cats = run(_categories, provider, profile.id)
    card = run(
        provider.accounts.create_account,
        Account(user_id=profile.id, name="Studio Card", account_type=AccountType.CREDIT_CARD),
    )
    _owed(run, provider, profile, "100.00")
    _deposit(run, provider, account, "100.00", is_pending=True)
    _deposit(run, provider, account, "100.00", is_transfer=True)
    _deposit(run, provider, account, "100.00", is_ignored=True)
    _deposit(run, provider, account, "100.00", category_id=cats["Software & subscriptions"])
    _deposit(run, provider, account, "100.00", category_id=cats["Owner contributions"])
    _deposit(run, provider, card, "100.00")
    _deposit(run, provider, account, "100.00", DUE + timedelta(days=rs.LATE_DAYS + 1))
    _deposit(run, provider, account, "100.00", DUE - timedelta(days=31))  # before it was issued
    assert _match(run, provider, profile).suggested == 0 and _live(run, provider, profile) == []
    # A deposit the deposit default filed as revenue still counts
    _deposit(run, provider, account, "100.00", category_id=cats["Sales & services"])
    assert _match(run, provider, profile).applied == 1


def test_personal_books_have_no_receivables(client, run, provider) -> None:
    personal = run(provider.profiles.get_profile, OWNER_USER_ID)
    assert run(rs.run_matching, provider, personal) == rs.MatchRun()


# --- review, undo, by hand -------------------------------------------------------------


def test_confirm_pays_and_learns(books, run, provider) -> None:
    profile, account = books
    owed = _owed(run, provider, profile, "3350.00")
    _deposit(run, provider, account, "3350.00", DUE - timedelta(days=12))
    _match(run, provider, profile)
    (suggestion,) = _live(run, provider, profile)
    fresh = run(provider.profiles.get_profile, profile.id)
    assert run(rs.confirm, provider, fresh, suggestion.id)
    paid = _get(run, provider, owed)
    assert paid.status == ReceivableStatus.PAID and paid.paid_by == PaidBy.CONFIRMED
    assert run(provider.receivables.list_payer_names, profile.id)
    assert not run(rs.confirm, provider, fresh, suggestion.id)  # already decided


def test_not_this_one_is_never_suggested_again(books, run, provider) -> None:
    profile, account = books
    owed = _owed(run, provider, profile, "3350.00")
    first = _deposit(run, provider, account, "3350.00", DUE - timedelta(days=12))
    second = _deposit(run, provider, account, "3350.00", DUE - timedelta(days=20))
    _match(run, provider, profile)
    (suggestion,) = _live(run, provider, profile)
    assert suggestion.transaction_id == first.id
    fresh = run(provider.profiles.get_profile, profile.id)
    assert run(rs.reject, provider, fresh, suggestion.id)
    (nxt,) = _live(run, provider, profile)
    assert nxt.transaction_id == second.id
    assert run(rs.reject, provider, fresh, nxt.id)
    assert _live(run, provider, profile) == []
    assert _get(run, provider, owed).status == ReceivableStatus.OPEN
    _match(run, provider, profile)
    assert _live(run, provider, profile) == []


def test_mark_unpaid_restores_the_deposit_and_keeps_it_apart(books, run, provider) -> None:
    profile, account = books
    owed = _owed(run, provider, profile, "3350.00")
    tx = _deposit(run, provider, account, "3350.00")
    _match(run, provider, profile)
    fresh = run(provider.profiles.get_profile, profile.id)
    assert run(rs.mark_unpaid, provider, fresh, owed.id)
    reopened = _get(run, provider, owed)
    assert reopened.status == ReceivableStatus.OPEN and reopened.paid_on is None
    assert reopened.match_id is None and reopened.paid_by is None
    assert run(provider.transactions.get_transaction, tx.id).category_id is None
    assert _live(run, provider, profile) == []  # the undone pair isn't tried again


def test_mark_paid_by_hand(books, run, provider) -> None:
    profile, account = books
    fresh = run(provider.profiles.get_profile, profile.id)
    cash = _owed(run, provider, profile, "120.00", "INV-7")
    assert run(rs.mark_paid, provider, fresh, cash.id, None, date(2026, 3, 5))
    paid = _get(run, provider, cash)
    assert paid.paid_by == PaidBy.MANUAL and paid.paid_on == date(2026, 3, 5)

    short = _owed(run, provider, profile, "900.00", "INV-8")
    tx = _deposit(run, provider, account, "640.00", text="MOBILE DEPOSIT")
    assert [t.id for t in run(rs.likely_deposits, provider, fresh, short)] == [tx.id]
    assert run(rs.mark_paid, provider, fresh, short.id, tx.id)
    paid = _get(run, provider, short)
    assert paid.paid_by == PaidBy.CONFIRMED and paid.paid_amount == Decimal("640.00")
    # A deposit already paying something can't be chosen again
    other = _owed(run, provider, profile, "640.00", "INV-9")
    assert not run(rs.mark_paid, provider, fresh, other.id, tx.id)


def test_void_is_final_and_drops_its_suggestion(books, run, provider) -> None:
    profile, account = books
    owed = _owed(run, provider, profile, "3350.00")
    _deposit(run, provider, account, "3350.00", DUE - timedelta(days=12))
    _match(run, provider, profile)
    fresh = run(provider.profiles.get_profile, profile.id)
    assert run(rs.void, provider, fresh, owed.id, VoidReason.CANCELLED)
    voided = _get(run, provider, owed)
    assert voided.status == ReceivableStatus.VOID and voided.void_reason == VoidReason.CANCELLED
    assert _live(run, provider, profile) == []
    assert not run(rs.void, provider, fresh, owed.id, VoidReason.CANCELLED)


def test_always_ask_waits_even_for_a_sure_match(books, run, provider) -> None:
    profile, account = books
    profile.settings[profile_service.MATCH_THRESHOLD] = profile_service.ALWAYS_ASK
    run(provider.profiles.update_profile, profile)
    owed = _owed(run, provider, profile, "3350.00")
    _learn(run, provider, profile)
    _deposit(run, provider, account, "3350.00")
    assert _match(run, provider, profile).applied == 0
    assert _get(run, provider, owed).status == ReceivableStatus.NEEDS_REVIEW


def test_another_business_cannot_touch_these(books, client, run, provider) -> None:
    profile, account = books
    owed = _owed(run, provider, profile, "3350.00")
    _deposit(run, provider, account, "3350.00", DUE - timedelta(days=12))
    _match(run, provider, profile)
    (suggestion,) = _live(run, provider, profile)
    _add_business(client, "Second Co")
    other = next(
        p for p in run(provider.profiles.list_profiles, OWNER_USER_ID) if p.name == "Second Co"
    )
    assert not run(rs.confirm, provider, other, suggestion.id)
    assert not run(rs.reject, provider, other, suggestion.id)
    assert not run(rs.mark_paid, provider, other, owed.id, None)
    assert not run(rs.void, provider, other, owed.id, VoidReason.CANCELLED)
    assert _get(run, provider, owed).status == ReceivableStatus.NEEDS_REVIEW


# --- deposits that go away -------------------------------------------------------------


def test_moving_the_account_away_reopens_what_it_paid(books, run, provider) -> None:
    profile, account = books
    owed = _owed(run, provider, profile, "3350.00")
    _deposit(run, provider, account, "3350.00")
    _match(run, provider, profile)
    assert _get(run, provider, owed).status == ReceivableStatus.PAID
    personal = run(provider.profiles.get_profile, OWNER_USER_ID)
    fresh_account = run(provider.accounts.get_account, account.id)
    run(business.move_account, provider, fresh_account, personal)
    reopened = _get(run, provider, owed)
    assert reopened.status == ReceivableStatus.OPEN and reopened.match_id is None
    assert _live(run, provider, profile) == []


def test_a_deposit_moved_in_can_pay(books, run, provider) -> None:
    profile, _ = books
    owed = _owed(run, provider, profile, "3350.00")
    home = run(
        provider.accounts.create_account,
        Account(user_id=OWNER_USER_ID, name="Old Checking", account_type=AccountType.CHECKING),
    )
    _deposit(run, provider, home, "3350.00")
    fresh = run(provider.profiles.get_profile, profile.id)
    run(business.move_account, provider, run(provider.accounts.get_account, home.id), fresh)
    assert _get(run, provider, owed).status == ReceivableStatus.PAID


# --- deposit wording ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "key"),
    [
        ("ACH CREDIT NORTHWIND CLIENT CO", "NORTHWIND CLIENT"),
        ("INCOMING WIRE NORTHWIND CLIENT", "NORTHWIND CLIENT"),
        ("WIRE TRANSFER FROM NORTHWIND LLC", "NORTHWIND"),
        ("ZELLE FROM JANE DOE", "JANE DOE"),
        ("REMOTE DEPOSIT FROM ACME", "ACME"),
        ("ACH DEPOSIT GUSTO", "GUSTO"),
        ("MOBILE DEPOSIT", ""),
        ("DEPOSIT 88213", ""),
        # Charges read as before, and a name that only starts like a prefix is kept
        ("ACH DEBIT NETFLIX", "NETFLIX"),
        ("WIREBARLEY SEND", "WIREBARLEY SEND"),
        ("DEPOSITPHOTOS", "DEPOSITPHOTOS"),
    ],
)
def test_the_payer_comes_first_in_deposit_text(text: str, key: str) -> None:
    assert normalize_merchant(text) == key


def test_customer_keys() -> None:
    owed = Receivable(
        user_id=UUID(int=1),
        customer_name="Northwind Client, Inc.",
        amount=Decimal(1),
        issued_on=DUE,
        due_on=DUE,
    )
    assert rs.customer_key(owed) == "NORTHWIND CLIENT"
    assert rs.customer_key(owed.model_copy(update={"customer_ref": "C-17"})) == "ref:C-17"


# --- after a sync ---------------------------------------------------------------------


async def test_a_synced_deposit_pays_its_invoice(env) -> None:  # noqa: F811
    shop = account("ACT-shop", name="Shop 0002", mask="0002")
    env.bank.answer = ExternalAccountSet(accounts=[shop], transactions=[])
    await env.sync()
    biz = await profile_service.create_business_profile(
        env.provider,
        "Northwind",
        household=env.user_id,
        session_factory=env.provider._session_factory,
    )
    shop_account = next(a for a in await env.accounts() if a.external_id == "ACT-shop")
    await business.move_account(env.provider, shop_account, biz)
    today = date.today()
    owed = await env.provider.receivables.create_receivable(
        Receivable(
            user_id=biz.id,
            customer_name=CUSTOMER,
            reference="INV-1013",
            amount=Decimal("3350.00"),
            issued_on=today - timedelta(days=30),
            due_on=today,
        )
    )
    env.bank.answer = ExternalAccountSet(
        accounts=[shop],
        transactions=[
            tx("T1", "ACT-shop", "3350.00", "ACH CREDIT NORTHWIND CLIENT CO", 1),
            tx("T2", "ACT-shop", "75.00", "MOBILE DEPOSIT", 1),
        ],
    )
    result = await env.sync()
    assert not result.errors and not result.warnings

    paid = await env.provider.receivables.get_receivable(owed.id)
    assert paid is not None and paid.status == ReceivableStatus.PAID
    assert paid.paid_by == PaidBy.AUTO
    names = await _categories(env.provider, biz.id)
    deposits = {
        t.original_description: t
        for t in await env.provider.transactions.list_transactions(biz.id, limit=50)
    }
    assert deposits["ACH CREDIT NORTHWIND CLIENT CO"].category_id == names["Sales & services"]
    # The other deposit got the deposit default; the match came first and filed its own
    assert deposits["MOBILE DEPOSIT"].category_id == names["Sales & services"]
    match = await env.provider.receivables.get_match(paid.match_id)
    assert match is not None and match.previous_category_id is None


# --- alerts ---------------------------------------------------------------------------


def _alerts(run, provider, find, today: date = DUE):
    from datetime import UTC, datetime

    from kash.services.notifications.prefs import NotificationPrefs
    from kash.services.scheduler import Schedule

    now = datetime(today.year, today.month, today.day, 12, tzinfo=UTC)
    facts = rules.Facts(provider, Schedule(enabled=False, hours=[], timezone="UTC"), now)
    return run(find, facts, NotificationPrefs())


def test_a_payment_to_review_alerts_once_per_suggestion(books, run, provider) -> None:
    profile, account = books
    _owed(run, provider, profile, "3350.00")
    _deposit(run, provider, account, "3350.00", DUE - timedelta(days=12))
    _match(run, provider, profile)
    (suggestion,) = _live(run, provider, profile)
    (alert,) = _alerts(run, provider, rules.receivables_to_review)
    assert alert.key == str(suggestion.id) and alert.profile == profile.id
    assert alert.text == f"A payment needs review in {profile.name}"
    rule = next(r for r in rules.RULES if r.kind == "receivable_review")
    message = rules.build_message(rule, [alert], DUE)
    assert message.title == "Payment to review"
    assert message.url == f"/receivables?profile={profile.id}"  # opens the right books

    _owed(run, provider, profile, "120.00", "INV-2")
    _deposit(run, provider, account, "120.00", DUE - timedelta(days=12), text="MOBILE DEPOSIT")
    _match(run, provider, profile)
    texts = {a.text for a in _alerts(run, provider, rules.receivables_to_review)}
    assert texts == {f"2 payments need review in {profile.name}"}


def test_an_invoice_a_week_late_alerts_once(books, run, provider) -> None:
    profile, _ = books
    late = _owed(run, provider, profile, "3350.00")
    _owed(run, provider, profile, "90.00", reference="", customer="Cash Customer")
    today = DUE + timedelta(days=rules.RECEIVABLE_OVERDUE_DAYS)
    alerts = _alerts(run, provider, rules.receivables_overdue, today)
    assert [a.text for a in alerts] == [
        f"INV-1013 from {CUSTOMER} is 7 days overdue",
        "Cash Customer is 7 days overdue",
    ]
    assert alerts[0].key == str(late.id)
    for alert in alerts:
        assert "3350" not in alert.text and "$" not in alert.text and "90" not in alert.text
    # A day sooner, or paid: quiet
    assert _alerts(run, provider, rules.receivables_overdue, today - timedelta(days=1)) == []
    fresh = run(provider.profiles.get_profile, profile.id)
    run(rs.mark_paid, provider, fresh, late.id, None, today)
    assert len(_alerts(run, provider, rules.receivables_overdue, today)) == 1


def test_an_overdue_alert_waits_for_a_bank_that_is_behind(books, run, provider) -> None:
    from datetime import UTC, datetime

    from kash.domain.models import BankConnection
    from kash.services.security import encrypt_credentials

    profile, _ = books
    _owed(run, provider, profile, "3350.00")
    today = DUE + timedelta(days=rules.RECEIVABLE_OVERDUE_DAYS)
    stale = datetime(DUE.year, DUE.month, DUE.day, tzinfo=UTC)
    connection = run(
        provider.bank_connections.create_connection,
        BankConnection(
            user_id=OWNER_USER_ID,
            provider_name="mock",
            institution_name="Bank",
            encrypted_credentials=encrypt_credentials("creds"),
            last_synced_at=stale,
        ),
    )
    account = run(
        provider.accounts.create_account,
        Account(
            user_id=profile.id,
            name="Linked Checking",
            account_type=AccountType.CHECKING,
            connection_id=connection.id,
            external_id="ACT-1",
            balance_as_of=stale,
        ),
    )
    assert _alerts(run, provider, rules.receivables_overdue, today) == []
    account.balance_as_of = stale + timedelta(days=rules.RECEIVABLE_OVERDUE_DAYS)
    run(provider.accounts.update_account, account)
    assert len(_alerts(run, provider, rules.receivables_overdue, today)) == 1


def test_receivable_alerts_can_be_turned_off() -> None:
    from kash.services.notifications.prefs import NotificationPrefs

    chosen = NotificationPrefs(receivable_review=False, receivable_overdue=False)
    assert notification_prefs.from_stored(notification_prefs.to_stored(chosen)) == chosen
    assert NotificationPrefs().receivable_review and NotificationPrefs().receivable_overdue


# --- the page -------------------------------------------------------------------------


def _form(**changes: str) -> dict[str, str]:
    return {
        "customer_name": CUSTOMER,
        "reference": "INV-1013",
        "amount": "$3,350.00",
        "issued_on": str(DUE - timedelta(days=30)),
        "due_on": str(DUE),
        **changes,
    }


def test_a_personal_profile_has_no_receivables_page(client) -> None:
    page = client.get("/receivables", follow_redirects=False)
    assert page.status_code == 303 and page.headers["location"] == "/"
    assert 'href="/receivables"' not in client.get("/").text


def test_add_one_by_hand_and_see_it_paid(books, client, run, provider) -> None:
    profile, account = books
    _deposit(run, provider, account, "3350.00")
    added = client.post("/receivables", data=_form(), follow_redirects=False)
    assert "1+paid+by+a+matching+deposit" in added.headers["location"]
    (owed,) = run(provider.receivables.list_receivables, profile.id)
    assert owed.amount == Decimal("3350.00") and owed.status == ReceivableStatus.PAID
    page = client.get("/receivables").text
    assert "Paid · 1" in page and "matched automatically" in page
    assert 'href="/receivables"' in client.get("/").text  # in the business's nav


@pytest.mark.parametrize(
    ("changes", "error"),
    [
        ({"customer_name": " "}, "customer"),
        ({"amount": "0"}, "amount"),
        ({"amount": "lots"}, "amount"),
        ({"due_on": ""}, "due date"),
        ({"due_on": str(DUE - timedelta(days=60))}, "before the invoice date"),
        ({"source_url": "javascript:alert(1)"}, "http"),
    ],
)
def test_what_a_receivable_needs(books, client, run, provider, changes, error) -> None:
    profile, _ = books
    page = client.post("/receivables", data=_form(**changes))
    assert error in page.text
    assert run(provider.receivables.list_receivables, profile.id) == []


def test_review_from_the_page(books, client, run, provider) -> None:
    profile, account = books
    owed = _owed(run, provider, profile, "3350.00", source_url="https://example.com/inv/1013")
    _deposit(run, provider, account, "3350.00", DUE - timedelta(days=12))
    client.post("/receivables/check")
    page = client.get("/receivables").text
    assert "Needs review" in page and "Arrived 12 days before the expected date" in page
    assert 'href="https://example.com/inv/1013"' not in page  # under the open list only
    (suggestion,) = _live(run, provider, profile)
    client.post(f"/receivables/matches/{suggestion.id}/confirm")
    assert _get(run, provider, owed).paid_by == PaidBy.CONFIRMED
    client.post(f"/receivables/{owed.id}/unpaid")
    assert _get(run, provider, owed).status == ReceivableStatus.OPEN
    assert "Needs review" not in client.get("/receivables").text  # undone: not offered again


def test_edit_void_and_delete_from_the_page(books, client, run, provider) -> None:
    profile, _ = books
    owed = _owed(run, provider, profile, "3350.00")
    client.post(
        f"/receivables/{owed.id}/edit",
        data=_form(amount="3400", payer_hint="NW CLIENT", source_url="https://example.com/x"),
    )
    edited = _get(run, provider, owed)
    assert edited.amount == Decimal("3400.00") and edited.payer_hints == ["NW CLIENT"]
    assert 'href="https://example.com/x"' in client.get("/receivables").text

    client.post(f"/receivables/{owed.id}/void", data={"reason": "written_off"})
    assert _get(run, provider, owed).void_reason == VoidReason.WRITTEN_OFF
    assert "Void · 1" in client.get("/receivables").text
    assert "can be changed" in client.post(f"/receivables/{owed.id}/edit", data=_form()).text

    other = _owed(run, provider, profile, "10.00", "INV-2")
    client.post(f"/receivables/{other.id}/paid", data={"transaction_id": "none"})
    assert "can be deleted" in client.post(f"/receivables/{other.id}/delete").text
    client.post(f"/receivables/{other.id}/unpaid")
    client.post(f"/receivables/{other.id}/delete")
    assert run(provider.receivables.get_receivable, other.id) is None


def test_another_business_gets_nowhere_from_its_pages(books, client, run, provider) -> None:
    profile, account = books
    owed = _owed(run, provider, profile, "3350.00")
    _deposit(run, provider, account, "3350.00", DUE - timedelta(days=12))
    _match(run, provider, profile)
    (suggestion,) = _live(run, provider, profile)

    def state() -> list[Any]:
        rows = [_get(run, provider, owed), *_live(run, provider, profile)]
        return [r.model_dump(exclude={"updated_at"}) for r in rows]

    before = state()
    _add_business(client, "Second Co")  # and switch to it
    for url, form in [
        (f"/receivables/{owed.id}/edit", _form(customer_name="Changed")),
        (f"/receivables/{owed.id}/void", {"reason": "cancelled"}),
        (f"/receivables/{owed.id}/paid", {"transaction_id": "none"}),
        (f"/receivables/{owed.id}/unpaid", {}),
        (f"/receivables/{owed.id}/delete", {}),
        (f"/receivables/matches/{suggestion.id}/confirm", {}),
        (f"/receivables/matches/{suggestion.id}/reject", {}),
    ]:
        assert client.post(url, data=form).status_code == 200  # back to its own page
    assert state() == before
    assert CUSTOMER not in client.get("/receivables").text


def test_the_threshold_setting(books, client, run, provider) -> None:
    profile, _ = books
    settings = client.get("/settings?section=books").text
    assert 'name="match_threshold"' in settings
    form = {"name": profile.name, "deposit_default": "1", "match_threshold": "ask"}
    client.post(f"/settings/profiles/{profile.id}/update", data=form)
    saved = run(provider.profiles.get_profile, profile.id)
    assert profile_service.match_threshold(saved) is None
    client.post(f"/settings/profiles/{profile.id}/update", data={**form, "match_threshold": "95"})
    assert profile_service.match_threshold(run(provider.profiles.get_profile, profile.id)) == 95
    client.post(f"/settings/profiles/{profile.id}/update", data={**form, "match_threshold": "7"})
    assert profile_service.match_threshold(run(provider.profiles.get_profile, profile.id)) == 95


def test_a_paid_deposit_says_what_it_paid(books, client, run, provider) -> None:
    profile, account = books
    owed = _owed(run, provider, profile, "3350.00", due=date.today())
    _deposit(run, provider, account, "3350.00", date.today())
    _match(run, provider, profile)
    page = client.get("/transactions").text
    assert "INV-1013 \\u00b7 Northwind Client" in page  # JSON for the pop-up
    assert f"/receivables?q=INV-1013#r-{owed.id}" in page
    linked = client.get("/receivables?q=INV-1013").text
    assert f'id="r-{owed.id}"' in linked


def test_the_dashboard_card(books, client, run, provider) -> None:
    profile, account = books
    today = date.today()
    _owed(run, provider, profile, "100.00", "INV-1", due=today + timedelta(days=5))
    _owed(run, provider, profile, "250.00", "INV-2", due=today - timedelta(days=3))
    _owed(run, provider, profile, "40.00", "INV-3", due=today, customer="Elsewhere Ltd")
    _deposit(run, provider, account, "40.00", today, text="MOBILE DEPOSIT")
    _match(run, provider, profile)
    page = client.get("/").text
    assert "Receivables" in page and "1 payment needs review" in page
    assert "$390.00" in page and "$250.00" in page


def test_receivable_alerts_show_once_there_is_a_business(books, client, run, provider) -> None:
    html = client.get("/settings?section=notifications").text
    assert re.search(r'name="receivable_review"[^>]*checked', html)
    assert re.search(r'name="receivable_overdue"[^>]*checked', html)
    data = {
        "hour": "8",
        "overdue_days": "3",
        "due_days": "3",
        "budget_percent": "100",
        "large_amount": "500",
        "receivable_overdue": "1",
    }
    client.post("/settings/notifications", data=data)
    stored = run(provider.users.get_user, OWNER_USER_ID).notification_prefs
    prefs = notification_prefs.from_stored(stored)
    assert not prefs.receivable_review and prefs.receivable_overdue
