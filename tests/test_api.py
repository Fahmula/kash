"""API v1 (ADR-025, docs/API.md): tokens, scopes, limits, the receivables an app sends,
what it reads back, the profit and loss, and Settings → Connected apps."""

import re
from datetime import date, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

import pytest

from kash.api.routes import money
from kash.domain.models import (
    Account,
    AccountType,
    ApiClient,
    Profile,
    ProfileKind,
    Receivable,
    ReceivableStatus,
)
from kash.owner import OWNER_USER_ID
from kash.services import connected_apps
from tests.test_business_profile import _add_business, _business, _categories
from tests.test_profit_and_loss import _seed, _tx
from tests.test_receivables import DUE, _deposit, _owed

API = "/api/v1"
BODY: dict[str, Any] = {
    "customer": {"name": "Northwind Client Co", "id": "cust-17"},
    "amount": "3350.00",
    "issued_on": (DUE - timedelta(days=30)).isoformat(),
    "due_on": DUE.isoformat(),
    "reference": "INV-1013",
}


@pytest.fixture
def shop(client: Any, run: Any, provider: Any) -> tuple[Profile, Account]:
    """A business with a checking account; the client is switched to it."""
    _add_business(client)
    profile = _business(run, provider)
    account = run(
        provider.accounts.create_account,
        Account(user_id=profile.id, name="Studio Checking", account_type=AccountType.CHECKING),
    )
    return profile, account


def _connect(
    run: Any,
    provider: Any,
    profile: Profile,
    name: str = "Invoicing app",
    scopes: tuple[str, ...] = ("receivables",),
    revenue: UUID | None = None,
) -> tuple[ApiClient, dict[str, str]]:
    app, token = run(connected_apps.create, provider, profile, name, list(scopes), revenue, None)
    return app, {"Authorization": f"Bearer {token}"}


def _put(client: Any, auth: dict[str, str], external_id: str = "INV-1013", **changes: Any) -> Any:
    return client.put(f"{API}/receivables/{external_id}", json={**BODY, **changes}, headers=auth)


def _stored(run: Any, provider: Any, app: ApiClient, external_id: str = "INV-1013") -> Receivable:
    found = run(provider.receivables.get_by_external, app.id, external_id)
    assert found is not None
    return found


def _error(response: Any) -> dict[str, Any]:
    return response.json()["error"]


# --- tokens, scopes and limits ----------------------------------------------------------


def test_me_says_which_app_and_business_the_token_is_for(client, run, provider, shop) -> None:
    profile, _ = shop
    app, auth = _connect(run, provider, profile)
    assert client.get(f"{API}/me", headers=auth).json() == {
        "app": "Invoicing app",
        "profile": "Northwind Studio",
        "scopes": ["receivables"],
        "currency": "USD",
        "match_threshold": 90,
    }
    assert run(provider.api_clients.get_client, app.id).last_used_at is not None


def test_the_api_takes_only_a_bearer_token_never_the_login(client, run, provider, shop) -> None:
    profile, _ = shop
    _connect(run, provider, profile)
    for headers in ({}, {"Authorization": "Bearer kash_wrong"}, {"Authorization": "Basic x"}):
        response = client.get(f"{API}/me", headers=headers)  # the client is logged in
        assert response.status_code == 401
        assert response.headers["www-authenticate"] == "Bearer"
        assert _error(response)["code"] == "unauthorized"


def test_with_no_app_connected_every_request_is_refused(client) -> None:
    for method, path in (
        ("GET", "/me"),
        ("GET", "/receivables"),
        ("GET", "/receivables/INV-1"),
        ("PUT", "/receivables/INV-1"),
        ("POST", "/receivables/INV-1/void"),
        ("GET", "/reports/profit-and-loss?start=2026-01-01&end=2026-01-31"),
    ):
        assert client.request(method, API + path).status_code == 401, path


def test_a_new_token_replaces_the_old_one_and_keeps_the_receivables(
    client, run, provider, shop
) -> None:
    profile, _ = shop
    app, old = _connect(run, provider, profile)
    assert _put(client, old).status_code == 201
    token = run(connected_apps.rotate, provider, app)
    assert client.get(f"{API}/me", headers=old).status_code == 401
    new = {"Authorization": f"Bearer {token}"}
    assert client.get(f"{API}/receivables/INV-1013", headers=new).status_code == 200


