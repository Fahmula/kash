"""Bank sync: reconnected banks reuse accounts, and a sync never leaves balances ahead
of transactions (or drops transactions).

Every test uses a scripted bank (no SimpleFIN, no network) against a throwaway
in-memory database.
"""

import asyncio
import logging
from collections import Counter
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import httpx
import pytest

from kash.db.models import ProfileModel, UserModel
from kash.db.repositories.provider import DatabaseDataProvider
from kash.db.session import create_engine_and_factory, init_db
from kash.domain.models import (
    Account,
    AccountType,
    BankConnection,
    BankConnectionStatus,
    Category,
    ExternalAccount,
    ExternalAccountSet,
    ExternalTransaction,
)
from kash.services.bank.exceptions import (
    BankAuthenticationError,
    BankNetworkError,
    BankRateLimitError,
)
from kash.services.bank.identity import seen_twice
from kash.services.bank.simplefin import SimpleFINProvider, reset_rate_limit_tracker
from kash.services.bank.sync import ALREADY_RUNNING, BankSyncService
from kash.services.security import encrypt_credentials
from tests.fakes import ScriptedBankProvider

NOW = datetime.now(UTC)
AS_OF_1 = NOW - timedelta(hours=6)
AS_OF_2 = NOW - timedelta(hours=1)


def account(
    ext_id: str,
    name: str = "Everyday Checking 1234",
    balance: str = "100.00",
    mask: str | None = "1234",
    org: str | None = "org-1",
    as_of: datetime = AS_OF_1,
    kind: AccountType = AccountType.CHECKING,
    currency: str = "USD",
    login: str | None = None,
) -> ExternalAccount:
    return ExternalAccount(
        external_id=ext_id,
        name=name,
        account_type=kind,
        currency=currency,
        current_balance=Decimal(balance),
        mask=mask,
        institution_id=org,
        balance_as_of=as_of,
        login_id=login,
    )


def card(ext_id: str, mask: str, balance: str = "-50.00", **kwargs) -> ExternalAccount:
    kwargs.setdefault("name", f"Visa {mask}")
    return account(ext_id, mask=mask, balance=balance, kind=AccountType.CREDIT_CARD, **kwargs)


def naive(d: datetime | None) -> datetime | None:
    """SQLite returns datetimes without a time zone."""
    return d.replace(tzinfo=None) if d else d


def tx(
    ext_id: str,
    acc: str,
    amount: str,
    desc: str,
    days_ago: float = 1,
    pending: bool = False,
) -> ExternalTransaction:
    return ExternalTransaction(
        external_id=ext_id,
        account_external_id=acc,
        posted_at=NOW - timedelta(days=days_ago),
        amount=Decimal(amount),
        description=desc,
        is_pending=pending,
    )


@pytest.fixture
async def env():
    engine, factory = create_engine_and_factory("sqlite+aiosqlite:///:memory:")
    await init_db(engine)
    user_id = uuid4()
    async with factory() as session:
        session.add(UserModel(id=user_id, email="sync@example.test", hashed_password="pw"))
        session.add(
            ProfileModel(id=user_id, kind="personal", name="Personal", owner_user_id=user_id)
        )
        await session.commit()
    provider = DatabaseDataProvider(session_factory=factory)
    bank = ScriptedBankProvider()
    connection = await provider.bank_connections.create_connection(
        BankConnection(
            user_id=user_id,
            provider_name="scripted",
            institution_name="SimpleFIN (bridge)",
            encrypted_credentials=encrypt_credentials("https://user:secret@bridge.example/sfin"),
        )
    )
    service = BankSyncService(provider, providers={"scripted": bank})

    class Env:
        pass

    e = Env()
    e.provider, e.user_id, e.bank, e.connection, e.service = (
        provider,
        user_id,
        bank,
        connection,
        service,
    )

    async def sync(**kwargs):
        return await service.sync_connection(connection.id, user_id, **kwargs)

    async def accounts():
        return await provider.accounts.list_accounts(user_id, include_inactive=True)

    async def transactions(account_id=None):
        return await provider.transactions.list_transactions(
            user_id, account_id=account_id, limit=1000
        )

    e.sync, e.accounts, e.transactions = sync, accounts, transactions
    yield e
    await engine.dispose()


# ==============================================================================
# Task 1: account identity (reconnects, replaced cards, new accounts)
# ==============================================================================


async def _connection(env):
    return await env.provider.bank_connections.get_connection(env.connection.id)


def checking() -> ExternalAccount:
    return account("ACT-chk", name="Everyday Checking 0001", mask="0001")


async def _visa_with_history(env):
    """A checking account and a Visa ••1234 with history (one transaction categorized)."""
    env.bank.answer = ExternalAccountSet(
        accounts=[checking(), card("ACT-1234", "1234")],
        transactions=[
            tx("TRN-1", "ACT-1234", "-20.00", "BOOKSTORE", days_ago=40),
            tx("TRN-2", "ACT-1234", "-9.99", "STREAMING", days_ago=10),
        ],
    )
    await env.sync()
    visa = next(a for a in await env.accounts() if a.external_id == "ACT-1234")
    streaming = next(
        t for t in await env.transactions(visa.id) if t.original_description == "STREAMING"
    )
    category = await env.provider.categories.create_category(
        Category(user_id=env.user_id, name="Subscriptions")
    )
    streaming.category_id = category.id
    await env.provider.transactions.update_transaction(streaming)
    return visa, category


async def _descriptions(env, account_id):
    return sorted(t.original_description for t in await env.transactions(account_id))


async def test_first_sync_never_asks(env) -> None:
    """A fresh connection adds everything, even two cards at one bank."""
    env.bank.answer = ExternalAccountSet(
        accounts=[
            account("ACT-1"),
            account("ACT-2", name="Savings 5678", mask="5678", kind=AccountType.SAVINGS),
            account("ACT-3", name="Brokerage", mask=None, kind=AccountType.INVESTMENT),
            card("ACT-4", "1111"),
            card("ACT-5", "2222"),
        ],
        transactions=[tx("TRN-1", "ACT-1", "-1.00", "A", days_ago=30)],
    )
    result = await env.sync(trigger="initial")
    assert (result.outcome, result.new_accounts_count, result.new_transactions_count) == (
        "ok",
        5,
        1,
    )
    assert (await _connection(env)).pending_accounts == []
    assert len(env.bank.calls) == 1  # a first sync already asks for 90 days
    accounts = await env.accounts()
    assert {a.institution_id for a in accounts} == {"org-1"}
    assert "Visa 1111" in {a.provider_account_name for a in accounts}


