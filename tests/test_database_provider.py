"""Integration tests for DatabaseDataProvider and all SQL repositories."""

import uuid
from datetime import date, timedelta
from decimal import Decimal

import pytest

from kash.db.models import BillDetectionCandidateModel, ProfileModel, UserModel
from kash.db.repositories.provider import DatabaseDataProvider
from kash.db.session import create_engine_and_factory, init_db
from kash.domain.models import (
    Account,
    AccountType,
    Bill,
    BillFrequency,
    CandidateStatus,
    Category,
    Goal,
    Rule,
    RuleAction,
    RuleCondition,
    Transaction,
    TransactionType,
)


@pytest.fixture
async def db_provider():
    """Create a fully initialized in-memory SQLite DatabaseDataProvider."""
    engine, session_factory = create_engine_and_factory("sqlite+aiosqlite:///:memory:")
    await init_db(engine)

    # Seed test user
    user_id = uuid.uuid4()
    async with session_factory() as session:
        user = UserModel(
            id=user_id,
            email="test_provider@example.com",
            hashed_password="hash",
        )
        session.add(user)
        session.add(
            ProfileModel(id=user_id, kind="personal", name="Personal", owner_user_id=user_id)
        )
        await session.commit()

    provider = DatabaseDataProvider(session_factory=session_factory)
    yield provider, user_id

    await engine.dispose()


async def test_accounts_repository(db_provider):
    """Test full CRUD on SQL Account repository."""
    provider, user_id = db_provider

    # Create
    acc = Account(
        user_id=user_id,
        name="Main Checking",
        account_type=AccountType.CHECKING,
        current_balance=Decimal("2500.50"),
        mask="1234",
    )
    created = await provider.accounts.create_account(acc)
    assert created.id == acc.id
    assert created.current_balance == Decimal("2500.5000")

    # Get
    fetched = await provider.accounts.get_account(created.id)
    assert fetched is not None
    assert fetched.name == "Main Checking"

    # List
    acc_list = await provider.accounts.list_accounts(user_id)
    assert len(acc_list) == 1
    assert acc_list[0].id == created.id

    # Update
    created.name = "Primary Checking"
    created.current_balance = Decimal("2750.00")
    updated = await provider.accounts.update_account(created)
    assert updated.name == "Primary Checking"
    assert updated.current_balance == Decimal("2750.0000")

    # Delete
    deleted = await provider.accounts.delete_account(created.id)
    assert deleted is True
    assert await provider.accounts.get_account(created.id) is None


async def test_transactions_and_balance_sync(db_provider):
    """Test transaction ledger CRUD and atomic account balance synchronization."""
    provider, user_id = db_provider

    # Create account with 1000 balance
    acc = await provider.accounts.create_account(
        Account(
            user_id=user_id,
            name="Checking",
            account_type=AccountType.CHECKING,
            current_balance=Decimal("1000.00"),
        )
    )

    # Create expense of 150.00
    tx1 = await provider.transactions.create_transaction(
        Transaction(
            user_id=user_id,
            account_id=acc.id,
            date=date(2026, 4, 1),
            amount=Decimal("-150.00"),
            type=TransactionType.DEBIT,
            original_description="Trader Joe's",
            clean_description="Trader Joe's",
        )
    )
    # Account balance should decrease to 850.00
    acc_after_tx1 = await provider.accounts.get_account(acc.id)
    assert acc_after_tx1.current_balance == Decimal("850.0000")

    # Create income of 500.00
    await provider.transactions.create_transaction(
        Transaction(
            user_id=user_id,
            account_id=acc.id,
            date=date(2026, 4, 2),
            amount=Decimal("500.00"),
            type=TransactionType.CREDIT,
            original_description="Direct Deposit",
            clean_description="Salary",
        )
    )
    acc_after_tx2 = await provider.accounts.get_account(acc.id)
    assert acc_after_tx2.current_balance == Decimal("1350.0000")

    # List & Search
    search_results = await provider.transactions.list_transactions(user_id=user_id, search="Trader")
    assert len(search_results) == 1
    assert search_results[0].id == tx1.id

    # Update transaction amount from -150 to -200 (should decrease account by 50 more)
    tx1.amount = Decimal("-200.00")
    await provider.transactions.update_transaction(tx1)
    acc_after_update = await provider.accounts.get_account(acc.id)
    assert acc_after_update.current_balance == Decimal("1300.0000")

    # Delete transaction (should reverse the -200, balance back to 1500)
    await provider.transactions.delete_transaction(tx1.id)
    acc_after_delete = await provider.accounts.get_account(acc.id)
    assert acc_after_delete.current_balance == Decimal("1500.0000")


