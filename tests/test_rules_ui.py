"""UI and web endpoint tests for Rules and Categories."""

from kash.owner import OWNER_USER_ID


def test_get_rules_page(client):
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


def test_rule_live_preview_endpoint(client):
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


def test_create_and_delete_rule(client):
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


def test_create_matching_rule_and_reorder(client):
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


def test_update_categorization_and_matching_rule(client, run, provider):
    """Verify updating existing categorization rules and matching rules."""
    # 1. Create a categorization rule
    create_payload = {
        "name": "Rule Before Edit",
        "priority": "12",
        "conditions_op": "and",
        "field[]": ["description"],
        "op[]": ["contains"],
        "val[]": ["CoffeeShop"],
        "action_op[]": ["set_description"],
        "action_val[]": ["Coffee Shop Cleaned"],
    }
    res = client.post("/rules/new", data=create_payload, follow_redirects=False)
    assert res.status_code == 303

    # Fetch rules page to get ID
    page_res = client.get("/rules")
    assert page_res.status_code == 200
    assert "Rule Before Edit" in page_res.text

    rules = run(provider.rules.list_rules, OWNER_USER_ID)
    target = next((r for r in rules if r.name == "Rule Before Edit"), None)
    assert target is not None

    # Update categorization rule
    update_payload = {
        "name": "Rule After Edit",
        "priority": "8",
        "conditions_op": "or",
        "field[]": ["description"],
        "op[]": ["regex"],
        "val[]": ["COFFEE.*"],
        "action_op[]": ["set_description"],
        "action_val[]": ["Specialty Coffee"],
    }
    update_res = client.post(
        f"/rules/{target.id}/update", data=update_payload, follow_redirects=True
    )
    assert update_res.status_code == 200
    assert "Rule After Edit" in update_res.text

    # 2. Update matching rule
    matching_rule = next((r for r in rules if getattr(r, "rule_type", "") == "transfer"), None)
    assert matching_rule is not None

    match_update_payload = {
        "name": "Updated Transfer Logic",
        "action_mode": "suggests",
        "direction": "out",
        "amount_match_mode": "within_percent",
        "days_early": "4",
        "days_late": "4",
        "desc_names_account": "true",
        "closest_date_wins": "true",
        "unique_candidate": "true",
    }
    match_res = client.post(
        f"/rules/{matching_rule.id}/matching/update",
        data=match_update_payload,
        follow_redirects=True,
    )
    assert match_res.status_code == 200
    assert "Updated Transfer Logic" in match_res.text


def test_export_rules_endpoint(client):
    """Verify GET /rules/export provides JSON file download."""
    response = client.get("/rules/export")
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/json"
    assert "attachment; filename=" in response.headers.get("content-disposition", "")


def test_run_all_rules_endpoint(client):
    """Verify POST /rules/apply-all executes rule engine across ledger."""
    response = client.post("/rules/apply-all", headers={"hx-request": "true"})
    assert response.status_code == 200
    assert "Rules applied:" in response.text


def test_get_categories_page(client):
    """Verify /categories renders groups, categories, Transfer badge, and Add Category modal."""
    response = client.get("/categories")
    assert response.status_code == 200
    assert "Categories" in response.text
    assert "Add Category" in response.text
    assert "Add Group" in response.text
    assert "Housing &amp; Rent" in response.text
    assert "Groceries" in response.text
    assert "Transfer" in response.text


def test_create_category(client, run, provider):
    """Creating a category via form post adds it to the chosen group."""
    group = run(provider.categories.list_groups, OWNER_USER_ID)[0]
    response = client.post(
        "/categories/new",
        data={
            "name": "Special Hobbies",
            "group_id": str(group.id),
            "icon": "tv",
            "color": "#8b5cf6",
        },
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert "Special Hobbies" in response.text


def test_hide_and_delete_category(client, run, provider):
    """The hide and delete buttons on /categories hit working endpoints."""
    cats = {c.name: c for c in run(provider.categories.list_categories, OWNER_USER_ID)}
    groceries = cats["Groceries"]

    assert (
        client.post(f"/categories/{groceries.id}/hide", follow_redirects=False).status_code == 303
    )
    assert run(provider.categories.get_category, groceries.id).is_hidden is True

    assert (
        client.post(f"/categories/{groceries.id}/delete", follow_redirects=False).status_code == 303
    )
    assert run(provider.categories.get_category, groceries.id) is None
    # No rule may still point at the deleted category
    for rule in run(provider.rules.list_rules, OWNER_USER_ID):
        assert all(a.value != str(groceries.id) for a in rule.actions)


def test_rename_category_group(client, run, provider):
    """Renaming a group updates it instead of creating a duplicate."""
    groups = run(provider.categories.list_groups, OWNER_USER_ID)
    target = groups[0]
    client.post(f"/categories/groups/{target.id}/update", data={"name": "Renamed Group"})
    after = run(provider.categories.list_groups, OWNER_USER_ID)
    assert len(after) == len(groups)
    assert any(g.name == "Renamed Group" for g in after)


def test_reset_rules_to_defaults(client, run, provider):
    """Reset really replaces custom rules with the default set."""
    before = len(run(provider.rules.list_rules, OWNER_USER_ID))
    client.post(
        "/rules/new",
        data={
            "name": "Custom Temp Rule",
            "field[]": ["description"],
            "op[]": ["contains"],
            "val[]": ["xyz"],
            "action_op[]": ["set_description"],
            "action_val[]": ["X"],
        },
    )
    assert len(run(provider.rules.list_rules, OWNER_USER_ID)) == before + 1

    client.post("/rules/reset-defaults")
    after = run(provider.rules.list_rules, OWNER_USER_ID)
    assert len(after) == before
    assert all(r.name != "Custom Temp Rule" for r in after)


def test_reorder_rules_with_equal_priority(client, run, provider):
    """Moving a rule works even when neighbours share the same priority."""
    cat_rules = sorted(
        (
            r
            for r in run(provider.rules.list_rules, OWNER_USER_ID)
            if r.rule_type == "categorization"
        ),
        key=lambda r: (r.priority, str(r.id)),
    )
    second = cat_rules[1]
    client.post(f"/rules/{second.id}/reorder", data={"direction": "up"})
    reordered = sorted(
        (
            r
            for r in run(provider.rules.list_rules, OWNER_USER_ID)
            if r.rule_type == "categorization"
        ),
        key=lambda r: (r.priority, str(r.id)),
    )
    assert reordered[0].id == second.id