def test_a_turned_off_app_is_refused_until_turned_on(client, run, provider, shop) -> None:
    profile, _ = shop
    app, auth = _connect(run, provider, profile)
    run(connected_apps.set_enabled, provider, app, False)
    assert client.get(f"{API}/me", headers=auth).status_code == 401
    run(connected_apps.set_enabled, provider, app, True)
    assert client.get(f"{API}/me", headers=auth).status_code == 200


def test_an_app_without_the_receivables_scope_reads_no_receivables(
    client, run, provider, shop
) -> None:
    profile, _ = shop
    _, auth = _connect(run, provider, profile, scopes=("reports",))
    assert client.get(f"{API}/me", headers=auth).json()["scopes"] == ["reports"]
    for response in (
        client.get(f"{API}/receivables", headers=auth),
        _put(client, auth),
        client.get(f"{API}/receivables/INV-1013", headers=auth),
    ):
        assert response.status_code == 403 and _error(response)["code"] == "insufficient_scope"
        assert "receivables scope" in _error(response)["message"]


def test_an_app_may_make_so_many_requests_a_minute(client, run, provider, shop, monkeypatch):
    profile, _ = shop
    _, auth = _connect(run, provider, profile)
    monkeypatch.setattr(connected_apps, "requests", connected_apps.RequestLimit(limit=2))
    assert client.get(f"{API}/me", headers=auth).status_code == 200
    assert client.get(f"{API}/me", headers=auth).status_code == 200
    response = client.get(f"{API}/me", headers=auth)
    assert response.status_code == 429 and _error(response)["code"] == "rate_limited"
    assert 1 <= int(response.headers["retry-after"]) <= 60


def test_wrong_tokens_are_limited_per_address_like_logins(client, run, provider, shop) -> None:
    profile, _ = shop
    _, auth = _connect(run, provider, profile)
    wrong = {"Authorization": "Bearer kash_guess"}
    for _ in range(connected_apps.wrong_tokens.limit):
        assert client.get(f"{API}/me", headers=wrong).status_code == 401
    response = client.get(f"{API}/me", headers=auth)
    assert response.status_code == 429 and int(response.headers["retry-after"]) > 0


# --- sending receivables ------------------------------------------------------------------


def test_put_creates_then_replaces_and_the_same_put_changes_nothing(
    client, run, provider, shop
) -> None:
    profile, _ = shop
    app, auth = _connect(run, provider, profile)
    first = _put(client, auth, payer_hints=["NW CLIENT"], expected_on=DUE.isoformat())
    assert first.status_code == 201
    made = first.json()
    assert made["status"] == "open" and made["amount"] == "3350.00"
    assert made["customer"] == {"name": "Northwind Client Co", "id": "cust-17"}
    assert made["created_at"] == made["updated_at"]
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{6}Z", made["updated_at"])

    same = _put(client, auth, amount="3350", payer_hints=["NW CLIENT"], expected_on=DUE.isoformat())
    assert same.status_code == 200 and same.json()["updated_at"] == made["updated_at"]

    stored = _stored(run, provider, app)
    stored.notes = "Called them on Monday"
    run(provider.receivables.update_receivable, stored)

    replaced = _put(client, auth, reference="INV-1013-A")  # hints and expected date left out
    assert replaced.status_code == 200
    assert replaced.json()["updated_at"] > made["updated_at"]
    assert replaced.json()["payer_hints"] == [] and replaced.json()["expected_on"] is None
    assert _stored(run, provider, app).notes == "Called them on Monday"  # Kash's own stays


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"amount": 3350}, "amount"),
        ({"amount": "0"}, "amount"),
        ({"amount": "-5.00"}, "amount"),
        ({"amount": "12.345"}, "amount"),
        ({"amount": "1234567890123"}, "amount"),
        ({"issued_on": "2026-13-01"}, "issued_on"),
        ({"issued_on": "02/01/2026"}, "issued_on"),
        ({"due_on": "2025-01-01"}, "due_on"),
        ({"expected_on": "2025-01-01"}, "expected_on"),
        ({"source_url": "javascript:alert(1)"}, "source_url"),
        ({"reference": "x" * 101}, "reference"),
        ({"payer_hints": ["NW"] * 11}, "payer_hints"),
        ({"customer": {"name": "  "}}, "customer.name"),
        ({"currency": "EUR"}, "currency"),
    ],
)
def test_what_an_app_sends_is_checked(client, run, provider, shop, changes, field) -> None:
    profile, _ = shop
    _, auth = _connect(run, provider, profile)
    response = _put(client, auth, **changes)
    assert response.status_code == 422
    assert _error(response)["code"] == "invalid_field" and _error(response)["field"] == field