async def test_reconnect_with_new_ids_reuses_accounts_and_history(env) -> None:
    env.bank.answer = ExternalAccountSet(
        accounts=[
            account("ACT-old-chk"),
            account("ACT-old-sav", name="Savings 5678", mask="5678", balance="900.00"),
        ],
        transactions=[
            tx("TRN-a", "ACT-old-chk", "-12.34", "COFFEE SHOP", days_ago=1),
            tx("TRN-b", "ACT-old-chk", "-50.00", "GROCERY MART", days_ago=1.5),
            tx("TRN-c", "ACT-old-sav", "1.25", "INTEREST", days_ago=1),
        ],
    )
    first = await env.sync()
    assert first.outcome == "ok" and first.new_accounts_count == 2
    before = {a.name: a for a in await env.accounts()}
    coffee = next(t for t in await env.transactions() if t.original_description == "COFFEE SHOP")
    category = await env.provider.categories.create_category(
        Category(user_id=env.user_id, name="Coffee")
    )
    coffee.category_id = category.id
    coffee.notes = "with Sam"
    await env.provider.transactions.update_transaction(coffee)

    # Removed and re-added in SimpleFIN: every account and transaction id is new.
    env.bank.answer = ExternalAccountSet(
        accounts=[
            account("ACT-new-chk", balance="80.00", as_of=AS_OF_2),
            account("ACT-new-sav", name="Savings 5678", mask="5678", balance="901.25"),
        ],
        transactions=[
            tx("TRN-a2", "ACT-new-chk", "-12.34", "COFFEE SHOP", days_ago=1),
            tx("TRN-b2", "ACT-new-chk", "-50.00", "GROCERY MART", days_ago=1.5),
            tx("TRN-d2", "ACT-new-chk", "-7.66", "BAKERY", days_ago=0.5),
            tx("TRN-c2", "ACT-new-sav", "1.25", "INTEREST", days_ago=1),
        ],
    )
    second = await env.sync()

    assert second.outcome == "ok", second.warnings
    assert (second.new_accounts_count, second.relinked_accounts_count) == (0, 2)
    after = {a.name: a for a in await env.accounts()}
    assert set(after) == set(before)  # no duplicate accounts
    checking = after["Everyday Checking 1234"]
    assert checking.id == before["Everyday Checking 1234"].id
    assert checking.external_id == "ACT-new-chk"
    assert checking.current_balance == Decimal("80.00")
    # Old transactions matched (not duplicated), the new one imported, edits kept.
    txs = await env.transactions(checking.id)
    assert sorted(t.original_description for t in txs) == ["BAKERY", "COFFEE SHOP", "GROCERY MART"]
    kept = next(t for t in txs if t.original_description == "COFFEE SHOP")
    assert (kept.id, kept.category_id, kept.notes) == (coffee.id, category.id, "with Sam")
    assert kept.external_id == "TRN-a2"  # follows the bank's new id from now on
    assert (await _connection(env)).pending_accounts == []  # nothing needed asking

    # And the syncs after it change nothing
    for _ in range(2):
        again = await env.sync(force_window_days=90)
        assert (again.new_accounts_count, again.relinked_accounts_count) == (0, 0)
        assert again.new_transactions_count == 0
    assert len(await env.accounts()) == 2 and len(await env.transactions()) == 4


async def test_reconnect_matches_reference_numbers_masked_differently(env) -> None:
    """Regression: after a bank was re-added in SimpleFIN, two Zelle transfers were
    imported twice: Kash had "...XXXX1358..." and the bank sent "...88881358..."."""
    env.bank.answer = ExternalAccountSet(
        accounts=[account("ACT-old")],
        transactions=[
            tx("TRN-a", "ACT-old", "-1000.00", "To M / C TRNSFRXXXX1358 - ZELLE", days_ago=8),
            tx("TRN-b", "ACT-old", "50.00", "Deposit S / S POP XXXX0042 - ZELLE", days_ago=5),
        ],
    )
    await env.sync()
    saved = {t.external_id: t.id for t in await env.transactions()}

    env.bank.answer = ExternalAccountSet(
        accounts=[account("ACT-new")],
        transactions=[
            tx("TRN-a2", "ACT-new", "-1000.00", "To M / C TRNSFR88881358 - ZELLE", days_ago=8),
            tx("TRN-b2", "ACT-new", "50.00", "Deposit S / S POP 88850042 - ZELLE", days_ago=5),
            # Same day and amount, another reference number: another transfer
            tx("TRN-c2", "ACT-new", "50.00", "Deposit S / S POP 88850077 - ZELLE", days_ago=5),
        ],
    )
    result = await env.sync()

    assert (result.relinked_accounts_count, result.new_transactions_count) == (1, 1)
    after = {t.external_id: t.id for t in await env.transactions()}
    assert after.keys() == {"TRN-a2", "TRN-b2", "TRN-c2"}
    assert (after["TRN-a2"], after["TRN-b2"]) == (saved["TRN-a"], saved["TRN-b"])


async def test_reconnect_after_the_bank_reworded_a_transaction(env) -> None:
    """A transaction the bank renamed under the same id is still recognized when the
    ids change later (bank re-added), though Kash keeps the description it first saw."""
    env.bank.answer = ExternalAccountSet(
        accounts=[account("ACT-old")],
        transactions=[tx("TRN-a", "ACT-old", "-4.50", "PURCHASE AUTHORIZED COFFEE", days_ago=1)],
    )
    await env.sync()
    env.bank.answer = ExternalAccountSet(
        accounts=[account("ACT-old")],
        transactions=[tx("TRN-a", "ACT-old", "-4.50", "COFFEE SHOP", days_ago=1)],
    )
    assert (await env.sync()).new_transactions_count == 0

    env.bank.answer = ExternalAccountSet(
        accounts=[account("ACT-new")],
        transactions=[tx("TRN-a2", "ACT-new", "-4.50", "COFFEE SHOP", days_ago=1)],
    )
    result = await env.sync()
    assert (result.relinked_accounts_count, result.new_transactions_count) == (1, 0)
    (kept,) = await env.transactions()
    assert (kept.external_id, kept.original_description) == ("TRN-a2", "PURCHASE AUTHORIZED COFFEE")


