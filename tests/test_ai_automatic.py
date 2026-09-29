"""AI phase C: auto-apply threshold, Undo, corrections, after-sync runs (docs/AI_PLAN.md)."""

from datetime import date, timedelta

from kash.domain.models import SuggestionStatus
from kash.owner import OWNER_USER_ID
from kash.services import scheduler
from kash.services.ai import categorize
from tests.test_ai_categorize import FakeClient, _categories, _code, _enable_ai, _pending
from tests.test_ai_settings import _save
from tests.test_ui import _account, _tx


def _by_description(answers: dict[str, tuple[str, float]]):
    """Answer each item by its description: {"BURGER KING": ("Dining & Takeout", 0.97)}."""

    def answer(payload):
        out = []
        for item in payload["items"]:
            name, confidence = answers[item["description"]]
            out.append(
                {"id": item["id"], "category": _code(payload, name), "confidence": confidence}
            )
        return out

    return answer


def _auto_apply(run, provider, threshold: float | None, after_sync: bool = True) -> None:
    _enable_ai(run, provider)
    saved = run(provider.settings.get_settings, OWNER_USER_ID)
    run(
        provider.settings.save_settings,
        saved.model_copy(
            update={"ai_auto_apply_threshold": threshold, "ai_run_after_sync": after_sync}
        ),
    )


def _status(run, provider, tx_id) -> SuggestionStatus:
    rows = run(provider.ai.suggestions_for_transactions, [tx_id])
    return rows[0].status


def _category(run, provider, tx_id):
    return run(provider.transactions.get_transaction, tx_id).category_id


FOOD_SURE_PHONE_UNSURE = {
    "BURGER KING": ("Dining & Takeout", 0.97),
    "US MOBILE": ("Utilities", 0.7),
}


def test_confident_answers_are_applied_and_the_rest_wait(client, run, provider) -> None:
    cats = _categories(run, provider)
    acc = _account(run, provider)
    food = _tx(run, provider, acc, "BURGER KING", "-10")
    phone = _tx(run, provider, acc, "US MOBILE", "-25")
    _auto_apply(run, provider, 0.9)

    summary = run(
        categorize.run, provider, OWNER_USER_ID, FakeClient(_by_description(FOOD_SURE_PHONE_UNSURE))
    )
    assert (summary.applied, summary.suggestions) == (1, 1)
    assert _category(run, provider, food.id) == cats["Dining & Takeout"].id
    assert _category(run, provider, phone.id) is None
    assert _status(run, provider, food.id) == SuggestionStatus.AUTO_APPLIED
    assert _status(run, provider, phone.id) == SuggestionStatus.PENDING


def test_never_auto_apply_leaves_everything_for_review(client, run, provider) -> None:
    acc = _account(run, provider)
    food = _tx(run, provider, acc, "BURGER KING", "-10")
    _auto_apply(run, provider, None)
    answer = _by_description({"BURGER KING": ("Dining & Takeout", 1.0)})
    summary = run(categorize.run, provider, OWNER_USER_ID, FakeClient(answer))
    assert summary.applied == 0 and _category(run, provider, food.id) is None


def test_undo_puts_it_back_for_review_but_keeps_later_user_changes(client, run, provider) -> None:
    cats = _categories(run, provider)
    acc = _account(run, provider)
    a = _tx(run, provider, acc, "BURGER KING", "-10")
    b = _tx(run, provider, acc, "TACO BELL", "-8")
    _auto_apply(run, provider, 0.9)
    answer = _by_description(
        {"BURGER KING": ("Dining & Takeout", 0.97), "TACO BELL": ("Dining & Takeout", 0.97)}
    )
    run(categorize.run, provider, OWNER_USER_ID, FakeClient(answer))
    # The user re-categorizes Taco Bell by hand before undoing everything.
    client.post(f"/transactions/{b.id}/category", data={"category_id": str(cats["Shopping"].id)})
    assert _status(run, provider, b.id) == SuggestionStatus.CHANGED

    ids = [s.id for s in run(provider.ai.suggestions_for_transactions, [a.id, b.id])]
    assert run(categorize.undo, provider, OWNER_USER_ID, ids) == 1
    assert _category(run, provider, a.id) is None
    assert _status(run, provider, a.id) == SuggestionStatus.PENDING
    assert _category(run, provider, b.id) == cats["Shopping"].id


