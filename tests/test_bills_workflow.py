"""Bill detection review, payment matching, and rolling due dates (with a real DB)."""

from datetime import date, timedelta
from decimal import Decimal
from uuid import uuid4

from kash.domain.models import (
    Bill,
    BillFrequency,
    BillOccurrence,
    BillOccurrenceStatus,
    CandidateStatus,
)
from kash.owner import OWNER_USER_ID
from kash.services.bills.service import (
    accept_candidate,
    dismiss_candidate,
    refresh_bills,
    scan_for_bills,
)
from kash.services.dates import shift_months
from tests.test_ui import _account, _tx

TODAY = date.today()


def _monthly(run, provider, acc, desc, amount, count=4, last=None):
    last = last or TODAY - timedelta(days=5)
    return [
        _tx(run, provider, acc, desc, amount, when=shift_months(last, i - count + 1))
        for i in range(count)
    ]


def _pending(run, provider):
    return run(
        provider.bills.list_detection_candidates, OWNER_USER_ID, CandidateStatus.PENDING_REVIEW
    )


def test_scan_accept_and_dismiss(client, run, provider) -> None:
    acc = _account(run, provider)
    _monthly(run, provider, acc, "NETFLIX.COM 866-579-7172", "-15.49")
    _monthly(run, provider, acc, "SPOTIFY USA", "-11.99")

    result = run(scan_for_bills, provider, OWNER_USER_ID)
    assert result.new == 2
    candidates = {c.normalized_merchant: c for c in _pending(run, provider)}
    assert set(candidates) == {"NETFLIX", "SPOTIFY"}

    # Scanning again updates instead of duplicating.
    again = run(scan_for_bills, provider, OWNER_USER_ID)
    assert (again.new, again.updated) == (0, 2)

    bill = run(accept_candidate, provider, candidates["NETFLIX"].id, "Netflix Premium", None)
    assert bill.name == "Netflix Premium" and bill.expected_amount == Decimal("15.49")
    assert bill.detected_automatically and bill.frequency == BillFrequency.MONTHLY
    assert bill.next_due_date >= TODAY
    occs = run(provider.bills.list_occurrences, bill.id)
    assert [o.status for o in occs] == [BillOccurrenceStatus.UPCOMING]

    assert run(dismiss_candidate, provider, candidates["SPOTIFY"].id)
    assert run(provider.bills.list_dismissed_merchants, OWNER_USER_ID) == {"SPOTIFY|11.99"}

    # Neither comes back: one is a bill now, the other was dismissed.
    final = run(scan_for_bills, provider, OWNER_USER_ID)
    assert final.new == 0 and _pending(run, provider) == []


def test_candidate_removed_when_it_stops_qualifying(client, run, provider) -> None:
    acc = _account(run, provider)
    txs = _monthly(run, provider, acc, "HULU 877-8244858", "-7.99")
    run(scan_for_bills, provider, OWNER_USER_ID)
    assert len(_pending(run, provider)) == 1
    for t in txs[1:]:
        run(provider.transactions.delete_transaction, t.id)
    assert run(scan_for_bills, provider, OWNER_USER_ID).removed == 1


def _bill(
    run,
    provider,
    due,
    amount="15.49",
    variable=False,
    frequency=BillFrequency.MONTHLY,
    merchant="NETFLIX",
):
    return run(
        provider.bills.create_bill,
        Bill(
            id=uuid4(),
            user_id=OWNER_USER_ID,
            name="Netflix",
            merchant_name=merchant,
            expected_amount=Decimal(amount),
            is_variable_amount=variable,
            frequency=frequency,
            due_day=due.day,
            next_due_date=due,
        ),
    )


