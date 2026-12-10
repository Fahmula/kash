"""Unit and integration tests for Bank Providers and BankSyncService."""

import base64
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import httpx
import pytest

from kash.db.models import ProfileModel, UserModel
from kash.db.repositories.provider import DatabaseDataProvider
from kash.db.session import create_engine_and_factory, init_db
from kash.domain.models import (
    NO_DESCRIPTION,
    AccountType,
    BankConnection,
    BankConnectionStatus,
    Category,
    Rule,
    RuleAction,
    RuleCondition,
)
from kash.services.bank.exceptions import (
    BankAuthenticationError,
    BankInvalidTokenError,
    BankNetworkError,
    BankRateLimitError,
)
from kash.services.bank.simplefin import (
    PAYEE_PLACEHOLDER,
    SimpleFINProvider,
    reset_rate_limit_tracker,
)
from kash.services.bank.sync import (
    BankSyncService,
    _window_start,
    generate_transaction_fingerprint,
)
from kash.services.security import encrypt_credentials
from tests.fakes import MockBankProvider

# ==============================================================================
# Fake bank provider (test double) sanity checks
# ==============================================================================


async def test_mock_provider_token_exchange():
    """Test token exchange for mock institutions and invalid tokens."""
    provider = MockBankProvider()

    # Chase token
    inst, creds = await provider.exchange_token("mock_token_chase")
    assert inst == "Mock Chase Bank"
    assert "mock_cred:" in creds

    # Wells Fargo token
    inst, creds = await provider.exchange_token("mock_token_wells")
    assert inst == "Mock Wells Fargo"

    # Invalid token raises BankInvalidTokenError
    with pytest.raises(BankInvalidTokenError):
        await provider.exchange_token("invalid_token_xyz")


async def test_mock_provider_fetch_accounts():
    """Verify that MockBankProvider returns normalized external accounts."""
    provider = MockBankProvider()
    accounts = await provider.fetch_accounts("mock_cred:chase")

    assert len(accounts) == 3
    checking = next(a for a in accounts if a.account_type == AccountType.CHECKING)
    assert checking.external_id == "mock_acc_chk_01"
    assert checking.current_balance == Decimal("5432.10")
    assert checking.mask == "4122"

    credit = next(a for a in accounts if a.account_type == AccountType.CREDIT_CARD)
    assert credit.current_balance == Decimal("-450.75")


async def test_mock_provider_fetch_transactions():
    """Verify transaction fetching, filtering, and incremental sync simulation."""
    provider = MockBankProvider()

    # Normal fetch
    txs = await provider.fetch_transactions("mock_cred:chase")
    assert len(txs) == 10
    assert all(isinstance(t.amount, Decimal) for t in txs)

    # Date filter: since 5 days ago
    since_date = datetime.now(UTC) - timedelta(days=5)
    filtered = await provider.fetch_transactions("mock_cred:chase", since=since_date)
    assert len(filtered) < len(txs)
    assert all(t.posted_at >= since_date for t in filtered)

    # Incremental sync simulation
    incremental_txs = await provider.fetch_transactions("mock_cred:chase:incremental")
    assert len(incremental_txs) == 11
    assert any(t.external_id == "mock_tx_inc_001" for t in incremental_txs)


async def test_mock_provider_error_simulations():
    """Verify simulated provider errors."""
    provider = MockBankProvider()

    with pytest.raises(BankAuthenticationError):
        await provider.fetch_accounts("mock_cred:error_auth")

    with pytest.raises(BankRateLimitError):
        await provider.fetch_accounts("mock_cred:error_rate_limit")

    with pytest.raises(BankNetworkError):
        await provider.fetch_transactions("mock_cred:error_network")


# ==============================================================================
# SimpleFINProvider Tests
# ==============================================================================


