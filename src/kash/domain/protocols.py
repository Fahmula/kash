"""Abstract repository protocols and data provider interfaces.

Decouples UI routing and business logic from the persistence layer
(SQLite / PostgreSQL via SQLAlchemy) and makes services easy to test with fakes.
"""

from datetime import date, datetime
from decimal import Decimal
from typing import Protocol
from uuid import UUID

from kash.domain.models import (
    Account,
    BankConnection,
    Bill,
    BillDetectionCandidate,
    BillOccurrence,
    BillStatus,
    Budget,
    CandidateStatus,
    Category,
    CategoryBudgetProgress,
    CategoryGroup,
    DashboardSummary,
    ExternalAccount,
    ExternalTransaction,
    Goal,
    Rule,
    Transaction,
)


class AccountRepository(Protocol):
    """Protocol for account management operations."""

    async def list_accounts(
        self, user_id: UUID, include_inactive: bool = False
    ) -> list[Account]: ...
    async def get_account(self, account_id: UUID) -> Account | None: ...
    async def get_by_external_id(self, connection_id: UUID, external_id: str) -> Account | None: ...
    async def create_account(self, account: Account) -> Account: ...
    async def update_account(self, account: Account) -> Account: ...
    async def delete_account(self, account_id: UUID) -> bool: ...


class TransactionRepository(Protocol):
    """Protocol for transaction ledger operations."""

    async def list_transactions(
        self,
        user_id: UUID,
        account_id: UUID | None = None,
        category_id: UUID | None = None,
        start_date: date | None = None,
        end_date: date | None = None,
        search: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[Transaction]: ...
    async def get_transaction(self, tx_id: UUID) -> Transaction | None: ...
    async def get_by_external_id(
        self, account_id: UUID, external_id: str
    ) -> Transaction | None: ...
    async def find_by_fingerprint(
        self, account_id: UUID, fingerprint: str
    ) -> Transaction | None: ...
    async def create_transaction(self, tx: Transaction) -> Transaction: ...
    async def update_transaction(self, tx: Transaction) -> Transaction: ...
    async def delete_transaction(self, tx_id: UUID) -> bool: ...
    async def delete_by_account(self, account_id: UUID) -> int: ...


class CategoryRepository(Protocol):
    """Protocol for category and group operations."""

    async def list_groups(self, user_id: UUID) -> list[CategoryGroup]: ...
    async def get_group(self, group_id: UUID) -> CategoryGroup | None: ...
    async def create_group(self, group: CategoryGroup) -> CategoryGroup: ...
    async def update_group(self, group: CategoryGroup) -> CategoryGroup: ...
    async def list_categories(
        self, user_id: UUID, include_hidden: bool = False
    ) -> list[Category]: ...
    async def get_category(self, category_id: UUID) -> Category | None: ...
    async def create_category(self, category: Category) -> Category: ...
    async def update_category(self, category: Category) -> Category: ...
    async def delete_category(self, category_id: UUID) -> bool: ...


class RuleRepository(Protocol):
    """Protocol for transaction categorization rules."""

    async def list_rules(self, user_id: UUID, rule_type: str | None = None) -> list[Rule]: ...
    async def get_rule(self, rule_id: UUID) -> Rule | None: ...
    async def create_rule(self, rule: Rule) -> Rule: ...
    async def update_rule(self, rule: Rule) -> Rule: ...
    async def delete_rule(self, rule_id: UUID) -> bool: ...
    async def apply_all_rules(self, user_id: UUID) -> int: ...


class BillRepository(Protocol):
    """Protocol for bills, occurrences, and automatic detection candidates."""

    async def list_bills(self, user_id: UUID, status: BillStatus | None = None) -> list[Bill]: ...
    async def get_bill(self, bill_id: UUID) -> Bill | None: ...
    async def create_bill(self, bill: Bill) -> Bill: ...
    async def update_bill(self, bill: Bill) -> Bill: ...
    async def delete_bill(self, bill_id: UUID) -> bool: ...
    async def list_upcoming_occurrences(
        self, user_id: UUID, days_ahead: int = 14
    ) -> list[tuple[Bill, BillOccurrence]]: ...
    async def list_detection_candidates(
        self,
        user_id: UUID,
        status: CandidateStatus = CandidateStatus.PENDING_REVIEW,
    ) -> list[BillDetectionCandidate]: ...
    async def update_candidate_status(
        self, candidate_id: UUID, status: CandidateStatus
    ) -> bool: ...


class BudgetRepository(Protocol):
    """Protocol for monthly category budgeting and progress tracking."""

    async def get_budget(self, user_id: UUID, period: str) -> list[Budget]: ...
    async def set_category_budget(
        self,
        user_id: UUID,
        category_id: UUID,
        period: str,
        amount: Decimal,
        rollover: bool = False,
    ) -> Budget: ...
    async def get_budget_progress(
        self, user_id: UUID, period: str
    ) -> list[CategoryBudgetProgress]: ...


class GoalRepository(Protocol):
    """Protocol for financial savings goals tracking."""

    async def list_goals(self, user_id: UUID) -> list[Goal]: ...
    async def get_goal(self, goal_id: UUID) -> Goal | None: ...
    async def create_goal(self, goal: Goal) -> Goal: ...
    async def update_goal(self, goal: Goal) -> Goal: ...
    async def delete_goal(self, goal_id: UUID) -> bool: ...


class DashboardRepository(Protocol):
    """Protocol for high-level dashboard summaries and metric cards."""

    async def get_summary(
        self,
        user_id: UUID,
        start: date | None = None,
        end: date | None = None,
        compare_start: date | None = None,
        compare_end: date | None = None,
    ) -> DashboardSummary: ...


class BankConnectionRepository(Protocol):
    """Protocol for external bank connection persistence and lifecycle."""

    async def list_connections(self, user_id: UUID) -> list[BankConnection]: ...
    async def get_connection(self, connection_id: UUID) -> BankConnection | None: ...
    async def create_connection(self, connection: BankConnection) -> BankConnection: ...
    async def update_connection(self, connection: BankConnection) -> BankConnection: ...
    async def delete_connection(self, connection_id: UUID) -> bool: ...


class BankProvider(Protocol):
    """Protocol for external bank synchronization providers (e.g. SimpleFIN)."""

    @property
    def provider_name(self) -> str: ...

    async def exchange_token(self, setup_token: str) -> tuple[str, str]:
        """Exchange setup token for (institution_name, access_credentials)."""
        ...

    async def fetch_accounts(self, credentials: str) -> list[ExternalAccount]:
        """Fetch normalized accounts from provider."""
        ...

    async def fetch_transactions(
        self,
        credentials: str,
        since: datetime | None = None,
        until: datetime | None = None,
    ) -> list[ExternalTransaction]:
        """Fetch normalized transactions from provider within query window."""
        ...

    async def test_connection(self, credentials: str) -> bool:
        """Validate credentials without modifying state."""
        ...


class DataProvider(Protocol):
    """Central unified data provider interface.

    Implemented by DatabaseDataProvider; tests can supply their own implementation.
    """

    @property
    def accounts(self) -> AccountRepository: ...

    @property
    def transactions(self) -> TransactionRepository: ...

    @property
    def categories(self) -> CategoryRepository: ...

    @property
    def rules(self) -> RuleRepository: ...

    @property
    def bills(self) -> BillRepository: ...

    @property
    def budgets(self) -> BudgetRepository: ...

    @property
    def goals(self) -> GoalRepository: ...

    @property
    def dashboard(self) -> DashboardRepository: ...

    @property
    def bank_connections(self) -> BankConnectionRepository: ...
