"""Unit tests for SQLAlchemy 2.0 Async declarative models, constraints, and precision."""

import uuid
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from kash.db.models import (
    AccountModel,
    BudgetModel,
    CategoryGroupModel,
    CategoryModel,
    ProfileModel,
    TransactionModel,
    TransactionSplitModel,
    UserModel,
)
from kash.db.session import create_engine_and_factory, init_db


@pytest.fixture
async def async_session():
    """Create in-memory SQLite async engine and clean session for testing."""
    engine, session_factory = create_engine_and_factory("sqlite+aiosqlite:///:memory:")
    await init_db(engine)

    async with session_factory() as session:
        yield session

    await engine.dispose()


async def test_numeric_decimal_precision(async_session: AsyncSession):
    """Ensure exact Decimal(18, 4) representation without floating point corruption."""
    user = UserModel(
        id=uuid.uuid4(),
        email="test_precision@example.com",
        hashed_password="hash",
    )
    async_session.add(user)
    async_session.add(
        ProfileModel(id=user.id, kind="personal", name="Personal", owner_user_id=user.id)
    )
    await async_session.flush()

    exact_balance = Decimal("123456789.9876")
    account = AccountModel(
        id=uuid.uuid4(),
        user_id=user.id,
        name="High Precision Checking",
        account_type="checking",
        current_balance=exact_balance,
    )
    async_session.add(account)
    await async_session.commit()

    # Query back
    result = await async_session.execute(select(AccountModel).where(AccountModel.id == account.id))
    fetched = result.scalar_one()
    assert fetched.current_balance == exact_balance
    assert isinstance(fetched.current_balance, Decimal)


async def test_cascade_delete_user(async_session: AsyncSession):
    """Verify that deleting a user cascades to accounts, transactions, and categories."""
    user = UserModel(
        id=uuid.uuid4(),
        email="cascade@example.com",
        hashed_password="hash",
    )
    async_session.add(user)
    async_session.add(
        ProfileModel(id=user.id, kind="personal", name="Personal", owner_user_id=user.id)
    )
    await async_session.flush()

    account = AccountModel(
        id=uuid.uuid4(),
        user_id=user.id,
        name="Checking",
        account_type="checking",
    )
    group = CategoryGroupModel(
        id=uuid.uuid4(),
        user_id=user.id,
        name="Essentials",
    )
    async_session.add_all([account, group])
    await async_session.flush()

    cat = CategoryModel(
        id=uuid.uuid4(),
        user_id=user.id,
        group_id=group.id,
        name="Groceries",
    )
    async_session.add(cat)
    await async_session.flush()

    tx = TransactionModel(
        id=uuid.uuid4(),
        user_id=user.id,
        account_id=account.id,
        category_id=cat.id,
        date=date(2026, 4, 1),
        amount=Decimal("-45.5000"),
        type="debit",
        original_description="Market",
        clean_description="Market",
    )
    async_session.add(tx)
    await async_session.commit()

    # Delete user
    await async_session.delete(user)
    await async_session.commit()

    # Verify everything cascaded
    accounts_res = await async_session.execute(
        select(AccountModel).where(AccountModel.user_id == user.id)
    )
    assert len(accounts_res.scalars().all()) == 0

    tx_res = await async_session.execute(
        select(TransactionModel).where(TransactionModel.user_id == user.id)
    )
    assert len(tx_res.scalars().all()) == 0

    cats_res = await async_session.execute(
        select(CategoryModel).where(CategoryModel.user_id == user.id)
    )
    assert len(cats_res.scalars().all()) == 0


async def test_unique_budget_constraint(async_session: AsyncSession):
    """Verify unique constraint on (user_id, category_id, period) in budgets table."""
    user = UserModel(id=uuid.uuid4(), email="budget_uq@example.com", hashed_password="hash")
    async_session.add(user)
    async_session.add(
        ProfileModel(id=user.id, kind="personal", name="Personal", owner_user_id=user.id)
    )
    await async_session.flush()

    cat = CategoryModel(id=uuid.uuid4(), user_id=user.id, name="Utilities")
    async_session.add(cat)
    await async_session.flush()

    b1 = BudgetModel(
        id=uuid.uuid4(),
        user_id=user.id,
        category_id=cat.id,
        period="2026-04",
        budgeted_amount=Decimal("200.0000"),
    )
    async_session.add(b1)
    await async_session.commit()

    # Attempt duplicate budget for same category and period
    b2 = BudgetModel(
        id=uuid.uuid4(),
        user_id=user.id,
        category_id=cat.id,
        period="2026-04",
        budgeted_amount=Decimal("300.0000"),
    )
    async_session.add(b2)
    with pytest.raises(IntegrityError):
        await async_session.commit()
    await async_session.rollback()


async def test_transaction_split_cascade(async_session: AsyncSession):
    """Verify transaction splits are automatically removed when parent transaction is deleted."""
    user = UserModel(id=uuid.uuid4(), email="splits@example.com", hashed_password="hash")
    async_session.add(user)
    async_session.add(
        ProfileModel(id=user.id, kind="personal", name="Personal", owner_user_id=user.id)
    )
    await async_session.flush()

    account = AccountModel(
        id=uuid.uuid4(), user_id=user.id, name="Checking", account_type="checking"
    )
    async_session.add(account)
    await async_session.flush()

    tx = TransactionModel(
        id=uuid.uuid4(),
        user_id=user.id,
        account_id=account.id,
        date=date(2026, 4, 1),
        amount=Decimal("-100.0000"),
        type="debit",
        original_description="Target Store",
        clean_description="Target",
    )
    async_session.add(tx)
    await async_session.flush()

    s1 = TransactionSplitModel(
        id=uuid.uuid4(),
        transaction_id=tx.id,
        amount=Decimal("60.0000"),
        notes="Groceries part",
    )
    s2 = TransactionSplitModel(
        id=uuid.uuid4(),
        transaction_id=tx.id,
        amount=Decimal("40.0000"),
        notes="Home supplies part",
    )
    async_session.add_all([s1, s2])
    await async_session.commit()

    # Verify splits exist
    splits_res = await async_session.execute(
        select(TransactionSplitModel).where(TransactionSplitModel.transaction_id == tx.id)
    )
    assert len(splits_res.scalars().all()) == 2

    # Delete parent transaction
    await async_session.delete(tx)
    await async_session.commit()

    # Verify splits were deleted
    splits_after = await async_session.execute(
        select(TransactionSplitModel).where(TransactionSplitModel.transaction_id == tx.id)
    )
    assert len(splits_after.scalars().all()) == 0
