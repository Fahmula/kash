import pytest
from fastapi.testclient import TestClient

from kash.main import app
from kash.services import DEMO_USER_ID
from kash.web.router import get_data_provider

client = TestClient(app)


@pytest.fixture(autouse=True)
def reset_provider():
    get_data_provider.cache_clear()
    yield
    get_data_provider.cache_clear()


def test_dashboard_screen() -> None:
    response = client.get("/")
    assert response.status_code == 200
    html = response.text

    # Assert total net worth and key stats match concept image
    assert "$12,482.36" in html
    assert "$4,250.00" in html
    assert "$2,987.32" in html
    assert "$1,012.68" in html
    assert html.count("Good morning") == 1
    assert "Alex" in html
    assert "kash-hero-card" in html
    assert "Monthly Surplus" in html
    assert "Whole Foods" in html
    assert "Recent Transactions" in html


def test_accounts_screen() -> None:
    response = client.get("/accounts")
    assert response.status_code == 200
    html = response.text

    assert "Chase Checking" in html
    assert "4321" in html
    assert "Chase Savings" in html
    assert "8765" in html
    assert "Chase Credit Card" in html
    assert "$12,482.36" in html


def test_bills_screen_and_detection_banner() -> None:
    response = client.get("/bills")
    assert response.status_code == 200
    html = response.text

    assert "Upcoming Bills" in html
    assert "Rent" in html
    assert "Electricity" in html
    assert "Netflix" in html
    assert "Spotify" in html
    # Flagship detection banner check
    assert "We detected" in html
    assert "new recurring bills" in html


def test_bill_candidate_actions() -> None:
    candidate_id = "00000000-0000-0000-0000-000000000001"  # Dummy or real

    # Dismiss endpoint
    resp = client.post(f"/bills/candidates/{candidate_id}/dismiss")
    assert resp.status_code == 200

    # Accept endpoint
    resp = client.post(f"/bills/candidates/{candidate_id}/accept")
    assert resp.status_code == 200
    assert "Bill accepted" in resp.text


def test_budget_screen() -> None:
    response = client.get("/budget")
    assert response.status_code == 200
    html = response.text

    assert "April 2025" in html
    assert "67%" in html
    assert "$1,012.68" in html
    assert "Housing" in html
    assert "Food &amp; Dining" in html
    assert "Transportation" in html


def test_transactions_screen_and_search() -> None:
    response = client.get("/transactions")
    assert response.status_code == 200
    html = response.text
    assert "Transactions" in html
    assert "Whole Foods" in html

    # Filtered search full page
    resp_search = client.get("/transactions?search=Amazon")
    assert resp_search.status_code == 200
    assert "Amazon" in resp_search.text

    # HTMX partial search
    resp_htmx = client.get("/transactions?search=Amazon", headers={"HX-Request": "true"})
    assert resp_htmx.status_code == 200
    assert 'id="tx-table-container"' in resp_htmx.text
    assert "Amazon" in resp_htmx.text
    # Should be partial fragment, not containing base HTML shell
    assert "<!DOCTYPE html>" not in resp_htmx.text


def test_create_transaction_post() -> None:
    # First get an account and category from demo provider
    import asyncio

    from kash.web.router import get_data_provider

    provider = get_data_provider()
    accs = asyncio.run(provider.accounts.list_accounts(DEMO_USER_ID))
    cats = asyncio.run(provider.categories.list_categories(DEMO_USER_ID))

    payload = {
        "date": "2025-04-15",
        "description": "Phone Test Coffee",
        "amount": "-6.75",
        "account_id": str(accs[0].id),
        "category_id": str(cats[0].id),
    }

    # HTMX post returns partial table
    resp = client.post("/transactions/new", data=payload, headers={"HX-Request": "true"})
    assert resp.status_code == 200
    assert "Phone Test Coffee" in resp.text
    assert "-$6.75" in resp.text


def test_create_account_post() -> None:
    payload = {
        "name": "Phone Test Savings",
        "account_type": "savings",
        "starting_balance": "5000.00",
    }
    resp = client.post("/accounts/new", data=payload, follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"] == "/accounts"


def test_create_bill_post() -> None:
    payload = {
        "name": "Gym Membership",
        "expected_amount": "49.99",
        "frequency": "monthly",
    }
    resp = client.post("/bills/new", data=payload, follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"] == "/bills"


def test_set_budget_post() -> None:
    import asyncio

    from kash.web.router import get_data_provider

    provider = get_data_provider()
    cats = asyncio.run(provider.categories.list_categories(DEMO_USER_ID))

    payload = {
        "category_id": str(cats[0].id),
        "amount": "1500.00",
    }
    resp = client.post("/budget/set", data=payload, follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"] == "/budget"


def test_goals_screen_and_creation() -> None:
    # GET /goals
    resp = client.get("/goals")
    assert resp.status_code == 200
    assert "Goals" in resp.text
    assert "Emergency Fund" in resp.text
    assert "Vacation to Japan" in resp.text

    # POST /goals/new
    payload = {
        "name": "House Downpayment",
        "target_amount": "50000.00",
        "current_amount": "12000.00",
        "target_date": "2027-06-30",
        "notes": "First home purchase fund",
    }
    resp_post = client.post("/goals/new", data=payload, follow_redirects=False)
    assert resp_post.status_code == 303
    assert resp_post.headers["location"] == "/goals"


def test_more_and_secondary_screens() -> None:
    for route in ("/more", "/goals", "/categories", "/rules", "/reports", "/settings"):
        response = client.get(route)
        assert response.status_code == 200, f"Route {route} failed with {response.status_code}"
