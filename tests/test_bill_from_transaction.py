"""Make a bill from a transaction (TASK-P7-07, services/bills/from_transaction.py)."""

from datetime import date, timedelta
from decimal import Decimal

from kash.domain.models import BillOccurrenceStatus, CandidateStatus
from kash.owner import OWNER_USER_ID
from kash.services.bills import from_transaction
from kash.services.bills.service import dismissal_key, refresh_bills, scan_for_bills
from kash.services.dates import shift_months
from tests.test_ui import _account, _tx

PAID_ON = date.today() - timedelta(days=3)


def _netflix(run, provider, acc, when=PAID_ON, **extra):
    return _tx(run, provider, acc, "NETFLIX.COM 866-579", "-15.49", when=when,
               merchant_name="Netflix", **extra)  # fmt: skip


def _make(client, tx, **fields):
    data = {
        "name": "Netflix",
        "expected_amount": "15.49",
        "frequency": "monthly",
        "next_due_date": shift_months(tx.date, 1, tx.date.day).isoformat(),
        "merchant": "NETFLIX",
        "next": "/transactions",
    }
    return client.post(
        f"/transactions/{tx.id}/make-bill", data=data | fields, follow_redirects=False
    )


def test_draft_is_filled_in_from_the_transaction(client, run, provider) -> None:
    cats = {c.name: c for c in run(provider.categories.list_categories, OWNER_USER_ID)}
    acc = _account(run, provider)
    tx = _netflix(run, provider, acc, category_id=cats["Subscriptions"].id)
    d = run(from_transaction.draft, provider, OWNER_USER_ID, tx.id)
    assert (d.problem, d.existing) == (None, None)
    assert (d.name, d.merchant, d.amount) == ("Netflix", "NETFLIX", Decimal("15.49"))
    assert d.category_id == cats["Subscriptions"].id
    assert d.next_dues["monthly"] == shift_months(PAID_ON, 1, PAID_ON.day)
    assert d.next_dues["weekly"] == PAID_ON + timedelta(days=7)

    html = client.get(f"/transactions/{tx.id}/bill-draft").text
    assert 'action="/transactions/' in html and 'value="Netflix"' in html
    assert 'value="15.49"' in html and 'value="NETFLIX"' in html
    assert "is recorded as the first one" in html


def test_the_transaction_becomes_the_first_payment(client, run, provider) -> None:
    acc = _account(run, provider)
    tx = _netflix(run, provider, acc)
    resp = _make(client, tx)
    assert "notice=Bill" in resp.headers["location"] and "added" in resp.headers["location"]

    [bill] = run(provider.bills.list_bills, OWNER_USER_ID)
    assert (bill.name, bill.merchant_name, bill.account_id) == ("Netflix", "NETFLIX", acc.id)
    occs = sorted(run(provider.bills.list_occurrences, bill.id), key=lambda o: o.due_date)
    assert [(o.due_date, o.status) for o in occs] == [
        (PAID_ON, BillOccurrenceStatus.PAID),
        (shift_months(PAID_ON, 1, PAID_ON.day), BillOccurrenceStatus.UPCOMING),
    ]
    assert occs[0].matched_transaction_id == tx.id and occs[0].paid_amount == Decimal("15.49")

    # Next month's charge is matched as the next payment.
    due = occs[1].due_date
    later = _netflix(run, provider, acc, when=due)
    run(refresh_bills, provider, OWNER_USER_ID, due + timedelta(days=1))
    paid = [o for o in run(provider.bills.list_occurrences, bill.id) if o.matched_transaction_id]
    assert {o.matched_transaction_id for o in paid} == {tx.id, later.id}


def test_no_duplicates_when_the_merchant_already_has_a_bill(client, run, provider) -> None:
    acc = _account(run, provider)
    first = _netflix(run, provider, acc)
    _make(client, first)
    again = _netflix(run, provider, acc, when=PAID_ON - timedelta(days=31))
    d = run(from_transaction.draft, provider, OWNER_USER_ID, again.id)
    assert d.existing is not None and d.existing.name == "Netflix" and not d.already_paid
    assert "is already a bill" in client.get(f"/transactions/{again.id}/bill-draft").text
    assert "error=Netflix+is+already+a+bill" in _make(client, again).headers["location"]
    assert len(run(provider.bills.list_bills, OWNER_USER_ID)) == 1

    # The payment that started the bill says so.
    d = run(from_transaction.draft, provider, OWNER_USER_ID, first.id)
    assert (
        d.already_paid
        and "already recorded" in client.get(f"/transactions/{first.id}/bill-draft").text
    )


def test_only_posted_spending_can_become_a_bill(client, run, provider) -> None:
    acc = _account(run, provider)
    cases = {
        "Only money going out": _tx(run, provider, acc, "PAYROLL", "2000"),
        "Transfers": _tx(run, provider, acc, "TO SAVINGS", "-100", is_transfer=True),
        "Wait until": _tx(run, provider, acc, "NETFLIX", "-15.49", is_pending=True),
        "no merchant name": _tx(run, provider, acc, "#12345", "-9"),
    }
    for message, tx in cases.items():
        assert message in run(from_transaction.draft, provider, OWNER_USER_ID, tx.id).problem
        assert "error=" in _make(client, tx).headers["location"]
    assert run(provider.bills.list_bills, OWNER_USER_ID) == []


def test_next_due_must_follow_the_payment(client, run, provider) -> None:
    acc = _account(run, provider)
    tx = _netflix(run, provider, acc)
    resp = _make(client, tx, next_due_date=PAID_ON.isoformat())
    assert "must+be+after" in resp.headers["location"]


def test_choices_in_the_form_are_used(client, run, provider) -> None:
    acc = _account(run, provider)
    tx = _tx(run, provider, acc, "CITY POWER CO 4471", "-88.10", merchant_name="City Power")
    due = PAID_ON + timedelta(days=90)
    _make(client, tx, name="Electric", expected_amount="90", frequency="quarterly",
          next_due_date=due.isoformat(), merchant="City Power", is_variable="1")  # fmt: skip
    [bill] = run(provider.bills.list_bills, OWNER_USER_ID)
    assert (bill.name, bill.expected_amount, bill.frequency.value) == (
        "Electric", Decimal("88.10"), "quarterly",  # variable: the average paid so far
    )  # fmt: skip
    assert bill.is_variable_amount and bill.merchant_name == "CITY POWER"
    assert bill.next_due_date == due


def test_clears_a_dismissed_or_pending_bill_suggestion(client, run, provider) -> None:
    acc = _account(run, provider)
    for months in range(4, 0, -1):
        _netflix(run, provider, acc, when=shift_months(PAID_ON, -months, PAID_ON.day))
    tx = _netflix(run, provider, acc)
    run(scan_for_bills, provider, OWNER_USER_ID)
    [candidate] = run(provider.bills.list_detection_candidates, OWNER_USER_ID)
    run(provider.bills.add_dismissal, OWNER_USER_ID, dismissal_key("NETFLIX", Decimal("15.49")))

    _make(client, tx)
    assert run(provider.bills.list_dismissed_merchants, OWNER_USER_ID) == set()
    assert run(provider.bills.get_candidate, candidate.id).status == CandidateStatus.ACCEPTED


def test_popup_offers_it_for_spending(client, run, provider) -> None:
    acc = _account(run, provider)
    _netflix(run, provider, acc)
    page = client.get("/transactions").text
    assert "Make this a bill" in page and "txLoadBillForm" in page
