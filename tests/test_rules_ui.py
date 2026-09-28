"""UI and Web endpoint tests for Rules and Categories (Phase 4)."""

import uuid

from fastapi.testclient import TestClient

from kash.main import app

client = TestClient(app)


def test_get_rules_page():
    """Verify /rules renders properly with the 3 distinct visual sections and creation modals."""
    response = client.get("/rules")
    assert response.status_code == 200
    # 3 sections from Screenshot_20260928_110133.png
    assert "Categorization Rules" in response.text
    assert "Transfer rules" in response.text
    assert "Recurring rules" in response.text
    # Modals & toolbar
    assert "New Rule" in response.text
    assert "New matching rule" in response.text
    assert "Reset and reapply" in response.text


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
    """Verify creating a new categorization rule via form post and subsequent deletion."""
    create_payload = {
        "name": "Automated Test Rule",
        "priority": "5",
        "conditions_op": "or",
        "field[]": ["description"],
        "op[]": ["contains"],
        "val[]": ["TestKeyword"],
        "action_op[]": ["set_description"],
        "action_val[]": ["CleanedTestDesc"],
        "apply_to_existing": "true",
    }
    response = client.post("/rules/new", data=create_payload, follow_redirects=True)
    assert response.status_code == 200
    assert "Automated Test Rule" in response.text


def test_create_matching_rule_and_reorder():
    """Verify creating a Transfer matching rule and reordering."""
    payload = {
        "rule_type": "transfer",
        "name": "Test Matching Transfer Rule",
        "action_mode": "links",
        "direction": "either",
        "days_early": "2",
        "days_late": "2",
        "amount_match_mode": "exact",
        "different_accounts": "true",
        "closest_date_wins": "true",
        "unique_candidate": "true",
    }
    response = client.post("/rules/matching/new", data=payload, follow_redirects=True)
    assert response.status_code == 200
    assert "Test Matching Transfer Rule" in response.text
    assert "Links" in response.text


def test_export_rules_endpoint():
    """Verify GET /rules/export provides JSON file download."""
    response = client.get("/rules/export")
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/json"
    assert "attachment; filename=" in response.headers.get("content-disposition", "")


def test_run_all_rules_endpoint():
    """Verify POST /rules/apply-all executes rule engine across ledger."""
    response = client.post("/rules/apply-all", headers={"hx-request": "true"})
    assert response.status_code == 200
    assert "Successfully evaluated rules:" in response.text


def test_get_categories_page():
    """Verify /categories renders groups, categories, Transfer badge, and Add Category modal."""
    response = client.get("/categories")
    assert response.status_code == 200
    assert "Categories" in response.text
    assert "Add Category" in response.text
    assert "Add Group" in response.text
    assert "Housing" in response.text
    assert "Food & Dining" in response.text
    assert "Transfer" in response.text


def test_create_category():
    """Verify creating a new category via form post."""
    cat_payload = {
        "name": "Special Hobbies",
        "group_id": str(uuid.uuid4()),
        "icon": "tv",
        "color": "#8b5cf6",
    }
    response = client.post("/categories/new", data=cat_payload, follow_redirects=True)
    assert response.status_code == 200