def test_a_missing_field_bad_json_and_bad_ids_are_named(client, run, provider, shop) -> None:
    profile, _ = shop
    _, auth = _connect(run, provider, profile)
    missing = client.put(
        f"{API}/receivables/INV-1",
        json={k: v for k, v in BODY.items() if k != "amount"},
        headers=auth,
    )
    assert _error(missing) == {
        "code": "invalid_field",
        "message": "amount is required.",
        "field": "amount",
    }
    headers = {**auth, "content-type": "application/json"}
    for content in (b"{nope", b"[1, 2]"):
        response = client.put(f"{API}/receivables/INV-1", content=content, headers=headers)
        assert response.status_code == 422 and _error(response)["code"] == "invalid_json"
    for bad in ("bad%20id", "x" * 201, "inv%2F1"):
        response = client.put(f"{API}/receivables/{bad}", json=BODY, headers=auth)
        assert response.status_code in (404, 422), bad
    assert _error(client.put(f"{API}/receivables/a b", json=BODY, headers=auth))["field"] == (
        "external_id"
    )


def test_a_body_over_64_kb_is_refused(client, run, provider, shop) -> None:
    profile, _ = shop
    _, auth = _connect(run, provider, profile)
    big = {**BODY, "reference": "x" * 70_000}
    response = client.put(f"{API}/receivables/INV-1", json=big, headers=auth)
    assert response.status_code == 413 and _error(response)["code"] == "body_too_large"


# --- what an app reads back -------------------------------------------------------------


def test_a_matched_deposit_pays_it_under_the_apps_category_and_undo_reopens_it(
    client, run, provider, shop
) -> None:
    profile, account = shop
    other_income = run(_categories, provider, profile.id)["Other business income"]
    app, auth = _connect(run, provider, profile, revenue=other_income)
    deposit = _deposit(run, provider, account, "3350.00")

    paid = _put(client, auth).json()
    assert paid["status"] == "paid"
    payment = paid["payment"]
    assert payment["paid_on"] == deposit.date.isoformat() and payment["amount"] == "3350.00"
    assert payment["matched_by"] == "auto" and payment["score"] >= 90
    assert payment["reasons"] and payment["paid_together_with"] == []
    assert "ACH" not in str(paid) and "Studio Checking" not in str(paid)  # no bank text
    assert run(provider.transactions.get_transaction, deposit.id).category_id == other_income

    receivable = _stored(run, provider, app)
    assert client.post(f"/receivables/{receivable.id}/unpaid").status_code < 400
    changed = client.get(
        f"{API}/receivables", params={"updated_since": paid["updated_at"]}, headers=auth
    ).json()["receivables"]
    assert [(r["external_id"], r["status"], r["payment"]) for r in changed] == [
        ("INV-1013", "open", None)
    ]
    assert run(provider.transactions.get_transaction, deposit.id).category_id != other_income


def test_a_likely_payment_waits_for_review_in_kash(client, run, provider, shop) -> None:
    profile, account = shop
    _, auth = _connect(run, provider, profile)
    _deposit(run, provider, account, "3250.00")  # $100 under: a fee?
    found = _put(client, auth).json()
    assert found["status"] == "needs_review" and found["payment"] is None
    assert found["review"]["score"] >= 50
    assert any("under" in reason for reason in found["review"]["reasons"])