def test_manual_category_changes_are_recorded(client, run, provider) -> None:
    cats = _categories(run, provider)
    acc = _account(run, provider)
    food = _tx(run, provider, acc, "BURGER KING", "-10")
    phone = _tx(run, provider, acc, "US MOBILE", "-25")
    _auto_apply(run, provider, 0.9)
    run(
        categorize.run, provider, OWNER_USER_ID, FakeClient(_by_description(FOOD_SURE_PHONE_UNSURE))
    )

    # Same category as the pending suggestion, set from the transactions page: accepted.
    client.post(
        f"/transactions/{phone.id}/category", data={"category_id": str(cats["Utilities"].id)}
    )
    assert _status(run, provider, phone.id) == SuggestionStatus.ACCEPTED
    # Re-saving an auto-applied category unchanged keeps it; a different one is a correction.
    same = str(cats["Dining & Takeout"].id)
    client.post(f"/transactions/{food.id}/category", data={"category_id": same})
    assert _status(run, provider, food.id) == SuggestionStatus.AUTO_APPLIED
    client.post(f"/transactions/{food.id}/category", data={"category_id": str(cats["Shopping"].id)})
    assert _status(run, provider, food.id) == SuggestionStatus.CHANGED


def test_after_sync_sends_only_recent_transactions(client, run, provider, monkeypatch) -> None:
    acc = _account(run, provider)
    _tx(run, provider, acc, "BURGER KING", "-10")
    _tx(run, provider, acc, "OLD DINER", "-12", when=date.today() - timedelta(days=45))
    _auto_apply(run, provider, 0.9)
    fake = FakeClient(_by_description({"BURGER KING": ("Dining & Takeout", 0.97)}))
    monkeypatch.setattr(categorize, "AIClient", lambda conn: fake)

    summary = run(categorize.run_after_sync, provider, OWNER_USER_ID)
    assert summary is not None and summary.applied == 1
    assert [i["description"] for i in fake.items] == ["BURGER KING"]
    assert run(provider.ai.list_runs, OWNER_USER_ID)[0].trigger == "sync"


def test_after_sync_respects_the_settings_and_never_raises(
    client, run, provider, monkeypatch
) -> None:
    acc = _account(run, provider)
    _tx(run, provider, acc, "BURGER KING", "-10")
    fake = FakeClient(fail="provider down")
    monkeypatch.setattr(categorize, "AIClient", lambda conn: fake)

    assert run(categorize.run_after_sync, provider, OWNER_USER_ID) is None  # AI off
    _auto_apply(run, provider, 0.9, after_sync=False)
    assert run(categorize.run_after_sync, provider, OWNER_USER_ID) is None  # after-sync off
    assert fake.requests == []

    _auto_apply(run, provider, 0.9, after_sync=True)
    summary = run(categorize.run_after_sync, provider, OWNER_USER_ID)
    assert summary is not None and summary.error == "provider down"

    def boom(conn):
        raise RuntimeError("unexpected")

    monkeypatch.setattr(categorize, "AIClient", boom)
    assert run(categorize.run_after_sync, provider, OWNER_USER_ID) is None


def test_scheduled_sync_runs_ai_afterwards(client, run, provider, monkeypatch) -> None:
    calls = []

    async def fake_after_sync(p, user_id):
        calls.append(user_id)

    monkeypatch.setattr(scheduler, "run_after_sync", fake_after_sync)
    run(scheduler.sync_all, provider, {})
    assert calls == [OWNER_USER_ID]


def test_settings_confidence_and_after_sync(client, run, provider) -> None:
    _save(client, auto_apply="90")  # the after-sync box left unticked
    saved = run(provider.settings.get_settings, OWNER_USER_ID)
    assert (saved.ai_auto_apply_threshold, saved.ai_run_after_sync) == (0.9, False)
    html = client.get("/settings").text
    assert '<option value="90" selected>When at least 90% sure</option>' in html
    [box] = [line for line in html.splitlines() if 'name="after_sync"' in line]
    assert "checked" not in box

    _save(client, auto_apply="95", after_sync="1")
    saved = run(provider.settings.get_settings, OWNER_USER_ID)
    assert (saved.ai_auto_apply_threshold, saved.ai_run_after_sync) == (0.95, True)
    assert "error=" in _save(client, auto_apply="42").headers["location"]


def test_badge_review_section_and_undo_route(client, run, provider) -> None:
    acc = _account(run, provider)
    food = _tx(run, provider, acc, "BURGER KING", "-10")
    _auto_apply(run, provider, 0.9)
    run(
        categorize.run,
        provider,
        OWNER_USER_ID,
        FakeClient(_by_description({"BURGER KING": ("Dining & Takeout", 0.97)})),
    )
    assert ">AI</span>" in client.get("/transactions").text
    page = client.get("/ai/review").text
    assert "Categorized automatically" in page and "97%" in page
    assert "at least 90% sure are applied automatically" in page

    [s] = run(provider.ai.suggestions_for_transactions, [food.id])
    resp = client.post("/ai/undo", data={"ids": str(s.id)}, follow_redirects=False)
    assert "Undone+for+1+transaction" in resp.headers["location"]
    assert _category(run, provider, food.id) is None
    assert [p.transaction_id for p in _pending(run, provider)] == [food.id]
    assert ">AI</span>" not in client.get("/transactions").text
