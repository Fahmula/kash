"""Unit tests for the Core Financial Logic & Ledger Engine."""

import uuid
from datetime import date
from decimal import Decimal

import pytest

from kash.domain.models import (
    Account,
    AccountType,
    Budget,
    Category,
    Transaction,
    TransactionSplit,
    TransactionType,
)
from kash.services.ledger import (
    calculate_budget_progress,
    calculate_cashflow,
    calculate_net_worth,
    calculate_running_balances,
    detect_transfers,
    quantize_currency,
    validate_transaction_splits,
)

USER_ID = uuid.uuid4()


def test_quantize_currency():
    """Verify precision quantization with HALF_UP rounding."""
    amt = Decimal("10.55555")
    assert quantize_currency(amt) == Decimal("10.5556")
    assert quantize_currency(Decimal("10.55554")) == Decimal("10.5555")


def test_calculate_net_worth():
    """Verify assets minus liabilities calculation."""
    checking = Account(
        user_id=USER_ID,
        name="Checking",
        account_type=AccountType.CHECKING,
        current_balance=Decimal("5420.50"),
    )
    savings = Account(
        user_id=USER_ID,
        name="Savings",
        account_type=AccountType.SAVINGS,
        current_balance=Decimal("12000.00"),
    )
    credit_card = Account(
        user_id=USER_ID,
        name="Visa",
        account_type=AccountType.CREDIT_CARD,
        current_balance=Decimal("1420.50"),  # Positive balance represents debt owed
    )
    inactive_acc = Account(
        user_id=USER_ID,
        name="Old Account",
        account_type=AccountType.CHECKING,
        current_balance=Decimal("1000.00"),
        is_active=False,
    )
    excluded_acc = Account(
        user_id=USER_ID,
        name="Tracked Only",
        account_type=AccountType.INVESTMENT,
        current_balance=Decimal("50000.00"),
        include_in_net_worth=False,
    )

    accounts = [checking, savings, credit_card, inactive_acc, excluded_acc]
    # Net worth = 5420.50 + 12000.00 - 1420.50 = 16000.00
    net_worth = calculate_net_worth(accounts)
    assert net_worth == Decimal("16000.0000")


def test_calculate_cashflow():
    """Verify income, expenses, and surplus with transfer exclusions."""
    acc_id = uuid.uuid4()
    cat_salary = uuid.uuid4()
    cat_groceries = uuid.uuid4()

    txs = [
        # Regular income
        Transaction(
            user_id=USER_ID,
            account_id=acc_id,
            category_id=cat_salary,
            date=date(2026, 4, 1),
            amount=Decimal("4000.00"),
            type=TransactionType.CREDIT,
            original_description="Salary Payroll",
            clean_description="Salary",
        ),
        # Regular expense
        Transaction(
            user_id=USER_ID,
            account_id=acc_id,
            category_id=cat_groceries,
            date=date(2026, 4, 5),
            amount=Decimal("-150.75"),
            type=TransactionType.DEBIT,
            original_description="Whole Foods",
            clean_description="Whole Foods",
        ),
        # Transfer - MUST NOT be counted as expense
        Transaction(
            user_id=USER_ID,
            account_id=acc_id,
            category_id=None,
            date=date(2026, 4, 10),
            amount=Decimal("-1000.00"),
            type=TransactionType.DEBIT,
            original_description="Transfer to Savings",
            clean_description="Transfer",
            is_transfer=True,
        ),
        # Ignored transaction - MUST NOT be counted
        Transaction(
            user_id=USER_ID,
            account_id=acc_id,
            category_id=cat_groceries,
            date=date(2026, 4, 12),
            amount=Decimal("-50.00"),
            type=TransactionType.DEBIT,
            original_description="Reimbursed lunch",
            clean_description="Lunch",
            is_ignored=True,
        ),
        # Pending transaction (not counted by default)
        Transaction(
            user_id=USER_ID,
            account_id=acc_id,
            category_id=cat_groceries,
            date=date(2026, 4, 15),
            amount=Decimal("-75.00"),
            type=TransactionType.DEBIT,
            original_description="Pending grocery",
            clean_description="Grocery",
            is_pending=True,
        ),
    ]

    summary = calculate_cashflow(txs, month_prefix="2026-04", include_pending=False)
    assert summary.income == Decimal("4000.0000")
    assert summary.expenses == Decimal("150.7500")
    assert summary.surplus == Decimal("3849.2500")

    # With pending included
    summary_with_pending = calculate_cashflow(txs, month_prefix="2026-04", include_pending=True)
    assert summary_with_pending.expenses == Decimal("225.7500")
    assert summary_with_pending.surplus == Decimal("3774.2500")