async def test_simplefin_token_exchange_success():
    """Test successful token decode and POST claim."""
    claim_url = "https://bridge.simplefin.org/simplefin/claim/ABC123XYZ"
    setup_token = base64.b64encode(claim_url.encode("utf-8")).decode("ascii")

    expected_access_url = "https://user:secret@bridge.simplefin.org/simplefin"

    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == claim_url
        assert request.method == "POST"
        return httpx.Response(200, text=expected_access_url)

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as client:
        provider = SimpleFINProvider(client=client)
        institution, access_url = await provider.exchange_token(setup_token)

        assert "SimpleFIN" in institution
        assert access_url == expected_access_url

    # Direct Access URL
    provider_direct = SimpleFINProvider()
    direct_inst, direct_url = await provider_direct.exchange_token(
        "https://direct_user:direct_pass@bridge.simplefin.org/simplefin"
    )
    assert "SimpleFIN" in direct_inst
    assert direct_url == "https://direct_user:direct_pass@bridge.simplefin.org/simplefin"


async def test_simplefin_token_exchange_invalid():
    """Test invalid setup token handling."""
    provider = SimpleFINProvider()

    # Invalid base64
    with pytest.raises(BankInvalidTokenError, match="invalid base64"):
        await provider.exchange_token("@@@not-base64@@@")

    # Not a URL
    not_url_token = base64.b64encode(b"just-plain-text").decode("ascii")
    with pytest.raises(BankInvalidTokenError, match="valid claim URL"):
        await provider.exchange_token(not_url_token)


async def test_simplefin_fetch_accounts_and_transactions():
    """Test parsing SimpleFIN v2 accounts and transactions payload."""
    now_epoch = int(datetime.now(UTC).timestamp())

    fake_simplefin_response = {
        "errors": [],
        "accounts": [
            {
                "id": "SF-ACC-01",
                "name": "Freedom Visa Credit Card 9876",
                "currency": "USD",
                "balance": "-250.50",
                "available-balance": "4749.50",
                "balance-date": now_epoch,
                "transactions": [
                    {
                        "id": "SF-TX-001",
                        "posted": now_epoch - 3600,
                        "amount": "-45.00",
                        "description": "Trader Joe's Groceries",
                        "pending": False,
                    }
                ],
                "org": {"name": "Chase Bank"},
            },
            {
                "id": "SF-ACC-02",
                "name": "High Yield Savings 1234",
                "currency": "USD",
                "balance": "8000.00",
                "balance-date": now_epoch,
                "transactions": [],
                "org": {"name": "Ally Bank"},
            },
        ],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=fake_simplefin_response)

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as client:
        provider = SimpleFINProvider(client=client)
        access_url = "https://user:pass@bridge.simplefin.org/simplefin"

        # Fetch accounts
        accounts = await provider.fetch_accounts(access_url)
        assert len(accounts) == 2

        cc = accounts[0]
        assert cc.account_type == AccountType.CREDIT_CARD
        assert cc.current_balance == Decimal("-250.50")
        assert cc.available_balance == Decimal("4749.50")
        assert cc.mask == "9876"
        assert cc.institution_name == "Chase Bank"
        assert cc.balance_as_of == datetime.fromtimestamp(now_epoch, tz=UTC)

        sav = accounts[1]
        assert sav.account_type == AccountType.SAVINGS
        assert sav.current_balance == Decimal("8000.00")
        assert sav.mask == "1234"
        assert sav.balance_as_of is not None

        # Fetch transactions
        txs = await provider.fetch_transactions(access_url)
        assert len(txs) == 1
        assert txs[0].external_id == "SF-TX-001"
        assert txs[0].amount == Decimal("-45.00")
        assert txs[0].description == "Trader Joe's Groceries"
        assert txs[0].is_pending is False


async def test_simplefin_rate_limit_guard():
    """Verify that exceeding daily request limit raises BankRateLimitError."""
    reset_rate_limit_tracker()

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"accounts": []})

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as client:
        provider = SimpleFINProvider(client=client)
        access_url = "https://user:pass@ratelimit-bridge.simplefin.org/simplefin"

        # Perform 24 requests (max limit)
        for _ in range(24):
            await provider.fetch_accounts(access_url)

        # 25th request should be blocked before making HTTP request
        with pytest.raises(BankRateLimitError, match="rate limit reached"):
            await provider.fetch_accounts(access_url)

    reset_rate_limit_tracker()


