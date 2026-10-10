"""How categorization rules read on the Rules page (describe_conditions, the rule cards)."""

from html import escape
from uuid import UUID, uuid4

from kash.domain.models import Rule, RuleAction, RuleCondition
from kash.owner import OWNER_USER_ID
from kash.services.rules.matching import describe_conditions, regex_alternatives


def _rule(op: str, *conditions, actions=()) -> Rule:
    return Rule(
        user_id=uuid4(),
        name="Test",
        conditions_op=op,
        conditions=list(conditions),
        actions=list(actions),
    )


def test_a_regex_is_split_into_its_top_level_alternatives() -> None:
    assert regex_alternatives(r"AMAZON|WAL-MART|BOSS / MONEY") == [
        "AMAZON",
        "WAL-MART",
        "BOSS / MONEY",
    ]
    # not inside groups or [...] classes, not escaped
    assert regex_alternatives(r"a(b|c)|[x|y]z|\|esc") == ["a(b|c)", "[x|y]z", r"\|esc"]
    assert regex_alternatives("SINGLE") == ["SINGLE"]


def test_or_conditions_of_the_same_kind_are_one_line() -> None:
    rule = _rule(
        "or",
        RuleCondition(field="description", op="regex", value="AMAZON|TARGET"),
        RuleCondition(field="description", op="regex", value="WALMART"),
        RuleCondition(field="merchant", op="contains", value="COSTCO"),
    )
    lines = describe_conditions(rule)
    assert [(line.label, line.values) for line in lines] == [
        ("Description matches any of", ["AMAZON", "TARGET", "WALMART"]),
        ("Merchant contains", ["COSTCO"]),
    ]


def test_and_conditions_stay_separate_and_name_their_field() -> None:
    rule = _rule(
        "and",
        RuleCondition(field="merchant", op="contains", value="COSTCO"),
        RuleCondition(field="amount", op="lt", value="-150"),
    )
    assert [line.label for line in describe_conditions(rule)] == [
        "Merchant contains",
        "Amount is under",
    ]


def test_a_group_of_conditions_is_one_line_of_sentences() -> None:
    rule = _rule(
        "or",
        {
            "op": "and",
            "conditions": [
                {"field": "description", "op": "starts_with", "value": "SQ *"},
                {"field": "amount", "op": "gt", "value": "-15"},
            ],
        },
        {"field": "description", "op": "contains", "value": "Corner Coffee"},
    )
    group, plain = describe_conditions(rule)
    assert group.plain and group.label == "All of"
    assert group.values == ["Description starts with “SQ *”", "Amount is over “-15”"]
    assert (plain.label, plain.values) == ("Description contains", ["Corner Coffee"])


def test_rule_cards_show_chips_hidden_categories_and_deleted_ones(client, run, provider) -> None:
    categories = run(provider.categories.list_categories, OWNER_USER_ID)
    hidden = categories[0]
    hidden.is_hidden = True
    run(provider.categories.update_category, hidden)
    run(
        provider.rules.create_rule,
        Rule(
            user_id=OWNER_USER_ID,
            name="Hidden target",
            conditions_op="or",
            conditions=[RuleCondition(field="description", op="regex", value="ZZTOP|ZZBOTTOM")],
            actions=[RuleAction(op="set_category", value=str(hidden.id))],
        ),
    )
    run(
        provider.rules.create_rule,
        Rule(
            user_id=OWNER_USER_ID,
            name="Gone target",
            conditions=[RuleCondition(field="merchant", op="equals", value="GONE")],
            actions=[RuleAction(op="set_category", value=str(UUID(int=7)))],
        ),
    )
    html = client.get("/rules?q=target").text
    assert ">ZZTOP</code>" in html and ">ZZBOTTOM</code>" in html
    assert "Description matches any of" in html and "Merchant is" in html
    assert f"<span>{escape(hidden.name)}</span>" in html  # hidden, but still its name
    assert "Category deleted" in html
