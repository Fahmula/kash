"""Unit tests for the Rule Evaluation & Execution Engine."""

import uuid
from datetime import date
from decimal import Decimal

import pytest

from kash.domain.models import (
    Account,
    AccountType,
    Bill,
    BillFrequency,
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
    evaluate_recurring_rules,
    evaluate_transfer_rules,
    generate_rule_criteria_summary,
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


def test_transfer_matching_rule_evaluation():
    """Verify evaluation of transfer rules linking debit and credit legs."""
    acc_checking = Account(
        id=uuid.uuid4(),
        user_id=USER_ID,
        name="Chase Checking",
        account_type=AccountType.CHECKING,
    )
    acc_savings = Account(
        id=uuid.uuid4(),
        user_id=USER_ID,
        name="Chase Savings",
        account_type=AccountType.SAVINGS,
    )
    accounts_by_id = {acc_checking.id: acc_checking, acc_savings.id: acc_savings}

    tx_debit = Transaction(
        id=uuid.uuid4(),
        user_id=USER_ID,
        account_id=acc_checking.id,
        date=date(2026, 4, 10),
        amount=Decimal("-500.00"),
        type=TransactionType.DEBIT,
        original_description="Online Transfer to Savings",
        clean_description="Online Transfer to Savings",
    )
    tx_credit = Transaction(
        id=uuid.uuid4(),
        user_id=USER_ID,
        account_id=acc_savings.id,
        date=date(2026, 4, 11),
        amount=Decimal("500.00"),
        type=TransactionType.CREDIT,
        original_description="Deposit from Checking",
        clean_description="Deposit from Checking",
    )

    transfer_rule = Rule(
        user_id=USER_ID,
        name="Exact amount, nearby date",
        priority=1,
        is_active=True,
        rule_type="transfer",
        action_mode="links",
        config={
            "different_accounts": True,
            "amount_match_mode": "exact",
            "days_early": 2,
            "days_late": 2,
            "closest_date_wins": True,
            "unique_candidate": True,
        },
    )

    matches = evaluate_transfer_rules(
        rules=[transfer_rule],
        transactions=[tx_debit, tx_credit],
        accounts_by_id=accounts_by_id,
    )

    assert len(matches) == 1
    m = matches[0]
    assert m.rule_name == "Exact amount, nearby date"
    assert m.action_mode == "links"
    assert m.tx_out.id == tx_debit.id
    assert m.tx_in.id == tx_credit.id
    assert "Exact amount match" in m.reasons


def test_recurring_matching_rule_evaluation():
    """Verify evaluation of recurring rules linking expected bills with transactions."""
    acc_checking = Account(
        id=uuid.uuid4(),
        user_id=USER_ID,
        name="Chase Checking",
        account_type=AccountType.CHECKING,
    )
    bill = Bill(
        id=uuid.uuid4(),
        user_id=USER_ID,
        account_id=acc_checking.id,
        name="Netflix",
        merchant_name="Netflix",
        expected_amount=Decimal("15.99"),
        frequency=BillFrequency.MONTHLY,
        next_due_date=date(2026, 4, 15),
    )

    tx = Transaction(
        id=uuid.uuid4(),
        user_id=USER_ID,
        account_id=acc_checking.id,
        date=date(2026, 4, 16),
        amount=Decimal("-15.99"),
        type=TransactionType.DEBIT,
        original_description="NETFLIX.COM PAYMENT",
        clean_description="Netflix",
    )

    rec_rule = Rule(
        user_id=USER_ID,
        name="Same account, exact amount",
        priority=1,
        is_active=True,
        rule_type="recurring",
        action_mode="links",
        config={
            "same_account": True,
            "amount_match_mode": "exact",
            "days_early": 3,
            "days_late": 5,
            "description_similarity": 0.60,
        },
    )

    matches = evaluate_recurring_rules(
        rules=[rec_rule],
        transactions=[tx],
        bills=[bill],
    )

    assert len(matches) == 1
    m = matches[0]
    assert m.rule_name == "Same account, exact amount"
    assert m.transaction.id == tx.id
    assert m.bill.id == bill.id


def test_generate_rule_criteria_summary():
    """Verify human-readable bullet generation for transfer and recurring rules."""
    transfer_rule = Rule(
        user_id=USER_ID,
        name="Transfer Rule",
        rule_type="transfer",
        config={
            "different_accounts": True,
            "amount_match_mode": "exact",
            "days_early": 2,
            "days_late": 2,
            "closest_date_wins": True,
            "unique_candidate": True,
        },
    )
    bullets = generate_rule_criteria_summary(transfer_rule)
    assert "two different accounts" in bullets
    assert "the amount matches exactly" in bullets
    assert "up to 2 days early, 2 days late" in bullets
    assert "the closest date wins" in bullets
    assert "only one candidate fits" in bullets


def test_regex_rejects_catastrophic_backtracking_patterns():
    """Nested quantifiers like (a+)+ can hang Python's regex engine, so they are refused."""
    for pattern in (r"(a+)+$", r"(\w*)*x", r"(.+)+"):
        with pytest.raises(ValueError, match="nested quantifiers"):
            compile_rule_regex(pattern)
    # Ordinary alternation groups are fine
    assert compile_rule_regex(r"(uber|lyft)+ trip").search("UBER TRIP")


def test_numeric_condition_with_non_numeric_value_never_matches():
    tx = Transaction(
        user_id=USER_ID,
        account_id=ACC_ID,
        date=date(2026, 4, 1),
        amount=Decimal("-5.00"),
        type=TransactionType.DEBIT,
        original_description="Snack",
        clean_description="Snack",
    )
    # Previously "abc" silently became 0, so "-5 < abc" was True.
    assert match_condition({"field": "amount", "op": "lt", "value": "abc"}, tx) is False


def test_rule_matches_original_description_after_rename():
    """A rule written for the raw bank text still applies after the display name changes."""
    cat_id = uuid.uuid4()
    tx = Transaction(
        user_id=USER_ID,
        account_id=ACC_ID,
        date=date(2026, 4, 1),
        amount=Decimal("-9.99"),
        type=TransactionType.DEBIT,
        original_description="SQ *BLUE BOTTLE 1234",
        clean_description="Blue Bottle",
    )
    rule = Rule(
        user_id=USER_ID,
        name="Coffee",
        conditions=[RuleCondition(field="description", op="starts_with", value="SQ *")],
        actions=[RuleAction(op="set_category", value=str(cat_id))],
    )
    matched = apply_rules_to_transaction([rule], tx)
    assert matched == [rule]
    assert tx.category_id == cat_id
    assert tx.clean_description == "Blue Bottle"
