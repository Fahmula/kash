"""AI categorization: what is sent, how answers are applied, the AI page (docs/AI_PLAN.md)."""

import json
from datetime import date, timedelta
from typing import Any

from kash.domain.models import SuggestionStatus
from kash.owner import OWNER_USER_ID
from kash.services.ai import categorize
from kash.services.ai.providers import AIProviderError, ChatResult, Connection
from kash.services.security import encrypt_credentials
from tests.test_ui import _account, _tx

TODAY = date.today()


class FakeClient:
    """Records every request; answers with ``answer(payload) -> results``."""

    def __init__(self, answer=None, fail: str | None = None):
        self.conn = Connection.build("openrouter", "", "test/model", "sk-or-v1-test")
        self.requests: list[dict[str, Any]] = []
        self.calls: list[dict[str, Any]] = []
        self.answer = answer or (lambda payload: [])
        self.fail = fail

    async def chat_json(
        self, system: str, user: str, max_tokens: int = 1000, temperature: float = 0.0
    ) -> ChatResult:
        payload = json.loads(user)
        self.requests.append(payload)
        self.calls.append({"system": system, "max_tokens": max_tokens, "temperature": temperature})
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


def _enable_ai(run, provider, **extra) -> None:
    saved = run(provider.settings.get_settings, OWNER_USER_ID)
    run(
        provider.settings.save_settings,
        saved.model_copy(
            update={
                "ai_enabled": True,
                "ai_provider": "openrouter",
                "ai_model": "test/model",
                "ai_api_key_encrypted": encrypt_credentials("sk-or-v1-test"),
                **extra,
            }
        ),
    )


# --- What is sent -------------------------------------------------------------------


def test_only_eligible_transactions_are_sent(client, run, provider) -> None:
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

    fake = FakeClient()
    summary = run(categorize.run, provider, OWNER_USER_ID, fake)
    sent = [i["description"] for i in fake.items]
    assert sent == ["PANDA EXPRESS ##"] and summary.groups_sent == 1  # store number masked


def test_payload_is_minimal_and_masked(client, run, provider) -> None:
    cats = _categories(run, provider)
    acc = _account(run, provider, "Rewards Checking 4821")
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
    assert "merchant" not in item and "bank_text" not in item
    assert (item["direction"], item["amount"], item["month"], item["account"]) == (
        "out",
        42,
        "2026-09",
        "checking",
    )
    raw = json.dumps(payload)
    for secret in ("private note", "Rewards", "4821", "27", str(acc.id), "41.60"):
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
    assert summary.applied == 3  # 90% sure = the default threshold
    applied = run(provider.ai.list_suggestions, OWNER_USER_ID, "auto_applied")
    assert len(applied) == 3 and len({s.category_id for s in applied}) == 1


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


def test_no_quota_everything_is_sent_in_batches(client, run, provider) -> None:
    from kash.services.ai.options import AIOptions, to_stored

    _enable_ai(run, provider, ai_options=to_stored(AIOptions(batch_size=10)))
    acc = _account(run, provider)
    for i in range(23):
        _tx(run, provider, acc, f"MERCHANT {chr(65 + i)}{chr(65 + i)}", "-10")
    fake = FakeClient(_all("Dining & Takeout"))
    summary = run(categorize.run, provider, OWNER_USER_ID, fake)
    assert [len(p["items"]) for p in fake.requests] == [10, 10, 3]
    assert summary.groups_sent == 23 and summary.applied == 23
    assert run(categorize.find_candidates, provider, OWNER_USER_ID).groups == []


