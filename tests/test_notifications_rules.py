"""What each alert fires on, stays quiet about, and when it can fire again."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest

from kash.domain.models import (
    NO_DESCRIPTION,
    AccountType,
    BankConnection,
    BankConnectionStatus,
    Bill,
    BillFrequency,
    BillOccurrence,
    BillOccurrenceStatus,
    BillStatus,
    Category,
    TransactionSource,
)
from kash.owner import OWNER_USER_ID
from kash.services.notifications import prefs as notification_prefs
from kash.services.notifications import rules
from kash.services.notifications.prefs import NotificationPrefs
from kash.services.scheduler import Schedule, interval_hours
from kash.services.security import encrypt_credentials
from tests.test_ui import _account, _tx

NOW = datetime.now(UTC).replace(hour=12, minute=0, second=0, microsecond=0)
TODAY = NOW.date()
EVERY_4_HOURS = Schedule(enabled=True, hours=interval_hours(4), timezone="UTC")
SYNC_OFF = Schedule(enabled=False, hours=[], timezone="UTC")
PREFS = NotificationPrefs()


def _facts(provider, schedule=EVERY_4_HOURS, now=NOW):
    return rules.Facts(provider, schedule, now)


def _bill(run, provider, name="Netflix", account=None, status=BillStatus.ACTIVE, due=TODAY):
    return run(
        provider.bills.create_bill,
        Bill(
            id=uuid4(),
            user_id=OWNER_USER_ID,
            account_id=account.id if account else None,
            name=name,
            merchant_name=name.upper(),
            expected_amount=Decimal("15.49"),
            frequency=BillFrequency.MONTHLY,
            next_due_date=due,
            status=status,
        ),
    )


def _due(run, provider, bill, days_ago, status=BillOccurrenceStatus.UPCOMING):
    occurrence = BillOccurrence(
        id=uuid4(),
        bill_id=bill.id,
        due_date=TODAY - timedelta(days=days_ago),
        expected_amount=bill.expected_amount,
        status=status,
    )
    run(provider.bills.save_occurrence, occurrence)
    return occurrence


def _connection(run, provider, name="Chase", status=BankConnectionStatus.ACTIVE, synced=NOW, **kw):
    return run(
        provider.bank_connections.create_connection,
        BankConnection(
            user_id=OWNER_USER_ID,
            provider_name="mock",
            institution_name=name,
            encrypted_credentials=encrypt_credentials("creds"),
            status=status,
            last_synced_at=synced,
            **kw,
        ),
    )


def _linked(run, provider, connection, name="Checking", as_of=NOW, bank="bank-1", **kw):
    return _account(
        run,
        provider,
        name=name,
        connection_id=connection.id,
        external_id=name,
        balance_as_of=as_of,
        institution_id=bank,
        **kw,
    )


def _texts(alerts) -> list[str]:
    return [a.text for a in alerts]


# --- Bills overdue --------------------------------------------------------------------


def test_a_bill_alerts_once_it_is_the_chosen_days_late(client, run, provider) -> None:
    bill = _bill(run, provider)
    occurrence = _due(run, provider, bill, 3)
    prefs = NotificationPrefs(overdue_days=3)
    alerts = run(rules.bills_overdue, _facts(provider), prefs)
    assert _texts(alerts) == ["Netflix is 3 days overdue"]
    assert alerts[0].key == f"{bill.id}:{occurrence.due_date}"

    assert run(rules.bills_overdue, _facts(provider), NotificationPrefs(overdue_days=5)) == []


def test_a_missed_bill_still_alerts_after_it_rolled_forward(client, run, provider) -> None:
    bill = _bill(run, provider)
    _due(run, provider, bill, 8, BillOccurrenceStatus.MISSED)
    _due(run, provider, bill, -22)  # the next due date is already open
    assert _texts(run(rules.bills_overdue, _facts(provider), PREFS)) == [
        "Netflix is 8 days overdue"
    ]


def test_one_day_is_singular(client, run, provider) -> None:
    _due(run, provider, _bill(run, provider), 1)
    alerts = run(rules.bills_overdue, _facts(provider), NotificationPrefs(overdue_days=1))
    assert _texts(alerts) == ["Netflix is 1 day overdue"]


@pytest.mark.parametrize("status", [BillOccurrenceStatus.PAID, BillOccurrenceStatus.DISMISSED])
def test_settled_bills_are_quiet(client, run, provider, status) -> None:
    _due(run, provider, _bill(run, provider), 10, status)
    assert run(rules.bills_overdue, _facts(provider), PREFS) == []


def test_paused_bills_are_quiet(client, run, provider) -> None:
    _due(run, provider, _bill(run, provider, status=BillStatus.PAUSED), 10)
    assert run(rules.bills_overdue, _facts(provider), PREFS) == []


def test_old_missed_bills_dont_flood_when_this_is_turned_on(client, run, provider) -> None:
    _due(run, provider, _bill(run, provider), 61, BillOccurrenceStatus.MISSED)
    assert run(rules.bills_overdue, _facts(provider), PREFS) == []
    _due(run, provider, _bill(run, provider, "Rent"), 60, BillOccurrenceStatus.MISSED)
    assert _texts(run(rules.bills_overdue, _facts(provider), PREFS)) == ["Rent is 60 days overdue"]


def test_a_stale_bank_holds_a_bill_alert_until_it_catches_up(client, run, provider) -> None:
    connection = _connection(run, provider)
    account = _linked(run, provider, connection, as_of=NOW - timedelta(days=5))
    _due(run, provider, _bill(run, provider, account=account), 4)
    assert run(rules.bills_overdue, _facts(provider), PREFS) == []  # can't know it wasn't paid

    account = run(provider.accounts.get_account, account.id)
    account.balance_as_of = NOW
    run(provider.accounts.update_account, account)
    assert len(run(rules.bills_overdue, _facts(provider), PREFS)) == 1


def test_yesterdays_bank_data_is_recent_enough(client, run, provider) -> None:
    """Banks report once a day, so this morning's check only has yesterday's data."""
    connection = _connection(run, provider)
    account = _linked(run, provider, connection, as_of=NOW - timedelta(days=1))
    _due(run, provider, _bill(run, provider, account=account), 3)
    assert len(run(rules.bills_overdue, _facts(provider), PREFS)) == 1


def test_a_bill_with_no_account_waits_for_every_linked_account(client, run, provider) -> None:
    connection = _connection(run, provider)
    _linked(run, provider, connection, name="Fresh", bank="a")
    _linked(run, provider, connection, name="Stale", bank="b", as_of=NOW - timedelta(days=9))
    _due(run, provider, _bill(run, provider), 3)
    assert run(rules.bills_overdue, _facts(provider), PREFS) == []


def test_a_manual_account_has_nothing_to_wait_for(client, run, provider) -> None:
    account = _account(run, provider)
    _due(run, provider, _bill(run, provider, account=account), 3)
    assert len(run(rules.bills_overdue, _facts(provider), PREFS)) == 1


# --- Bills due ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("days", "text"),
    [
        (0, "Netflix is due today"),
        (1, "Netflix is due tomorrow"),
        (3, "Netflix is due in 3 days"),
    ],
)
def test_due_soon_wording(client, run, provider, days, text) -> None:
    _bill(run, provider, due=TODAY + timedelta(days=days))
    assert _texts(run(rules.bills_due, _facts(provider), PREFS)) == [text]


def test_due_later_than_chosen_is_quiet(client, run, provider) -> None:
    _bill(run, provider, due=TODAY + timedelta(days=4))
    assert run(rules.bills_due, _facts(provider), PREFS) == []


def test_past_due_is_not_due_soon(client, run, provider) -> None:
    _bill(run, provider, due=TODAY - timedelta(days=1))
    assert run(rules.bills_due, _facts(provider), PREFS) == []


# --- Sync -----------------------------------------------------------------------------


def test_reconnecting_alerts_at_once(client, run, provider) -> None:
    _connection(run, provider, status=BankConnectionStatus.REAUTH_REQUIRED)
    assert _texts(run(rules.sync_problems, _facts(provider), PREFS)) == [
        "Chase needs you to reconnect"
    ]


def test_one_failed_sync_is_quiet_but_a_lasting_one_alerts(client, run, provider) -> None:
    _connection(
        run,
        provider,
        status=BankConnectionStatus.ERROR,
        synced=NOW - timedelta(hours=7),  # every 4 hours: two runs have failed by 8
    )
    assert run(rules.sync_problems, _facts(provider), PREFS) == []
    later = _facts(provider, now=NOW + timedelta(hours=1))
    assert _texts(run(rules.sync_problems, later, PREFS)) == ["Chase can't sync"]


def test_with_sync_off_a_failure_gets_a_day(client, run, provider) -> None:
    _connection(run, provider, status=BankConnectionStatus.ERROR, synced=NOW - timedelta(hours=23))
    assert run(rules.sync_problems, _facts(provider, SYNC_OFF), PREFS) == []
    later = _facts(provider, SYNC_OFF, NOW + timedelta(hours=1))
    assert len(run(rules.sync_problems, later, PREFS)) == 1


def test_warnings_on_a_healthy_connection_are_quiet(client, run, provider) -> None:
    _connection(run, provider, last_error_message="Synced with warnings: slow bank")
    assert run(rules.sync_problems, _facts(provider), PREFS) == []


def test_paused_connections_are_quiet(client, run, provider) -> None:
    _connection(run, provider, status=BankConnectionStatus.PAUSED, synced=NOW - timedelta(days=30))
    assert run(rules.sync_problems, _facts(provider), PREFS) == []


def test_a_sync_stuck_without_an_error_alerts(client, run, provider) -> None:
    """A rate limit leaves the status alone, so it only shows as no successful sync."""
    _connection(run, provider, synced=NOW - timedelta(hours=17))
    assert _texts(run(rules.sync_problems, _facts(provider), PREFS)) == ["Chase can't sync"]
    assert run(rules.sync_problems, _facts(provider, SYNC_OFF), PREFS) == []  # none expected


def test_a_problem_after_a_recovery_alerts_again(client, run, provider) -> None:
    connection = _connection(run, provider, status=BankConnectionStatus.REAUTH_REQUIRED)
    first = run(rules.sync_problems, _facts(provider), PREFS)[0].key
    connection.last_synced_at = NOW + timedelta(hours=4)
    run(provider.bank_connections.update_connection, connection)
    assert run(rules.sync_problems, _facts(provider), PREFS)[0].key != first


def test_a_bank_that_stopped_updating_alerts_with_no_error(client, run, provider) -> None:
    """SimpleFIN stops refreshing a bank and reports nothing wrong; syncs still succeed."""
    connection = _connection(run, provider)
    quiet = NOW - timedelta(days=4)
    _linked(run, provider, connection, name="Checking", as_of=quiet, bank="stuck")
    _linked(run, provider, connection, name="Savings", as_of=quiet, bank="stuck")
    _linked(run, provider, connection, name="Fidelity", bank="fine")
    assert _texts(run(rules.sync_problems, _facts(provider), PREFS)) == [
        "Checking and 1 more haven't updated in 4 days"
    ]


def test_a_stalled_bank_with_one_account_reads_naturally(client, run, provider) -> None:
    connection = _connection(run, provider)
    _linked(run, provider, connection, as_of=NOW - timedelta(days=3))
    assert _texts(run(rules.sync_problems, _facts(provider), PREFS)) == [
        "Checking hasn't updated in 3 days"
    ]


def test_two_quiet_days_are_normal(client, run, provider) -> None:
    connection = _connection(run, provider)
    _linked(run, provider, connection, as_of=NOW - timedelta(days=2, hours=23))
    assert run(rules.sync_problems, _facts(provider), PREFS) == []


def test_a_dormant_account_at_a_working_bank_is_quiet(client, run, provider) -> None:
    connection = _connection(run, provider)
    _linked(run, provider, connection, name="Old card", as_of=NOW - timedelta(days=30))
    _linked(run, provider, connection, name="Checking")
    assert run(rules.sync_problems, _facts(provider), PREFS) == []


def test_a_stalled_login_alerts_while_another_login_at_the_bank_works(
    client, run, provider
) -> None:
    """A personal and a business login at one bank (linked twice in SimpleFIN Bridge):
    SimpleFIN refreshes each on its own, so the personal one can stall alone."""
    connection = _connection(run, provider)
    quiet = NOW - timedelta(days=4)
    _linked(run, provider, connection, name="Personal loan", as_of=quiet, login_id="me")
    _linked(run, provider, connection, name="Checking", as_of=quiet, login_id="me")
    _linked(run, provider, connection, name="Business Checking", login_id="biz")
    assert _texts(run(rules.sync_problems, _facts(provider), PREFS)) == [
        "Checking and 1 more haven't updated in 4 days"
    ]


def test_a_dormant_account_at_a_working_login_is_quiet(client, run, provider) -> None:
    connection = _connection(run, provider)
    _linked(
        run, provider, connection, name="Old card", as_of=NOW - timedelta(days=30), login_id="me"
    )
    _linked(run, provider, connection, name="Checking", login_id="me")
    _linked(run, provider, connection, name="Business Checking", login_id="biz")
    assert run(rules.sync_problems, _facts(provider), PREFS) == []


def test_a_stalled_bank_alerts_again_if_it_stalls_again(client, run, provider) -> None:
    connection = _connection(run, provider)
    account = _linked(run, provider, connection, as_of=NOW - timedelta(days=4))
    first = run(rules.sync_problems, _facts(provider), PREFS)[0].key
    account = run(provider.accounts.get_account, account.id)
    account.balance_as_of = NOW - timedelta(days=3)
    run(provider.accounts.update_account, account)
    assert run(rules.sync_problems, _facts(provider), PREFS)[0].key != first


def test_a_connection_already_reported_isnt_reported_as_stalled_too(client, run, provider) -> None:
    connection = _connection(run, provider, status=BankConnectionStatus.REAUTH_REQUIRED)
    _linked(run, provider, connection, as_of=NOW - timedelta(days=9))
    assert _texts(run(rules.sync_problems, _facts(provider), PREFS)) == [
        "Chase needs you to reconnect"
    ]


def test_retired_accounts_dont_count_as_stalled(client, run, provider) -> None:
    connection = _connection(run, provider, retired_account_ids=["Replaced"])
    _linked(run, provider, connection, name="Replaced", as_of=NOW - timedelta(days=9))
    assert run(rules.sync_problems, _facts(provider), PREFS) == []


def test_an_account_with_no_bank_date_is_not_a_stall(client, run, provider) -> None:
    connection = _connection(run, provider)
    _linked(run, provider, connection, as_of=None)
    assert run(rules.sync_problems, _facts(provider), PREFS) == []


# --- Categories ------------------------------------------------------------------------


def _waiting(run, provider) -> list:
    return run(rules.transactions_needing_a_category, _facts(provider), PREFS)


def test_needs_category_counts_and_wording(client, run, provider) -> None:
    account = _account(run, provider)
    first = _tx(run, provider, account, "MYSTERY", "-5.00")
    assert _texts(_waiting(run, provider)) == ["1 transaction needs a category"]
    _tx(run, provider, account, "OTHER", "-6.00")
    alerts = _waiting(run, provider)
    assert _texts(alerts) == ["2 transactions need a category"] * 2
    assert str(first.id) in {a.key for a in alerts}


def test_only_recent_income_and_spending_need_a_category(client, run, provider) -> None:
    account = _account(run, provider)
    category = run(provider.categories.list_categories, OWNER_USER_ID)[0]
    old = TODAY - timedelta(days=31)
    _tx(run, provider, account, "OLD", "-5.00", when=old)
    _tx(run, provider, account, "PENDING", "-5.00", is_pending=True)
    _tx(run, provider, account, "TRANSFER", "-5.00", is_transfer=True)
    _tx(run, provider, account, "IGNORED", "-5.00", is_ignored=True)
    _tx(run, provider, account, "FILED", "-5.00", category_id=category.id)
    assert _waiting(run, provider) == []


def test_accounts_that_dont_count_never_need_a_category(client, run, provider) -> None:
    account = _account(run, provider, cash_flow="none")
    _tx(run, provider, account, "BUY VTI", "-500.00")
    assert _waiting(run, provider) == []


def test_the_uncategorized_list_matches_the_count(client, run, provider) -> None:
    account = _account(run, provider)
    _tx(run, provider, account, "MYSTERY", "-5.00")
    _tx(run, provider, account, "STILL PENDING", "-7.00", is_pending=True)
    page = client.get("/transactions?category_id=none").text
    assert "MYSTERY" in page and "STILL PENDING" not in page


# --- Budgets ---------------------------------------------------------------------------


def _budget(run, provider, spent: str, budget="100"):
    category = run(provider.categories.list_categories, OWNER_USER_ID)[0]
    run(
        provider.budgets.set_category_budget,
        OWNER_USER_ID,
        category.id,
        f"{TODAY:%Y-%m}",
        Decimal(budget),
    )
    account = _account(run, provider)
    _tx(run, provider, account, "SHOP", f"-{spent}", category_id=category.id, when=TODAY)
    return category


def test_over_budget(client, run, provider) -> None:
    category = _budget(run, provider, "101")
    assert _texts(run(rules.budgets_exceeded, _facts(provider), PREFS)) == [
        f"{category.name} is over budget"
    ]


def test_exactly_on_budget_is_not_over(client, run, provider) -> None:
    _budget(run, provider, "100")
    assert run(rules.budgets_exceeded, _facts(provider), PREFS) == []


def test_past_a_chosen_percent(client, run, provider) -> None:
    category = _budget(run, provider, "80")
    prefs = NotificationPrefs(budget_percent=80)
    assert _texts(run(rules.budgets_exceeded, _facts(provider), prefs)) == [
        f"{category.name} is past 80% of its budget"
    ]
    assert run(rules.budgets_exceeded, _facts(provider), NotificationPrefs(budget_percent=90)) == []


def test_getting_close_then_going_over_are_different_alerts(client, run, provider) -> None:
    prefs = NotificationPrefs(budget_percent=80)
    category = _budget(run, provider, "85")
    near = run(rules.budgets_exceeded, _facts(provider), prefs)[0].key
    account = _account(run, provider)
    _tx(run, provider, account, "MORE", "-50.00", category_id=category.id, when=TODAY)
    over = run(rules.budgets_exceeded, _facts(provider), prefs)[0].key
    assert near != over and f"{TODAY:%Y-%m}" in over


# --- Large transactions ----------------------------------------------------------------


LARGE = NotificationPrefs(large_tx=True, large_amount=Decimal("500"))


def _synced(run, provider, connection=None, age_days=30, **kw):
    """A linked account that has existed for a while, so what arrives now is new."""
    connection = connection or _connection(run, provider)
    account = _linked(run, provider, connection, **kw)
    account = run(provider.accounts.get_account, account.id)
    return _backdate(run, account, age_days)


def _backdate(run, account, days):
    async def update() -> None:
        from kash.db.models import AccountModel
        from kash.db.session import get_session_factory

        async with get_session_factory()() as session:
            model = await session.get(AccountModel, account.id)
            model.created_at = NOW - timedelta(days=days)
            await session.commit()

    run(update)
    return account


def _sync_tx(run, provider, account, description, amount, **kw):
    return _tx(run, provider, account, description, amount, source=TransactionSource.SYNC, **kw)


def _large(run, provider, prefs=LARGE) -> list[str]:
    return _texts(run(rules.large_transactions, _facts(provider), prefs))


def test_a_large_charge_alerts_with_the_merchant_name(client, run, provider) -> None:
    account = _synced(run, provider)
    tx = _sync_tx(run, provider, account, "AMZN 123", "-500.00", merchant_name="Amazon")
    alerts = run(rules.large_transactions, _facts(provider), LARGE)
    assert _texts(alerts) == ["Large transaction at Amazon"]
    assert alerts[0].key == str(tx.id)


def test_below_the_amount_is_quiet(client, run, provider) -> None:
    _sync_tx(run, provider, _synced(run, provider), "SHOP", "-499.99")
    assert _large(run, provider) == []


def test_bank_text_loses_anything_that_could_be_an_amount(client, run, provider) -> None:
    account = _synced(run, provider)
    _sync_tx(run, provider, account, "BEST BUY #1234 $612.40 SEATTLE", "-612.40")
    assert _large(run, provider) == ["Large transaction at BEST BUY SEATTLE"]


@pytest.mark.parametrize("description", [NO_DESCRIPTION, "12345 6789"])
def test_with_no_payee_it_names_the_account(client, run, provider, description) -> None:
    account = _synced(run, provider, name="Checking")
    _sync_tx(run, provider, account, description, "-600.00")
    assert _large(run, provider) == ["Large transaction on Checking"]


def test_a_paycheck_is_not_a_large_transaction(client, run, provider) -> None:
    _sync_tx(run, provider, _synced(run, provider), "ACME PAYROLL", "3000.00")
    assert _large(run, provider) == []


def test_a_hold_waits_until_it_posts(client, run, provider) -> None:
    """A hold can post under a new id at a new amount, which would say it twice."""
    _sync_tx(run, provider, _synced(run, provider), "HOTEL", "-800.00", is_pending=True)
    assert _large(run, provider) == []


@pytest.mark.parametrize("extra", [{"is_transfer": True}, {"is_ignored": True}])
def test_transfers_and_ignored_are_quiet(client, run, provider, extra) -> None:
    _sync_tx(run, provider, _synced(run, provider), "TO SAVINGS", "-2000.00", **extra)
    assert _large(run, provider) == []


def test_a_transfer_category_is_quiet(client, run, provider) -> None:
    category = run(
        provider.categories.create_category,
        Category(user_id=OWNER_USER_ID, name="Card payment", is_transfer=True),
    )
    account = _synced(run, provider)
    _sync_tx(run, provider, account, "VISA", "-900.00", category_id=category.id)
    assert _large(run, provider) == []


def test_a_new_accounts_history_is_not_news(client, run, provider) -> None:
    connection = _connection(run, provider)
    account = _linked(run, provider, connection)  # just added: this is its first import
    _sync_tx(run, provider, account, "RENT", "-1500.00")
    assert _large(run, provider) == []


def test_entered_by_hand_is_not_news(client, run, provider) -> None:
    _tx(run, provider, _synced(run, provider), "COUCH", "-900.00")
    assert _large(run, provider) == []


def test_only_the_last_week_counts(client, run, provider) -> None:
    account = _synced(run, provider)
    _sync_tx(run, provider, account, "OLD", "-900.00", when=TODAY - timedelta(days=8))
    _sync_tx(run, provider, account, "RECENT", "-900.00", when=TODAY - timedelta(days=7))
    assert _large(run, provider) == ["Large transaction at RECENT"]


def test_accounts_that_dont_count_are_quiet(client, run, provider) -> None:
    account = _synced(run, provider, cash_flow="none")
    _sync_tx(run, provider, account, "BUY VTI", "-5000.00")
    assert _large(run, provider) == []


# --- Low balances ----------------------------------------------------------------------


def _limit(account, amount: str = "200") -> NotificationPrefs:
    return NotificationPrefs(low_balance=True, balance_limits={str(account.id): Decimal(amount)})


def _low(run, provider, prefs) -> list[str]:
    return _texts(run(rules.low_balances, _facts(provider), prefs))


def test_a_balance_under_its_limit_alerts(client, run, provider) -> None:
    account = _account(run, provider, name="Checking", balance="199.99")
    assert _low(run, provider, _limit(account)) == ["Checking is below your limit"]


def test_exactly_on_the_limit_is_fine(client, run, provider) -> None:
    account = _account(run, provider, balance="200.00")
    assert _low(run, provider, _limit(account)) == []


def test_no_limit_no_alert(client, run, provider) -> None:
    _account(run, provider, balance="1.00")
    assert _low(run, provider, NotificationPrefs(low_balance=True)) == []


def test_each_account_has_its_own_limit(client, run, provider) -> None:
    checking = _account(run, provider, name="Checking", balance="150.00")
    savings = _account(run, provider, name="Savings", balance="150.00")
    prefs = NotificationPrefs(
        low_balance=True,
        balance_limits={str(checking.id): Decimal("100"), str(savings.id): Decimal("200")},
    )
    assert _low(run, provider, prefs) == ["Savings is below your limit"]


def test_pending_charges_count_like_on_screen(client, run, provider) -> None:
    connection = _connection(run, provider)
    account = _linked(run, provider, connection, balance="250.00")
    _tx(run, provider, account, "GROCERIES", "-75.00", is_pending=True)
    assert len(_low(run, provider, _limit(account))) == 1


@pytest.mark.parametrize(
    "kind", [AccountType.CREDIT_CARD, AccountType.LOAN, AccountType.INVESTMENT]
)
def test_debts_and_investments_are_never_low(client, run, provider, kind) -> None:
    account = _account(run, provider, balance="5.00", account_type=kind)
    assert _low(run, provider, _limit(account)) == []


@pytest.mark.parametrize(
    "status", [BankConnectionStatus.ERROR, BankConnectionStatus.REAUTH_REQUIRED]
)
def test_a_broken_connections_balance_means_nothing(client, run, provider, status) -> None:
    connection = _connection(run, provider, status=status)
    account = _linked(run, provider, connection, balance="5.00")
    prefs = _limit(account)
    assert _low(run, provider, prefs) == []
    assert run(rules.recovered_balances, _facts(provider), prefs) == []


def test_a_stale_balance_neither_alerts_nor_recovers(client, run, provider) -> None:
    connection = _connection(run, provider)
    low = _linked(run, provider, connection, name="A", balance="5", as_of=NOW - timedelta(days=6))
    high = _linked(run, provider, connection, name="B", balance="900", as_of=NOW - timedelta(6))
    assert _low(run, provider, _limit(low)) == []
    assert run(rules.recovered_balances, _facts(provider), _limit(high)) == []


def test_recovering_is_reported_for_rearming(client, run, provider) -> None:
    account = _account(run, provider, balance="500.00")
    assert run(rules.recovered_balances, _facts(provider), _limit(account)) == [str(account.id)]


# --- Messages --------------------------------------------------------------------------


def _rule(kind: str) -> rules.Rule:
    return next(r for r in rules.RULES if r.kind == kind)


def _alert(name: str, text: str = "") -> rules.Alert:
    return rules.Alert(name, name, text or f"{name} is 3 days overdue")


def test_one_thing_gets_its_own_sentence() -> None:
    message = rules.build_message(_rule("bill_overdue"), [_alert("Netflix")], TODAY)
    assert (message.title, message.body, message.url) == (
        "Bill overdue",
        "Netflix is 3 days overdue",
        "/bills",
    )


@pytest.mark.parametrize(
    ("names", "title", "body"),
    [
        (["A", "B"], "2 bills overdue", "A and B"),
        (["A", "B", "C"], "3 bills overdue", "A, B and C"),
        (["A", "B", "C", "D", "E"], "5 bills overdue", "A, B, C and 2 more"),
    ],
)
def test_several_things_are_grouped(names, title, body) -> None:
    rule = _rule("bill_overdue")
    message = rules.build_message(rule, [_alert(n) for n in names], TODAY)
    assert (message.title, message.body) == (title, body)


def test_a_bill_overdue_twice_counts_once_by_its_latest_date() -> None:
    alerts = [
        rules.Alert("new", "Netflix", "Netflix is 8 days overdue"),
        rules.Alert("old", "Netflix", "Netflix is 38 days overdue"),
    ]
    message = rules.build_message(_rule("bill_overdue"), alerts, TODAY)
    assert message.body == "Netflix is 8 days overdue"


def test_the_category_link_covers_what_was_counted() -> None:
    alert = rules.Alert("t", "transactions", "2 transactions need a category")
    message = rules.build_message(_rule("needs_category"), [alert], date(2026, 11, 1))
    assert message.url == "/transactions?category_id=none&start=2026-10-02"
    assert message.body == "2 transactions need a category"


def test_the_large_transaction_link_covers_the_week_it_looks_at() -> None:
    message = rules.build_message(_rule("large_tx"), [_alert("Amazon")], date(2026, 11, 8))
    assert message.url == "/transactions?start=2026-11-01"


def test_sync_problems_expire_sooner_than_digests() -> None:
    sync = rules.build_message(_rule("sync"), [_alert("Chase")], TODAY)
    daily = rules.build_message(_rule("bill_due"), [_alert("Rent")], TODAY)
    assert sync.ttl < daily.ttl


def test_tags_dont_replace_yesterdays_message() -> None:
    today = rules.build_message(_rule("bill_due"), [_alert("Rent")], TODAY)
    tomorrow = rules.build_message(_rule("bill_due"), [_alert("Rent")], TODAY + timedelta(days=1))
    assert today.tag != tomorrow.tag


def test_no_rule_puts_an_amount_in_its_text(client, run, provider) -> None:
    account = _synced(run, provider, balance="12.34")
    _sync_tx(run, provider, account, "DEPOSIT HOLD 612.40", "-612.40")
    prefs = NotificationPrefs(
        large_tx=True, low_balance=True, balance_limits={str(account.id): Decimal("15.49")}
    )
    _due(run, provider, _bill(run, provider, account=account), 5)
    _due(run, provider, _bill(run, provider, "Rent"), -1)
    _tx(run, provider, account, "MYSTERY 12.34", "-12.34")
    _budget(run, provider, "150")
    facts = _facts(provider)
    found = {rule.kind: run(rule.find, facts, prefs) for rule in rules.RULES}
    assert all(found[k] for k in ("large_tx", "low_balance", "bill_due", "needs_category"))
    for alert in [a for alerts in found.values() for a in alerts]:
        assert "$" not in alert.text
        for amount in ("15.49", "12.34", "612"):
            assert amount not in alert.text


# --- Preferences -----------------------------------------------------------------------


def test_preferences_survive_being_stored() -> None:
    chosen = NotificationPrefs(
        hour=21,
        bill_due=False,
        overdue_days=7,
        budget_percent=80,
        large_tx=True,
        large_amount=Decimal("250.50"),
        low_balance=True,
        balance_limits={"some-account": Decimal("75.25")},
    )
    assert notification_prefs.from_stored(notification_prefs.to_stored(chosen)) == chosen


@pytest.mark.parametrize(
    "stored",
    [
        None,
        "nonsense",
        {},
        {"hour": 99, "bill_overdue": "yes", "bill_due": {"on": "yes", "days": 999}},
        {"hour": "8", "budget": {"percent": 3}},
        {"large_tx": {"amount": "lots"}, "low_balance": {"limits": {"a": "-5", "b": "x"}}},
    ],
)
def test_bad_preferences_fall_back_to_the_defaults(stored) -> None:
    assert notification_prefs.from_stored(stored) == NotificationPrefs()
