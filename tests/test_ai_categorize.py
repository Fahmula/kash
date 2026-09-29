"""AI phase B: what is sent, suggestions, review decisions (docs/AI_PLAN.md)."""

import json
from datetime import date, timedelta
from typing import Any

import pytest

from kash.domain.models import SuggestionStatus
from kash.owner import OWNER_USER_ID
from kash.services.ai import categorize
from kash.services.ai.exclusions import EXCLUSION, ensure_default_exclusions
from kash.services.ai.providers import AIProviderError, ChatResult, Connection
from kash.services.security import encrypt_credentials
from tests.test_ui import _account, _tx

TODAY = date.today()


class FakeClient:
    """Records every request; answers with ``answer(payload) -> results``."""

    def __init__(self, answer=None, fail: str | None = None):
        self.conn = Connection.build("openrouter", "", "test/model", "sk-or-v1-test")
        self.requests: list[dict[str, Any]] = []
        self.answer = answer or (lambda payload: [])
        self.fail = fail

    async def chat_json(self, system: str, user: str, max_tokens: int = 1000) -> ChatResult:
        payload = json.loads(user)
        self.requests.append(payload)
        if self.fail:
            raise AIProviderError(self.fail)
        return ChatResult({"results": self.answer(payload)}, 100, 20)

    @property
    def items(self) -> list[dict[str, Any]]:
        return [item for p in self.requests for item in p["items"]]


def _code(payload: dict[str, Any], name: str) -> str:
    return next(c["code"] for c in payload["categories"] if c["name"] == name)


def _all(name: str, confidence: float = 0.9):
    """Answer every item with category ``name``."""
    return lambda p: [
        {"id": i["id"], "category": _code(p, name), "confidence": confidence, "reason": "food"}
        for i in p["items"]
    ]


def _categories(run, provider) -> dict[str, Any]:
    return {c.name: c for c in run(provider.categories.list_categories, OWNER_USER_ID)}


def _enable_ai(run, provider, limit: int = 500) -> None:
    saved = run(provider.settings.get_settings, OWNER_USER_ID)
    run(
        provider.settings.save_settings,
        saved.model_copy(
            update={
                "ai_enabled": True,
                "ai_provider": "openrouter",
                "ai_model": "test/model",
                "ai_api_key_encrypted": encrypt_credentials("sk-or-v1-test"),
                "ai_monthly_limit": limit,
            }
        ),
    )


# --- What is sent -------------------------------------------------------------------


def test_only_uncategorized_non_ambiguous_transactions_are_sent(client, run, provider) -> None:
    cats = _categories(run, provider)
    acc = _account(run, provider)
    closed = _account(run, provider, "Old card", is_active=False)
    _tx(run, provider, acc, "PANDA EXPRESS #3657", "-14.53")  # eligible
    _tx(run, provider, acc, "Groceries done", "-20", category_id=cats["Groceries"].id)
    _tx(run, provider, acc, "Pending thing", "-5", is_pending=True)
    _tx(run, provider, acc, "Ignored thing", "-5", is_ignored=True)
    _tx(run, provider, acc, "To savings", "-100", is_transfer=True)
    _tx(run, provider, acc, "Zero hold", "0")
    _tx(run, provider, closed, "Closed account buy", "-9")
    _tx(run, provider, acc, "Zelle from JOHN DOE", "500")  # ambiguous: never sent

    fake = FakeClient()
    summary = run(categorize.run, provider, OWNER_USER_ID, fake)
    sent = [i["description"] for i in fake.items]
    assert sent == ["PANDA EXPRESS ##"] and summary.groups_sent == 1  # store number masked

    candidates = run(categorize.find_candidates, provider, OWNER_USER_ID)
    assert [tx.clean_description for tx, _ in candidates.excluded] == ["Zelle from JOHN DOE"]
    assert "JOHN DOE" not in json.dumps(fake.requests)


def test_payload_is_minimal_and_masked(client, run, provider) -> None:
    cats = _categories(run, provider)
    acc = _account(run, provider, "Kasasa Cash Back 2738")
    _tx(
        run,
        provider,
        acc,
        "POS SHELL OIL 57442613 CARD 4417123412341234",
        "-41.60",
        when=date(2026, 9, 27),
        notes="private note",
        merchant_name="Shell Oil 1234567",
    )
    _tx(
        run,
        provider,
        acc,
        "SHELL 12",
        "-30",
        category_id=cats["Transport"].id,
        merchant_name="Shell Oil",
    )

    fake = FakeClient()
    run(categorize.run, provider, OWNER_USER_ID, fake)
    [payload] = fake.requests
    [item] = payload["items"]
    assert item["description"] == "POS SHELL OIL # CARD #"
    assert item["merchant"] == "Shell Oil #"
    assert (item["direction"], item["amount"], item["month"], item["account"]) == (
        "out",
        42,
        "2026-09",
        "checking",
    )
    raw = json.dumps(payload)
    for secret in ("private note", "Kasasa", "2738", "27", str(acc.id), "41.60"):
        assert secret not in raw.replace("2026-09", "")
    # Transfer and hidden categories can't be chosen; the user's own example is included.
    names = {c["name"] for c in payload["categories"]}
    assert "Transfers" not in names and "Groceries" in names
    assert {"merchant": "SHELL OIL", "category": _code(payload, "Transport")} in payload["examples"]