def test_a_batch_names_only_the_apps_own_receivables(client, run, provider, shop) -> None:
    profile, account = shop
    _, auth = _connect(run, provider, profile)
    _deposit(run, provider, account, "5800.00")
    _put(client, auth)
    second = _put(client, auth, "INV-1019", amount="2450.00", reference="INV-1019").json()
    assert second["status"] == "paid"
    assert second["payment"]["paid_together_with"] == ["INV-1013"]
    first = client.get(f"{API}/receivables/INV-1013", headers=auth).json()
    assert first["payment"]["paid_together_with"] == ["INV-1019"]


def test_a_batch_never_mixes_an_apps_receivables_with_others(client, run, provider, shop):
    profile, account = shop
    _, auth = _connect(run, provider, profile)
    by_hand = _owed(run, provider, profile, "1000.00", "HAND-1", customer="Northwind Client Co")
    _deposit(run, provider, account, "3450.00")
    sent = _put(client, auth, customer={"name": "Northwind Client Co"}, amount="2450.00").json()
    assert sent["status"] == "open"
    assert run(provider.receivables.get_receivable, by_hand.id).status == ReceivableStatus.OPEN


def test_changes_come_oldest_first_in_pages(client, run, provider, shop) -> None:
    profile, _ = shop
    _, auth = _connect(run, provider, profile)
    sent = [_put(client, auth, f"R{i}", reference=f"R{i}").json() for i in range(5)]
    client.post(f"{API}/receivables/R0/void", headers=auth)

    seen, cursor = [], None
    while True:
        params = {"limit": 2, **({"cursor": cursor} if cursor else {})}
        page = client.get(f"{API}/receivables", params=params, headers=auth).json()
        seen += [r["external_id"] for r in page["receivables"]]
        cursor = page["next_cursor"]
        if cursor is None:
            break
    assert seen == ["R1", "R2", "R3", "R4", "R0"]  # R0 changed last: it was voided

    since = client.get(
        f"{API}/receivables", params={"updated_since": sent[3]["updated_at"]}, headers=auth
    ).json()["receivables"]
    assert [r["external_id"] for r in since] == ["R3", "R4", "R0"]  # at or after: inclusive

    void = client.get(f"{API}/receivables", params={"status": "void"}, headers=auth).json()
    assert [r["external_id"] for r in void["receivables"]] == ["R0"]
    for params, field in (
        ({"cursor": "nope"}, "cursor"),
        ({"updated_since": "yesterday"}, "updated_since"),
        ({"status": "lost"}, "status"),
        ({"limit": 501}, "limit"),
    ):
        response = client.get(f"{API}/receivables", params=params, headers=auth)
        assert response.status_code == 422 and _error(response)["field"] == field


def test_an_app_sees_only_the_receivables_it_sent(client, run, provider, shop) -> None:
    profile, _ = shop
    _, mine = _connect(run, provider, profile)
    _, theirs = _connect(run, provider, profile, name="Shop app")
    _owed(run, provider, profile, "100.00", "HAND-1")
    _put(client, theirs, "ONLY-THEIRS")
    _put(client, theirs)  # the same id as mine: no clash
    _put(client, mine, amount="10.00")
    _add_business(client, "Second Shop")
    other = next(
        p
        for p in run(provider.profiles.list_profiles, OWNER_USER_ID)
        if p.kind == ProfileKind.BUSINESS and p.name == "Second Shop"
    )
    _, elsewhere = _connect(run, provider, other)
    _put(client, elsewhere, "ELSEWHERE")

    listed = client.get(f"{API}/receivables", headers=mine).json()["receivables"]
    assert [(r["external_id"], r["amount"]) for r in listed] == [("INV-1013", "10.00")]
    for external_id in ("ONLY-THEIRS", "ELSEWHERE", "HAND-1"):
        response = client.get(f"{API}/receivables/{external_id}", headers=mine)
        assert response.status_code == 404 and _error(response)["code"] == "not_found"
        assert client.post(f"{API}/receivables/{external_id}/void", headers=mine).status_code == 404


