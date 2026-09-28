from datetime import date
from decimal import Decimal
from uuid import uuid4

from kash.domain import (
    Account,
    AccountType,
    Bill,
    BillFrequency,
    BillStatus,
    DashboardSummary,
    Transaction,
    TransactionType,
)


def test_account_creation_and_precision() -> None:
    user_id = uuid4()
    account = Account(
        user_id=user_id,
        name="Chase Checking",
        account_type=AccountType.CHECKING,
        current_balance=Decimal("3482.1700"),
        mask="4321",
    )
    assert account.name == "Chase Checking"
    assert account.account_type == AccountType.CHECKING
    assert isinstance(account.current_balance, Decimal)
    assert account.current_balance == Decimal("3482.1700")


def test_transaction_decimal_preservation() -> None:
    user_id = uuid4()
    account_id = uuid4()
    tx = Transaction(
        user_id=user_id,
        account_id=account_id,
        date=date(2025, 4, 1),
        amount=Decimal("-86.2400"),
        type=TransactionType.DEBIT,
        original_description="WHOLEFDS 10429",
        clean_description="Whole Foods",
    )
    assert tx.amount == Decimal("-86.2400")
    assert tx.type == TransactionType.DEBIT

    # Test JSON serialization maintains Decimal string representation
    json_data = tx.model_dump_json()
    assert "-86.2400" in json_data


def test_bill_creation() -> None:
    user_id = uuid4()
    bill = Bill(
        user_id=user_id,
        name="Rent",
        merchant_name="Apartment Leasing",
        expected_amount=Decimal("1200.0000"),
        frequency=BillFrequency.MONTHLY,
        due_day=5,
        next_due_date=date(2025, 4, 5),
        status=BillStatus.ACTIVE,
    )
    assert bill.name == "Rent"
    assert bill.expected_amount == Decimal("1200.0000")
    assert bill.due_day == 5


def test_dashboard_summary_precision() -> None:
    summary = DashboardSummary(
        total_net_worth=Decimal("12482.3600"),
        monthly_net_worth_delta=Decimal("342.1700"),
        monthly_net_worth_delta_pct=Decimal("2.8000"),
        monthly_income=Decimal("4250.0000"),
        monthly_income_delta_pct=Decimal("12.0000"),
        monthly_expenses=Decimal("2987.3200"),
        monthly_expenses_delta_pct=Decimal("6.0000"),
        available_funds=Decimal("1012.6800"),
        budget_total_budgeted=Decimal("3000.0000"),
        budget_total_spent=Decimal("1987.3200"),
        budget_pct_used=Decimal("66.2440"),
        upcoming_bills_count=5,
        upcoming_bills_total=Decimal("1245.3200"),
    )
    assert summary.total_net_worth == Decimal("12482.3600")
    assert summary.upcoming_bills_count == 5
