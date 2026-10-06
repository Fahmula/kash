"""Rule proposals learned from AI categorizations (services/ai/rule_proposals.py)."""

from kash.owner import OWNER_USER_ID
from kash.services.ai import categorize, rule_proposals
from kash.services.rules.engine import rule_category_id
from tests.test_ai_categorize import FakeClient, _categories, _enable_ai
from tests.test_ui import _account, _tx


def _zippy(run, provider, acc, n=3, **extra):
    stores = [("#99821 NEW HAVEN CT", "Zippy Fuel #99821 New Haven"),
              ("#10442 MILFORD CT", "Zippy Fuel #10442 Milford"),
              ("#77 BRIDGEPORT CT", "Zippy Fuel")]  # fmt: skip
    return [
        _tx(
            run,
            provider,
            acc,
            f"POINT OF SALE WITHDRAWAL ZIPPY FUEL {where}",
            "-45",
            merchant_name=merchant,
            **extra,
        )  # fmt: skip
        for where, merchant in (stores * 3)[:n]
    ]


def _transport_rule(run, provider):
    cats = _categories(run, provider)
    return next(
        r
        for r in run(provider.rules.list_rules, OWNER_USER_ID, "categorization")
        if rule_category_id(r) == str(cats["Transport"].id)
    )


def _answer_all(name, confidence=0.95):
    from tests.test_ai_categorize import _code

    return lambda p: [
        {"id": i["id"], "category": _code(p, name), "confidence": confidence} for i in p["items"]
    ]


def test_proposes_adding_a_merchant_condition_to_the_existing_rule(client, run, provider) -> None:
    acc = _account(run, provider)
    _zippy(run, provider, acc)
    run(categorize.run, provider, OWNER_USER_ID, FakeClient(_answer_all("Transport")))
    rule = _transport_rule(run, provider)

    [p] = run(rule_proposals.find_proposals, provider, OWNER_USER_ID)
    assert p.kind == "add_condition" and p.rule.id == rule.id
    # The merchant words all three share, not the raw text with store numbers and cities.
    assert p.condition == {"field": "merchant", "op": "contains", "value": "ZIPPY FUEL"}
    assert len(p.evidence) == 3 and "3 transactions" in p.reason
    assert p.as_dict()["type"] == "add_condition" and p.as_dict()["rule_id"] == str(rule.id)


def test_approving_extends_the_rule_and_keeps_user_conditions(client, run, provider) -> None:
    acc = _account(run, provider)
    _zippy(run, provider, acc)
    run(categorize.run, provider, OWNER_USER_ID, FakeClient(_answer_all("Transport")))
    rule = _transport_rule(run, provider)
    before = rule.conditions_data
    later = _tx(run, provider, acc, "ZIPPY FUEL #5 HARTFORD", "-30", merchant_name="Zippy Fuel #5")
    [p] = run(rule_proposals.find_proposals, provider, OWNER_USER_ID)
    assert p.will_categorize == 1

    resp = client.post(f"/ai/proposals/{p.key}/apply", follow_redirects=False)
    assert "Rule+updated" in resp.headers["location"]
    updated = run(provider.rules.get_rule, rule.id)
    assert updated.conditions_data[: len(before)] == before  # the user's conditions untouched
    assert updated.conditions_data[-1] == p.condition
    assert updated.config["ai_conditions"] == [p.condition]
    cats = _categories(run, provider)
    assert run(provider.transactions.get_transaction, later.id).category_id == cats["Transport"].id
    assert run(rule_proposals.find_proposals, provider, OWNER_USER_ID) == []  # handled now

    # Only the AI's condition can be removed; the rule keeps the user's.
    [item] = run(rule_proposals.ai_added_conditions, provider, OWNER_USER_ID)
    client.post(f"/ai/rules/{rule.id}/conditions/{item.index}/remove")
    after = run(provider.rules.get_rule, rule.id)
    assert after.conditions_data == before and after.config["ai_conditions"] == []