def test_same_merchant_is_sent_once_and_every_transaction_gets_the_answer(
    client, run, provider
) -> None:
    acc = _account(run, provider)
    for days, amount in ((1, "-14.53"), (8, "-57.65"), (15, "-19.74")):
        _tx(run, provider, acc, "Point Of Sale Withdrawal PANDA / EXPRESS #3657", amount,
            when=TODAY - timedelta(days=days), merchant_name="Panda Express")  # fmt: skip
    fake = FakeClient(_all("Dining & Takeout"))
    summary = run(categorize.run, provider, OWNER_USER_ID, fake)
    assert len(fake.items) == 1 and fake.items[0]["count"] == 3
    assert summary.suggestions == 3
    pending = run(provider.ai.list_suggestions, OWNER_USER_ID, "pending")
    assert len(pending) == 3 and len({s.category_id for s in pending}) == 1


def test_never_sent_twice_and_errors_are_retried_later(client, run, provider) -> None:
    acc = _account(run, provider)
    _tx(run, provider, acc, "BURGER KING #32070", "-10.59")
    broken = FakeClient(fail="openrouter.ai answered with an error (500: boom).")
    summary = run(categorize.run, provider, OWNER_USER_ID, broken)
    assert summary.error and summary.groups_sent == 0
    [failed_run] = run(provider.ai.list_runs, OWNER_USER_ID)
    assert failed_run.status == "error" and "boom" in failed_run.error

    ok = FakeClient(_all("Dining & Takeout"))
    run(categorize.run, provider, OWNER_USER_ID, ok)  # the failed one is tried again
    again = FakeClient(_all("Dining & Takeout"))
    run(categorize.run, provider, OWNER_USER_ID, again)
    assert len(ok.items) == 1 and again.requests == []


def test_monthly_limit(client, run, provider) -> None:
    _enable_ai(run, provider, limit=1)
    acc = _account(run, provider)
    _tx(run, provider, acc, "BURGER KING", "-10")
    _tx(run, provider, acc, "POPEYES", "-9")
    fake = FakeClient(_all("Dining & Takeout"))
    summary = run(categorize.run, provider, OWNER_USER_ID, fake)
    assert len(fake.items) == 1 and summary.limit_reached
    later = FakeClient(_all("Dining & Takeout"))
    assert run(categorize.run, provider, OWNER_USER_ID, later).limit_reached
    assert later.requests == []


# --- Reading the reply ----------------------------------------------------------------


def test_unknown_unsure_and_invalid_answers_are_not_suggested(client, run, provider) -> None:
    acc = _account(run, provider)
    for name in ("MYSTERY LLC", "UNSURE CO", "BAD CODE INC", "MISSING SA", "SHOUTY ORG"):
        _tx(run, provider, acc, name, "-12")

    def answer(p):
        by_desc = {i["description"]: i["id"] for i in p["items"]}
        food = _code(p, "Dining & Takeout")
        return [
            {"id": by_desc["MYSTERY LLC"], "category": "unknown", "confidence": 0.99},
            {"id": by_desc["UNSURE CO"], "category": food, "confidence": 0.3},
            {"id": by_desc["BAD CODE INC"], "category": "c999", "confidence": 1},
            {"id": by_desc["SHOUTY ORG"], "category": food, "confidence": "very"},
            {"id": "t999", "category": food, "confidence": 1},  # not an item
        ]

    summary = run(categorize.run, provider, OWNER_USER_ID, FakeClient(answer))
    assert (summary.suggestions, summary.unknown) == (0, 5)
    statuses = {s.status for s in run(provider.ai.list_suggestions, OWNER_USER_ID)}
    assert statuses == {SuggestionStatus.UNKNOWN}


# --- Decisions ------------------------------------------------------------------------


def _pending(run, provider):
    return run(provider.ai.list_suggestions, OWNER_USER_ID, "pending")


