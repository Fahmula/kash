"""Bills progress for the current month: paid so far vs. left to pay."""

from datetime import date
from decimal import Decimal
from uuid import uuid4

from kash.domain.models import Bill, BillFrequency, BillOccurrence, BillOccurrenceStatus
from kash.owner import OWNER_USER_ID
from kash.services.bills.service import month_progress

TODAY = date(2026, 9, 15)


def _bill(run, provider, name, due, amount, frequency=BillFrequency.MONTHLY, variable=False):
    return run(
        provider.bills.create_bill,
        Bill(
            id=uuid4(),
            user_id=OWNER_USER_ID,
            name=name,
            merchant_name=name.upper(),
            expected_amount=Decimal(amount),
            is_variable_amount=variable,
            frequency=frequency,
            due_day=due.day,
            next_due_date=due,
        ),
    )


def _close(run, provider, bill, status, paid=None):
    [occ] = [
        o
        for o in run(provider.bills.list_occurrences, bill.id)
        if o.status == BillOccurrenceStatus.UPCOMING
    ]
    occ.status = status
    if paid:
        occ.paid_amount = Decimal(paid)
    run(provider.bills.save_occurrence, occ)
    return occ


def test_month_progress(client, run, provider) -> None:
    rent = _bill(run, provider, "Rent", date(2026, 9, 1), "1500")
    _close(run, provider, rent, BillOccurrenceStatus.PAID, "1500")
    run(
        provider.bills.save_occurrence,
        BillOccurrence(
            bill_id=rent.id, due_date=date(2026, 10, 1), expected_amount=Decimal("1500")
        ),
    )

    phone = _bill(run, provider, "Phone", date(2026, 9, 5), "60")
    _close(run, provider, phone, BillOccurrenceStatus.MISSED)  # overdue, still owed

    _bill(run, provider, "Netflix", date(2026, 9, 20), "15.49")  # still to pay
    _bill(run, provider, "Insurance", date(2026, 10, 3), "120")  # next month: not counted

    # Weekly bill: paid on the 8th, open on the 15th, and two more this month (22nd, 29th)
    cleaner = _bill(run, provider, "Cleaner", date(2026, 9, 8), "50", BillFrequency.WEEKLY)
    _close(run, provider, cleaner, BillOccurrenceStatus.PAID, "50")
    run(
        provider.bills.save_occurrence,
        BillOccurrence(
            bill_id=cleaner.id, due_date=date(2026, 9, 15), expected_amount=Decimal("50")
        ),
    )

    progress = run(month_progress, provider, OWNER_USER_ID, TODAY)
    names = [(i.bill.name, i.due_date.day, i.status) for i in progress.items]
    assert names == [
        ("Rent", 1, "paid"),
        ("Phone", 5, "overdue"),
        ("Cleaner", 8, "paid"),
        ("Cleaner", 15, "upcoming"),
        ("Netflix", 20, "upcoming"),
        ("Cleaner", 22, "upcoming"),
        ("Cleaner", 29, "upcoming"),
    ]
    assert progress.paid == Decimal("1550")
    assert progress.remaining == Decimal("60") + Decimal("15.49") + Decimal("150")
    assert progress.overdue == Decimal("60")
    assert progress.paid_count == 2 and progress.pct_paid == 87  # 1550 of 1775.49


def test_bills_page_shows_progress_and_late_payment(client, run, provider) -> None:
    today = date.today()
    phone = _bill(run, provider, "Phone", today.replace(day=1), "60")
    occ = _close(run, provider, phone, BillOccurrenceStatus.MISSED)

    html = client.get("/bills").text
    assert f"{today:%B} bills" in html and "Left to pay" in html
    assert "0 of" in html

    # Paying a missed bill late moves it to paid.
    client.post(f"/bills/occurrences/{occ.id}/paid")
    paid = run(provider.bills.get_occurrence, occ.id)
    assert paid.status == BillOccurrenceStatus.PAID
    html = client.get("/bills").text
    assert "$60.00 <span" in html  # paid so far


def test_no_progress_card_without_bills(client) -> None:
    assert "Left to pay" not in client.get("/bills").text