async def test_repeated_syncs_are_idempotent(env) -> None:
    env.bank.answer = ExternalAccountSet(
        accounts=[account("ACT-1")],
        transactions=[
            tx("TRN-1", "ACT-1", "-5.00", "A", days_ago=1),
            tx("TRN-2", "ACT-1", "-6.00", "B", days_ago=1, pending=True),
        ],
    )
    for _ in range(3):
        result = await env.sync(force_window_days=90)
        assert result.outcome == "ok"
    assert len(await env.accounts()) == 1
    assert len(await env.transactions()) == 2
    assert result.duplicate_transactions_count == 2 and result.new_transactions_count == 0


async def test_replaced_card_old_card_gone(env) -> None:
    """Card ••1234 replaced by ••5678; SimpleFIN drops the old card. Asked once; the
    old account keeps its history and continues with the new card."""
    visa, category = await _visa_with_history(env)
    env.bank.answer = ExternalAccountSet(
        accounts=[checking(), card("ACT-5678", "5678", balance="-12.00")],
        transactions=[tx("TRN-9", "ACT-5678", "-12.00", "GROCERY", days_ago=1)],
    )
    held_sync = await env.sync()
    assert (held_sync.new_accounts_count, held_sync.relinked_accounts_count) == (0, 0)
    assert held_sync.outcome == "partial" and "is it new, or replacing" in held_sync.warnings[0]
    (held,) = (await _connection(env)).pending_accounts
    assert held.suggested_ids[0] == visa.id  # preselected
    assert len(await env.accounts()) == 2 and await _descriptions(env, visa.id) == [
        "BOOKSTORE",
        "STREAMING",
    ]

    result = await env.service.link_pending_account(
        env.connection.id, env.user_id, "ACT-5678", visa.id
    )
    assert result.outcome == "ok" and result.new_accounts_count == 0
    kept = {a.id: a for a in await env.accounts()}[visa.id]
    assert (kept.external_id, kept.mask, kept.name) == ("ACT-5678", "5678", "Visa 5678")
    assert kept.current_balance == Decimal("-12.00")
    assert await _descriptions(env, visa.id) == ["BOOKSTORE", "GROCERY", "STREAMING"]
    streaming = next(
        t for t in await env.transactions(visa.id) if t.original_description == "STREAMING"
    )
    assert streaming.category_id == category.id
    conn = await _connection(env)
    assert conn.pending_accounts == [] and conn.retired_account_ids == ["ACT-1234"]

    again = await env.sync()  # asked only once
    assert (again.outcome, again.new_accounts_count) == ("ok", 0)
    assert len(await env.accounts()) == 2


async def test_replaced_card_that_repeats_the_old_history(env) -> None:
    """The new card brings the old card's transactions under new ids: not doubled."""
    visa, category = await _visa_with_history(env)
    env.bank.answer = ExternalAccountSet(
        accounts=[checking(), card("ACT-5678", "5678")],
        transactions=[
            tx("TRN-1b", "ACT-5678", "-20.00", "BOOKSTORE", days_ago=40),
            tx("TRN-2b", "ACT-5678", "-9.99", "STREAMING", days_ago=10),
            tx("TRN-9", "ACT-5678", "-12.00", "GROCERY", days_ago=1),
        ],
    )
    await env.sync()
    await env.service.link_pending_account(env.connection.id, env.user_id, "ACT-5678", visa.id)
    txs = await env.transactions(visa.id)
    assert sorted(t.original_description for t in txs) == ["BOOKSTORE", "GROCERY", "STREAMING"]
    streaming = next(t for t in txs if t.original_description == "STREAMING")
    assert (streaming.category_id, streaming.external_id) == (category.id, "TRN-2b")
    assert (await env.sync(force_window_days=90)).new_transactions_count == 0


async def test_replaced_card_while_the_bank_still_reports_the_old_one(env) -> None:
    """The old card keeps showing (at $0) next to the new one, both with the history:
    after the answer the old card is ignored; nothing is doubled or re-asked."""
    visa, _ = await _visa_with_history(env)
    env.bank.answer = ExternalAccountSet(
        accounts=[
            checking(),
            card("ACT-1234", "1234", balance="0.00"),
            card("ACT-5678", "5678", balance="-12.00"),
        ],
        transactions=[
            tx("TRN-1", "ACT-1234", "-20.00", "BOOKSTORE", days_ago=40),
            tx("TRN-2", "ACT-1234", "-9.99", "STREAMING", days_ago=10),
            tx("TRN-1b", "ACT-5678", "-20.00", "BOOKSTORE", days_ago=40),
            tx("TRN-2b", "ACT-5678", "-9.99", "STREAMING", days_ago=10),
            tx("TRN-9", "ACT-5678", "-12.00", "GROCERY", days_ago=1),
        ],
    )
    await env.sync()
    (held,) = (await _connection(env)).pending_accounts
    assert held.suggested_ids == [visa.id]
    await env.service.link_pending_account(env.connection.id, env.user_id, "ACT-5678", visa.id)

    for _ in range(2):  # the follow-up sync already ran; later ones stay the same
        result = await env.sync(force_window_days=90)
        assert (result.new_accounts_count, result.new_transactions_count) == (0, 0)
        assert (await _connection(env)).pending_accounts == []
    accounts = await env.accounts()
    assert len(accounts) == 2
    kept = next(a for a in accounts if a.id == visa.id)
    assert (kept.external_id, kept.current_balance) == ("ACT-5678", Decimal("-12.00"))
    assert await _descriptions(env, visa.id) == ["BOOKSTORE", "GROCERY", "STREAMING"]


async def test_second_card_at_the_same_bank(env) -> None:
    """Another card next to one you have: asked once; "new account" adds it."""
    visa, _ = await _visa_with_history(env)
    env.bank.answer = ExternalAccountSet(
        accounts=[
            checking(),
            card("ACT-1234", "1234"),
            card("ACT-7777", "7777", name="Travel Rewards 7777"),
        ],
        transactions=[tx("TRN-7", "ACT-7777", "-80.00", "AIRLINE", days_ago=35)],
    )
    held = await env.sync()
    assert held.new_accounts_count == 0
    (question,) = (await _connection(env)).pending_accounts
    assert question.suggested_ids == [visa.id]  # still reported, but the only card there

    result = await env.service.add_pending_account(env.connection.id, env.user_id, "ACT-7777")
    assert result.outcome == "ok"
    travel = next(a for a in await env.accounts() if a.external_id == "ACT-7777")
    assert await _descriptions(env, travel.id) == ["AIRLINE"]  # its history came in
    again = await env.sync()
    assert (again.outcome, again.new_accounts_count) == ("ok", 0)
    assert (await _connection(env)).pending_accounts == [] and len(await env.accounts()) == 3


