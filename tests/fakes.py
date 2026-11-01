"""Deterministic fake bank provider used only by the test suite."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import httpx

from kash.domain.models import (
    AccountType,
    ExternalAccount,
    ExternalAccountSet,
    ExternalTransaction,
)
from kash.services.bank.exceptions import (
    BankAuthenticationError,
    BankInvalidTokenError,
    BankNetworkError,
    BankRateLimitError,
)

MOCK_BALANCE_AS_OF = datetime(2026, 9, 30, 10, 5, tzinfo=UTC)


class FakePushService:
    """A push service: records what it's sent and answers ``status``, or raises ``error``."""

    def __init__(self, status: int = 201, error: Exception | None = None):
        self.status = status
        self.error = error
        self.requests: list[httpx.Request] = []
        self.client = httpx.AsyncClient(transport=httpx.MockTransport(self._handle))

    def _handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.error:
            raise self.error
        return httpx.Response(self.status)


class MockBankProvider:
    """Deterministic Mock Bank Provider implementing BankProvider protocol."""

    @property
    def provider_name(self) -> str:
        return "mock"

    async def exchange_token(self, setup_token: str) -> tuple[str, str]:
        """Exchange mock token for institution name and simulated credentials."""
        token_clean = setup_token.strip().lower()

        if "invalid" in token_clean:
            raise BankInvalidTokenError(
                "The provided setup token is invalid or has already been used.",
                provider_name=self.provider_name,
            )

        if "chase" in token_clean:
            institution = "Mock Chase Bank"
        elif "wells" in token_clean:
            institution = "Mock Wells Fargo"
        elif "citi" in token_clean:
            institution = "Mock Citibank"
        elif "fidelity" in token_clean:
            institution = "Mock Fidelity Investments"
        else:
            institution = "Mock Bank"

        credentials = f"mock_cred:{setup_token}"
        return institution, credentials

    def _check_error_simulation(self, credentials: str) -> None:
        """Simulate bank provider errors if requested in credentials."""
        if "error_auth" in credentials:
            raise BankAuthenticationError(
                "Mock authentication failed: credentials expired or revoked.",
                provider_name=self.provider_name,
            )
        if "error_rate_limit" in credentials:
            raise BankRateLimitError(
                "Mock rate limit reached: maximum 24 daily synchronization requests exceeded.",
                provider_name=self.provider_name,
                retry_after_seconds=3600,
            )
        if "error_network" in credentials:
            raise BankNetworkError(
                "Mock connection failed: network endpoint unreachable.",
                provider_name=self.provider_name,
            )

    async def fetch_accounts(self, credentials: str) -> list[ExternalAccount]:
        """Return deterministic accounts for mock synchronization."""
        self._check_error_simulation(credentials)

        return [
            ExternalAccount(
                external_id="mock_acc_chk_01",
                name="Mock Premier Checking",
                account_type=AccountType.CHECKING,
                currency="USD",
                current_balance=Decimal("5432.10"),
                available_balance=Decimal("5382.10"),
                mask="4122",
                institution_name="Mock Financial",
                balance_as_of=MOCK_BALANCE_AS_OF,
            ),
            ExternalAccount(
                external_id="mock_acc_sav_01",
                name="Mock High Yield Savings",
                account_type=AccountType.SAVINGS,
                currency="USD",
                current_balance=Decimal("12500.00"),
                available_balance=Decimal("12500.00"),
                mask="8831",
                institution_name="Mock Financial",
            ),
            ExternalAccount(
                external_id="mock_acc_cc_01",
                name="Mock Sapphire Credit Card",
                account_type=AccountType.CREDIT_CARD,
                currency="USD",
                current_balance=Decimal("-450.75"),
                available_balance=Decimal("9549.25"),
                mask="9012",
                institution_name="Mock Financial",
            ),
        ]

    async def fetch_transactions(
        self,
        credentials: str,
        since: datetime | None = None,
        until: datetime | None = None,
    ) -> list[ExternalTransaction]:
        """Return deterministic transactions within the requested window."""
        self._check_error_simulation(credentials)

        now = datetime.now(UTC)

        # Baseline deterministic transaction fixtures
        tx_fixtures = [
            ExternalTransaction(
                external_id="mock_tx_001",
                account_external_id="mock_acc_chk_01",
                posted_at=now - timedelta(days=28),
                amount=Decimal("3200.00"),
                description="TechCorp Payroll Direct Deposit",
                payee="TechCorp Inc",
                is_pending=False,
            ),
            ExternalTransaction(
                external_id="mock_tx_002",
                account_external_id="mock_acc_chk_01",
                posted_at=now - timedelta(days=25),
                amount=Decimal("-124.50"),
                description="Whole Foods Market #1024",
                payee="Whole Foods Market",
                is_pending=False,
            ),
            ExternalTransaction(
                external_id="mock_tx_003",
                account_external_id="mock_acc_cc_01",
                posted_at=now - timedelta(days=20),
                amount=Decimal("-15.99"),
                description="NETFLIX.COM PAYMENT DIG",
                payee="Netflix",
                is_pending=False,
            ),
            ExternalTransaction(
                external_id="mock_tx_004",
                account_external_id="mock_acc_cc_01",
                posted_at=now - timedelta(days=15),
                amount=Decimal("-45.20"),
                description="Shell Oil 57124 Service",
                payee="Shell Oil",
                is_pending=False,
            ),
            ExternalTransaction(
                external_id="mock_tx_005",
                account_external_id="mock_acc_cc_01",
                posted_at=now - timedelta(days=12),
                amount=Decimal("-10.99"),
                description="Spotify USA Monthly Sub",
                payee="Spotify",
                is_pending=False,
            ),
            ExternalTransaction(
                external_id="mock_tx_006",
                account_external_id="mock_acc_chk_01",
                posted_at=now - timedelta(days=10),
                amount=Decimal("-115.30"),
                description="ConEd Electric Utility Bill",
                payee="ConEd",
                is_pending=False,
            ),
            ExternalTransaction(
                external_id="mock_tx_007",
                account_external_id="mock_acc_sav_01",
                posted_at=now - timedelta(days=7),
                amount=Decimal("42.15"),
                description="HYSA Monthly Interest Paid",
                payee="Mock Savings Bank",
                is_pending=False,
            ),
            ExternalTransaction(
                external_id="mock_tx_008",
                account_external_id="mock_acc_cc_01",
                posted_at=now - timedelta(days=4),
                amount=Decimal("-68.40"),
                description="Amazon.com*2K81M Marketplace",
                payee="Amazon",
                is_pending=False,
            ),
            ExternalTransaction(
                external_id="mock_tx_009",
                account_external_id="mock_acc_chk_01",
                posted_at=now - timedelta(days=2),
                amount=Decimal("-6.75"),
                description="Blue Bottle Coffee Hayes",
                payee="Blue Bottle Coffee",
                is_pending=False,
            ),
            ExternalTransaction(
                external_id="mock_tx_010",
                account_external_id="mock_acc_chk_01",
                posted_at=now - timedelta(hours=12),
                amount=Decimal("-89.20"),
                description="Trader Joe's #541 Grocery",
                payee="Trader Joe's",
                is_pending=True,
            ),
        ]

        # Additional incremental transaction if requested
        if "incremental" in credentials:
            tx_fixtures.append(
                ExternalTransaction(
                    external_id="mock_tx_inc_001",
                    account_external_id="mock_acc_chk_01",
                    posted_at=now - timedelta(hours=2),
                    amount=Decimal("-4.50"),
                    description="Philz Coffee Mission",
                    payee="Philz Coffee",
                    is_pending=False,
                )
            )

        # Filter by since and until
        results = []
        for tx in tx_fixtures:
            posted = tx.posted_at
            if posted.tzinfo is None:
                posted = posted.replace(tzinfo=UTC)
            if since:
                s = since if since.tzinfo is not None else since.replace(tzinfo=UTC)
                if posted < s:
                    continue
            if until:
                u = until if until.tzinfo is not None else until.replace(tzinfo=UTC)
                if posted > u:
                    continue
            results.append(tx)

        return results

    async def fetch_account_set(
        self,
        credentials: str,
        since: datetime | None = None,
        account_ids: list[str] | None = None,
    ) -> ExternalAccountSet:
        """Accounts and transactions in one call, like SimpleFIN's /accounts."""
        accounts = await self.fetch_accounts(credentials)
        transactions = await self.fetch_transactions(credentials, since=since)
        if account_ids:
            accounts = [a for a in accounts if a.external_id in account_ids]
            transactions = [t for t in transactions if t.account_external_id in account_ids]
        return ExternalAccountSet(accounts=accounts, transactions=transactions)

    async def test_connection(self, credentials: str) -> bool:
        """Validate credentials without modifying state."""
        self._check_error_simulation(credentials)
        return True


