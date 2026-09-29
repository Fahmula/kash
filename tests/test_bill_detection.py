"""Merchant normalization and recurring-bill detection (pure functions)."""

from datetime import date, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest

from kash.domain.models import BillFrequency, Transaction, TransactionType
from kash.services.bills.detection import MIN_CONFIDENCE, detect_recurring
from kash.services.bills.merchant import normalize_merchant, same_merchant
from kash.services.dates import next_due, shift_months

TODAY = date(2026, 9, 29)
ACCOUNT = uuid4()


def tx(desc: str, amount: str, when: date, **extra) -> Transaction:
    amt = Decimal(amount)
    return Transaction(
        user_id=uuid4(),
        account_id=extra.pop("account_id", ACCOUNT),
        date=when,
        amount=amt,
        type=TransactionType.DEBIT if amt < 0 else TransactionType.CREDIT,
        original_description=desc,
        clean_description=desc,
        **extra,
    )


def monthly(desc: str, amounts: list[str], last: date = date(2026, 9, 12), **extra):
    n = len(amounts)
    return [
        tx(
            desc if isinstance(desc, str) else desc[i],
            amounts[i],
            shift_months(last, i - n + 1),
            **extra,
        )
        for i in range(n)
    ]


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("NETFLIX.COM 866-579-7172 CA", "NETFLIX"),
        ("Netflix.com", "NETFLIX"),
        ("POS PURCHASE NETFLIX.COM", "NETFLIX"),
        (
            "Point Of Sale Withdrawal PLANET FITNESS #1234 SPRINGFIELD NJ",
            "PLANET FITNESS SPRINGFIELD",
        ),
        ("SQ *BLUE BOTTLE COFFEE", "BLUE BOTTLE COFFEE"),
        ("T-MOBILE AUTOPAY 09/12", "TMOBILE"),
        ("VERIZON WIRELESS DES:PAYMENTS ID:12345 INDN:JANE DOE", "VERIZON WIRELESS"),
        ("SPOTIFY USA 877-778-1161", "SPOTIFY"),
        ("RECURRING PAYMENT AUTHORIZED ON 09/01 HULU 877-8244858 CA", "HULU"),
        ("PURCHASE AUTHORIZED ON 08/30 SHELL OIL 57444", "SHELL OIL"),
        ("", ""),
        ("12345 #9988", ""),
    ],
)
def test_normalize_merchant(raw: str, expected: str) -> None:
    assert normalize_merchant(raw) == expected


def test_same_merchant_prefixes() -> None:
    assert same_merchant("NETFLIX", "NETFLIX LOS GATOS")
    assert not same_merchant("NETFLIX", "HULU")
    assert not same_merchant("", "HULU")


def test_next_due_keeps_the_billing_day() -> None:
    jan31 = date(2026, 1, 31)
    feb = next_due(jan31, BillFrequency.MONTHLY, 31)
    assert feb == date(2026, 2, 28)
    assert next_due(feb, BillFrequency.MONTHLY, 31) == date(2026, 3, 31)
    assert next_due(date(2026, 1, 1), BillFrequency.BIWEEKLY) == date(2026, 1, 15)
    assert next_due(date(2026, 1, 15), BillFrequency.ANNUAL) == date(2027, 1, 15)


def test_detects_fixed_monthly_subscription_with_description_variants() -> None:
    txs = monthly(
        [
            "NETFLIX.COM 866-579-7172 CA",
            "Netflix.com",
            "NETFLIX.COM LOS GATOS CA",
            "NETFLIX.COM 866-579",
        ],
        ["-15.49"] * 4,
    )
    found = detect_recurring(txs, TODAY)
    assert len(found) == 1
    bill = found[0]
    assert bill.merchant_key == "NETFLIX" and bill.name == "Netflix"
    assert bill.frequency == BillFrequency.MONTHLY
    assert not bill.is_variable and bill.last_amount == Decimal("15.49")
    assert bill.confidence >= 90
    assert bill.next_date == date(2026, 10, 12)
    assert any("Same amount each time ($15.49)" in r for r in bill.reasons)
    assert any("3 of 3 gaps" in r for r in bill.reasons)


def test_detects_variable_utility() -> None:
    txs = monthly("PSEG ELECTRIC PAYMENT", ["-88.10", "-120.44", "-97.30", "-105.00"])
    [bill] = detect_recurring(txs, TODAY)
    assert bill.is_variable and bill.frequency == BillFrequency.MONTHLY
    assert MIN_CONFIDENCE <= bill.confidence < 90
    assert any(r.startswith("Amount varies") for r in bill.reasons)


def test_detects_biweekly_and_annual() -> None:
    gym = [tx("CRUNCH FITNESS", "-24.99", TODAY - timedelta(days=14 * i + 3)) for i in range(5)]
    domain = [
        tx("NAMECHEAP.COM", "-12.98", date(2025, 3, 2)),
        tx("NAMECHEAP.COM", "-12.98", date(2026, 3, 2)),
    ]
    found = {b.merchant_key: b for b in detect_recurring(gym + domain, TODAY)}
    assert found["CRUNCH FITNESS"].frequency == BillFrequency.BIWEEKLY
    assert found["NAMECHEAP"].frequency == BillFrequency.ANNUAL


def test_ignores_one_offs_irregular_shopping_and_income() -> None:
    txs = [
        tx("BEST BUY 00123", "-499.99", date(2026, 8, 3)),  # one-off
        *[
            tx("WALMART SUPERCENTER", f"-{a}", TODAY - timedelta(days=d))
            for a, d in [(52, 2), (130, 6), (18, 13), (77, 15), (240, 27), (35, 34), (61, 41)]
        ],
        *monthly("ACME PAYROLL", ["3000.00"] * 4),  # money in, not a bill
    ]
    assert detect_recurring(txs, TODAY) == []


def test_ignores_cancelled_subscription() -> None:
    old = monthly("HULU 877-8244858", ["-7.99"] * 4, last=date(2026, 5, 10))
    assert detect_recurring(old, TODAY) == []


def test_two_plans_at_one_merchant_are_separate() -> None:
    icloud = monthly("APPLE.COM/BILL", ["-2.99"] * 4, last=date(2026, 9, 3))
    music = monthly("APPLE.COM/BILL", ["-10.99"] * 4, last=date(2026, 9, 20))
    found = detect_recurring(icloud + music, TODAY)
    assert len(found) == 2
    assert {b.last_amount for b in found} == {Decimal("2.99"), Decimal("10.99")}
    assert all(b.name.startswith("Apple (") for b in found)


def test_irregular_gaps_score_below_threshold() -> None:
    dates = [
        date(2026, 3, 1),
        date(2026, 4, 20),
        date(2026, 5, 2),
        date(2026, 7, 1),
        date(2026, 9, 1),
    ]
    txs = [tx("RANDOM DINER", "-40.00", d) for d in dates]
    assert detect_recurring(txs, TODAY) == []
