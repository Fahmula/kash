"""Balances include pending transactions: a bank's balance leaves them out until they
post, though they are already listed."""

from datetime import date, timedelta
from decimal import Decimal
from uuid import uuid4

from kash.domain.models import (
    Account,
    AccountType,
    BalanceSnapshot,
    BankConnection,
    BankConnectionStatus,
)
from kash.owner import OWNER_USER_ID
from kash.services.ledger import balances_after_pending, pending_effect
from kash.services.reports import balance_series
from kash.services.security import encrypt_credentials
from tests.test_ui import _account, _tx


def _linked(balance: str, account_type: AccountType = AccountType.CHECKING) -> Account:
    return Account(
        user_id=OWNER_USER_ID,
        connection_id=uuid4(),
        name="Bank account",
        account_type=account_type,
        current_balance=Decimal(balance),
    )


def test_pending_charges_lower_a_bank_balance_and_raise_a_debt() -> None:
    charges = Decimal("-60.25")
    checking = _linked("1000.00")
    card = _linked("-300.00", AccountType.CREDIT_CARD)
    # some banks report what you owe as a positive amount: a charge still adds to it
    loan_owed = _linked("300.00", AccountType.LOAN)
    manual = checking.model_copy(update={"id": uuid4(), "connection_id": None})

    assert pending_effect(checking, charges) == charges
    assert pending_effect(card, charges) == charges
    assert pending_effect(loan_owed, charges) == -charges
    assert pending_effect(manual, charges) == 0  # Kash keeps its balance itself

    pending = {checking.id: charges, card.id: charges, loan_owed.id: charges, manual.id: charges}
    assert balances_after_pending([checking, card, loan_owed, manual], pending) == {
        checking.id: Decimal("939.75"),
        card.id: Decimal("-360.25"),
        loan_owed.id: Decimal("360.25"),
        manual.id: Decimal("1000.00"),
    }
    assert balances_after_pending([checking], {}) == {checking.id: Decimal("1000.00")}


def test_only_todays_point_of_a_balance_series_includes_pending() -> None:
    today = date(2026, 10, 10)
    checking = _linked("1000.00")
    yesterday = today - timedelta(days=1)
    snapshots = [BalanceSnapshot(account_id=checking.id, date=yesterday, balance=Decimal("990"))]

    series = balance_series(
        [checking], [], snapshots, [yesterday, today], today, {checking.id: Decimal("-25.50")}
    )

    assert series == [(yesterday, Decimal("990")), (today, Decimal("974.50"))]


def _connection(run, provider) -> BankConnection:
    return run(
        provider.bank_connections.create_connection,
        BankConnection(
            user_id=OWNER_USER_ID,
            provider_name="mock",
            institution_name="Bank",
            encrypted_credentials=encrypt_credentials("mock-access-url"),
            status=BankConnectionStatus.ACTIVE,
        ),
    )


def test_accounts_page_shows_balances_after_pending(client, run, provider) -> None:
    conn = _connection(run, provider)
    checking = _account(run, provider, balance="1000.00", connection_id=conn.id)
    card = _account(
        run,
        provider,
        name="Store Card",
        balance="-300.00",
        account_type=AccountType.CREDIT_CARD,
        connection_id=conn.id,
    )
    _tx(run, provider, checking, "COFFEE", "-25.50", is_pending=True)
    _tx(run, provider, checking, "GROCERIES", "-10.00")  # posted: in the bank's balance
    _tx(run, provider, card, "HARDWARE", "-40.00", is_pending=True)
    _tx(run, provider, card, "LUNCH", "-20.25", is_pending=True)

    assert run(provider.transactions.pending_totals, OWNER_USER_ID) == {
        checking.id: Decimal("-25.50"),
        card.id: Decimal("-60.25"),
    }
    page = client.get("/accounts").text
    assert "$974.50" in page
    assert "$1,000.00 posted" in page and "-$25.50 pending" in page
    assert "-$360.25" in page
    assert "-$300.00 posted" in page and "-$60.25 pending" in page
    assert "$614.25" in page  # net worth: 974.50 - 360.25


def test_manual_account_balance_ignores_pending(client, run, provider) -> None:
    wallet = _account(run, provider, name="Wallet", balance="500.00")
    _tx(run, provider, wallet, "SNACK", "-20.00", is_pending=True)

    page = client.get("/accounts").text
    assert "$500.00" in page and "$480.00" not in page
    assert " posted" not in page


def test_dashboard_balance_includes_pending(client, run, provider) -> None:
    conn = _connection(run, provider)
    checking = _account(run, provider, balance="1000.00", connection_id=conn.id)
    _tx(run, provider, checking, "COFFEE", "-25.50", is_pending=True)

    summary = run(provider.dashboard.get_summary, OWNER_USER_ID)
    assert summary.total_banking_balance == Decimal("974.50")
    assert summary.available_funds == Decimal("974.50")
    assert summary.total_net_worth == Decimal("974.50")
    assert "$974.50" in client.get("/").text