async def test_simplefin_http_errors():
    """Verify handling of HTTP 401, 429, and provider errors."""
    # 401 Unauthorized
    transport_401 = httpx.MockTransport(lambda req: httpx.Response(401, text="Auth failed"))
    async with httpx.AsyncClient(transport=transport_401) as client:
        provider = SimpleFINProvider(client=client)
        with pytest.raises(BankAuthenticationError):
            await provider.fetch_accounts("https://u:p@bridge401.simplefin.org/simplefin")

    # 429 Rate Limit
    transport_429 = httpx.MockTransport(lambda req: httpx.Response(429, text="Too many requests"))
    async with httpx.AsyncClient(transport=transport_429) as client:
        provider = SimpleFINProvider(client=client)
        with pytest.raises(BankRateLimitError):
            await provider.fetch_accounts("https://u:p@bridge429.simplefin.org/simplefin")


# ==============================================================================
# BankSyncService & Deduplication Integration Tests
# ==============================================================================


@pytest.fixture
async def db_provider():
    """Set up in-memory SQLite DatabaseDataProvider with a test user."""
    engine, session_factory = create_engine_and_factory("sqlite+aiosqlite:///:memory:")
    await init_db(engine)

    user_id = uuid4()
    async with session_factory() as session:
        user = UserModel(id=user_id, email="sync_tester@example.com", hashed_password="pw")
        session.add(user)
        session.add(
            ProfileModel(id=user_id, kind="personal", name="Personal", owner_user_id=user_id)
        )
        await session.commit()

    provider = DatabaseDataProvider(session_factory=session_factory)
    yield provider, user_id
    await engine.dispose()


async def test_bank_sync_service_initial_and_duplicate(db_provider):
    """Test initial sync, account creation, transaction import, and deduplication."""
    provider, user_id = db_provider

    # Seed a category and an auto-categorization rule
    cat = Category(
        user_id=user_id,
        name="Streaming Services",
        icon="tv",
        color="#8B5CF6",
    )
    saved_cat = await provider.categories.create_category(cat)

    rule = Rule(
        user_id=user_id,
        name="Netflix Categorization",
        priority=1,
        conditions=[RuleCondition(field="description", op="contains", value="netflix")],
        actions=[RuleAction(op="set_category", value=str(saved_cat.id))],
    )
    await provider.rules.create_rule(rule)

    # Create BankConnection with encrypted mock credentials
    enc_creds = encrypt_credentials("mock_cred:chase")
    conn = BankConnection(
        user_id=user_id,
        provider_name="mock",
        institution_name="Mock Chase Bank",
        encrypted_credentials=enc_creds,
        status=BankConnectionStatus.ACTIVE,
    )
    saved_conn = await provider.bank_connections.create_connection(conn)

    sync_service = BankSyncService(data_provider=provider, providers={"mock": MockBankProvider()})

    # 1. First Synchronization
    result1 = await sync_service.sync_connection(saved_conn.id, user_id)
    assert len(result1.errors) == 0
    assert result1.synced_accounts_count == 3
    assert result1.new_transactions_count == 10
    assert result1.duplicate_transactions_count == 0
    assert result1.applied_rules_count >= 1

    # Verify accounts were created
    accounts = await provider.accounts.list_accounts(user_id)
    assert len(accounts) == 3

    # Verify transactions were created and Netflix was auto-categorized
    txs = await provider.transactions.list_transactions(user_id, limit=50)
    assert len(txs) == 10
    netflix_tx = next(t for t in txs if "netflix" in t.original_description.lower())
    assert netflix_tx.category_id == saved_cat.id

    # 2. Second Synchronization (Immediate re-sync -> sliding window deduplication)
    result2 = await sync_service.sync_connection(saved_conn.id, user_id)
    assert len(result2.errors) == 0
    assert result2.new_transactions_count == 0
    assert result2.duplicate_transactions_count == 4

    # 3. Full window re-sync -> all 10 deduplicated
    result3 = await sync_service.sync_connection(saved_conn.id, user_id, force_window_days=90)
    assert len(result3.errors) == 0
    assert result3.new_transactions_count == 0
    assert result3.duplicate_transactions_count == 10

    # Total transactions count remains 10
    txs_after = await provider.transactions.list_transactions(user_id, limit=50)
    assert len(txs_after) == 10