async def test_new_bank_or_new_kind_is_added_without_asking(env) -> None:
    """A bank newly added in SimpleFIN, or a savings account next to a checking one."""
    await _visa_with_history(env)
    env.bank.answer = ExternalAccountSet(
        accounts=[
            checking(),
            card("ACT-1234", "1234"),
            account("ACT-sav", name="Savings 5678", mask="5678", kind=AccountType.SAVINGS),
            account("ACT-o2c", name="Checking 4321", mask="4321", org="org-2"),
            card("ACT-o2v", "8888", org="org-2"),
        ]
    )
    result = await env.sync()
    assert (result.outcome, result.new_accounts_count) == ("ok", 3)
    assert (await _connection(env)).pending_accounts == []


async def test_bank_changes_the_number_on_the_same_account(env) -> None:
    """Same SimpleFIN account, new card number: nothing to ask; the last 4 follow, and
    the name too unless the user renamed the account."""
    env.bank.answer = ExternalAccountSet(accounts=[card("ACT-1", "1234")])
    await env.sync()
    env.bank.answer = ExternalAccountSet(accounts=[card("ACT-1", "5678")])
    result = await env.sync()
    assert (result.new_accounts_count, result.relinked_accounts_count) == (0, 0)
    (acc,) = await env.accounts()
    assert (acc.mask, acc.name) == ("5678", "Visa 5678")

    acc.name = "Our Visa"
    await env.provider.accounts.update_account(acc)
    env.bank.answer = ExternalAccountSet(accounts=[card("ACT-1", "9999")])
    await env.sync()
    (acc,) = await env.accounts()
    assert (acc.mask, acc.name) == ("9999", "Our Visa")


async def test_new_account_on_existing_connection_gets_its_history(env) -> None:
    env.bank.answer = ExternalAccountSet(accounts=[account("ACT-1")])
    await env.sync()
    env.bank.answer = ExternalAccountSet(
        accounts=[account("ACT-1"), card("ACT-2", "7310", name="Store Card 7310")],
        transactions=[
            tx("TRN-1", "ACT-2", "-10.00", "RECENT", days_ago=1),
            tx("TRN-2", "ACT-2", "-20.00", "LAST MONTH", days_ago=30),
        ],
    )
    env.bank.calls.clear()
    result = await env.sync()
    assert result.new_accounts_count == 1 and result.new_transactions_count == 2
    assert env.bank.calls[1]["account_ids"] == ["ACT-2"]  # one extra request, that account only
    assert len(env.bank.calls) == 2


async def _two_cards_then_a_lookalike(env):
    """Two existing cards Kash can't tell apart, and the bank now sends a third id."""
    env.bank.answer = ExternalAccountSet(
        accounts=[
            card("ACT-1", "4444", name="Rewards Card 4444"),
            card("ACT-2", "4444", name="Rewards Card 4444"),
        ]
    )
    await env.sync()
    env.bank.answer = ExternalAccountSet(
        accounts=[card("ACT-3", "4444", name="Rewards Card 4444", balance="-12.00")],
        transactions=[
            tx("TRN-1", "ACT-3", "-12.00", "BOOKSTORE", days_ago=1),
            tx("TRN-2", "ACT-3", "-30.00", "GAS", days_ago=40),
        ],
    )
    return await env.sync()


async def test_lookalikes_are_never_guessed(env) -> None:
    result = await _two_cards_then_a_lookalike(env)
    assert (result.new_accounts_count, result.relinked_accounts_count) == (0, 0)
    assert result.skipped_transactions_count == 1  # its transactions wait too
    assert len(await env.accounts()) == 2 and await env.transactions() == []
    (held,) = (await _connection(env)).pending_accounts
    assert set(held.suggested_ids) == {a.id for a in await env.accounts()}
    assert "is it new, or replacing" in (await _connection(env)).last_error_message
    again = await env.sync()  # still held on every sync, still nothing created
    assert again.new_accounts_count == 0 and len(await env.accounts()) == 2


async def test_answers_are_checked(env) -> None:
    await _two_cards_then_a_lookalike(env)
    with pytest.raises(ValueError, match="no longer exists"):
        await env.service.link_pending_account(env.connection.id, env.user_id, "ACT-3", uuid4())
    euro = await env.provider.accounts.create_account(
        Account(
            user_id=env.user_id,
            name="Euro card",
            account_type=AccountType.CREDIT_CARD,
            currency="EUR",
        )
    )
    with pytest.raises(ValueError, match="same currency"):
        await env.service.link_pending_account(env.connection.id, env.user_id, "ACT-3", euro.id)
    with pytest.raises(ValueError, match="isn't waiting"):
        await env.service.add_pending_account(env.connection.id, env.user_id, "ACT-9")
    await env.service.add_pending_account(env.connection.id, env.user_id, "ACT-3")
    with pytest.raises(ValueError, match="isn't waiting"):  # answered twice (two tabs)
        await env.service.add_pending_account(env.connection.id, env.user_id, "ACT-3")
    assert len(await env.accounts()) == 4


async def test_account_without_digits(env) -> None:
    """Same name, no last 4 digits: shared transactions make it sure; without them, ask."""
    env.bank.answer = ExternalAccountSet(
        accounts=[account("ACT-1", name="Brokerage", mask=None)],
        transactions=[tx("TRN-1", "ACT-1", "-42.00", "FEE", days_ago=1)],
    )
    await env.sync()
    env.bank.answer = ExternalAccountSet(accounts=[account("ACT-2", name="Brokerage", mask=None)])
    held = await env.sync()
    assert (held.relinked_accounts_count, held.new_accounts_count) == (0, 0)
    assert len((await _connection(env)).pending_accounts) == 1

    env.bank.answer = ExternalAccountSet(
        accounts=[account("ACT-2", name="Brokerage", mask=None)],
        transactions=[tx("TRN-9", "ACT-2", "-42.00", "FEE", days_ago=1)],
    )
    sure = await env.sync()
    assert (sure.relinked_accounts_count, sure.new_accounts_count) == (1, 0)
    assert (await _connection(env)).pending_accounts == []
    assert len(await env.accounts()) == 1 and len(await env.transactions()) == 1


async def test_shared_transactions_count_however_the_bank_masks_numbers(env) -> None:
    env.bank.answer = ExternalAccountSet(
        accounts=[account("ACT-1", name="Brokerage", mask=None)],
        transactions=[tx("TRN-1", "ACT-1", "-42.00", "TRANSFER XXXX1358", days_ago=1)],
    )
    await env.sync()
    env.bank.answer = ExternalAccountSet(
        accounts=[account("ACT-2", name="Brokerage", mask=None)],
        transactions=[tx("TRN-9", "ACT-2", "-42.00", "TRANSFER 88881358", days_ago=1)],
    )
    result = await env.sync()
    assert (result.relinked_accounts_count, result.new_accounts_count) == (1, 0)
    assert len(await env.accounts()) == 1 and len(await env.transactions()) == 1


