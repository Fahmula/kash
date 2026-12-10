"""What bills and receivables share when they look for the transaction that paid them
(docs/BUSINESS_PROFILE.md, section 5): does it name the payee, is the amount close
enough, and which unused one in a date window is closest.
"""

from collections.abc import Callable, Iterable
from datetime import date
from decimal import Decimal
from uuid import UUID

from kash.domain.models import Transaction
from kash.services.bills.merchant import description_words, merchant_tokens, transaction_merchant


def names_payee(tx: Transaction, key: list[str], leading: int | None = None) -> bool:
    """Whether the transaction is to or from ``key`` (merchant words): its payee starts
    with the key's first ``leading`` words (all of them by default), or every word of
    the key appears anywhere in its payee or bank text, in any order ("ZELLE MARTIN"
    pays "MARTIN CARTER ... - ZELLE")."""
    if not key:
        return False
    lead = key[: leading or len(key)]
    if merchant_tokens(transaction_merchant(tx))[: len(lead)] == lead:
        return True
    return set(key) <= description_words(
        tx.merchant_name, tx.clean_description, tx.original_description
    )


def within_percent(paid: Decimal, expected: Decimal, percent: float) -> bool:
    """Whether ``paid`` is within ``percent`` of ``expected`` (either way)."""
    return expected > 0 and float(abs(paid - expected) / expected) * 100 <= percent


def closest_unused(
    transactions: Iterable[Transaction],
    used: set[UUID],
    lo: date,
    hi: date,
    target: date,
    accepts: Callable[[Transaction], bool],
) -> Transaction | None:
    """The transaction from ``lo`` to ``hi`` that isn't ``used`` yet and ``accepts``
    takes, nearest ``target``. Callers add what they take to ``used``, so each
    transaction pays one thing."""
    hits = [t for t in transactions if lo <= t.date <= hi and t.id not in used and accepts(t)]
    return min(hits, key=lambda t: abs((t.date - target).days), default=None)