def test_calculate_running_balances():
    """Verify chronological running balance calculation."""
    acc_id = uuid.uuid4()
    t1 = Transaction(
        user_id=USER_ID,
        account_id=acc_id,
        date=date(2026, 4, 1),
        amount=Decimal("1000.00"),
        type=TransactionType.CREDIT,
        original_description="Paycheck",
        clean_description="Paycheck",
    )
    t2 = Transaction(
        user_id=USER_ID,
        account_id=acc_id,
        date=date(2026, 4, 2),
        amount=Decimal("-250.00"),
        type=TransactionType.DEBIT,
        original_description="Rent share",
        clean_description="Rent share",
    )
    t3 = Transaction(
        user_id=USER_ID,
        account_id=acc_id,
        date=date(2026, 4, 3),
        amount=Decimal("-50.50"),
        type=TransactionType.DEBIT,
        original_description="Coffee",
        clean_description="Coffee",
    )

    initial_balance = Decimal("500.00")
    # Pass unordered
    entries = calculate_running_balances(initial_balance, [t3, t1, t2])
    assert len(entries) == 3
    assert entries[0].running_balance == Decimal("1500.0000")  # 500 + 1000
    assert entries[1].running_balance == Decimal("1250.0000")  # 1500 - 250
    assert entries[2].running_balance == Decimal("1199.5000")  # 1250 - 50.50


def test_validate_transaction_splits():
    """Verify split transaction validation against parent amount."""
    tx_id = uuid.uuid4()
    splits = [
        TransactionSplit(transaction_id=tx_id, amount=Decimal("60.00")),
        TransactionSplit(transaction_id=tx_id, amount=Decimal("40.00")),
    ]
    # Total matches
    assert validate_transaction_splits(Decimal("100.00"), splits) is True

    # Total does not match
    with pytest.raises(ValueError, match="does not match"):
        validate_transaction_splits(Decimal("105.00"), splits)


def test_calculate_budget_progress():
    """Verify category budget progress and percentage used calculation."""
    cat_id = uuid.uuid4()
    cat = Category(
        id=cat_id,
        user_id=USER_ID,
        name="Dining Out",
        icon="utensils",
        color="#f59e0b",
    )
    budget = Budget(
        user_id=USER_ID,
        category_id=cat_id,
        period="2026-04",
        budgeted_amount=Decimal("300.00"),
        enable_rollover=True,
        rollover_balance=Decimal("50.00"),  # Total budgeted = 350.00
    )
    tx = Transaction(
        user_id=USER_ID,
        account_id=uuid.uuid4(),
        category_id=cat_id,
        date=date(2026, 4, 10),
        amount=Decimal("-175.00"),
        type=TransactionType.DEBIT,
        original_description="Dinner",
        clean_description="Dinner",
    )

    progress = calculate_budget_progress(
        budgets=[budget],
        transactions=[tx],
        categories=[cat],
        period="2026-04",
    )

    assert len(progress) == 1
    item = progress[0]
    assert item.budgeted == Decimal("350.0000")
    assert item.spent == Decimal("175.0000")
    assert item.remaining == Decimal("175.0000")
    assert item.pct_used == Decimal("50.00")


def test_detect_transfers():
    """Verify automatic identification of offsetting transfer pairs."""
    acc_checking = uuid.uuid4()
    acc_savings = uuid.uuid4()

    tx_debit = Transaction(
        user_id=USER_ID,
        account_id=acc_checking,
        date=date(2026, 4, 1),
        amount=Decimal("-500.00"),
        type=TransactionType.DEBIT,
        original_description="Online Transfer Out",
        clean_description="Transfer Out",
    )
    tx_credit = Transaction(
        user_id=USER_ID,
        account_id=acc_savings,
        date=date(2026, 4, 2),  # 1 day later
        amount=Decimal("500.00"),
        type=TransactionType.CREDIT,
        original_description="Online Transfer In",
        clean_description="Transfer In",
    )
    tx_unrelated = Transaction(
        user_id=USER_ID,
        account_id=acc_checking,
        date=date(2026, 4, 1),
        amount=Decimal("-50.00"),
        type=TransactionType.DEBIT,
        original_description="Grocery store",
        clean_description="Grocery",
    )

    pairs = detect_transfers([tx_debit, tx_credit, tx_unrelated], max_days_difference=3)
    assert len(pairs) == 1
    assert pairs[0][0].id == tx_debit.id
    assert pairs[0][1].id == tx_credit.id
