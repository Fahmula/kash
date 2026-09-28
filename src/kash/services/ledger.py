"""Core Financial Logic and Double-Entry Ledger Engine.

Strictly enforces:
- Exact Decimal representation (no floating point arithmetic)
- Net worth calculations separating assets and liabilities
- Monthly cash flow (income, expenses, surplus/deficit) with transfer exclusion
- Chronological running balance rollups
- Split transaction validation and balancing
- Budget envelope tracking and percentage utilization
- Automatic transfer pair detection heuristics
"""

from collections.abc import Collection, Sequence
from decimal import ROUND_HALF_UP, Decimal
from typing import NamedTuple
from uuid import UUID

from kash.domain.models import (
    Account,
    AccountType,
    Budget,
    Category,
    CategoryBudgetProgress,
    Transaction,
    TransactionSplit,
)

FOUR_PLACES = Decimal("0.0001")
TWO_PLACES = Decimal("0.01")


class CashFlowSummary(NamedTuple):
    """Monthly cash flow metrics."""

    income: Decimal
    expenses: Decimal
    surplus: Decimal  # Positive is surplus, negative is deficit


class RunningBalanceEntry(NamedTuple):
    """Transaction paired with its calculated running balance."""

    transaction: Transaction
    running_balance: Decimal


def quantize_currency(amount: Decimal, places: Decimal = FOUR_PLACES) -> Decimal:
    """Quantize decimal to fixed decimal places using standard ROUND_HALF_UP."""
    return amount.quantize(places, rounding=ROUND_HALF_UP)


def calculate_net_worth(accounts: Sequence[Account]) -> Decimal:
    """Calculate total net worth across all active accounts flagged for inclusion.

    Asset accounts (checking, savings, cash, investment):
        Positive balance adds to net worth, negative balance subtracts.
    Liability accounts (credit_card, loan):
        A positive balance represents debt owed and subtracts from net worth.
        A negative balance also decreases net worth.
    """
    total = Decimal("0.0000")
    for acc in accounts:
        if not acc.is_active or not acc.include_in_net_worth:
            continue

        balance = acc.current_balance
        if acc.account_type in (AccountType.CREDIT_CARD, AccountType.LOAN):
            # For liabilities: if balance is positive (standard debt representation e.g. $1,420),
            # subtract it. If negative (e.g. -$1,420), add it (which also subtracts).
            if balance > 0:
                total -= balance
            else:
                total += balance
        else:
            # Standard assets
            total += balance

    return quantize_currency(total)


def counts_as_cash_flow(
    tx: Transaction, transfer_category_ids: Collection[UUID] = frozenset()
) -> bool:
    """Whether a transaction is real income or spending.

    Money moving between your own accounts is not income or spending. A
    transaction is left out when it is ignored, marked as a transfer (or paired
    with the other leg of a transfer), or sits in a category flagged
    "treat as transfer" (e.g. Transfers, Credit Card Payment).
    """
    if tx.is_transfer or tx.is_ignored or tx.matched_transfer_id is not None:
        return False
    return tx.category_id is None or tx.category_id not in transfer_category_ids


def calculate_cashflow(
    transactions: Sequence[Transaction],
    month_prefix: str | None = None,
    include_pending: bool = False,
    transfer_category_ids: Collection[UUID] = frozenset(),
) -> CashFlowSummary:
    """Compute income, expenses, and surplus/deficit.

    - Only transactions where ``counts_as_cash_flow`` is true are counted.
    - Pending transactions are skipped unless ``include_pending=True``.
    - If ``month_prefix`` ('YYYY-MM') is given, only that month is counted.
    - Positive amounts are income, negative amounts are expenses.
    """
    income = Decimal("0.0000")
    expenses = Decimal("0.0000")

    for tx in transactions:
        if not counts_as_cash_flow(tx, transfer_category_ids):
            continue
        if tx.is_pending and not include_pending:
            continue
        if month_prefix is not None and tx.date.strftime("%Y-%m") != month_prefix:
            continue

        if tx.amount > 0:
            income += tx.amount
        elif tx.amount < 0:
            expenses += abs(tx.amount)

    income = quantize_currency(income)
    expenses = quantize_currency(expenses)
    surplus = quantize_currency(income - expenses)

    return CashFlowSummary(income=income, expenses=expenses, surplus=surplus)


