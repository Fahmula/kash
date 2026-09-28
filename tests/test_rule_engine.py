"""Unit tests for the Rule Evaluation & Execution Engine."""

import uuid
from datetime import date
from decimal import Decimal

import pytest

from kash.domain.models import (
    Category,
    Rule,
    RuleAction,
    RuleCondition,
    Transaction,
    TransactionType,
)
from kash.services.rules import (
    apply_rules_to_transaction,
    compile_rule_regex,
    evaluate_conditions,
    match_condition,
    normalize_text,
    preview_rule,
    strip_accents,
)

USER_ID = uuid.uuid4()
ACC_ID = uuid.uuid4()


def test_strip_accents_and_normalize():
    """Verify diacritics removal and case-insensitive normalization."""
    assert strip_accents("Mercado Livre") == "Mercado Livre"
    assert strip_accents("MERCADO LÍVRE") == "MERCADO LIVRE"
    assert strip_accents("CAFÉ RÉUNION") == "CAFE REUNION"
    assert normalize_text("Crédit Agricole") == "CREDIT AGRICOLE"


def test_compile_rule_regex():
    """Verify regex safety policy."""
    # Valid regex
    p = compile_rule_regex(r"uber|lyft")
    assert p.search("UBER TRIP") is not None
    assert p.search("lyft ride") is not None

    # Invalid regex syntax
    with pytest.raises(ValueError, match="Invalid regular expression"):
        compile_rule_regex(r"[unclosed")

    # Empty pattern or pattern matching empty string
    with pytest.raises(ValueError, match="cannot be empty"):
        compile_rule_regex("")

    with pytest.raises(ValueError, match="must not match an empty string"):
        compile_rule_regex(".*")

    with pytest.raises(ValueError, match="must not match an empty string"):
        compile_rule_regex("a?")


def test_match_condition_string_operators():
    """Verify string condition operators with case and accent insensitivity."""
    tx = Transaction(
        user_id=USER_ID,
        account_id=ACC_ID,
        date=date(2026, 4, 1),
        amount=Decimal("-45.00"),
        type=TransactionType.DEBIT,
        original_description="PAG*PADARIA DO JOÃO",
        clean_description="Padaria do João",
    )

    # Contains (with and without accent)
    assert (
        match_condition({"field": "description", "op": "contains", "value": "padaria"}, tx) is True
    )
    assert match_condition({"field": "description", "op": "contains", "value": "JOAO"}, tx) is True
    assert (
        match_condition({"field": "description", "op": "contains", "value": "starbucks"}, tx)
        is False
    )

    # Not contains
    assert (
        match_condition({"field": "description", "op": "not_contains", "value": "starbucks"}, tx)
        is True
    )
    assert (
        match_condition({"field": "description", "op": "not_contains", "value": "joao"}, tx)
        is False
    )

    # Starts with
    assert (
        match_condition({"field": "description", "op": "starts_with", "value": "PADARIA"}, tx)
        is True
    )
    assert (
        match_condition({"field": "description", "op": "starts_with", "value": "JOAO"}, tx) is False
    )

    # Ends with
    assert match_condition({"field": "description", "op": "ends_with", "value": "JOAO"}, tx) is True

    # Regex
    assert (
        match_condition({"field": "description", "op": "regex", "value": r"padaria|mercado"}, tx)
        is True
    )


def test_match_condition_numeric_and_date():
    """Verify numeric amount and date comparison operators."""
    tx = Transaction(
        user_id=USER_ID,
        account_id=ACC_ID,
        date=date(2026, 4, 15),
        amount=Decimal("-120.50"),
        type=TransactionType.DEBIT,
        original_description="Electricity Bill",
        clean_description="Electric",
    )

    # Amount comparisons
    assert match_condition({"field": "amount", "op": "lt", "value": "-100"}, tx) is True
    assert match_condition({"field": "amount", "op": "gt", "value": "-200"}, tx) is True
    assert match_condition({"field": "amount", "op": "gt", "value": "0"}, tx) is False

    # Date comparisons
    assert match_condition({"field": "date", "op": "gte", "value": "2026-04-01"}, tx) is True
    assert match_condition({"field": "date", "op": "lt", "value": "2026-04-10"}, tx) is False


def test_empty_condition_value_safety():
    """Verify that empty, None, or whitespace-only condition values safely return False."""
    tx = Transaction(
        user_id=USER_ID,
        account_id=ACC_ID,
        date=date(2026, 4, 1),
        amount=Decimal("-50.00"),
        type=TransactionType.DEBIT,
        original_description="Coffee Shop",
        clean_description="Coffee",
    )

    assert match_condition({"field": "description", "op": "contains", "value": ""}, tx) is False
    assert match_condition({"field": "description", "op": "contains", "value": "   "}, tx) is False
    assert match_condition({"field": "description", "op": "contains", "value": None}, tx) is False