def test_bill_words_match_anywhere_in_the_bank_text(client, run, provider) -> None:
    """ "ZELLE MARTIN" pays a Zelle whose text puts MARTIN first and ZELLE last, even
    though the bank's payee is just "Zelle Transfer"."""
    acc = _account(run, provider)
    due = TODAY - timedelta(days=1)
    bill = _bill(run, provider, due, amount="1000", merchant="ZELLE MARTIN")
    text = "External Withdrawal MARTIN / CARTER ONLNE TRNSFR88881358 - ZELLE"
    # Same amount and date but another person: not this bill.
    _tx(run, provider, acc, "NOW Withdrawal Zelle JANE / DOE", "-1000", when=due,
        merchant_name="Zelle Transfer")  # fmt: skip
    payment = _tx(run, provider, acc, text, "-1000", when=due + timedelta(days=1),
                  merchant_name="Zelle Transfer")  # fmt: skip

    result = run(refresh_bills, provider, OWNER_USER_ID)
    assert result.paid == 1
    paid = run(provider.bills.list_occurrences, bill.id)[0]
    assert paid.status == BillOccurrenceStatus.PAID and paid.matched_transaction_id == payment.id


def test_payment_marks_paid_and_rolls_forward(client, run, provider) -> None:
    acc = _account(run, provider)
    due = TODAY - timedelta(days=2)
    bill = _bill(run, provider, due)
    payment = _tx(run, provider, acc, "NETFLIX.COM 866-579", "-15.49", when=due + timedelta(days=1))
    _tx(run, provider, acc, "HULU", "-15.49", when=due)  # other merchant, same amount

    result = run(refresh_bills, provider, OWNER_USER_ID)
    assert (result.paid, result.missed, result.created) == (1, 0, 1)
    occs = run(provider.bills.list_occurrences, bill.id)
    paid, upcoming = occs
    assert paid.status == BillOccurrenceStatus.PAID and paid.matched_transaction_id == payment.id
    assert upcoming.status == BillOccurrenceStatus.UPCOMING
    assert upcoming.due_date == shift_months(due, 1, due.day)
    assert run(provider.bills.get_bill, bill.id).next_due_date == upcoming.due_date

    # Idempotent: nothing changes on a second run.
    again = run(refresh_bills, provider, OWNER_USER_ID)
    assert (again.paid, again.missed, again.created) == (0, 0, 0)


def test_missed_and_price_change(client, run, provider) -> None:
    acc = _account(run, provider)
    first_due = shift_months(TODAY, -2)
    bill = _bill(run, provider, first_due)
    # Month 1: nothing paid. Month 2: paid at a new price.
    second_due = shift_months(first_due, 1, first_due.day)
    _tx(run, provider, acc, "NETFLIX.COM", "-17.99", when=second_due)

    result = run(refresh_bills, provider, OWNER_USER_ID)
    statuses = [o.status for o in run(provider.bills.list_occurrences, bill.id)]
    assert statuses[:2] == [BillOccurrenceStatus.MISSED, BillOccurrenceStatus.PAID]
    assert statuses[-1] == BillOccurrenceStatus.UPCOMING
    assert result.missed == 1 and result.paid == 1
    updated = run(provider.bills.get_bill, bill.id)
    assert updated.expected_amount == Decimal("17.99")  # expects the new price from now on

    html = client.get("/bills").text
    assert "Price changed: $15.49 → $17.99" in html


def test_payment_arriving_after_the_window_closed_pays_a_missed_due_date(
    client, run, provider
) -> None:
    """The bank stopped syncing, so the window closed before the payment was seen."""
    acc = _account(run, provider)
    due = TODAY - timedelta(days=30)
    bill = _bill(run, provider, due)
    assert run(refresh_bills, provider, OWNER_USER_ID).missed == 1
    assert run(provider.bills.list_occurrences, bill.id)[0].status == BillOccurrenceStatus.MISSED

    payment = _tx(run, provider, acc, "NETFLIX.COM", "-15.49", when=due + timedelta(days=1))
    result = run(refresh_bills, provider, OWNER_USER_ID)

    assert result.paid == 1 and result.missed == 0
    paid = run(provider.bills.list_occurrences, bill.id)[0]
    assert paid.status == BillOccurrenceStatus.PAID
    assert paid.matched_transaction_id == payment.id
    assert paid.paid_amount == Decimal("15.49")
    assert run(refresh_bills, provider, OWNER_USER_ID).paid == 0  # settled, stays settled