def test_accept_change_and_skip(client, run, provider) -> None:
    cats = _categories(run, provider)
    acc = _account(run, provider)
    a = _tx(run, provider, acc, "BURGER KING", "-10")
    b = _tx(run, provider, acc, "US MOBILE", "-25")
    c = _tx(run, provider, acc, "EBAY", "-98")
    run(categorize.run, provider, OWNER_USER_ID, FakeClient(_all("Dining & Takeout")))
    by_tx = {s.transaction_id: s for s in _pending(run, provider)}

    food, phone = cats["Dining & Takeout"].id, cats["Utilities"].id
    assert run(categorize.decide, provider, OWNER_USER_ID, [by_tx[a.id].id], food) == 1
    assert run(categorize.decide, provider, OWNER_USER_ID, [by_tx[b.id].id], phone) == 1
    assert run(categorize.decide, provider, OWNER_USER_ID, [by_tx[c.id].id], None) == 0

    assert run(provider.transactions.get_transaction, a.id).category_id == food
    assert run(provider.transactions.get_transaction, b.id).category_id == phone
    assert run(provider.transactions.get_transaction, c.id).category_id is None
    statuses = {
        s.transaction_id: s.status for s in run(provider.ai.list_suggestions, OWNER_USER_ID)
    }
    assert statuses == {
        a.id: SuggestionStatus.ACCEPTED,
        b.id: SuggestionStatus.CHANGED,
        c.id: SuggestionStatus.REJECTED,
    }
    # Deciding again does nothing (no longer pending).
    assert run(categorize.decide, provider, OWNER_USER_ID, [by_tx[c.id].id], food) == 0


def test_decide_never_overwrites_and_refuses_hidden_categories(client, run, provider) -> None:
    cats = _categories(run, provider)
    acc = _account(run, provider)
    tx = _tx(run, provider, acc, "BURGER KING", "-10")
    run(categorize.run, provider, OWNER_USER_ID, FakeClient(_all("Dining & Takeout")))
    [s] = _pending(run, provider)

    hidden = cats["Groceries"].model_copy(update={"is_hidden": True})
    run(provider.categories.update_category, hidden)
    with pytest.raises(ValueError, match="Unknown category"):
        run(categorize.decide, provider, OWNER_USER_ID, [s.id], hidden.id)

    tx.category_id = cats["Shopping"].id  # categorized by hand meanwhile
    run(provider.transactions.update_transaction, tx)
    assert run(categorize.decide, provider, OWNER_USER_ID, [s.id], cats["Utilities"].id) == 0
    assert run(provider.transactions.get_transaction, tx.id).category_id == cats["Shopping"].id


# --- Exclusion list -------------------------------------------------------------------


def test_default_exclusions_are_seeded_once_and_survive_a_rules_reset(
    client, run, provider
) -> None:
    exclusions = run(provider.rules.list_rules, OWNER_USER_ID, EXCLUSION)
    assert {r.name for r in exclusions} == {
        "Person-to-person payments",
        "Transfers, deposits and cash",
    }
    assert run(ensure_default_exclusions, provider, OWNER_USER_ID) == 0  # not twice

    run(provider.rules.delete_rule, exclusions[0].id)
    assert run(ensure_default_exclusions, provider, OWNER_USER_ID) == 0  # deleting sticks

    client.post("/rules/reset-defaults")
    assert len(run(provider.rules.list_rules, OWNER_USER_ID, EXCLUSION)) == 1


def test_exclusion_rules_never_categorize(client, run, provider) -> None:
    acc = _account(run, provider)
    tx = _tx(run, provider, acc, "Zelle from JOHN DOE", "500")
    run(provider.rules.apply_all_rules, OWNER_USER_ID)
    assert run(provider.transactions.get_transaction, tx.id).category_id is None


@pytest.mark.parametrize(
    ("description", "excluded"),
    [
        ("Zelle Transfer from JOHN DOE", True),
        ("VENMO PAYMENT 1023", True),
        ("CASH APP*JANE", True),
        ("PayPal Instant Transfer", True),
        ("Transfer from Savings", True),
        ("Mobile Deposit", True),
        ("Descriptive Deposit Cash Back / Reward", False),
        ("Point Of Sale Withdrawal PANDA / EXPRESS", False),
        ("External Withdrawal SOUTHERN / CONNECT", False),
    ],
)
def test_default_exclusion_patterns(client, run, provider, description, excluded) -> None:
    from kash.services.ai.exclusions import load_exclusions, matching_exclusion

    acc = _account(run, provider)
    tx = _tx(run, provider, acc, description, "-10")
    rules = run(load_exclusions, provider, OWNER_USER_ID)
    assert (matching_exclusion(tx, rules) is not None) is excluded


# --- Pages ----------------------------------------------------------------------------


