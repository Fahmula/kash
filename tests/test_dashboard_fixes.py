"""Fixes from 2026-09-30: local times, card payments, the spending donut, upcoming bills."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from kash.domain.models import AccountType
from kash.owner import OWNER_USER_ID
from kash.services import formatting
from kash.services.transfers import mark_debt_payments
from kash.web.routes.dashboard import DONUT_CIRCUMFERENCE, donut_slices
from tests.test_bills_workflow import _bill
from tests.test_ui import _account, _tx


def test_times_are_shown_in_the_sync_time_zone() -> None:
    noon_utc = datetime(2026, 9, 30, 16, 0, tzinfo=UTC)
    assert formatting.clock(noon_utc) == "4:00 PM"  # default display zone: UTC
    formatting.configure(formatting.DisplaySettings(timezone="America/New_York"))
    assert formatting.clock(noon_utc) == "12:00 PM"
    assert formatting.clock(datetime(2026, 9, 30, 16, 0)) == "12:00 PM"  # naive = UTC
    late = datetime(2026, 10, 1, 2, 30, tzinfo=UTC)  # still Sep 30 in New York
    assert formatting.fulldate(late) == "Sep 30, 2026"
    assert formatting.day(date(2026, 10, 1)) == "Oct 1"  # plain dates are not shifted


def test_saving_sync_time_zone_changes_displayed_times(client, run, provider) -> None:
    client.post(
        "/settings/sync", data={"interval": "4", "timezone": "Europe/London", "enabled": "1"}
    )
    assert formatting.current().timezone == "Europe/London"


def test_card_payments_stop_counting_as_income_when_type_changes(client, run, provider) -> None:
    card = _account(run, provider, name="Visa")  # imported as checking by mistake
    payment = _tx(run, provider, card, "PAYMENT THANK YOU", "250.00")
    refund = _tx(run, provider, card, "AMAZON REFUND", "20.00")
    spend = _tx(run, provider, card, "SHELL OIL", "-40.00")
    cats = {c.name: c for c in run(provider.categories.list_categories, OWNER_USER_ID)}
    refund.category_id = cats["Shopping"].id  # categorized refunds keep netting spending
    run(provider.transactions.update_transaction, refund)

    resp = client.post(
        f"/accounts/{card.id}/update",
        data={"name": "Visa", "account_type": "credit_card"},
        follow_redirects=False,
    )
    assert "1+payment+into+this+account+no+longer+count" in resp.headers["location"]
    get = lambda tx: run(provider.transactions.get_transaction, tx.id)  # noqa: E731
    assert get(payment).is_transfer is True
    assert get(refund).is_transfer is False and get(spend).is_transfer is False

    # Changing the type again later doesn't touch payments you un-marked.
    unmarked = get(payment).model_copy(update={"is_transfer": False})
    run(provider.transactions.update_transaction, unmarked)
    client.post(f"/accounts/{card.id}/update", data={"name": "Visa", "account_type": "credit_card"})
    assert get(payment).is_transfer is False


def test_only_debt_accounts_and_only_listed_transactions(client, run, provider) -> None:
    checking = _account(run, provider)
    deposit = _tx(run, provider, checking, "PAYROLL", "1000")
    assert run(mark_debt_payments, provider, OWNER_USER_ID, checking.id) == 0
    loan = _account(run, provider, name="Car loan", account_type=AccountType.LOAN)
    old = _tx(run, provider, loan, "PAYMENT", "300")
    new = _tx(run, provider, loan, "PAYMENT", "300")
    assert run(mark_debt_payments, provider, OWNER_USER_ID, loan.id, only={new.id}) == 1
    assert run(provider.transactions.get_transaction, old.id).is_transfer is False
    assert run(provider.transactions.get_transaction, deposit.id).is_transfer is False


def test_donut_is_a_full_ring_with_an_other_slice() -> None:
    spending = [
        {"name": f"C{i}", "color": "#000", "category_id": None, "total": Decimal(10 * (i + 1))}
        for i in range(8)
    ]
    total = sum((s["total"] for s in spending), Decimal("0"))
    slices = donut_slices(spending, total)
    assert len(slices) == 6 and slices[-1]["name"] == "Other (3)" and slices[-1]["other"]
    assert slices[0]["name"] == "C7"  # largest first
    drawn = sum(s["stroke_len"] for s in slices)
    assert abs(drawn - float(DONUT_CIRCUMFERENCE)) < 0.05  # no grey gap
    assert donut_slices([], Decimal("0")) == []
    few = donut_slices(spending[:3], Decimal("60"))
    assert [s["name"] for s in few] == ["C2", "C1", "C0"]  # no "Other" when all fit


def test_dashboard_donut_hover_data_and_links(client, run, provider) -> None:
    acc = _account(run, provider)
    _tx(run, provider, acc, "SHELL OIL", "-40.00")
    html = client.get("/").text
    assert 'id="kash-donut"' in html and "kash-slice" in html
    assert "/transactions?category_id=none&amp;start=" in html  # uncategorized row link
    assert 'data-pct="100"' in html


def test_dashboard_lists_the_same_upcoming_bills_as_the_bills_page(client, run, provider) -> None:
    today = date.today()
    for days in (3, 10, 13):
        _bill(run, provider, today + timedelta(days=days), merchant=f"M{days}")
    dashboard = client.get("/").text
    assert dashboard.count(">Netflix<") == 3  # 10 and 13 days out were missing (7-day window)
    assert "No bills due in the next 14 days" not in dashboard