def test_prompt_and_advanced_options_are_used(client, run, provider) -> None:
    from kash.services.ai.options import AIOptions, to_stored
    from kash.services.ai.prompt import DEFAULT_INSTRUCTIONS, OUTPUT_FORMAT

    acc = _account(run, provider)
    _tx(run, provider, acc, "BURGER KING", "-10")
    _tx(
        run,
        provider,
        acc,
        "SHELL OIL",
        "-40",
        category_id=_categories(run, provider)["Transport"].id,
    )
    fake = FakeClient()
    run(categorize.run, provider, OWNER_USER_ID, fake)
    [call] = fake.calls
    assert call["system"].startswith(DEFAULT_INSTRUCTIONS) and call["system"].endswith(
        OUTPUT_FORMAT
    )
    assert call["temperature"] == 0.0 and fake.requests[0]["examples"]

    custom = AIOptions(
        system_prompt="Be brief.", temperature=0.3, max_tokens=900, send_examples=False
    )
    _enable_ai(run, provider, ai_options=to_stored(custom))
    _tx(run, provider, acc, "POPEYES", "-9")
    fake = FakeClient()
    run(categorize.run, provider, OWNER_USER_ID, fake)
    [call] = fake.calls
    assert call["system"] == "Be brief.\n\n" + OUTPUT_FORMAT  # the format is always added
    assert (call["temperature"], call["max_tokens"]) == (0.3, 900)
    assert fake.requests[0]["examples"] == []


def test_only_one_run_at_a_time(client, run, provider) -> None:
    async def overlapping():
        async with categorize._running:
            return await categorize.run(provider, OWNER_USER_ID, FakeClient())

    assert run(overlapping).busy is True


# --- Reading the reply ----------------------------------------------------------------


def test_unknown_unsure_and_invalid_answers_are_not_applied(client, run, provider) -> None:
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
    # A guess below the threshold is kept for learning but changes nothing.
    assert (summary.applied, summary.left, summary.unknown) == (0, 2, 3)
    statuses = {s.status for s in run(provider.ai.list_suggestions, OWNER_USER_ID)}
    assert statuses == {SuggestionStatus.UNKNOWN, SuggestionStatus.PENDING}
    assert all(
        t.category_id is None for t in run(provider.transactions.list_transactions, OWNER_USER_ID)
    )


# --- Decisions ------------------------------------------------------------------------


def _pending(run, provider):
    return run(provider.ai.list_suggestions, OWNER_USER_ID, "pending")


# --- Nothing is filtered by merchant patterns --------------------------------------------


def test_payments_to_people_are_sent_and_left_to_the_prompt(client, run, provider) -> None:
    acc = _account(run, provider)
    _tx(run, provider, acc, "Zelle from JOHN DOE", "500")
    fake = FakeClient()
    run(categorize.run, provider, OWNER_USER_ID, fake)
    assert [i["description"] for i in fake.items] == ["Zelle from JOHN DOE"]
    assert "Zelle" in fake.calls[0]["system"]  # the prompt, not code, says how to treat it


# --- Ask again ------------------------------------------------------------------------


def test_ask_again_re_asks_only_the_no_answer_transactions(client, run, provider) -> None:
    cats = _categories(run, provider)
    acc = _account(run, provider)
    unknown_tx = _tx(run, provider, acc, "INTEREST CHARGE ON PURCHASES", "-33.68")
    chosen_tx = _tx(run, provider, acc, "MYSTERY LLC", "-5")
    _tx(run, provider, acc, "PANDA EXPRESS #3657", "-14.53")

    first = FakeClient()  # no answers at all: everything becomes "unknown"
    run(categorize.run, provider, OWNER_USER_ID, first)
    assert len(first.items) == 3

    # The user categorizes one by hand; another is asked again with a better answer.
    chosen_tx.category_id = cats["Groceries"].id
    run(provider.transactions.update_transaction, chosen_tx)

    retry = run(categorize.retryable, provider, OWNER_USER_ID)
    assert {s.transaction_id for s in retry} == {
        unknown_tx.id,
        next(t.id for t in run(provider.transactions.list_transactions, OWNER_USER_ID)
             if t.original_description.startswith("PANDA")),
    }  # fmt: skip

    only_interest = [s.id for s in retry if s.transaction_id == unknown_tx.id]
    second = FakeClient(
        lambda p: [
            {"id": i["id"], "category": _code(p, "Taxes & Fees"), "confidence": 0.95}
            for i in p["items"]
        ]
    )
    summary = run(categorize.ask_again, provider, OWNER_USER_ID, second, only_interest)
    assert [i["description"] for i in second.items] == ["INTEREST CHARGE ON PURCHASES"]
    assert summary.applied == 1
    after = run(provider.transactions.get_transaction, unknown_tx.id)
    assert after.category_id == cats["Taxes & Fees"].id
    # Its old "unknown" row was replaced, not duplicated.
    rows = run(provider.ai.suggestions_for_transactions, [unknown_tx.id])
    assert [r.status.value for r in rows] == ["auto_applied"]