async def test_bank_sync_service_incremental_sync(db_provider):
    """Test incremental sync importing only newly posted transactions."""
    provider, user_id = db_provider

    enc_creds = encrypt_credentials("mock_cred:chase")
    conn = BankConnection(
        user_id=user_id,
        provider_name="mock",
        institution_name="Mock Chase Bank",
        encrypted_credentials=enc_creds,
        status=BankConnectionStatus.ACTIVE,
    )
    saved_conn = await provider.bank_connections.create_connection(conn)

    sync_service = BankSyncService(data_provider=provider, providers={"mock": MockBankProvider()})
    await sync_service.sync_connection(saved_conn.id, user_id)

    # Switch connection to simulate incremental charges
    saved_conn.encrypted_credentials = encrypt_credentials("mock_cred:chase:incremental")
    await provider.bank_connections.update_connection(saved_conn)

    result_inc = await sync_service.sync_connection(saved_conn.id, user_id)
    assert result_inc.new_transactions_count == 1
    assert result_inc.duplicate_transactions_count == 10

    txs = await provider.transactions.list_transactions(user_id, limit=50)
    assert len(txs) == 11
    assert any(t.external_id == "mock_tx_inc_001" for t in txs)


async def test_bank_sync_service_auth_error_status(db_provider):
    """Verify that authentication failure transitions connection to reauth_required."""
    provider, user_id = db_provider

    enc_creds = encrypt_credentials("mock_cred:error_auth")
    conn = BankConnection(
        user_id=user_id,
        provider_name="mock",
        institution_name="Mock Auth Error Bank",
        encrypted_credentials=enc_creds,
        status=BankConnectionStatus.ACTIVE,
    )
    saved_conn = await provider.bank_connections.create_connection(conn)

    sync_service = BankSyncService(data_provider=provider, providers={"mock": MockBankProvider()})
    result = await sync_service.sync_connection(saved_conn.id, user_id)

    assert len(result.errors) > 0
    updated_conn = await provider.bank_connections.get_connection(saved_conn.id)
    assert updated_conn.status == BankConnectionStatus.REAUTH_REQUIRED
    assert "authentication failed" in updated_conn.last_error_message.lower()


def test_transaction_fingerprint_generation():
    """Verify fuzzy transaction fingerprint determinism and variation."""
    acc_id = uuid4()
    d = date(2025, 4, 15)
    amt = Decimal("-42.50")

    fp1 = generate_transaction_fingerprint(acc_id, d, amt, "WHOLE FOODS #1024")
    fp2 = generate_transaction_fingerprint(acc_id, d, amt, "whole foods #1024")
    assert fp1 == fp2  # Case-insensitive

    # Different amount produces different fingerprint
    fp3 = generate_transaction_fingerprint(acc_id, d, Decimal("-42.51"), "WHOLE FOODS #1024")
    assert fp1 != fp3


async def test_simplefin_retries_when_it_cannot_connect(monkeypatch):
    """A DNS/connect failure is retried (it never reached SimpleFIN); the sync succeeds."""
    from kash.services.bank import simplefin

    monkeypatch.setattr(simplefin, "CONNECT_RETRY_DELAYS", (0.0, 0.0, 0.0))
    reset_rate_limit_tracker()
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if len(calls) < 3:
            raise httpx.ConnectError("[Errno -3] Temporary failure in name resolution")
        return httpx.Response(200, json={"accounts": []})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = SimpleFINProvider(client=client)
        assert await provider.fetch_accounts("https://u:p@retry.simplefin.org/simplefin") == []
    assert len(calls) == 3
    reset_rate_limit_tracker()


