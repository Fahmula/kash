"""Database Dashboard metrics and summary repository."""

from datetime import date
from decimal import Decimal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from kash.db.models import (
    AccountModel,
    BillModel,
    BillOccurrenceModel,
    BudgetModel,
    TransactionModel,
)
from kash.db.repositories.mappers import account_to_domain, transaction_to_domain
from kash.domain.models import AccountType, BillOccurrenceStatus, BillStatus, DashboardSummary
from kash.services.ledger import calculate_cashflow, calculate_net_worth, quantize_currency


class SqlDashboardRepository:
    """SQL-backed implementation of DashboardRepository protocol."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]):
        self._session_factory = session_factory

    async def get_summary(self, user_id: UUID) -> DashboardSummary:
        today = date.today()
        current_month = today.strftime("%Y-%m")

        async with self._session_factory() as session:
            # 1. Accounts & Net worth
            acc_stmt = select(AccountModel).where(AccountModel.user_id == user_id)
            acc_res = await session.execute(acc_stmt)
            accounts = [account_to_domain(a) for a in acc_res.scalars().all()]
            total_net_worth = calculate_net_worth(accounts)

            # Available funds: Liquid asset accounts (checking, savings, cash)
            available_funds = sum(
                (
                    a.current_balance
                    for a in accounts
                    if a.is_active
                    and a.account_type
                    in (AccountType.CHECKING, AccountType.SAVINGS, AccountType.CASH)
                    and a.current_balance > 0
                ),
                Decimal("0.0000"),
            )

            # 2. Transactions & Monthly Cash flow
            tx_stmt = select(TransactionModel).where(
                TransactionModel.user_id == user_id,
                TransactionModel.is_transfer.is_(False),
                TransactionModel.is_ignored.is_(False),
            )
            tx_res = await session.execute(tx_stmt)
            transactions = [transaction_to_domain(t) for t in tx_res.scalars().all()]
            cashflow = calculate_cashflow(transactions, month_prefix=current_month)

            # 3. Budget totals for current month
            b_stmt = select(BudgetModel).where(
                BudgetModel.user_id == user_id,
                BudgetModel.period == current_month,
            )
            b_res = await session.execute(b_stmt)
            budgets = b_res.scalars().all()
            total_budgeted = sum(
                (
                    b.budgeted_amount + (b.rollover_balance if b.enable_rollover else Decimal("0"))
                    for b in budgets
                ),
                Decimal("0.0000"),
            )

            # Budget spent for current month
            # Non-transfer, non-ignored debits in this month
            budgeted_cat_ids = {b.category_id for b in budgets}
            month_expenses = sum(
                (
                    abs(t.amount)
                    for t in transactions
                    if t.amount < 0
                    and t.category_id in budgeted_cat_ids
                    and t.date.strftime("%Y-%m") == current_month
                ),
                Decimal("0.0000"),
            )

            pct_used = (
                quantize_currency(
                    (month_expenses / total_budgeted) * Decimal("100"), Decimal("0.01")
                )
                if total_budgeted > 0
                else Decimal("0.00")
            )

            # 4. Upcoming bills
            bill_stmt = (
                select(BillOccurrenceModel)
                .join(BillModel, BillOccurrenceModel.bill_id == BillModel.id)
                .where(
                    BillModel.user_id == user_id,
                    BillModel.status == BillStatus.ACTIVE.value,
                    BillOccurrenceModel.status == BillOccurrenceStatus.UPCOMING.value,
                )
            )
            bill_res = await session.execute(bill_stmt)
            upcoming_occurrences = bill_res.scalars().all()
            upcoming_bills_count = len(upcoming_occurrences)
            upcoming_bills_total = sum(
                (o.expected_amount for o in upcoming_occurrences), Decimal("0.0000")
            )

            return DashboardSummary(
                total_net_worth=quantize_currency(total_net_worth),
                monthly_net_worth_delta=Decimal("0.0000"),
                monthly_net_worth_delta_pct=Decimal("0.0"),
                monthly_income=cashflow.income,
                monthly_income_delta_pct=Decimal("0.0"),
                monthly_expenses=cashflow.expenses,
                monthly_expenses_delta_pct=Decimal("0.0"),
                available_funds=quantize_currency(available_funds),
                budget_total_budgeted=quantize_currency(total_budgeted),
                budget_total_spent=quantize_currency(month_expenses),
                budget_pct_used=pct_used,
                upcoming_bills_count=upcoming_bills_count,
                upcoming_bills_total=quantize_currency(upcoming_bills_total),
            )