async def test_renamed_account_is_recognized_by_shared_transactions(env) -> None:
    env.bank.answer = ExternalAccountSet(
        accounts=[account("ACT-1")],
        transactions=[tx("TRN-1", "ACT-1", "-42.00", "UTILITY CO", days_ago=1)],
    )
    await env.sync()
    (acc,) = await env.accounts()
    acc.name = "Joint checking"  # renamed in Kash
    acc.provider_account_name = None  # as on accounts synced before 0017
    await env.provider.accounts.update_account(acc)

    env.bank.answer = ExternalAccountSet(
        accounts=[account("ACT-9", name="CHECKING ...1234")],
        transactions=[tx("TRN-9", "ACT-9", "-42.00", "UTILITY CO", days_ago=1)],
    )
    result = await env.sync()
    assert result.relinked_accounts_count == 1
    assert [a.id for a in await env.accounts()] == [acc.id]
    assert len(await env.transactions()) == 1


async def test_connection_removed_in_kash_and_added_again(env) -> None:
    """Same SimpleFIN account ids under a new Kash connection: the kept accounts are
    reused instead of duplicated."""
    env.bank.answer = ExternalAccountSet(
        accounts=[account("ACT-1")], transactions=[tx("TRN-1", "ACT-1", "-1.00", "X")]
    )
    await env.sync()
    await env.provider.bank_connections.delete_connection(env.connection.id)
    (detached,) = await env.accounts()
    assert detached.connection_id is None

    again = await env.provider.bank_connections.create_connection(
        BankConnection(
            user_id=env.user_id,
            provider_name="scripted",
            institution_name="SimpleFIN (bridge)",
            encrypted_credentials=encrypt_credentials("new-token"),
        )
    )
    result = await env.service.sync_connection(again.id, env.user_id)
    assert result.relinked_accounts_count == 1 and result.new_accounts_count == 0
    (acc,) = await env.accounts()
    assert (acc.id, acc.connection_id) == (detached.id, again.id)
    assert len(await env.transactions()) == 1


async def _second_connection(env) -> BankConnection:
    return await env.provider.bank_connections.create_connection(
        BankConnection(
            user_id=env.user_id,
            provider_name="scripted",
            institution_name="SimpleFIN (bridge)",
            encrypted_credentials=encrypt_credentials("second-token"),
        )
    )


async def test_a_second_connection_adds_only_what_kash_does_not_have(env) -> None:
    """A second token on the same SimpleFIN account sees the accounts the first one
    syncs (same ids) and a bank login added since: only the new accounts are added."""
    home = account("ACT-1", name="Rewards Checking 4821", mask="4821")
    env.bank.answer = ExternalAccountSet(
        accounts=[home], transactions=[tx("TRN-1", "ACT-1", "-5.00", "COFFEE")]
    )
    await env.sync()
    second = await _second_connection(env)
    env.bank.answer = ExternalAccountSet(
        accounts=[home, account("ACT-2", name="Business Checking 9150", mask="9150")],
        transactions=[
            tx("TRN-1", "ACT-1", "-5.00", "COFFEE"),
            tx("TRN-2", "ACT-2", "-9.00", "FUEL"),
        ],
    )
    first = await env.service.sync_connection(second.id, env.user_id, trigger="initial")
    assert (first.new_accounts_count, first.new_transactions_count) == (1, 1)
    assert first.warnings == [
        "Already synced through your other SimpleFIN connection, so not added again: "
        "Rewards Checking 4821. One connection sees every bank you link in SimpleFIN Bridge."
    ]
    by_id = {a.external_id: a for a in await env.accounts()}
    assert set(by_id) == {"ACT-1", "ACT-2"}
    assert by_id["ACT-1"].connection_id == env.connection.id
    assert by_id["ACT-2"].connection_id == second.id
    assert len(await env.transactions()) == 2

    # Later syncs leave it to the first connection, without asking or warning
    again = await env.service.sync_connection(second.id, env.user_id)
    assert (again.outcome, again.new_accounts_count) == ("ok", 0)
    conn = await env.provider.bank_connections.get_connection(second.id)
    assert conn.pending_accounts == [] and conn.last_error_message is None
    assert len(await env.accounts()) == 2

    # The first connection is removed in Kash: the second takes the account over
    await env.provider.bank_connections.delete_connection(env.connection.id)
    taken = await env.service.sync_connection(second.id, env.user_id)
    assert (taken.relinked_accounts_count, taken.new_accounts_count) == (1, 0)
    kept = next(a for a in await env.accounts() if a.external_id == "ACT-1")
    assert (kept.id, kept.connection_id) == (by_id["ACT-1"].id, second.id)
    assert len(await env.transactions()) == 2


# One bank, two logins (personal and business) linked in SimpleFIN Bridge: each login
# reports the accounts it can see under its own ids


def shared_checking(ext_id: str, login: str, **kwargs) -> ExternalAccount:
    kwargs.setdefault("as_of", AS_OF_1 if login == "biz" else AS_OF_2)
    return account(ext_id, name="Rewards Checking 4821", mask="4821", login=login, **kwargs)


def shared_activity(ext_id: str, suffix: str) -> list[ExternalTransaction]:
    """The same two bank transactions, under the ids one login gives them."""
    return [
        tx(f"TRN-1{suffix}", ext_id, "-5.00", "COFFEE"),
        tx(f"TRN-2{suffix}", ext_id, "-40.00", "GROCERY", days_ago=2),
    ]