def test_an_old_missed_due_date_stays_missed(client, run, provider) -> None:
    acc = _account(run, provider)
    due = TODAY - timedelta(days=75)
    bill = _bill(run, provider, due)
    run(refresh_bills, provider, OWNER_USER_ID)

    _tx(run, provider, acc, "NETFLIX.COM", "-15.49", when=due)
    run(refresh_bills, provider, OWNER_USER_ID)
    oldest = run(provider.bills.list_occurrences, bill.id)[0]
    assert oldest.due_date == due and oldest.status == BillOccurrenceStatus.MISSED


def test_variable_bill_matches_any_amount_and_averages(client, run, provider) -> None:
    acc = _account(run, provider)
    due = TODAY - timedelta(days=1)
    bill = _bill(run, provider, due, amount="90.00", variable=True, merchant="PSEG")
    _tx(run, provider, acc, "PSEG ELECTRIC PAYMENT", "-131.20", when=due)
    run(refresh_bills, provider, OWNER_USER_ID)
    assert run(provider.bills.get_bill, bill.id).expected_amount == Decimal("131.20")


def test_disabled_recurring_rule_turns_matching_off(client, run, provider) -> None:
    acc = _account(run, provider)
    for rule in run(provider.rules.list_rules, OWNER_USER_ID, rule_type="recurring"):
        rule.is_active = False
        run(provider.rules.update_rule, rule)
    due = TODAY - timedelta(days=1)
    bill = _bill(run, provider, due)
    _tx(run, provider, acc, "NETFLIX.COM", "-15.49", when=due)
    run(refresh_bills, provider, OWNER_USER_ID)
    [occ] = run(provider.bills.list_occurrences, bill.id)
    assert occ.status == BillOccurrenceStatus.UPCOMING


def test_bills_page_and_routes(client, run, provider) -> None:
    acc = _account(run, provider)
    _monthly(run, provider, acc, "PLANET FITNESS #1234", "-24.99")

    resp = client.post("/bills/scan", follow_redirects=False)
    assert "notice=Found+1+possible+bill" in resp.headers["location"]
    html = client.get(resp.headers["location"]).text
    assert "Found 1 possible bill to review." in html
    assert "Planet Fitness" in html and "Why this looks like a bill" in html
    assert "Charged monthly" in html

    [cand] = _pending(run, provider)
    resp = client.post(
        f"/bills/candidates/{cand.id}/accept",
        data={"name": "Gym", "amount": "25.00"},
        follow_redirects=False,
    )
    assert "notice=Added+Gym" in resp.headers["location"]
    [bill] = run(provider.bills.list_bills, OWNER_USER_ID)
    assert bill.expected_amount == Decimal("25.00")

    html = client.get("/bills").text
    assert "openBillModal(" in html

    # The page recorded last month's payment; the open due date is the last one.
    *_, occ = run(provider.bills.list_occurrences, bill.id)
    assert occ.status == BillOccurrenceStatus.UPCOMING
    client.post(f"/bills/occurrences/{occ.id}/paid")
    occs = run(provider.bills.list_occurrences, bill.id)
    assert (
        occs[0].status == BillOccurrenceStatus.PAID
        and occs[-1].status == BillOccurrenceStatus.UPCOMING
    )

    new_due = (TODAY + timedelta(days=40)).isoformat()
    client.post(
        f"/bills/{bill.id}/edit",
        data={
            "name": "Planet Fitness",
            "expected_amount": "29.99",
            "frequency": "monthly",
            "next_due_date": new_due,
            "merchant": "PLANET FITNESS",
            "status": "paused",
        },
    )
    edited = run(provider.bills.get_bill, bill.id)
    assert edited.name == "Planet Fitness" and edited.expected_amount == Decimal("29.99")
    assert edited.status.value == "paused" and edited.next_due_date.isoformat() == new_due

    client.post(f"/bills/{bill.id}/delete")
    assert run(provider.bills.list_bills, OWNER_USER_ID) == []