async def test_simplefin_gives_up_after_connect_retries(monkeypatch):
    from kash.services.bank import simplefin

    monkeypatch.setattr(simplefin, "CONNECT_RETRY_DELAYS", (0.0, 0.0, 0.0))
    reset_rate_limit_tracker()
    calls = []

    def unreachable(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        raise httpx.ConnectError("[Errno -3] Temporary failure in name resolution")

    async with httpx.AsyncClient(transport=httpx.MockTransport(unreachable)) as client:
        with pytest.raises(BankNetworkError, match="name resolution"):
            await SimpleFINProvider(client=client).fetch_accounts("https://u:p@a.example/simplefin")
    assert len(calls) == 4  # first try + 3 retries
    reset_rate_limit_tracker()


async def test_simplefin_timeout_is_retried_once_then_explained(monkeypatch):
    """A slow answer is tried once more (it may have counted against the quota, so
    only once), and the error says it timed out instead of ending in a blank."""
    from kash.services.bank import simplefin

    monkeypatch.setattr(simplefin, "TIMEOUT_RETRY_DELAY", 0.0)
    reset_rate_limit_tracker()
    calls = []

    def slow(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        raise httpx.ReadTimeout("")  # httpx's real timeouts often have no message

    async with httpx.AsyncClient(transport=httpx.MockTransport(slow)) as client:
        with pytest.raises(BankNetworkError, match="timed out waiting for SimpleFIN to answer"):
            await SimpleFINProvider(client=client).fetch_accounts("https://u:p@b.example/simplefin")
    assert len(calls) == 2
    assert len(simplefin._REQUEST_HISTORY["u:p@b.example"]) == 2  # both count toward the quota

    calls.clear()

    def slow_once(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if len(calls) == 1:
            raise httpx.ReadTimeout("")
        return httpx.Response(200, json={"accounts": []})

    async with httpx.AsyncClient(transport=httpx.MockTransport(slow_once)) as client:
        assert (
            await SimpleFINProvider(client=client).fetch_accounts("https://u:p@c.example/x") == []
        )
    assert len(calls) == 2
    reset_rate_limit_tracker()


async def test_simplefin_accounts_call_asks_for_balances_only():
    reset_rate_limit_tracker()
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"accounts": []})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = SimpleFINProvider(client=client)
        await provider.fetch_accounts("https://u:p@d.example/simplefin")
        await provider.fetch_transactions("https://u:p@d.example/simplefin")
    accounts, transactions = (dict(r.url.params) for r in seen)
    assert accounts == {"version": "2", "balances-only": "1"}
    assert "balances-only" not in transactions
    assert transactions["pending"] == "1" and "start-date" in transactions
    reset_rate_limit_tracker()


def test_simplefin_timeouts_allow_slow_answers():
    from kash.services.bank import simplefin

    assert simplefin.READ_TIMEOUT_SECONDS >= 120 and simplefin.CONNECT_TIMEOUT_SECONDS <= 15


async def test_sync_marks_card_payments_as_transfers(db_provider):
    """Money into a credit card whose other leg isn't found is a payment, not income."""
    from kash.domain.models import ExternalTransaction

    provider, user_id = db_provider

    class WithCardPayment(MockBankProvider):
        async def fetch_transactions(self, credentials, since=None, until=None):
            txs = await super().fetch_transactions(credentials, since=since, until=until)
            return [
                *txs,
                ExternalTransaction(
                    external_id="card_payment_1",
                    account_external_id="mock_acc_cc_01",
                    posted_at=datetime.now(UTC) - timedelta(days=1),
                    amount=Decimal("250.00"),
                    description="PAYMENT THANK YOU",
                    is_pending=False,
                ),
            ]

    conn = await provider.bank_connections.create_connection(
        BankConnection(
            user_id=user_id,
            provider_name="mock",
            institution_name="Mock Chase Bank",
            encrypted_credentials=encrypt_credentials("mock_cred:chase"),
            status=BankConnectionStatus.ACTIVE,
        )
    )
    service = BankSyncService(data_provider=provider, providers={"mock": WithCardPayment()})
    assert not (await service.sync_connection(conn.id, user_id)).errors

    txs = {t.external_id: t for t in await provider.transactions.list_transactions(user_id)}
    assert txs["card_payment_1"].is_transfer is True
    assert txs["mock_tx_007"].is_transfer is False  # savings interest is still income


async def test_simplefin_pending_without_posted_date_uses_transacted_at():
    """SimpleFIN sends posted=0 for pending transactions; they must not land on 1970-01-01."""
    now = datetime.now(UTC)
    transacted = int((now - timedelta(days=2)).timestamp())
    payload = {
        "errors": [],
        "accounts": [
            {
                "id": "SF-ACC-01",
                "name": "Checking 1111",
                "currency": "USD",
                "balance": "100.00",
                "balance-date": int(now.timestamp()),
                "transactions": [
                    {
                        "id": "P1",
                        "posted": 0,
                        "transacted_at": transacted,
                        "amount": "-5.57",
                        "description": "WHOLEFOODS",
                        "pending": True,
                    },
                    {
                        "id": "P2",
                        "posted": 0,
                        "amount": "-28.13",
                        "description": "AMAZON",
                        "pending": True,
                    },
                ],
            }
        ],
    }
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json=payload))
    async with httpx.AsyncClient(transport=transport) as client:
        txs = await SimpleFINProvider(client=client).fetch_transactions(
            "https://user:pass@bridge.simplefin.org/simplefin"
        )
    by_id = {t.external_id: t for t in txs}
    assert by_id["P1"].posted_at == datetime.fromtimestamp(transacted, tz=UTC)
    assert by_id["P2"].posted_at.date() == now.date()