def test_void_is_final_and_a_paid_receivable_keeps_its_amount(client, run, provider, shop):
    profile, account = shop
    _, auth = _connect(run, provider, profile)
    _put(client, auth, "INV-1")
    voided = client.post(
        f"{API}/receivables/INV-1/void", json={"reason": "paid_elsewhere"}, headers=auth
    ).json()
    assert voided["status"] == "void" and voided["void"]["reason"] == "paid_elsewhere"
    again = client.post(
        f"{API}/receivables/INV-1/void", json={"reason": "written_off"}, headers=auth
    )
    assert again.status_code == 200 and again.json() == voided
    response = _put(client, auth, "INV-1")
    assert response.status_code == 409 and _error(response)["code"] == "receivable_void"

    _deposit(run, provider, account, "3350.00")
    assert _put(client, auth).json()["status"] == "paid"
    for change in ({"amount": "3300.00"}, {"due_on": (DUE + timedelta(days=1)).isoformat()}):
        response = _put(client, auth, **change)
        assert response.status_code == 409 and _error(response)["code"] == "receivable_paid"
    renamed = _put(client, auth, customer={"name": "Northwind Client Company", "id": "cust-17"})
    assert renamed.status_code == 200 and renamed.json()["status"] == "paid"
    refused = client.post(f"{API}/receivables/INV-1013/void", headers=auth)
    assert refused.status_code == 409 and _error(refused)["code"] == "receivable_paid"


def test_removing_an_app_keeps_its_receivables_as_if_added_by_hand(
    client, run, provider, shop
) -> None:
    profile, _ = shop
    app, auth = _connect(run, provider, profile)
    _put(client, auth)
    receivable = _stored(run, provider, app)
    assert client.post(f"/settings/apps/{app.id}/remove").status_code < 400
    assert client.get(f"{API}/me", headers=auth).status_code == 401
    kept = run(provider.receivables.get_receivable, receivable.id)
    assert kept is not None and kept.client_id is None and kept.external_id == "INV-1013"
    assert "INV-1013" in client.get("/receivables").text


# --- the profit and loss -----------------------------------------------------------------

FIRST_HALF = {"start": "2026-01-01", "end": "2026-06-30"}


@pytest.fixture
def books(client: Any, run: Any, provider: Any) -> tuple[Profile, dict[str, str]]:
    """A business with six months of books (tests/test_profit_and_loss.py) and an app
    that may read its reports."""
    _add_business(client)
    profile = _business(run, provider)
    run(_seed, provider, profile.id)
    _, auth = _connect(run, provider, profile, scopes=("reports",))
    return profile, auth


def _report(client: Any, auth: dict[str, str], **params: str) -> Any:
    return client.get(f"{API}/reports/profit-and-loss", params=params, headers=auth)


def test_the_profit_and_loss_has_the_same_numbers_as_in_kash(client, books) -> None:
    _, auth = books
    response = _report(client, auth, **FIRST_HALF)
    assert response.status_code == 200
    report = response.json()
    assert {k: report[k] for k in ("basis", "currency", "start", "end", "period")} == {
        "basis": "cash",
        "currency": "USD",
        "start": "2026-01-01",
        "end": "2026-06-30",
        "period": "month",
    }
    assert [(p["start"], p["end"]) for p in report["periods"]][:2] == [
        ("2026-01-01", "2026-01-31"),
        ("2026-02-01", "2026-02-28"),
    ]
    assert report["periods"][0] == {
        "start": "2026-01-01",
        "end": "2026-01-31",
        "revenue": "1000.00",
        "cost_of_goods_sold": "200.00",
        "gross_profit": "800.00",
        "operating_expenses": "30.00",
        "operating_profit": "770.00",
        "owner_draws": "0.00",
        "owner_contributions": "0.00",
    }
    profit = [p["operating_profit"] for p in report["periods"]]
    assert profit == ["770.00", "410.00", "0.00", "10.00", "0.00", "0.00"]
    assert report["total"] == {
        "revenue": "1450.00",
        "cost_of_goods_sold": "200.00",
        "gross_profit": "1250.00",
        "operating_expenses": "60.00",
        "operating_profit": "1190.00",
        "owner_draws": "300.00",
        "owner_contributions": "100.00",
    }
    lines = [(x["section"], x["name"], x["uncategorized"], x["total"]) for x in report["lines"]]
    assert lines == [
        ("revenue", "Sales & services", False, "1400.00"),
        ("revenue", "Uncategorized deposits", True, "50.00"),
        ("cost_of_goods_sold", "Inventory & materials", False, "200.00"),
        ("operating_expenses", "Software & subscriptions", False, "20.00"),
        ("operating_expenses", "Uncategorized", True, "40.00"),
    ]
    assert report["lines"][0]["amounts"] == ["1000.00", "400.00", "0.00", "0.00", "0.00", "0.00"]
    # Only totals leave Kash: no transactions, bank text, accounts or ids
    text = response.text
    assert "TX " not in text and "Studio Checking" not in text and '"id"' not in text