def test_ask_again_button_and_route(client, run, provider, monkeypatch) -> None:
    from kash.web.routes import ai as ai_routes

    acc = _account(run, provider)
    _tx(run, provider, acc, "TFT STRATFORD #506", "-13.77")
    _enable_ai(run, provider)
    first = FakeClient()
    run(categorize.run, provider, OWNER_USER_ID, first)

    page = client.get("/ai/review").text
    assert page.count("Ask again") >= 2 and "Ask again for all" in page

    second = FakeClient(
        lambda p: [
            {"id": i["id"], "category": _code(p, "Shopping"), "confidence": 0.95}
            for i in p["items"]
        ]  # fmt: skip
    )
    monkeypatch.setattr(ai_routes, "AIClient", lambda conn: second)
    resp = client.post("/ai/ask-again", data={"ids": ""}, follow_redirects=False)
    assert "Asking+the+AI+again+about+1+transaction" in resp.headers["location"]
    assert [i["description"] for i in second.items] == ["TFT STRATFORD #506"]

    again = client.post("/ai/ask-again", data={"ids": ""}, follow_redirects=False)
    assert "Nothing+to+ask+again" in again.headers["location"]
    assert (
        "error="
        in client.post("/ai/ask-again", data={"ids": "not-a-uuid"}, follow_redirects=False).headers[
            "location"
        ]
    )


# --- Pages ----------------------------------------------------------------------------


def test_ai_page_lists_what_the_ai_passed_on(client, run, provider, monkeypatch) -> None:
    from kash.web.routes import ai as ai_routes

    acc = _account(run, provider)
    _tx(run, provider, acc, "TFT STRATFORD #506", "-13.77")
    _enable_ai(run, provider)
    fake = FakeClient(
        lambda p: [
            {"id": i["id"], "category": "unknown", "confidence": 0, "reason": "no merchant"}
            for i in p["items"]
        ]
    )
    monkeypatch.setattr(ai_routes, "AIClient", lambda conn: fake)
    client.post("/ai/run", follow_redirects=False)
    page = client.get("/ai/review").text
    assert "TFT STRATFORD" in page and "No answer" in page and "no merchant" in page
    assert "uncategorized" in page.lower()


def test_ai_page_run_preview_and_history(client, run, provider, monkeypatch) -> None:
    from kash.web.routes import ai as ai_routes

    acc = _account(run, provider)
    _tx(run, provider, acc, "BURGER KING #32070", "-10.59")
    _tx(run, provider, acc, "MYSTERY LLC", "-5")

    # Off: the page explains, and running is refused without contacting anyone.
    assert "AI categorization is off" in client.get("/ai/review").text
    assert "error=Turn+on" in client.post("/ai/run", follow_redirects=False).headers["location"]

    _enable_ai(run, provider)

    def answer(p):
        by_desc = {i["description"]: i["id"] for i in p["items"]}
        food = _code(p, "Dining & Takeout")
        return [
            {"id": by_desc["BURGER KING ##"], "category": food, "confidence": 0.97},
            {"id": by_desc["MYSTERY LLC"], "category": food, "confidence": 0.4},
        ]

    fake = FakeClient(answer)
    monkeypatch.setattr(ai_routes, "AIClient", lambda conn: fake)

    preview = client.get("/ai/run/preview").text
    assert "BURGER KING #" in preview and fake.requests == []
    assert "You categorize bank transactions" in preview  # the prompt is shown too

    resp = client.post("/ai/run", follow_redirects=False)  # runs in the background
    assert "Categorizing+2+merchants" in resp.headers["location"]
    page = client.get("/ai/review").text
    assert "Recent AI categorization" in page and "97% sure" in page and "Undo" in page
    # Below the threshold: nothing is applied, but the guess is listed to use or ignore.
    assert "MYSTERY" in page and "Guess" in page and "40% sure" in page and "To review" not in page
    uncategorized = client.get("/transactions?category_id=none").text
    assert "MYSTERY LLC" in uncategorized and "BURGER KING" not in uncategorized
    assert "AI activity" in client.get("/more").text


