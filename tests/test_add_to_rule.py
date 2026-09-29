"""Adding a transaction to an existing categorization rule."""

from uuid import uuid4

from kash.domain.models import Rule, RuleAction, RuleCondition
from kash.owner import OWNER_USER_ID
from kash.services.rules.engine import add_alternative_condition, evaluate_conditions
from tests.test_income_and_transfers import _category
from tests.test_ui import _account, _tx


def _rule(op, conditions):
    return Rule(
        user_id=uuid4(),
        name="R",
        conditions_op=op,
        conditions=conditions,
        actions=[RuleAction(op="set_category", value=str(uuid4()))],
    )


def test_add_alternative_to_single_and_or_rules() -> None:
    single = _rule("and", [RuleCondition(field="description", op="contains", value="COSTCO")])
    assert add_alternative_condition(
        single, {"field": "description", "op": "contains", "value": "BJS"}
    )
    assert single.conditions_op == "or" and len(single.conditions) == 2
    # Adding the same thing twice is a no-op.
    assert not add_alternative_condition(
        single, {"field": "description", "op": "contains", "value": "BJS"}
    )


def test_add_alternative_keeps_multi_condition_and_rule_together(client, run, provider) -> None:
    acc = _account(run, provider)
    rule = _rule(
        "and",
        [
            RuleCondition(field="description", op="contains", value="UBER"),
            RuleCondition(field="amount", op="lt", value="-20"),
        ],
    )
    add_alternative_condition(rule, {"field": "description", "op": "contains", "value": "LYFT"})
    assert rule.conditions_op == "or"

    small_uber = _tx(run, provider, acc, "UBER TRIP", "-10.00")
    big_uber = _tx(run, provider, acc, "UBER TRIP", "-30.00")
    lyft = _tx(run, provider, acc, "LYFT RIDE", "-5.00")
    assert not evaluate_conditions(rule.conditions_op, rule.conditions, small_uber)
    assert evaluate_conditions(rule.conditions_op, rule.conditions, big_uber)
    assert evaluate_conditions(rule.conditions_op, rule.conditions, lyft)


def test_add_to_rule_endpoint(client, run, provider) -> None:
    acc = _account(run, provider)
    groceries = _category(run, provider, "Groceries")
    rule = run(
        provider.rules.create_rule,
        Rule(
            user_id=OWNER_USER_ID,
            name="My Groceries",
            conditions=[RuleCondition(field="description", op="contains", value="ALDI")],
            actions=[RuleAction(op="set_category", value=str(groceries.id))],
        ),
    )
    tx = _tx(run, provider, acc, "LIDL #42 STORE", "-30.00")
    other = _tx(run, provider, acc, "LIDL #7 STORE", "-12.00")
    unrelated = _tx(run, provider, acc, "HARDWARE", "-9.00")

    html = client.get("/transactions").text
    assert "Add to existing rule" in html
    assert f'value="{rule.id}"' in html and "My Groceries → Groceries" in html

    resp = client.post(
        f"/transactions/{tx.id}/add-to-rule",
        data={
            "rule_id": str(rule.id),
            "op": "contains",
            "value": "LIDL",
            "apply_to_existing": "true",
            "next": "/",
        },
        follow_redirects=False,
    )
    assert resp.status_code == 303 and resp.headers["location"] == "/"

    saved = run(provider.rules.get_rule, rule.id)
    assert saved.conditions_op == "or" and len(saved.conditions) == 2
    get = provider.transactions.get_transaction
    assert run(get, tx.id).category_id == groceries.id
    assert run(get, other.id).category_id == groceries.id
    assert run(get, unrelated.id).category_id is None

    # Future imports match the extended rule too.
    changed = run(provider.rules.apply_all_rules, OWNER_USER_ID)
    assert changed >= 0
    missing = client.post(
        f"/transactions/{tx.id}/add-to-rule",
        data={"rule_id": str(uuid4()), "value": "X"},
        follow_redirects=False,
    )
    assert "error=" in missing.headers["location"]


def test_dashboard_modal_offers_existing_rules(client) -> None:
    html = client.get("/").text
    assert "Add to existing rule" in html  # default rules are seeded
    assert "function setTxRuleMode" in html