def test_periods_are_clipped_to_the_range(client, books) -> None:
    _, auth = books
    report = _report(client, auth, start="2026-02-15", end="2026-05-10", period="quarter").json()
    assert [(p["start"], p["end"]) for p in report["periods"]] == [
        ("2026-02-15", "2026-03-31"),
        ("2026-04-01", "2026-05-10"),
    ]
    year = _report(client, auth, start="2025-07-01", end="2026-06-30", period="year").json()
    assert [p["revenue"] for p in year["periods"]] == ["0.00", "1450.00"]


def test_the_report_counts_only_this_business(client, run, provider, books) -> None:
    _, auth = books
    home = run(
        provider.accounts.create_account,
        Account(user_id=OWNER_USER_ID, name="Home Checking", account_type=AccountType.CHECKING),
    )
    run(_tx, provider, home, date(2026, 2, 1), "3210.00")
    assert _report(client, auth, **FIRST_HALF).json()["total"]["revenue"] == "1450.00"


def test_the_report_needs_the_reports_scope(client, run, provider, books) -> None:
    profile, _ = books
    _, auth = _connect(run, provider, profile, name="Billing")  # receivables only
    response = _report(client, auth, **FIRST_HALF)
    assert response.status_code == 403 and _error(response)["code"] == "insufficient_scope"
    assert "reports scope" in _error(response)["message"]


@pytest.mark.parametrize(
    ("params", "field"),
    [
        ({"end": "2026-06-30"}, "start"),
        ({"start": "2026-01-01"}, "end"),
        ({**FIRST_HALF, "start": "2026-13-01"}, "start"),
        ({**FIRST_HALF, "start": "20260101"}, "start"),
        ({**FIRST_HALF, "end": "June"}, "end"),
        ({"start": "2026-06-30", "end": "2026-01-01"}, "end"),
        ({**FIRST_HALF, "period": "week"}, "period"),
        ({"start": "2020-01-01", "end": "2026-06-30", "period": "month"}, "period"),
    ],
)
def test_a_report_asked_for_wrongly_says_why(client, books, params, field) -> None:
    _, auth = books
    response = _report(client, auth, **params)
    assert response.status_code == 422
    assert _error(response)["code"] == "invalid_field" and _error(response)["field"] == field


def test_sixty_months_is_the_most_by_month(client, books) -> None:
    _, auth = books
    report = _report(client, auth, start="2022-01-01", end="2026-12-31").json()
    assert len(report["periods"]) == 60
    assert _report(client, auth, start="2000-01-01", end="2026-12-31", period="year").is_success


def test_money_is_never_minus_zero() -> None:
    assert money(Decimal("-0.00")) == "0.00"
    assert money(Decimal("-12.5")) == "-12.50"


# --- Settings → Connected apps ------------------------------------------------------------


def _token_on(page: str) -> str:
    found = re.search(r'id="new-app-token"[^>]*value="(kash_[^"]+)"', page)
    assert found is not None
    return found.group(1)