def test_review_page_run_preview_and_decide(client, run, provider, monkeypatch) -> None:
    from kash.web.routes import ai as ai_routes

    cats = _categories(run, provider)
    acc = _account(run, provider)
    _tx(run, provider, acc, "BURGER KING #32070", "-10.59")
    _tx(run, provider, acc, "Zelle from JOHN DOE", "500")

    # Off: the page explains, and running is refused without contacting anyone.
    assert "AI categorization is off" in client.get("/ai/review").text
    assert "error=Turn+on" in client.post("/ai/run", follow_redirects=False).headers["location"]

    _enable_ai(run, provider)
    fake = FakeClient(_all("Dining & Takeout"))
    monkeypatch.setattr(ai_routes, "AIClient", lambda conn: fake)

    preview = client.get("/ai/run/preview").text
    assert "BURGER KING #" in preview and "JOHN DOE" not in preview and fake.requests == []

    resp = client.post("/ai/run", follow_redirects=False)
    assert "AI+done%3A+1+suggestion" in resp.headers["location"]
    page = client.get("/ai/review").text
    assert "Suggested:" in page and "Dining &amp; Takeout" in page and "Likely" in page
    assert "Needs your review" in page and "Zelle from JOHN DOE" in page

    [s] = _pending(run, provider)
    client.post(
        "/ai/decide",
        data={"ids_1": str(s.id), "category_1": str(cats["Dining & Takeout"].id),
              "decide": "accept:1"},
    )  # fmt: skip
    assert "No suggestions waiting" in client.get("/ai/review").text
    assert "AI suggestions" in client.get("/more").text


def test_sidebar_link_only_when_ai_is_on(client, run, provider) -> None:
    assert 'href="/ai/review"' not in client.get("/").text
    _enable_ai(run, provider)
    assert 'href="/ai/review"' in client.get("/").text


def test_accept_all_uses_each_cards_category(client, run, provider) -> None:
    cats = _categories(run, provider)
    acc = _account(run, provider)
    a = _tx(run, provider, acc, "BURGER KING", "-10")
    b = _tx(run, provider, acc, "US MOBILE", "-25")
    c = _tx(run, provider, acc, "EBAY", "-98")
    _enable_ai(run, provider)
    run(categorize.run, provider, OWNER_USER_ID, FakeClient(_all("Dining & Takeout")))
    by_tx = {s.transaction_id: s for s in _pending(run, provider)}
    assert "Accept all" in client.get("/ai/review").text

    food, phone = cats["Dining & Takeout"].id, cats["Utilities"].id
    resp = client.post(
        "/ai/decide",
        data={
            "ids_1": str(by_tx[a.id].id), "category_1": str(food),
            "ids_2": str(by_tx[b.id].id), "category_2": str(phone),  # changed on the card
            "ids_3": str(by_tx[c.id].id), "category_3": str(food),
            "decide": "accept:all",
        },
        follow_redirects=False,
    )  # fmt: skip
    assert "Categorized+3+transactions" in resp.headers["location"]
    assert run(provider.transactions.get_transaction, a.id).category_id == food
    assert run(provider.transactions.get_transaction, b.id).category_id == phone
    statuses = {
        s.transaction_id: s.status for s in run(provider.ai.list_suggestions, OWNER_USER_ID)
    }
    assert (
        statuses[b.id] == SuggestionStatus.CHANGED and statuses[a.id] == SuggestionStatus.ACCEPTED
    )


def test_single_card_buttons_only_touch_that_card(client, run, provider) -> None:
    cats = _categories(run, provider)
    acc = _account(run, provider)
    a = _tx(run, provider, acc, "BURGER KING", "-10")
    b = _tx(run, provider, acc, "US MOBILE", "-25")
    run(categorize.run, provider, OWNER_USER_ID, FakeClient(_all("Dining & Takeout")))
    by_tx = {s.transaction_id: s for s in _pending(run, provider)}
    food = str(cats["Dining & Takeout"].id)
    form = {"ids_1": str(by_tx[a.id].id), "category_1": food,
            "ids_2": str(by_tx[b.id].id), "category_2": food}  # fmt: skip

    client.post("/ai/decide", data={**form, "decide": "skip:2"})
    assert run(provider.transactions.get_transaction, a.id).category_id is None
    assert [s.transaction_id for s in _pending(run, provider)] == [a.id]
    client.post("/ai/decide", data={**form, "decide": "accept:1"})
    assert (
        run(provider.transactions.get_transaction, a.id).category_id == cats["Dining & Takeout"].id
    )
    assert run(provider.transactions.get_transaction, b.id).category_id is None


def test_ai_off_never_contacts_a_provider(client, run, provider, monkeypatch) -> None:
    from kash.services.ai import providers

    def boom(*args, **kwargs):
        raise AssertionError("no provider call expected")

    monkeypatch.setattr(providers.AIClient, "chat_json", boom)
    acc = _account(run, provider)
    _tx(run, provider, acc, "BURGER KING", "-10")
    for path in ("/", "/transactions", "/ai/review", "/ai/run/preview", "/settings"):
        assert client.get(path).status_code == 200
    client.post("/ai/run")
    assert run(provider.ai.list_suggestions, OWNER_USER_ID) == []