def test_creates_a_rule_when_the_category_has_none_and_it_goes_last(client, run, provider) -> None:
    from kash.domain.models import Category

    run(provider.categories.create_category, Category(user_id=OWNER_USER_ID, name="Pets"))
    acc = _account(run, provider)
    for merchant in ("Paws Palace Hamden", "Paws Palace Hamden", "Paws Palace Hamden"):
        _tx(run, provider, acc, f"POS {merchant.upper()} 0042", "-12", merchant_name=merchant)
    run(categorize.run, provider, OWNER_USER_ID, FakeClient(_answer_all("Pets")))
    [p] = run(rule_proposals.find_proposals, provider, OWNER_USER_ID)
    assert p.kind == "create_rule" and p.rule is None
    assert p.condition["value"] == "PAWS PALACE HAMDEN"

    run(rule_proposals.apply_proposal, provider, OWNER_USER_ID, p.key)
    rules = run(provider.rules.list_rules, OWNER_USER_ID, "categorization")
    new = next(r for r in rules if r.config.get("origin") == "ai_suggested")
    assert new.priority == max(r.priority for r in rules)  # after the user's rules
    assert new.name == "Pets"

    # Removing its only condition deletes a rule the AI created.
    run(rule_proposals.remove_ai_condition, provider, OWNER_USER_ID, new.id, 0)
    assert run(provider.rules.get_rule, new.id) is None


def test_no_proposal_without_enough_consistent_evidence(client, run, provider) -> None:
    acc = _account(run, provider)
    first = _zippy(run, provider, acc, n=1)[0]  # only one
    run(categorize.run, provider, OWNER_USER_ID, FakeClient(_answer_all("Transport")))
    assert run(rule_proposals.find_proposals, provider, OWNER_USER_ID) == []

    _zippy(run, provider, acc, n=2)  # now three from the same chain
    run(categorize.run, provider, OWNER_USER_ID, FakeClient(_answer_all("Transport")))
    assert len(run(rule_proposals.find_proposals, provider, OWNER_USER_ID)) == 1
    # The user files one of them elsewhere: the evidence disagrees, no proposal.
    client.post(
        f"/transactions/{first.id}/category",
        data={"category_id": str(_categories(run, provider)["Shopping"].id)},
    )
    assert run(rule_proposals.find_proposals, provider, OWNER_USER_ID) == []


def test_no_proposal_that_would_match_differently_categorized_history(
    client, run, provider
) -> None:
    acc = _account(run, provider)
    cats = _categories(run, provider)
    _zippy(run, provider, acc)
    run(categorize.run, provider, OWNER_USER_ID, FakeClient(_answer_all("Transport")))
    # An older Zippy Fuel purchase the user filed as Groceries (snacks, say).
    _tx(run, provider, acc, "ZIPPY FUEL #3", "-8", merchant_name="Zippy Fuel #3",
        category_id=cats["Groceries"].id)  # fmt: skip
    assert run(rule_proposals.find_proposals, provider, OWNER_USER_ID) == []


def test_manual_categories_add_a_rule_right_away_and_guesses_are_not_evidence(
    client, run, provider
) -> None:
    acc = _account(run, provider)
    cats = _categories(run, provider)
    txs = _zippy(run, provider, acc)
    run(categorize.run, provider, OWNER_USER_ID, FakeClient(_answer_all("Shopping", 0.5)))
    assert run(rule_proposals.find_proposals, provider, OWNER_USER_ID) == []  # just guesses

    def file_under_transport(tx):
        return client.post(
            f"/transactions/{tx.id}/category",
            data={"category_id": str(cats["Transport"].id)},
            follow_redirects=False,
        )

    first = file_under_transport(txs[0])
    assert "notice=" not in first.headers["location"]  # one transaction is not enough
    second = file_under_transport(txs[1])  # the second matching one: a rule is added now
    assert "Added+rule" in second.headers["location"] and "ZIPPY+FUEL" in second.headers["location"]
    rule = _transport_rule(run, provider)
    assert "ZIPPY FUEL" in [str(c["value"]).upper() for c in rule.conditions_data]
    # ...and it already covered the third, still uncategorized, one.
    assert run(provider.transactions.get_transaction, txs[2].id).category_id == cats["Transport"].id
    assert run(rule_proposals.find_proposals, provider, OWNER_USER_ID) == []