def test_use_guess_applies_the_category_and_counts_as_accepted(client, run, provider) -> None:
    cats = _categories(run, provider)
    acc = _account(run, provider)
    guess_tx = _tx(run, provider, acc, "MYSTERY LLC", "-5")
    other_tx = _tx(run, provider, acc, "UNSURE CO", "-6")
    fake = FakeClient(
        lambda p: [
            {"id": i["id"], "category": _code(p, "Dining & Takeout"), "confidence": 0.4}
            for i in p["items"]
        ]
    )
    run(categorize.run, provider, OWNER_USER_ID, fake)
    guesses = {s.transaction_id: s for s in _pending(run, provider)}
    assert set(guesses) == {guess_tx.id, other_tx.id}  # both kept as guesses, nothing applied

    # The user categorizes one by hand; "use guess" then leaves it alone.
    other_tx.category_id = cats["Groceries"].id
    run(provider.transactions.update_transaction, other_tx)
    ids = f"{guesses[guess_tx.id].id},{guesses[other_tx.id].id}"
    resp = client.post("/ai/accept", data={"ids": ids}, follow_redirects=False)
    assert "Categorized+1+transaction" in resp.headers["location"]

    assert run(provider.transactions.get_transaction, guess_tx.id).category_id == (
        cats["Dining & Takeout"].id
    )
    assert run(provider.transactions.get_transaction, other_tx.id).category_id == (
        cats["Groceries"].id
    )
    [row] = run(provider.ai.suggestions_for_transactions, [guess_tx.id])
    assert row.status.value == "accepted"
    assert (
        "error="
        in client.post("/ai/accept", data={"ids": "nope"}, follow_redirects=False).headers[
            "location"
        ]
    )


def test_uncategorized_list_and_dashboard_offer_the_guesses(client, run, provider) -> None:
    acc = _account(run, provider)
    _tx(run, provider, acc, "MYSTERY LLC", "-5")
    _tx(run, provider, acc, "UNSURE CO", "-6")
    fake = FakeClient(
        lambda p: [
            {"id": i["id"], "category": _code(p, "Dining & Takeout"), "confidence": 0.55}
            for i in p["items"]
        ]
    )
    run(categorize.run, provider, OWNER_USER_ID, fake)

    page = client.get("/transactions?category_id=none").text
    assert "2 AI suggestions for these transactions" in page and "Accept all" in page
    assert "AI: Dining &amp; Takeout · 55%" in page
    # Only on the needs-a-category list.
    assert "AI suggestion" not in client.get("/transactions").text

    assert "2 with an AI suggestion" in client.get("/").text

    # Accept all from that list returns to it, with a notice.
    ids = ",".join(str(s.id) for s in _pending(run, provider))
    resp = client.post(
        "/ai/accept",
        data={"ids": ids, "next": "/transactions?category_id=none"},
        follow_redirects=False,
    )
    assert resp.headers["location"].startswith("/transactions?category_id=none&notice=")
    assert "Needs a category (0 transactions)" in client.get("/transactions?category_id=none").text

    # The redirect target must be on this site.
    evil = client.post(
        "/ai/accept", data={"ids": ids, "next": "https://evil.example/"}, follow_redirects=False
    )
    assert evil.headers["location"].startswith("/ai/review")


def test_history_shows_ten_then_all(client, run, provider) -> None:
    acc = _account(run, provider)
    for i in range(12):
        _tx(run, provider, acc, f"SHOP {chr(65 + i)}{chr(65 + i)}", "-10")
    run(categorize.run, provider, OWNER_USER_ID, FakeClient(_all("Shopping", 0.95)))
    page = client.get("/ai/review").text
    assert page.count(">Undo</button>") == 10 and "Show all 12" in page
    assert client.get("/ai/review?show=all").text.count(">Undo</button>") == 12


def test_sidebar_link_only_when_ai_is_on(client, run, provider) -> None:
    assert 'href="/ai/review"' not in client.get("/").text
    _enable_ai(run, provider)
    assert 'href="/ai/review"' in client.get("/").text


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