async def test_an_account_seen_through_two_logins_is_kept_once(env) -> None:
    """The personal login is linked next to the business one, which already shows the
    personal checking: its copy is skipped without asking, on every sync. When the
    login Kash follows goes away, the other copy carries on with the history."""
    business = account("ACT-biz", name="Business Checking 9150", mask="9150", login="biz")
    env.bank.answer = ExternalAccountSet(
        accounts=[shared_checking("ACT-b", "biz"), business],
        transactions=shared_activity("ACT-b", "b"),
    )
    await env.sync()
    home = next(a for a in await env.accounts() if a.external_id == "ACT-b")

    env.bank.answer = ExternalAccountSet(
        accounts=[shared_checking("ACT-b", "biz"), business, shared_checking("ACT-p", "me")],
        transactions=shared_activity("ACT-b", "b") + shared_activity("ACT-p", "p"),
    )
    for _ in range(2):
        result = await env.sync()
        assert (result.outcome, result.warnings) == ("ok", [])
        assert (result.new_accounts_count, result.new_transactions_count) == (0, 0)
        assert (await _connection(env)).pending_accounts == []
    assert len(await env.accounts()) == 2 and len(await env.transactions(home.id)) == 2
    assert {a.id: a for a in await env.accounts()}[home.id].login_id == "biz"

    # The business login is removed in SimpleFIN Bridge: Kash follows the personal
    # login's copy, keeps the history and adds only what is new
    env.bank.answer = ExternalAccountSet(
        accounts=[shared_checking("ACT-p", "me", balance="88.00")],
        transactions=shared_activity("ACT-p", "p")
        + [tx("TRN-3p", "ACT-p", "-12.00", "PHARMACY", days_ago=0.5)],
    )
    moved = await env.sync()
    assert (moved.relinked_accounts_count, moved.new_accounts_count) == (1, 0)
    kept = {a.id: a for a in await env.accounts()}[home.id]
    assert (kept.external_id, kept.current_balance) == ("ACT-p", Decimal("88.00"))
    assert kept.login_id == "me"  # its stall alert now follows the personal login
    assert await _descriptions(env, home.id) == ["COFFEE", "GROCERY", "PHARMACY"]
    assert (await _connection(env)).retired_account_ids == []

    # ...and the business login linked again (new ids) is a copy once more
    env.bank.answer = ExternalAccountSet(
        accounts=[
            shared_checking("ACT-p", "me", balance="88.00"),
            shared_checking("ACT-b2", "biz2", balance="88.00"),
        ],
        transactions=shared_activity("ACT-p", "p") + shared_activity("ACT-b2", "b2"),
    )
    back = await env.sync()
    assert (back.new_accounts_count, back.relinked_accounts_count) == (0, 0)
    assert (await _connection(env)).pending_accounts == []
    assert len(await env.accounts()) == 2 and len(await env.transactions(home.id)) == 3


async def test_a_first_sync_through_two_logins_adds_each_account_once(env) -> None:
    """Both logins in a new connection: one account each, the most recently refreshed
    copy followed; two alike accounts of one login are still two accounts."""
    twins = [
        account(f"ACT-s{i}", name="Share Savings", mask=None, balance="5.00", login="me")
        for i in (1, 2)
    ]
    env.bank.answer = ExternalAccountSet(
        accounts=[shared_checking("ACT-b", "biz"), shared_checking("ACT-p", "me"), *twins],
        transactions=shared_activity("ACT-b", "b") + shared_activity("ACT-p", "p"),
    )
    result = await env.sync(trigger="initial")
    assert (result.outcome, result.new_accounts_count) == ("ok", 3)
    by_id = {a.external_id: a for a in await env.accounts()}
    assert set(by_id) == {"ACT-p", "ACT-s1", "ACT-s2"}  # the personal login refreshed last
    assert len(await env.transactions(by_id["ACT-p"].id)) == 2


async def test_copies_need_the_same_activity_or_balance(env) -> None:
    """Different activity, or no activity and different balances: not surely the same
    account, so asked about as before. Without last 4 digits, alike names and shared
    transactions aren't enough when the balances differ."""
    env.bank.answer = ExternalAccountSet(accounts=[shared_checking("ACT-b", "biz")])
    await env.sync()
    env.bank.answer = ExternalAccountSet(
        accounts=[shared_checking("ACT-b", "biz"), shared_checking("ACT-p", "me", balance="7.00")]
    )
    await env.sync()
    (held,) = (await _connection(env)).pending_accounts
    assert held.account.external_id == "ACT-p"
    env.bank.answer = ExternalAccountSet(
        accounts=[shared_checking("ACT-b", "biz"), shared_checking("ACT-p", "me")],
        transactions=shared_activity("ACT-b", "b") + [tx("TRN-9", "ACT-p", "-1.00", "OTHER")],
    )
    await env.sync()
    assert len((await _connection(env)).pending_accounts) == 1

    keys = {"A": Counter({(NOW.date(), Decimal("-5.00"), "coffee"): 1})}
    keys["B"] = keys["A"]
    plain = {"name": "Checking", "mask": None, "login": "biz"}
    a = account("A", balance="10.00", **plain)
    b = account("B", balance="11.00", **{**plain, "login": "me"})
    assert not seen_twice(a, b, keys)
    assert seen_twice(a, b.model_copy(update={"current_balance": Decimal("10.00")}), keys)
    assert not seen_twice(a, a.model_copy(update={"external_id": "B"}), keys)  # one login


async def test_a_copy_answered_as_a_replacement_is_not_ignored_for_good(env) -> None:
    """Before Kash recognized copies, the personal login's copy was answered "replaces
    this account", retiring the business login's id. Seen as a live copy, it is taken
    off that list, so it can take over when the personal login goes away."""
    env.bank.answer = ExternalAccountSet(accounts=[shared_checking("ACT-b", "biz")])
    await env.sync()
    home = (await env.accounts())[0]
    env.bank.answer = ExternalAccountSet(
        accounts=[shared_checking("ACT-b", "biz"), shared_checking("ACT-p", "me", balance="7.00")]
    )
    await env.sync()
    await env.service.link_pending_account(env.connection.id, env.user_id, "ACT-p", home.id)
    assert (await _connection(env)).retired_account_ids == ["ACT-b"]

    env.bank.answer = ExternalAccountSet(
        accounts=[
            shared_checking("ACT-b", "biz", balance="7.00"),
            shared_checking("ACT-p", "me", balance="7.00"),
        ]
    )
    result = await env.sync()
    assert (result.outcome, result.new_accounts_count) == ("ok", 0)
    conn = await _connection(env)
    assert (conn.retired_account_ids, conn.pending_accounts) == ([], [])

    env.bank.answer = ExternalAccountSet(accounts=[shared_checking("ACT-b", "biz", balance="7.00")])
    moved = await env.sync()
    assert moved.relinked_accounts_count == 1
    (only,) = await env.accounts()
    assert (only.id, only.external_id) == (home.id, "ACT-b")