def calculate_running_balances(
    starting_balance: Decimal,
    transactions: Sequence[Transaction],
    sort_chronological: bool = True,
) -> list[RunningBalanceEntry]:
    """Compute running balances for an account across a series of transactions.

    If `sort_chronological` is True, transactions are sorted by date ascending.
    Running balance at step i = running_balance_{i-1} + tx.amount.
    """
    tx_list = list(transactions)
    if sort_chronological:
        tx_list.sort(key=lambda t: (t.date, t.created_at))

    entries: list[RunningBalanceEntry] = []
    current = starting_balance
    for tx in tx_list:
        current += tx.amount
        entries.append(
            RunningBalanceEntry(transaction=tx, running_balance=quantize_currency(current))
        )

    return entries


def validate_transaction_splits(parent_amount: Decimal, splits: Sequence[TransactionSplit]) -> bool:
    """Validate that the sum of split amounts equals the parent transaction amount.

    Returns True if valid. Raises ValueError if splits do not match.
    """
    if not splits:
        return True

    total_split = sum((s.amount for s in splits), Decimal("0.0000"))
    diff = abs(parent_amount - total_split)

    if diff > FOUR_PLACES:
        raise ValueError(
            f"Split amounts total {total_split}, which does not match "
            f"parent transaction amount {parent_amount} (discrepancy: {diff})"
        )
    return True


def calculate_budget_progress(
    budgets: Sequence[Budget],
    transactions: Sequence[Transaction],
    categories: Sequence[Category],
    period: str,
) -> list[CategoryBudgetProgress]:
    """Calculate budget progress for each budgeted category in a given period ('YYYY-MM').

    - Aggregates debits (expenses) per category for non-transfer, non-ignored transactions.
    - Rollover balances are incorporated if `enable_rollover` is True.
    - Returns list of CategoryBudgetProgress objects sorted by spent descending.
    """
    cat_map = {c.id: c for c in categories}

    # Pre-aggregate expenses by category_id for the period
    expenses_by_cat: dict[UUID, Decimal] = {}
    for tx in transactions:
        if tx.is_transfer or tx.is_ignored or tx.amount >= 0:
            continue
        if tx.date.strftime("%Y-%m") != period:
            continue
        if tx.category_id is not None:
            expenses_by_cat[tx.category_id] = expenses_by_cat.get(
                tx.category_id, Decimal("0.0000")
            ) + abs(tx.amount)

    results: list[CategoryBudgetProgress] = []
    for b in budgets:
        if b.period != period:
            continue
        cat = cat_map.get(b.category_id)
        if not cat:
            continue

        budgeted = b.budgeted_amount
        if b.enable_rollover:
            budgeted += b.rollover_balance
        budgeted = quantize_currency(budgeted)

        spent = quantize_currency(expenses_by_cat.get(b.category_id, Decimal("0.0000")))
        remaining = quantize_currency(budgeted - spent)

        if budgeted > 0:
            pct_raw = (spent / budgeted) * Decimal("100")
            pct_used = quantize_currency(pct_raw, TWO_PLACES)
        else:
            pct_used = Decimal("100.00") if spent > 0 else Decimal("0.00")

        results.append(
            CategoryBudgetProgress(
                category_id=cat.id,
                category_name=cat.name,
                category_icon=cat.icon,
                category_color=cat.color,
                budgeted=budgeted,
                spent=spent,
                remaining=remaining,
                pct_used=pct_used,
            )
        )

    # Sort highest expenditure first
    results.sort(key=lambda r: r.spent, reverse=True)
    return results


def detect_transfers(
    transactions: Sequence[Transaction],
    max_days_difference: int = 3,
) -> list[tuple[Transaction, Transaction]]:
    """Heuristic transfer detection between accounts.

    Pairs a debit from Account A with a credit to Account B when:
    - Different accounts
    - Offsetting amounts: `abs(tx_debit.amount + tx_credit.amount) < 0.01`
    - Date within `max_days_difference`
    - Neither transaction is already flagged as a transfer or matched
    """
    unmatched_debits = [
        tx
        for tx in transactions
        if tx.amount < 0 and not tx.is_transfer and not tx.matched_transfer_id
    ]
    unmatched_credits = [
        tx
        for tx in transactions
        if tx.amount > 0 and not tx.is_transfer and not tx.matched_transfer_id
    ]

    matched_pairs: list[tuple[Transaction, Transaction]] = []
    used_credits: set[UUID] = set()

    for debit in unmatched_debits:
        target_amount = abs(debit.amount)
        for credit in unmatched_credits:
            if credit.id in used_credits:
                continue
            if credit.account_id == debit.account_id:
                # Same account is not an inter-account transfer
                continue

            # Check matching amount
            if abs(credit.amount - target_amount) <= FOUR_PLACES:
                # Check date proximity
                day_delta = abs((debit.date - credit.date).days)
                if day_delta <= max_days_difference:
                    matched_pairs.append((debit, credit))
                    used_credits.add(credit.id)
                    break

    return matched_pairs