def test_settings_connects_an_app_and_shows_its_token_once(client, run, provider, shop) -> None:
    profile, _ = shop
    other_income = run(_categories, provider, profile.id)["Other business income"]
    page = client.post(
        "/settings/apps",
        data={
            "profile_id": str(profile.id),
            "name": "Invoicing app",
            "scopes": "receivables",
            "revenue_category_id": str(other_income),
        },
    )
    token = _token_on(page.text)
    assert "Connected Invoicing app" in page.text
    (app,) = run(provider.api_clients.list_clients, profile.id)
    assert app.revenue_category_id == other_income and app.token_hint == token[:9] + "…"
    assert token not in client.get("/settings").text  # shown once
    assert app.token_hint in client.get("/settings").text
    auth = {"Authorization": f"Bearer {token}"}
    assert client.get(f"{API}/me", headers=auth).status_code == 200

    rotated = _token_on(client.post(f"/settings/apps/{app.id}/token").text)
    assert client.get(f"{API}/me", headers=auth).status_code == 401
    auth = {"Authorization": f"Bearer {rotated}"}
    client.post(f"/settings/apps/{app.id}/disable")
    assert client.get(f"{API}/me", headers=auth).status_code == 401
    client.post(f"/settings/apps/{app.id}/enable")
    assert client.get(f"{API}/me", headers=auth).status_code == 200

    client.post(
        f"/settings/apps/{app.id}/update",
        data={"name": "Billing", "scopes": "receivables", "revenue_category_id": ""},
    )
    saved = run(provider.api_clients.get_client, app.id)
    assert saved.name == "Billing" and saved.revenue_category_id is None


def test_settings_gives_the_reports_scope_only_when_asked(client, run, provider, shop) -> None:
    profile, _ = shop
    page = client.get("/settings").text
    connect = page[page.index('action="/settings/apps"') :]
    assert re.search(r'value="receivables"[^>]*checked', connect)
    assert not re.search(r'value="reports"[^>]*checked', connect)
    client.post(
        "/settings/apps",
        data={"profile_id": str(profile.id), "name": "Books", "scopes": "reports"},
    )
    (app,) = run(provider.api_clients.list_clients, profile.id)
    assert app.scopes == ["reports"]
    client.post(
        f"/settings/apps/{app.id}/update",
        data={"name": "Books", "scopes": ["receivables", "reports"]},
    )
    assert run(provider.api_clients.get_client, app.id).scopes == ["receivables", "reports"]


@pytest.mark.parametrize(
    ("form", "error"),
    [
        ({"name": ""}, "Give the app a name"),
        ({"scopes": "everything"}, "Choose what the app may do"),
        ({"profile_id": str(OWNER_USER_ID)}, "That business no longer exists"),
    ],
)
def test_settings_refuses_an_app_it_cant_make(client, run, provider, shop, form, error) -> None:
    profile, _ = shop
    data = {"profile_id": str(profile.id), "name": "Invoicing app", "scopes": "receivables"}
    page = client.post("/settings/apps", data={**data, **form})
    assert error in page.text
    assert run(provider.api_clients.list_clients, profile.id) == []


def test_a_household_without_a_business_has_no_connected_apps(client) -> None:
    page = client.get("/settings").text
    assert 'id="apps"' not in page and "Connected apps" not in page


def test_the_api_reference_is_behind_the_login(client) -> None:
    page = client.get("/settings/api")
    assert page.status_code == 200
    assert "/api/v1/receivables/{external_id}" in page.text and "ReceivableIn" in page.text
    assert "/api/v1/reports/profit-and-loss" in page.text and "ProfitAndLossOut" in page.text
    schema = client.get("/settings/api/openapi.json").json()
    assert {"/receivables/{external_id}", "/reports/profit-and-loss"} <= set(schema["paths"])
    assert client.get(f"{API}/openapi.json").status_code in (401, 404)
    client.cookies.clear()
    assert client.get("/settings/api", follow_redirects=False).status_code == 303


def test_receivables_page_says_which_app_sent_one(client, run, provider, shop) -> None:
    profile, _ = shop
    _, auth = _connect(run, provider, profile)
    _put(client, auth)
    assert "Sent by" in client.get("/receivables").text
    assert "Invoicing app" in client.get("/receivables").text


def test_moving_an_account_reopens_what_its_deposit_paid_and_the_app_sees_it(
    client, run, provider, shop
) -> None:
    profile, account = shop
    _, auth = _connect(run, provider, profile)
    _deposit(run, provider, account, "3350.00")
    paid = _put(client, auth).json()
    assert paid["status"] == "paid"
    response = client.post(f"/accounts/{account.id}/move", data={"to_profile": str(OWNER_USER_ID)})
    assert response.status_code < 400
    now = client.get(f"{API}/receivables/INV-1013", headers=auth).json()
    assert now["status"] == "open" and now["updated_at"] > paid["updated_at"]