async def test_sync_repairs_date_of_still_pending_transaction(db_provider):
    """A pending transaction saved with a bad date gets its date fixed on the next sync."""
    from kash.domain.models import ExternalTransaction

    provider, user_id = db_provider
    tx_day = datetime.now(UTC) - timedelta(days=1)
    state = {"posted_at": datetime(1970, 1, 1, tzinfo=UTC)}

    class WithPending(MockBankProvider):
        async def fetch_transactions(self, credentials, since=None, until=None):
            return [
                ExternalTransaction(
                    external_id="pending_1",
                    account_external_id="mock_acc_cc_01",
                    posted_at=state["posted_at"],
                    amount=Decimal("-5.57"),
                    description="WHOLEFOODS",
                    is_pending=True,
                )
            ]

    conn = await provider.bank_connections.create_connection(
        BankConnection(
            user_id=user_id,
            provider_name="mock",
            institution_name="Mock Chase Bank",
            encrypted_credentials=encrypt_credentials("mock_cred:chase"),
            status=BankConnectionStatus.ACTIVE,
        )
    )
    service = BankSyncService(data_provider=provider, providers={"mock": WithPending()})
    assert not (await service.sync_connection(conn.id, user_id)).errors

    state["posted_at"] = tx_day
    assert not (await service.sync_connection(conn.id, user_id)).errors

    txs = [
        t
        for t in await provider.transactions.list_transactions(user_id)
        if t.external_id == "pending_1"
    ]
    assert len(txs) == 1
    assert txs[0].date == tx_day.date() and txs[0].is_pending


async def _pending_sync_setup(provider, user_id, state):
    """A mock connection whose transactions are whatever ``state["txs"]`` holds."""

    class FromState(MockBankProvider):
        async def fetch_transactions(self, credentials, since=None, until=None):
            return list(state["txs"])

    conn = await provider.bank_connections.create_connection(
        BankConnection(
            user_id=user_id,
            provider_name="mock",
            institution_name="Mock Chase Bank",
            encrypted_credentials=encrypt_credentials("mock_cred:chase"),
            status=BankConnectionStatus.ACTIVE,
        )
    )
    return conn, BankSyncService(data_provider=provider, providers={"mock": FromState()})


def _ext(external_id, amount, days_ago=1, pending=False):
    from kash.domain.models import ExternalTransaction

    return ExternalTransaction(
        external_id=external_id,
        account_external_id="mock_acc_cc_01",
        posted_at=datetime.now(UTC) - timedelta(days=days_ago),
        amount=Decimal(amount),
        description=f"STORE {external_id}",
        is_pending=pending,
    )


async def _by_id(provider, user_id):
    return {t.external_id: t for t in await provider.transactions.list_transactions(user_id)}


async def test_sync_removes_pending_that_posted_under_new_id_and_keeps_category(db_provider):
    provider, user_id = db_provider
    state = {"txs": [_ext("other", "-1.00", days_ago=3), _ext("hold_1", "-28.13", pending=True)]}
    conn, service = await _pending_sync_setup(provider, user_id, state)
    assert not (await service.sync_connection(conn.id, user_id)).errors

    # The user categorizes the pending charge
    hold = (await _by_id(provider, user_id))["hold_1"]
    from kash.domain.models import Category

    shopping = await provider.categories.create_category(Category(user_id=user_id, name="Shopping"))
    hold.category_id = shopping.id
    await provider.transactions.update_transaction(hold)

    # It posts under a new id
    state["txs"] = [_ext("other", "-1.00", days_ago=3), _ext("posted_1", "-28.13")]
    result = await service.sync_connection(conn.id, user_id)
    assert not result.errors and result.removed_pending_count == 1

    txs = await _by_id(provider, user_id)
    assert "hold_1" not in txs
    assert txs["posted_1"].category_id == shopping.id and not txs["posted_1"].is_pending