async def test_categories_repository(db_provider):
    """Test category creation, retrieval, and updates."""
    provider, user_id = db_provider

    cat = await provider.categories.create_category(
        Category(
            user_id=user_id,
            name="Groceries",
            icon="shopping-cart",
            color="#059669",
        )
    )
    assert cat.name == "Groceries"

    cats = await provider.categories.list_categories(user_id)
    assert len(cats) == 1
    assert cats[0].id == cat.id

    cat.name = "Food & Groceries"
    updated = await provider.categories.update_category(cat)
    assert updated.name == "Food & Groceries"


async def test_rules_repository(db_provider):
    """Test rule creation, ordering, and deletion."""
    provider, user_id = db_provider

    rule = await provider.rules.create_rule(
        Rule(
            user_id=user_id,
            name="Auto TJ Groceries",
            priority=1,
            conditions=[RuleCondition(field="description", op="contains", value="Trader Joe")],
            actions=[RuleAction(op="set_description", value="Trader Joe's")],
        )
    )
    assert rule.name == "Auto TJ Groceries"

    rules = await provider.rules.list_rules(user_id)
    assert len(rules) == 1
    assert rules[0].id == rule.id

    deleted = await provider.rules.delete_rule(rule.id)
    assert deleted is True
    assert len(await provider.rules.list_rules(user_id)) == 0


async def test_bills_and_occurrences(db_provider):
    """Test bill creation, automatic occurrence generation, and upcoming queries."""
    provider, user_id = db_provider

    due_date = date.today() + timedelta(days=5)
    bill = await provider.bills.create_bill(
        Bill(
            user_id=user_id,
            name="Internet",
            merchant_name="Fiber ISP",
            expected_amount=Decimal("79.99"),
            frequency=BillFrequency.MONTHLY,
            next_due_date=due_date,
        )
    )
    assert bill.name == "Internet"

    # Verify occurrence was automatically created
    upcoming = await provider.bills.list_upcoming_occurrences(user_id, days_ahead=14)
    assert len(upcoming) == 1
    b, occ = upcoming[0]
    assert b.id == bill.id
    assert occ.expected_amount == Decimal("79.9900")
    assert occ.due_date == due_date


async def test_detection_candidates(db_provider):
    """Test candidate review and status transitions."""
    provider, user_id = db_provider

    # Seed a candidate directly via session
    cand_id = uuid.uuid4()
    async with provider._session_factory() as session:
        session.add(
            BillDetectionCandidateModel(
                id=cand_id,
                user_id=user_id,
                merchant_name="Spotify USA",
                normalized_merchant="spotify",
                detected_frequency="monthly",
                average_amount=Decimal("11.99"),
                last_amount=Decimal("11.99"),
                confidence_score=Decimal("95.00"),
                evidence_transaction_ids=[],
                next_estimated_date=date.today() + timedelta(days=10),
            )
        )
        await session.commit()

    candidates = await provider.bills.list_detection_candidates(user_id)
    assert len(candidates) == 1
    assert candidates[0].merchant_name == "Spotify USA"

    # Accept candidate
    ok = await provider.bills.update_candidate_status(cand_id, CandidateStatus.ACCEPTED)
    assert ok is True

    # No longer in pending_review
    pending = await provider.bills.list_detection_candidates(
        user_id, status=CandidateStatus.PENDING_REVIEW
    )
    assert len(pending) == 0