async def test_new_accounts_sync_without_history_when_that_request_fails(env) -> None:
    """The extra request for a new account's history fails (SimpleFIN sent no JSON):
    the sync still saves what the first request brought, with a warning."""
    env.bank.answer = ExternalAccountSet(accounts=[account("ACT-1")])
    await env.sync()
    fetch = env.bank.fetch_account_set

    async def no_history(credentials, since=None, account_ids=None):
        if account_ids:
            raise BankNetworkError(
                "SimpleFIN sent an answer that isn't JSON (HTTP 200).", provider_name="x"
            )
        return await fetch(credentials, since=since, account_ids=account_ids)

    env.bank.fetch_account_set = no_history
    env.bank.answer = ExternalAccountSet(
        accounts=[account("ACT-1"), card("ACT-2", "7310", name="Store Card 7310")],
        transactions=[tx("TRN-1", "ACT-2", "-10.00", "RECENT", days_ago=1)],
    )
    result = await env.sync()
    assert (result.outcome, result.new_accounts_count, result.new_transactions_count) == (
        "partial",
        1,
        1,
    )
    assert any("Couldn't fetch older history" in w for w in result.warnings)
    assert (await _connection(env)).status == BankConnectionStatus.ACTIVE


# ==============================================================================
# Task 2: balances never get ahead of transactions; failures are reported
# ==============================================================================


async def _first_sync(env) -> None:
    env.bank.answer = ExternalAccountSet(
        accounts=[account("ACT-1", balance="100.00", as_of=AS_OF_1)],
        transactions=[tx("TRN-1", "ACT-1", "-5.00", "FIRST", days_ago=1)],
    )
    assert (await env.sync()).outcome == "ok"


async def test_failed_fetch_changes_nothing(env) -> None:
    await _first_sync(env)
    synced_at = (
        await env.provider.bank_connections.get_connection(env.connection.id)
    ).last_synced_at
    env.bank.answer = ExternalAccountSet(
        accounts=[account("ACT-1", balance="87.66", as_of=AS_OF_2)],
        transactions=[tx("TRN-2", "ACT-1", "-12.34", "NEW CHARGE", days_ago=0.1)],
    )
    env.bank.fail_with = BankNetworkError("timed out waiting for SimpleFIN", provider_name="x")
    result = await env.sync(trigger="scheduled")
    assert result.outcome == "failed"
    (acc,) = await env.accounts()
    assert acc.current_balance == Decimal("100.00")
    assert naive(acc.balance_as_of) == naive(AS_OF_1)
    conn = await env.provider.bank_connections.get_connection(env.connection.id)
    assert conn.status == BankConnectionStatus.ERROR and "timed out" in conn.last_error_message
    assert conn.last_synced_at == synced_at

    env.bank.fail_with = None  # next sync (scheduled or manual) catches up
    result = await env.sync(trigger="scheduled")
    assert result.outcome == "ok" and result.new_transactions_count == 1
    (acc,) = await env.accounts()
    assert acc.current_balance == Decimal("87.66")
    assert naive(acc.balance_as_of) == naive(AS_OF_2)


async def test_failure_while_saving_transactions_keeps_old_balance(env, monkeypatch) -> None:
    """An intermittent database error part way: the balance isn't updated without the
    transactions behind it, and the next sync saves them (nothing twice)."""
    await _first_sync(env)
    env.bank.answer = ExternalAccountSet(
        accounts=[account("ACT-1", balance="70.00", as_of=AS_OF_2)],
        transactions=[
            tx("TRN-1", "ACT-1", "-5.00", "FIRST", days_ago=1),
            tx("TRN-2", "ACT-1", "-10.00", "SECOND", days_ago=0.5),
            tx("TRN-3", "ACT-1", "-20.00", "THIRD", days_ago=0.2),
        ],
    )
    repo = env.provider.transactions
    real_create = repo.create_transaction
    calls = {"n": 0}

    async def flaky_create(t):
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("database is locked")
        return await real_create(t)

    monkeypatch.setattr(repo, "create_transaction", flaky_create)
    result = await env.sync()
    assert result.outcome == "failed" and "transactions" in result.errors[0]
    (acc,) = await env.accounts()
    assert acc.current_balance == Decimal("100.00")

    monkeypatch.setattr(repo, "create_transaction", real_create)
    result = await env.sync()
    assert result.outcome == "ok"
    assert sorted(t.original_description for t in await env.transactions()) == [
        "FIRST",
        "SECOND",
        "THIRD",
    ]
    (acc,) = await env.accounts()
    assert acc.current_balance == Decimal("70.00")


async def test_pending_charge_posting_under_a_new_id_never_disappears(env) -> None:
    """Regression: the posted charge was taken for a duplicate of the pending one, then
    the pending one was deleted as dropped: gone until the next sync."""
    env.bank.answer = ExternalAccountSet(
        accounts=[account("ACT-1")],
        transactions=[tx("TRN-pend", "ACT-1", "-12.34", "COFFEE SHOP", days_ago=0.1, pending=True)],
    )
    await env.sync()
    (pending,) = await env.transactions()
    category = await env.provider.categories.create_category(
        Category(user_id=env.user_id, name="Coffee")
    )
    pending.category_id = category.id
    await env.provider.transactions.update_transaction(pending)

    env.bank.answer = ExternalAccountSet(
        accounts=[account("ACT-1")],
        transactions=[tx("TRN-post", "ACT-1", "-12.34", "COFFEE SHOP", days_ago=0.1)],
    )
    result = await env.sync()
    (posted,) = await env.transactions()
    assert (posted.id, posted.is_pending, posted.external_id) == (pending.id, False, "TRN-post")
    assert posted.category_id == category.id
    assert result.removed_pending_count == 0 and result.updated_transactions_count == 1


async def test_two_identical_purchases_on_one_day_are_both_kept(env) -> None:
    env.bank.answer = ExternalAccountSet(
        accounts=[account("ACT-1")],
        transactions=[
            tx("TRN-1", "ACT-1", "-3.50", "VENDING", days_ago=1),
            tx("TRN-2", "ACT-1", "-3.50", "VENDING", days_ago=1),
        ],
    )
    assert (await env.sync()).new_transactions_count == 2
    assert (await env.sync(force_window_days=90)).new_transactions_count == 0
    assert len(await env.transactions()) == 2


async def test_rate_limit_leaves_status_and_reports(env) -> None:
    await _first_sync(env)
    env.bank.fail_with = BankRateLimitError("rate limit reached", provider_name="x")
    result = await env.sync(trigger="scheduled")
    assert result.outcome == "failed"
    conn = await env.provider.bank_connections.get_connection(env.connection.id)
    assert conn.status == BankConnectionStatus.ACTIVE and "rate limit" in conn.last_error_message