async def test_sync_removes_dropped_pending_but_keeps_ones_outside_the_window(db_provider):
    provider, user_id = db_provider
    state = {
        "txs": [
            _ext("other", "-1.00"),
            _ext("dropped", "-50.00", pending=True),
            _ext("older_hold", "-90.00", days_ago=10, pending=True),
            _ext("ancient", "-5.57", days_ago=30, pending=True),
        ]
    }
    conn, service = await _pending_sync_setup(provider, user_id, state)
    assert not (await service.sync_connection(conn.id, user_id)).errors

    # Next sync (window = last sync - 7 days) only returns the other transaction
    state["txs"] = [_ext("other", "-1.00")]
    result = await service.sync_connection(conn.id, user_id)
    assert result.removed_pending_count == 2

    txs = await _by_id(provider, user_id)
    assert "dropped" not in txs  # in the window and not returned: the bank dropped it
    assert "ancient" not in txs  # pending far longer than any hold lasts
    assert "older_hold" in txs  # before the window: the bank just didn't resend it


async def test_sync_keeps_pending_when_nothing_comes_back(db_provider):
    provider, user_id = db_provider
    state = {"txs": [_ext("hold_1", "-28.13", pending=True)]}
    conn, service = await _pending_sync_setup(provider, user_id, state)
    assert not (await service.sync_connection(conn.id, user_id)).errors

    state["txs"] = []
    assert (await service.sync_connection(conn.id, user_id)).removed_pending_count == 0
    assert "hold_1" in await _by_id(provider, user_id)


async def test_pending_posting_with_same_id_takes_the_posted_amount(db_provider):
    provider, user_id = db_provider
    state = {"txs": [_ext("tab", "-40.00", pending=True)]}
    conn, service = await _pending_sync_setup(provider, user_id, state)
    assert not (await service.sync_connection(conn.id, user_id)).errors

    state["txs"] = [_ext("tab", "-48.00")]  # tip added when it posted
    assert not (await service.sync_connection(conn.id, user_id)).errors

    tab = (await _by_id(provider, user_id))["tab"]
    assert tab.amount == Decimal("-48.00") and not tab.is_pending


async def test_sync_always_marks_payments_into_cards_as_transfers(db_provider):
    """No setting: money into a credit card or loan is a payment, not income."""
    provider, user_id = db_provider

    state = {"txs": [_ext("other", "-1.00"), _ext("card_payment", "250.00")]}
    conn, service = await _pending_sync_setup(provider, user_id, state)
    assert not (await service.sync_connection(conn.id, user_id)).errors
    assert (await _by_id(provider, user_id))["card_payment"].is_transfer is True


async def test_sync_does_not_mark_investment_transactions_as_transfers(db_provider):
    """No hidden flag: the account's "Income & spending" setting decides what counts."""
    from kash.domain.models import AccountCashFlow, ExternalAccount

    provider, user_id = db_provider

    class WithBrokerage(MockBankProvider):
        async def fetch_accounts(self, credentials):
            return [
                ExternalAccount(
                    external_id="brokerage",
                    name="Individual 9208",
                    account_type=AccountType.INVESTMENT,
                    current_balance=Decimal("1000.00"),
                    institution_name="Fidelity",
                )
            ]

        async def fetch_transactions(self, credentials, since=None, until=None):
            tx = _ext("buy_1", "-500.00")
            return [tx.model_copy(update={"account_external_id": "brokerage"})]

    conn = await provider.bank_connections.create_connection(
        BankConnection(
            user_id=user_id,
            provider_name="mock",
            institution_name="Fidelity",
            encrypted_credentials=encrypt_credentials("mock_cred:fidelity"),
            status=BankConnectionStatus.ACTIVE,
        )
    )
    service = BankSyncService(data_provider=provider, providers={"mock": WithBrokerage()})
    assert not (await service.sync_connection(conn.id, user_id)).errors

    brokerage = next(
        a for a in await provider.accounts.list_accounts(user_id) if a.external_id == "brokerage"
    )
    assert brokerage.cash_flow == AccountCashFlow.NONE  # new investment accounts don't count
    assert (await _by_id(provider, user_id))["buy_1"].is_transfer is False