class ScriptedBankProvider:
    """A bank whose answer a test sets (and changes) directly.

    ``answer`` is returned by every fetch (filtered by ``since``/``account_ids`` like
    SimpleFIN); ``fail_with`` raises instead. ``calls`` records each fetch's arguments.
    """

    provider_name = "scripted"

    def __init__(self, answer: ExternalAccountSet | None = None) -> None:
        self.answer = answer or ExternalAccountSet()
        self.fail_with: Exception | None = None
        self.calls: list[dict[str, object]] = []

    async def exchange_token(self, setup_token: str) -> tuple[str, str]:
        return "Scripted Bank", f"scripted:{setup_token}"

    async def fetch_account_set(
        self,
        credentials: str,
        since: datetime | None = None,
        account_ids: list[str] | None = None,
    ) -> ExternalAccountSet:
        self.calls.append({"since": since, "account_ids": account_ids})
        if self.fail_with is not None:
            raise self.fail_with
        accounts = [
            a for a in self.answer.accounts if not account_ids or a.external_id in account_ids
        ]
        transactions = [
            t
            for t in self.answer.transactions
            if (not account_ids or t.account_external_id in account_ids)
            and (since is None or t.is_pending or t.posted_at >= since)
        ]
        return self.answer.model_copy(update={"accounts": accounts, "transactions": transactions})

    async def fetch_accounts(self, credentials: str) -> list[ExternalAccount]:
        return (await self.fetch_account_set(credentials)).accounts

    async def fetch_transactions(
        self, credentials: str, since: datetime | None = None, until: datetime | None = None
    ) -> list[ExternalTransaction]:
        return (await self.fetch_account_set(credentials, since=since)).transactions

    async def test_connection(self, credentials: str) -> bool:
        return True
