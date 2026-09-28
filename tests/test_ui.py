"""Integration tests for responsive web routes and UI rendering."""

from fastapi.testclient import TestClient

from kash.main import app

client = TestClient(app)


def test_dashboard_screen() -> None:
    response = client.get("/")
    assert response.status_code == 200
    html = response.text

    # Assert total net worth and key stats match concept image
    assert "$12,482.36" in html
    assert "$4,250.00" in html
    assert "$2,987.32" in html
    assert "$1,012.68" in html
    assert "Good morning" in html
    assert "Alex" in html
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

    # Filtered search
    resp_search = client.get("/transactions?search=Amazon")
    assert resp_search.status_code == 200
    assert "Amazon" in resp_search.text


def test_more_and_secondary_screens() -> None:
    for route in ("/more", "/categories", "/rules", "/reports", "/settings"):
        response = client.get(route)
        assert response.status_code == 200, f"Route {route} failed with {response.status_code}"