def test_manual_bill_with_match_text(client, run, provider) -> None:
    resp = client.post(
        "/bills/new",
        data={
            "name": "Rent",
            "expected_amount": "1,500",
            "frequency": "monthly",
            "next_due_date": TODAY.isoformat(),
            "merchant": "ZELLE TO LANDLORD",
        },
        follow_redirects=False,
    )
    assert resp.status_code == 303
    [bill] = run(provider.bills.list_bills, OWNER_USER_ID)
    assert bill.merchant_name == "ZELLE TO LANDLORD" and bill.expected_amount == Decimal("1500")
    bad = client.post(
        "/bills/new", data={"name": "X", "expected_amount": "abc"}, follow_redirects=False
    )
    assert "error=" in bad.headers["location"]


def test_sync_runs_bill_hook(client, run, provider) -> None:
    """Connecting a bank imports transactions and then looks for bills."""
    from kash.services.bills import service

    calls = []
    original = service.refresh_bills

    async def spy(*args, **kwargs):
        calls.append(1)
        return await original(*args, **kwargs)

    service.refresh_bills = spy
    try:
        resp = client.post(
            "/connections/create",
            data={"token": "mock_token_fidelity", "provider_type": "mock"},
            follow_redirects=False,
        )
    finally:
        service.refresh_bills = original
    assert resp.status_code == 303
    assert calls, "bill hook did not run after import"


def test_occurrence_repo_round_trip(client, run, provider) -> None:
    bill = _bill(run, provider, TODAY)
    occ = BillOccurrence(
        bill_id=bill.id, due_date=TODAY + timedelta(days=30), expected_amount=Decimal("1")
    )
    run(provider.bills.save_occurrence, occ)
    assert run(provider.bills.get_occurrence, occ.id).due_date == occ.due_date


def test_accepted_bill_records_the_payment_just_made(client, run, provider) -> None:
    acc = _account(run, provider)
    txs = _monthly(run, provider, acc, "NETFLIX.COM 866-579-7172", "-15.49")
    run(scan_for_bills, provider, OWNER_USER_ID)
    [candidate] = _pending(run, provider)
    bill = run(accept_candidate, provider, candidate.id, None, None)

    result = run(refresh_bills, provider, OWNER_USER_ID)
    assert result.paid == 1
    paid, upcoming = run(provider.bills.list_occurrences, bill.id)
    assert paid.status == BillOccurrenceStatus.PAID
    assert paid.matched_transaction_id == txs[-1].id and paid.paid_amount == Decimal("15.49")
    assert upcoming.status == BillOccurrenceStatus.UPCOMING
    assert upcoming.due_date == bill.next_due_date

    # Only once: refreshing again finds nothing new.
    assert run(refresh_bills, provider, OWNER_USER_ID).paid == 0
    assert "Paid " in client.get("/bills").text


def test_new_bill_without_recent_payment_is_not_backfilled(client, run, provider) -> None:
    bill = run(
        provider.bills.create_bill,
        Bill(
            id=uuid4(),
            user_id=OWNER_USER_ID,
            name="Gym",
            merchant_name="GYM",
            expected_amount=Decimal("40"),
            frequency=BillFrequency.MONTHLY,
            due_day=(TODAY + timedelta(days=10)).day,
            next_due_date=TODAY + timedelta(days=10),
        ),
    )
    run(refresh_bills, provider, OWNER_USER_ID)
    occs = run(provider.bills.list_occurrences, bill.id)
    assert [o.status for o in occs] == [BillOccurrenceStatus.UPCOMING]