async def test_simplefin_description_falls_back_to_payee():
    """Some feeds send an empty description; a placeholder payee is no name at all."""
    raw = [
        {"id": "plain", "description": "POS SHEETZ 123", "payee": "Sheetz"},
        {"id": "payee_only", "description": "", "payee": "Dunkin'", "memo": ""},
        {"id": "memo_only", "description": "", "payee": "", "memo": "Wire fee"},
        {"id": "placeholder", "description": "", "payee": PAYEE_PLACEHOLDER, "memo": ""},
    ]
    response = {
        "errors": [],
        "accounts": [
            {
                "id": "acc",
                "name": "Checking",
                "currency": "USD",
                "balance": "1.00",
                "balance-date": 1793188800,
                "transactions": [{**tx, "posted": 1793188800, "amount": "-1.00"} for tx in raw],
            }
        ],
    }
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json=response))
    async with httpx.AsyncClient(transport=transport) as client:
        txs = await SimpleFINProvider(client=client).fetch_transactions(
            "https://user:pass@bridge.simplefin.org/simplefin"
        )

    by_id = {t.external_id: t for t in txs}
    assert by_id["plain"].description == "POS SHEETZ 123"
    assert by_id["payee_only"].description == "Dunkin'"
    assert by_id["memo_only"].description == "Wire fee"
    assert by_id["placeholder"].description == NO_DESCRIPTION
    assert by_id["placeholder"].payee is None


async def test_sync_names_a_row_once_the_bank_sends_text(db_provider):
    """It takes the bank's text and the rules that text matches; renamed rows stay."""
    provider, user_id = db_provider
    category = await provider.categories.create_category(
        Category(user_id=user_id, name="Coffee", color="#000000")
    )
    await provider.rules.create_rule(
        Rule(
            user_id=user_id,
            name="Coffee",
            conditions=[RuleCondition(field="description", op="contains", value="dunkin")],
            actions=[RuleAction(op="set_category", value=str(category.id))],
        )
    )
    unnamed = {"description": NO_DESCRIPTION, "payee": None}
    state = {
        "txs": [
            _ext("later", "-5.00").model_copy(update=unnamed),
            _ext("renamed", "-6.00").model_copy(update=unnamed),
            _ext("still_unnamed", "-7.00").model_copy(update=unnamed),
        ]
    }
    conn, service = await _pending_sync_setup(provider, user_id, state)
    assert not (await service.sync_connection(conn.id, user_id)).errors
    renamed = (await _by_id(provider, user_id))["renamed"]
    renamed.clean_description = "Rent"
    await provider.transactions.update_transaction(renamed)

    named = {"description": "Dunkin'", "payee": "Dunkin'"}
    state["txs"] = [
        state["txs"][0].model_copy(update=named),
        state["txs"][1].model_copy(update=named),
        state["txs"][2],
    ]
    assert not (await service.sync_connection(conn.id, user_id)).errors

    txs = await _by_id(provider, user_id)
    assert txs["later"].clean_description == "Dunkin'"
    assert txs["later"].original_description == "Dunkin'"
    assert txs["later"].merchant_name == "Dunkin'"
    assert txs["later"].category_id == category.id
    assert txs["renamed"].clean_description == "Rent"
    assert txs["still_unnamed"].clean_description == NO_DESCRIPTION


def test_each_sync_rereads_the_last_week():
    """The feed names recent transactions days later, after many syncs have passed."""
    last_synced = datetime(2026, 11, 1, 12, 0, tzinfo=UTC)
    connection = BankConnection(
        user_id=uuid4(),
        provider_name="mock",
        institution_name="Bank",
        encrypted_credentials="x",
        last_synced_at=last_synced,
    )
    start = _window_start(connection, last_synced + timedelta(hours=4), None)
    assert start == last_synced - timedelta(days=7)