def test_nested_condition_groups():
    """Verify composite boolean rules mixing root AND with nested OR."""
    tx_uber = Transaction(
        user_id=USER_ID,
        account_id=ACC_ID,
        date=date(2026, 4, 1),
        amount=Decimal("-25.00"),
        type=TransactionType.DEBIT,
        original_description="UBER *TRIP 123",
        clean_description="Uber Trip",
    )
    tx_uber_refund = Transaction(
        user_id=USER_ID,
        account_id=ACC_ID,
        date=date(2026, 4, 2),
        amount=Decimal("25.00"),
        type=TransactionType.CREDIT,
        original_description="UBER *REFUND",
        clean_description="Uber Refund",
    )

    # Rule: type == debit AND (description contains UBER OR description contains LYFT)
    conditions = [
        {"field": "type", "op": "equals", "value": "debit"},
        {
            "op": "or",
            "conditions": [
                {"field": "description", "op": "contains", "value": "UBER"},
                {"field": "description", "op": "contains", "value": "LYFT"},
            ],
        },
    ]

    assert evaluate_conditions("and", conditions, tx_uber) is True
    assert evaluate_conditions("and", conditions, tx_uber_refund) is False  # Fails debit condition


def test_apply_rule_actions():
    """Verify action execution: categorization, clean description, merchant, notes, ignore."""
    cat_rideshare = uuid.uuid4()
    cat_other = uuid.uuid4()

    tx = Transaction(
        user_id=USER_ID,
        account_id=ACC_ID,
        date=date(2026, 4, 1),
        amount=Decimal("-32.10"),
        type=TransactionType.DEBIT,
        original_description="UBER *TRIP 987 SF",
        clean_description="UBER *TRIP 987 SF",
    )

    rule1 = Rule(
        user_id=USER_ID,
        name="Uber Rideshare",
        priority=10,
        conditions=[RuleCondition(field="description", op="starts_with", value="UBER")],
        actions=[
            RuleAction(op="set_category", value=str(cat_rideshare)),
            RuleAction(op="set_description", value="Uber"),
            RuleAction(op="set_merchant", value="Uber Technologies"),
            RuleAction(op="append_notes", value="#travel #commute"),
        ],
    )

    # Lower priority rule attempting to set category
    rule2 = Rule(
        user_id=USER_ID,
        name="General Travel",
        priority=20,
        conditions=[RuleCondition(field="description", op="contains", value="Uber")],
        actions=[
            RuleAction(op="set_category", value=str(cat_other)),
            RuleAction(op="append_notes", value="#travel #expense"),  # #travel is duplicate
        ],
    )

    apply_rules_to_transaction([rule1, rule2], tx)

    # First rule set category; second rule was blocked from overwriting it
    assert tx.category_id == cat_rideshare
    assert tx.clean_description == "Uber"
    assert tx.original_description == "UBER *TRIP 987 SF"
    assert tx.merchant_name == "Uber Technologies"
    # Notes merged without duplicate #travel
    assert "#travel" in tx.notes
    assert "#commute" in tx.notes
    assert "#expense" in tx.notes
    assert tx.notes.count("#travel") == 1


def test_rule_preview():
    """Verify candidate rule preview against transactions."""
    cat_food = Category(
        id=uuid.uuid4(),
        user_id=USER_ID,
        name="Food",
        icon="utensils",
        color="#f97316",
    )
    t1 = Transaction(
        user_id=USER_ID,
        account_id=ACC_ID,
        date=date(2026, 4, 1),
        amount=Decimal("-15.00"),
        type=TransactionType.DEBIT,
        original_description="CHIPOTLE 123",
        clean_description="CHIPOTLE 123",
    )
    t2 = Transaction(
        user_id=USER_ID,
        account_id=ACC_ID,
        date=date(2026, 4, 2),
        amount=Decimal("-40.00"),
        type=TransactionType.DEBIT,
        original_description="SHELL OIL",
        clean_description="SHELL OIL",
    )

    res = preview_rule(
        transactions=[t1, t2],
        categories=[cat_food],
        conditions_op="or",
        conditions=[{"field": "description", "op": "contains", "value": "CHIPOTLE"}],
        actions=[
            {"op": "set_category", "value": str(cat_food.id)},
            {"op": "set_description", "value": "Chipotle Mexican Grill"},
        ],
        is_active=True,
        apply_to_existing=True,
    )

    assert res.matched_count == 1
    assert res.changed_count == 1
    assert len(res.items) == 1
    item = res.items[0]
    assert item.transaction_id == t1.id
    assert item.new_description == "Chipotle Mexican Grill"
    assert item.new_category_name == "Food"
    assert item.will_change is True
