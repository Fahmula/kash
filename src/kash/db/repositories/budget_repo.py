"""Database Budget and Progress tracking repository."""

from datetime import date
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from kash.db.models import BudgetModel, CategoryModel, TransactionModel
from kash.db.repositories.mappers import (
    budget_to_domain,
    category_to_domain,
    transaction_to_domain,
)
from kash.domain.models import Budget, CategoryBudgetProgress
from kash.services.ledger import calculate_budget_progress


class SqlBudgetRepository:
    """SQL-backed implementation of BudgetRepository protocol."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]):
        self._session_factory = session_factory

    async def get_budget(self, user_id: UUID, period: str) -> list[Budget]:
        async with self._session_factory() as session:
            stmt = select(BudgetModel).where(
                BudgetModel.user_id == user_id,
                BudgetModel.period == period,
            )
            result = await session.execute(stmt)
            return [budget_to_domain(row) for row in result.scalars().all()]

    async def set_category_budget(
        self,
        user_id: UUID,
        category_id: UUID,
        period: str,
        amount: Decimal,
        rollover: bool = False,
    ) -> Budget:
        async with self._session_factory() as session:
            stmt = select(BudgetModel).where(
                BudgetModel.user_id == user_id,
                BudgetModel.category_id == category_id,
                BudgetModel.period == period,
            )
            result = await session.execute(stmt)
            model = result.scalar_one_or_none()

            if model:
                model.budgeted_amount = amount
                model.enable_rollover = rollover
            else:
                model = BudgetModel(
                    id=uuid4(),
                    user_id=user_id,
                    category_id=category_id,
                    period=period,
                    budgeted_amount=amount,
                    enable_rollover=rollover,
                    rollover_balance=Decimal("0.0000"),
                )
                session.add(model)

            await session.commit()
            await session.refresh(model)
            return budget_to_domain(model)

    async def get_budget_progress(self, user_id: UUID, period: str) -> list[CategoryBudgetProgress]:
        async with self._session_factory() as session:
            # 1. Fetch budgets for the period
            b_stmt = select(BudgetModel).where(
                BudgetModel.user_id == user_id,
                BudgetModel.period == period,
            )
            b_res = await session.execute(b_stmt)
            budgets = [budget_to_domain(b) for b in b_res.scalars().all()]

            if not budgets:
                return []

            # 2. Fetch categories
            cat_ids = [b.category_id for b in budgets]
            c_stmt = select(CategoryModel).where(CategoryModel.id.in_(cat_ids))
            c_res = await session.execute(c_stmt)
            categories = [category_to_domain(c) for c in c_res.scalars().all()]

            # 3. Fetch transactions for the month
            # Period is formatted 'YYYY-MM'
            year, month = (int(part) for part in period.split("-", 1))
            first_day = date(year, month, 1)
            next_first = date(year + (month == 12), month % 12 + 1, 1)
            t_stmt = select(TransactionModel).where(
                TransactionModel.user_id == user_id,
                TransactionModel.is_transfer.is_(False),
                TransactionModel.is_ignored.is_(False),
                TransactionModel.date >= first_day,
                TransactionModel.date < next_first,
            )
            t_res = await session.execute(t_stmt)
            transactions = [transaction_to_domain(t) for t in t_res.scalars().all()]

            return calculate_budget_progress(
                budgets=budgets,
                transactions=transactions,
                categories=categories,
                period=period,
            )
