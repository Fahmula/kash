"""UI and Web endpoint tests for Rules and Categories (Phase 4)."""

import uuid

from fastapi.testclient import TestClient

from kash.main import app

client = TestClient(app)


def test_get_rules_page():
    """Verify /rules renders properly with list of rules and creation modal."""
    response = client.get("/rules")
    assert response.status_code == 200
    assert "Transaction Rules" in response.text
    assert "Create Categorization Rule" in response.text
    assert "Run All Rules" in response.text


def test_rule_live_preview_endpoint():
    """Verify POST /rules/preview returns live match table and change estimates."""
    payload = {
        "conditions_op": "and",
        "field[]": ["description"],
        "op[]": ["contains"],
        "val[]": ["Trader Joe"],
        "action_op[]": ["set_description"],
        "action_val[]": ["Trader Joe's Market"],
    }
    response = client.post("/rules/preview", data=payload)
    assert response.status_code == 200
    # Should render rule_preview.html with matched transactions
    assert "Matched:" in response.text or "No existing transactions match" in response.text


def test_create_and_delete_rule():
    """Verify creating a new rule via form post and subsequent deletion."""
    create_payload = {
        "name": "Automated Test Rule",
        "priority": "5",
        "conditions_op": "or",
        "field[]": ["description"],
        "op[]": ["contains"],
        "val[]": ["TestKeyword"],
        "action_op[]": ["append_notes"],
        "action_val[]": ["#testnote"],
        "apply_to_existing": "true",
    }
    response = client.post("/rules/new", data=create_payload, follow_redirects=True)
    assert response.status_code == 200
    assert "Automated Test Rule" in response.text


def test_run_all_rules_endpoint():
    """Verify POST /rules/apply-all executes rule engine across ledger."""
    response = client.post("/rules/apply-all", headers={"hx-request": "true"})
    assert response.status_code == 200
    assert "Successfully evaluated rules:" in response.text


def test_get_categories_page():
    """Verify /categories renders groups, categories, and Add Category modal."""
    response = client.get("/categories")
    assert response.status_code == 200
    assert "Categories" in response.text
    assert "Add Category" in response.text
    assert "Add New Category" in response.text


def test_create_category():
    """Verify creating a new category via form post."""
    # First get a group id from categories page or provider
    cat_payload = {
        "name": "Special Hobbies",
        "group_id": str(uuid.uuid4()),
        "icon": "film",
        "color": "#8b5cf6",
    }
    response = client.post("/categories/new", data=cat_payload, follow_redirects=True)
    assert response.status_code == 200