async def test_provider_warnings_save_data_and_are_shown(env) -> None:
    await _first_sync(env)
    env.bank.answer = ExternalAccountSet(
        accounts=[account("ACT-1", balance="95.00")],
        transactions=[tx("TRN-2", "ACT-1", "-5.00", "SECOND", days_ago=0.2)],
        warnings=["Connection to Example Bank may need attention"],
    )
    result = await env.sync()
    assert result.outcome == "partial" and result.new_transactions_count == 1
    conn = await env.provider.bank_connections.get_connection(env.connection.id)
    assert conn.status == BankConnectionStatus.ACTIVE
    assert "may need attention" in conn.last_error_message


async def test_bill_matching_failure_does_not_lose_the_sync(env) -> None:
    async def broken_hook(user_id, imported):
        raise RuntimeError("bill detection bug")

    env.service.on_transactions_imported = broken_hook
    env.bank.answer = ExternalAccountSet(
        accounts=[account("ACT-1", balance="100.00")],
        transactions=[tx("TRN-1", "ACT-1", "-5.00", "FIRST", days_ago=1)],
    )
    result = await env.sync()
    assert result.outcome == "partial" and "matching bills failed" in result.warnings[0]
    assert len(await env.transactions()) == 1
    (acc,) = await env.accounts()
    assert acc.current_balance == Decimal("100.00")
    conn = await env.provider.bank_connections.get_connection(env.connection.id)
    assert conn.last_synced_at is not None and conn.status == BankConnectionStatus.ACTIVE


async def test_overlapping_syncs_of_one_connection_are_refused(env) -> None:
    gate = asyncio.Event()
    real = env.bank.fetch_account_set

    async def slow(*args, **kwargs):
        await gate.wait()
        return await real(*args, **kwargs)

    env.bank.answer = ExternalAccountSet(
        accounts=[account("ACT-1")], transactions=[tx("TRN-1", "ACT-1", "-1.00", "X")]
    )
    env.bank.fetch_account_set = slow
    scheduled = asyncio.create_task(env.sync(trigger="scheduled"))
    await asyncio.sleep(0.01)
    manual = await env.sync(trigger="manual")
    assert manual.errors == [ALREADY_RUNNING]
    gate.set()
    assert (await scheduled).outcome == "ok"
    assert len(await env.transactions()) == 1
    conn = await env.provider.bank_connections.get_connection(env.connection.id)
    assert conn.last_error_message is None  # the refusal isn't saved as a sync error


async def test_sync_log_says_what_happened_without_secrets(env, caplog) -> None:
    caplog.set_level(logging.INFO, logger="kash")
    await _first_sync(env)
    env.bank.fail_with = BankAuthenticationError("SimpleFIN authentication failed", "x")
    await env.sync(trigger="scheduled")
    text = caplog.text
    assert "trigger=manual" in text and "trigger=scheduled" in text
    assert "event=fetched accounts=1 transactions=1" in text
    assert "event=finished outcome=ok" in text and "new=1" in text
    assert "event=failed stage=fetch error=BankAuthenticationError" in text
    assert "event=finished outcome=failed" in text
    # No credentials, access URL, account name/number or amounts (ids are random hex)
    for secret in ("secret", "bridge.example", "Everyday Checking", "100.00", "5.00"):
        assert secret not in text


# ==============================================================================
# SimpleFIN request and response handling
# ==============================================================================


async def test_simplefin_sync_is_one_request_without_end_date(env) -> None:
    reset_rate_limit_tracker()
    seen: list[httpx.Request] = []
    epoch = int(NOW.timestamp())

    body = {
        "errlist": [],
        "connections": [
            {"conn_id": "CON-1", "name": "Example CU", "org_id": "ORG-9", "sfin_url": "x"}
        ],
        "accounts": [
            {
                "id": "ACT-1",
                "conn_id": "CON-1",
                "name": "Share Draft 1234",
                "currency": "USD",
                "balance": "10.00",
                "balance-date": epoch,
                "transactions": [
                    {
                        "id": "TRN-1",
                        "posted": epoch - 60,
                        "amount": "-1.00",
                        "description": "A",
                    },
                    {"id": "", "posted": epoch, "amount": "-2.00", "description": "no id"},
                    {"id": "TRN-3", "posted": epoch, "amount": "abc", "description": "bad"},
                ],
            }
        ],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=body)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        env.service.register_provider("scripted", SimpleFINProvider(client=client))
        result = await env.sync()
    assert len(seen) == 1  # balances and transactions together
    params = dict(seen[0].url.params)
    assert params["pending"] == "1" and "start-date" in params
    assert "end-date" not in params and "balances-only" not in params
    assert result.new_transactions_count == 1 and result.rejected_transactions_count == 2
    assert result.outcome == "partial"  # the two unreadable ones are reported
    (acc,) = await env.accounts()
    assert acc.institution_id == "ORG-9" and acc.provider_account_name == "Share Draft 1234"
    (parsed,) = SimpleFINProvider()._parse_accounts(body)
    assert parsed.login_id == "CON-1"  # which bank login it came through
    reset_rate_limit_tracker()


async def test_simplefin_body_errors_only_fail_without_accounts() -> None:
    reset_rate_limit_tracker()
    bodies = iter(
        [
            {
                "errlist": [{"code": "con.auth", "msg": "Example CU needs you to sign in again"}],
                "accounts": [
                    {
                        "id": "ACT-1",
                        "name": "A",
                        "currency": "USD",
                        "balance": "1",
                        "balance-date": 1,
                        "transactions": [],
                    }
                ],
            },
            {"errors": ["Access denied: authentication required"], "accounts": []},
            {"errlist": [{"code": "gen.down", "msg": "Temporarily unavailable"}], "accounts": []},
        ]
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=next(bodies))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        sf = SimpleFINProvider(client=client)
        partial = await sf.fetch_account_set("https://u:p@sf.example/simplefin")
        assert len(partial.accounts) == 1
        assert partial.warnings == ["Example CU needs you to sign in again (con.auth)"]
        with pytest.raises(BankAuthenticationError):
            await sf.fetch_account_set("https://u:p@sf.example/simplefin")
        with pytest.raises(BankNetworkError, match="Temporarily unavailable"):
            await sf.fetch_account_set("https://u:p@sf.example/simplefin")
    reset_rate_limit_tracker()


async def test_simplefin_answer_that_is_not_json_is_a_provider_error() -> None:
    reset_rate_limit_tracker()

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        sf = SimpleFINProvider(client=client)
        with pytest.raises(BankNetworkError, match="isn't JSON"):
            await sf.fetch_account_set("https://u:p@sf.example/simplefin")
    reset_rate_limit_tracker()