async def test_budgets_and_progress(db_provider):
    """Test budget envelope upsert and progress calculation against transactions."""
    provider, user_id = db_provider

    cat = await provider.categories.create_category(
        Category(user_id=user_id, name="Restaurants", icon="utensils", color="#f59e0b")
    )
    acc = await provider.accounts.create_account(
        Account(user_id=user_id, name="Checking", account_type=AccountType.CHECKING)
    )

    current_period = date.today().strftime("%Y-%m")

    # Set budget
    budget = await provider.budgets.set_category_budget(
        user_id=user_id,
        category_id=cat.id,
        period=current_period,
        amount=Decimal("200.00"),
        rollover=False,
    )
    assert budget.budgeted_amount == Decimal("200.0000")

    # Add expense in that category
    await provider.transactions.create_transaction(
        Transaction(
            user_id=user_id,
            account_id=acc.id,
            category_id=cat.id,
            date=date.today(),
            amount=Decimal("-60.00"),
            type=TransactionType.DEBIT,
            original_description="Chipotle",
            clean_description="Chipotle",
        )
    )

    # Check progress
    progress = await provider.budgets.get_budget_progress(user_id, current_period)
    assert len(progress) == 1
    p = progress[0]
    assert p.budgeted == Decimal("200.0000")
    assert p.spent == Decimal("60.0000")
    assert p.remaining == Decimal("140.0000")
    assert p.pct_used == Decimal("30.00")


async def test_goals_repository(db_provider):
    """Test savings goal CRUD operations."""
    provider, user_id = db_provider

    goal = await provider.goals.create_goal(
        Goal(
            user_id=user_id,
            name="Emergency Fund",
            target_amount=Decimal("10000.00"),
            current_amount=Decimal("3500.00"),
        )
    )
    assert goal.name == "Emergency Fund"
    assert goal.pct_completed == 35

    goals = await provider.goals.list_goals(user_id)
    assert len(goals) == 1

    goal.current_amount = Decimal("5000.00")
    updated = await provider.goals.update_goal(goal)
    assert updated.pct_completed == 50

    deleted = await provider.goals.delete_goal(goal.id)
    assert deleted is True
    assert len(await provider.goals.list_goals(user_id)) == 0


async def test_dashboard_summary(db_provider):
    """Test dashboard summary computation with live database data."""
    provider, user_id = db_provider

    # Create checking (positive asset) and credit card (debt)
    await provider.accounts.create_account(
        Account(
            user_id=user_id,
            name="Checking",
            account_type=AccountType.CHECKING,
            current_balance=Decimal("4000.00"),
        )
    )
    await provider.accounts.create_account(
        Account(
            user_id=user_id,
            name="Credit Card",
            account_type=AccountType.CREDIT_CARD,
            current_balance=Decimal("500.00"),  # $500 debt
        )
    )

    # Net worth should be 4000 - 500 = 3500
    summary = await provider.dashboard.get_summary(user_id)
    assert summary.total_net_worth == Decimal("3500.0000")
    assert summary.available_funds == Decimal("4000.0000")


async def test_seed_initial_defaults_fresh_db():
    """Verify that seed_initial_defaults creates owner user, default categories, and rules."""
    from kash.db.session import close_db, create_engine_and_factory, init_db, seed_initial_defaults
    from kash.owner import OWNER_USER_ID

    engine, session_factory = create_engine_and_factory("sqlite+aiosqlite:///:memory:")
    await init_db(engine)
    await seed_initial_defaults(session_factory)

    provider = DatabaseDataProvider(session_factory=session_factory)

    # Categories should be seeded
    categories = await provider.categories.list_categories(OWNER_USER_ID)
    assert len(categories) > 0
    cat_names = [c.name for c in categories]
    assert "Groceries" in cat_names
    assert "Housing & Rent" in cat_names

    # Rules should be seeded
    rules = await provider.rules.list_rules(OWNER_USER_ID)
    assert len(rules) > 0

    # A fresh install has no accounts or transactions
    accounts = await provider.accounts.list_accounts(OWNER_USER_ID)
    assert len(accounts) == 0
    txs = await provider.transactions.list_transactions(OWNER_USER_ID)
    assert len(txs) == 0

    await engine.dispose()
    await close_db()