def test_the_ais_own_answers_alone_never_add_a_rule_automatically(client, run, provider) -> None:
    acc = _account(run, provider)
    txs = _zippy(run, provider, acc, n=2)
    run(categorize.run, provider, OWNER_USER_ID, FakeClient(_answer_all("Transport")))
    [proposal] = run(rule_proposals.find_proposals, provider, OWNER_USER_ID)
    assert not proposal.user_confirmed  # waits for approval on the AI page
    assert run(rule_proposals.auto_apply, provider, OWNER_USER_ID, {txs[0].id}) == []


def test_payments_to_people_never_make_a_rule_by_themselves(client, run, provider) -> None:
    acc = _account(run, provider)
    cats = _categories(run, provider)
    for amount in ("-500", "-750"):
        tx = _tx(run, provider, acc, "NOW Withdrawal Zelle SOMEONE / ELSE", amount,
                 merchant_name="Zelle Transfer")  # fmt: skip
        client.post(
            f"/transactions/{tx.id}/category", data={"category_id": str(cats["Shopping"].id)}
        )
    assert run(rule_proposals.find_proposals, provider, OWNER_USER_ID) == []


def test_description_is_used_only_without_a_merchant(client, run, provider) -> None:
    acc = _account(run, provider)
    for store in ("#1 NEW HAVEN", "#2 MILFORD", "#3 HAMDEN"):
        _tx(run, provider, acc, f"POS ZIPPY FUEL {store}", "-40")
    run(categorize.run, provider, OWNER_USER_ID, FakeClient(_answer_all("Transport")))
    [p] = run(rule_proposals.find_proposals, provider, OWNER_USER_ID)
    assert p.condition["field"] == "description" and p.condition["op"] == "contains"
    assert "#" not in p.condition["value"] and "ZIPPY" in p.condition["value"]


def test_dismissed_proposals_stay_dismissed(client, run, provider) -> None:
    _enable_ai(run, provider)
    acc = _account(run, provider)
    _zippy(run, provider, acc)
    run(categorize.run, provider, OWNER_USER_ID, FakeClient(_answer_all("Transport")))
    [p] = run(rule_proposals.find_proposals, provider, OWNER_USER_ID)
    page = client.get("/ai/review").text
    assert "Suggested rule changes" in page and "merchant contains “ZIPPY FUEL”" in page
    client.post(f"/ai/proposals/{p.key}/dismiss")
    assert run(rule_proposals.find_proposals, provider, OWNER_USER_ID) == []
    assert "Suggested rule changes" not in client.get("/ai/review").text
    # Settings saves keep the dismissal.
    client.post("/settings/ai", data={"ai_provider": "openrouter", "model": "x", "threshold": "90"})
    assert run(rule_proposals.find_proposals, provider, OWNER_USER_ID) == []


def test_generic_words_never_become_a_rule() -> None:
    from datetime import date
    from decimal import Decimal
    from uuid import uuid4

    from kash.domain.models import Transaction, TransactionType

    def tx(merchant):
        return Transaction(user_id=uuid4(), account_id=uuid4(), date=date.today(),
                           amount=Decimal("-5"), type=TransactionType.DEBIT,
                           original_description="ONLINE PAYMENT 123",
                           clean_description="ONLINE PAYMENT 123",
                           merchant_name=merchant)  # fmt: skip

    assert rule_proposals.condition_for([tx("Online Payment"), tx("Online Payment 2")]) is None
