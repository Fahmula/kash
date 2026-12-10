"""Profiles: the household's sets of books (ADR-022, docs/BUSINESS_PROFILE.md).

A profile sees and changes only its own rows. Another profile's id does nothing, as if
it didn't exist. A second profile is seeded straight into the database (no screen makes
one yet) with a row of every kind, each named with a word that only it uses, so a leak
shows up as that word on a page.
"""

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

import pytest

from kash.domain.models import (
    Account,
    AccountType,
    AISuggestion,
    Bill,
    BillDetectionCandidate,
    BillFrequency,
    CandidateStatus,
    Category,
    CategoryGroup,
    Goal,
    PaidBy,
    Profile,
    ProfileKind,
    Receivable,
    ReceivableMatch,
    ReceivableStatus,
    Rule,
    RuleAction,
    RuleCondition,
    SuggestionStatus,
    Transaction,
    TransactionType,
)
from kash.main import app
from kash.owner import OWNER_USER_ID
from kash.services.notifications import rules as alert_rules
from kash.services.profiles import household_accounts, household_profile_ids
from kash.services.scheduler import Schedule
from kash.web.deps import current_profile
from kash.web.router import router

MINE = "Homebooks"  # the personal profile's rows
OTHER = "Studiobooks"  # the other profile's rows
TODAY = date.today()
PERIOD = f"{TODAY:%Y-%m}"

# Pages and actions that belong to the household, not to a profile's books. Settings
# lists every profile's accounts for low-balance alerts, which are per person.
HOUSEHOLD = ("/connections/", "/merchant-icons/", "/settings", "/join/")


@dataclass
class Books:
    profile: UUID
    group: UUID
    category: UUID
    account: UUID
    transaction: UUID
    rule: UUID
    bill: UUID
    occurrence: UUID
    candidate: UUID
    goal: UUID
    suggestion: UUID
    receivable: UUID
    paid_receivable: UUID
    match: UUID


async def _seed(provider: Any, profile_id: UUID, mark: str) -> Books:
    group = await provider.categories.create_group(
        CategoryGroup(user_id=profile_id, name=f"{mark} Group")
    )
    category = await provider.categories.create_category(
        Category(user_id=profile_id, group_id=group.id, name=f"{mark} Category")
    )
    account = await provider.accounts.create_account(
        Account(
            user_id=profile_id,
            name=f"{mark} Checking",
            account_type=AccountType.CHECKING,
            current_balance=Decimal("1234.56"),
        )
    )
    tx = await provider.transactions.create_transaction(
        Transaction(
            user_id=profile_id,
            account_id=account.id,
            category_id=category.id,
            date=TODAY - timedelta(days=2),
            amount=Decimal("-42.00"),
            type=TransactionType.DEBIT,
            original_description=f"{mark} Payment",
            clean_description=f"{mark} Payment",
            merchant_name=f"{mark} Merchant",
        )
    )
    rule = await provider.rules.create_rule(
        Rule(
            user_id=profile_id,
            name=f"{mark} Rule",
            priority=5,
            conditions=[RuleCondition(field="description", op="contains", value=mark)],
            actions=[RuleAction(op="set_category", value=str(category.id))],
        )
    )
    bill = await provider.bills.create_bill(
        Bill(
            user_id=profile_id,
            account_id=account.id,
            category_id=category.id,
            name=f"{mark} Bill",
            merchant_name=f"{mark.lower()} bill",
            expected_amount=Decimal("42.00"),
            due_day=(TODAY + timedelta(days=5)).day,
            next_due_date=TODAY + timedelta(days=5),
        )
    )
    occurrence = (await provider.bills.list_occurrences(bill.id))[0]
    candidate = await provider.bills.save_candidate(
        BillDetectionCandidate(
            user_id=profile_id,
            merchant_name=f"{mark} Candidate",
            normalized_merchant=f"{mark.lower()} candidate",
            detected_frequency=BillFrequency.MONTHLY,
            average_amount=Decimal("9.99"),
            last_amount=Decimal("9.99"),
            confidence_score=Decimal("95"),
            next_estimated_date=TODAY + timedelta(days=10),
        )
    )
    goal = await provider.goals.create_goal(
        Goal(user_id=profile_id, name=f"{mark} Goal", target_amount=Decimal("500"))
    )
    await provider.budgets.set_category_budget(
        user_id=profile_id, category_id=category.id, period=PERIOD, amount=Decimal("100")
    )
    suggestion = AISuggestion(
        user_id=profile_id,
        transaction_id=tx.id,
        category_id=category.id,
        confidence=0.9,
        reason=f"{mark} reason",
        status=SuggestionStatus.AUTO_APPLIED,
        provider="test",
        model="test",
    )
    await provider.ai.save_suggestions([suggestion])
    deposit = await provider.transactions.create_transaction(
        Transaction(
            user_id=profile_id,
            account_id=account.id,
            date=TODAY - timedelta(days=1),
            amount=Decimal("900.00"),
            type=TransactionType.CREDIT,
            original_description=f"{mark} Deposit",
            clean_description=f"{mark} Deposit",
        )
    )
    owed = await provider.receivables.create_receivable(
        Receivable(
            user_id=profile_id,
            customer_name=f"{mark} Customer",
            reference=f"{mark}-INV",
            amount=Decimal("900.00"),
            issued_on=TODAY - timedelta(days=30),
            due_on=TODAY - timedelta(days=10),
            status=ReceivableStatus.NEEDS_REVIEW,
        )
    )
    paid = await provider.receivables.create_receivable(
        Receivable(
            user_id=profile_id,
            customer_name=f"{mark} Customer",
            amount=Decimal("50.00"),
            issued_on=TODAY - timedelta(days=30),
            due_on=TODAY - timedelta(days=10),
            status=ReceivableStatus.PAID,
            paid_on=TODAY - timedelta(days=9),
            paid_by=PaidBy.MANUAL,
        )
    )
    match = await provider.receivables.save_match(
        ReceivableMatch(
            user_id=profile_id,
            transaction_id=deposit.id,
            receivable_ids=[owed.id],
            score=70,
            reasons=[f"{mark} reason"],
        )
    )
    return Books(
        profile=profile_id,
        group=group.id,
        category=category.id,
        account=account.id,
        transaction=tx.id,
        rule=rule.id,
        bill=bill.id,
        occurrence=occurrence.id,
        candidate=candidate.id,
        goal=goal.id,
        suggestion=suggestion.id,
        receivable=owed.id,
        paid_receivable=paid.id,
        match=match.id,
    )


async def _seed_both(provider: Any) -> tuple[Books, Books]:
    other = await provider.profiles.create_profile(
        Profile(kind=ProfileKind.BUSINESS, name="Studio", owner_user_id=OWNER_USER_ID)
    )
    return await _seed(provider, OWNER_USER_ID, MINE), await _seed(provider, other.id, OTHER)


@pytest.fixture
def books(client, run, provider) -> tuple[Books, Books]:
    """(personal, other): two profiles with one of everything each."""
    return run(_seed_both, provider)


async def _snapshot(provider: Any, profile_id: UUID) -> dict[str, list[dict[str, Any]]]:
    """Every row of a profile's books, to compare before and after."""

    def rows(items: Any) -> list[dict[str, Any]]:
        dumped = (i.model_dump(exclude={"created_at", "updated_at"}) for i in items)
        return sorted(dumped, key=lambda d: str(d["id"]))

    bills = await provider.bills.list_bills(profile_id)
    occurrences = [o for b in bills for o in await provider.bills.list_occurrences(b.id)]
    candidates = [
        c
        for status in CandidateStatus
        for c in await provider.bills.list_detection_candidates(profile_id, status)
    ]
    return {
        "accounts": rows(await provider.accounts.list_accounts(profile_id, include_inactive=True)),
        "groups": rows(await provider.categories.list_groups(profile_id)),
        "categories": rows(
            await provider.categories.list_categories(profile_id, include_hidden=True)
        ),
        "transactions": rows(await provider.transactions.list_transactions(profile_id, limit=9999)),
        "rules": rows(await provider.rules.list_rules(profile_id)),
        "bills": rows(bills),
        "occurrences": rows(occurrences),
        "candidates": rows(candidates),
        "budgets": rows(await provider.budgets.get_budget(profile_id, PERIOD)),
        "goals": rows(await provider.goals.list_goals(profile_id)),
        "suggestions": rows(await provider.ai.list_suggestions(profile_id)),
        "receivables": rows(await provider.receivables.list_receivables(profile_id)),
        "matches": rows(await provider.receivables.list_matches(profile_id)),
        "payer_names": sorted(
            (k, sorted(v))
            for k, v in (await provider.receivables.list_payer_names(profile_id)).items()
        ),
    }


def _routes() -> list[Any]:
    def walk(routes: list[Any]) -> Any:
        for route in routes:
            if hasattr(route, "original_router"):
                yield from walk(route.original_router.routes)
            else:
                yield route

    return list(walk(router.routes))


def _foreign_posts(other: Books, mine: Books) -> dict[str, tuple[str, dict[str, str]]]:
    """Every books action that takes an id in its path, aimed at the other profile's row
    (route → (url, form))."""
    o = other
    later = str(TODAY + timedelta(days=30))
    return {
        "/accounts/{account_id}/toggle-sync": (f"/accounts/{o.account}/toggle-sync", {}),
        "/accounts/{account_id}/update": (
            f"/accounts/{o.account}/update",
            {"name": "Changed", "account_type": "savings", "balance_option": "1"},
        ),
        "/accounts/{account_id}/delete": (f"/accounts/{o.account}/delete", {}),
        "/accounts/{account_id}/move": (
            f"/accounts/{o.account}/move",
            {"to_profile": str(mine.profile)},
        ),
        "/categories/{cat_id}/update": (
            f"/categories/{o.category}/update",
            {"name": "Changed", "group_id": str(mine.group), "is_hidden": "1"},
        ),
        "/categories/{cat_id}/hide": (f"/categories/{o.category}/hide", {}),
        "/categories/{cat_id}/delete": (f"/categories/{o.category}/delete", {}),
        "/categories/groups/{group_id}/update": (
            f"/categories/groups/{o.group}/update",
            {"name": "Changed"},
        ),
        "/bills/candidates/{candidate_id}/accept": (
            f"/bills/candidates/{o.candidate}/accept",
            {"name": "Changed", "amount": "1"},
        ),
        "/bills/candidates/{candidate_id}/dismiss": (
            f"/bills/candidates/{o.candidate}/dismiss",
            {},
        ),
        "/bills/occurrences/{occurrence_id}/paid": (f"/bills/occurrences/{o.occurrence}/paid", {}),
        "/bills/{bill_id}/edit": (
            f"/bills/{o.bill}/edit",
            {"name": "Changed", "expected_amount": "1", "status": "archived"},
        ),
        "/bills/{bill_id}/delete": (f"/bills/{o.bill}/delete", {}),
        "/transactions/{transaction_id}/make-bill": (
            f"/transactions/{o.transaction}/make-bill",
            {"name": "Changed", "expected_amount": "1", "next_due_date": later},
        ),
        "/transactions/{transaction_id}/category": (
            f"/transactions/{o.transaction}/category",
            {"category_id": str(mine.category), "is_transfer": "on"},
        ),
        "/transactions/{transaction_id}/create-rule": (
            f"/transactions/{o.transaction}/create-rule",
            {"name": "Changed", "category_id": str(mine.category), "value": "x"},
        ),
        "/transactions/{transaction_id}/add-to-rule": (
            f"/transactions/{o.transaction}/add-to-rule",
            {"rule_id": str(mine.rule), "value": "x"},
        ),
        "/rules/{rule_id}/update": (
            f"/rules/{o.rule}/update",
            {"name": "Changed", "priority": "1", "val": "x"},
        ),
        "/rules/{rule_id}/matching/update": (f"/rules/{o.rule}/matching/update", {"name": "x"}),
        "/rules/{rule_id}/reorder": (f"/rules/{o.rule}/reorder", {"direction": "down"}),
        "/rules/{rule_id}/toggle": (f"/rules/{o.rule}/toggle", {}),
        "/rules/{rule_id}/delete": (f"/rules/{o.rule}/delete", {}),
        "/ai/rules/{rule_id}/conditions/{index}/remove": (
            f"/ai/rules/{o.rule}/conditions/0/remove",
            {},
        ),
        "/receivables/{receivable_id}/edit": (
            f"/receivables/{o.receivable}/edit",
            {"customer_name": "Changed", "amount": "1", "due_on": later},
        ),
        "/receivables/{receivable_id}/delete": (f"/receivables/{o.receivable}/delete", {}),
        "/receivables/{receivable_id}/paid": (
            f"/receivables/{o.receivable}/paid",
            {"transaction_id": "none"},
        ),
        "/receivables/{receivable_id}/unpaid": (f"/receivables/{o.paid_receivable}/unpaid", {}),
        "/receivables/{receivable_id}/void": (
            f"/receivables/{o.receivable}/void",
            {"reason": "cancelled"},
        ),
        "/receivables/matches/{match_id}/confirm": (f"/receivables/matches/{o.match}/confirm", {}),
        "/receivables/matches/{match_id}/reject": (f"/receivables/matches/{o.match}/reject", {}),
        "/ai/proposals/{key}/apply": ("/ai/proposals/x/apply", {}),
        "/ai/proposals/{key}/dismiss": ("/ai/proposals/x/dismiss", {}),
    }


def test_pages_show_only_the_current_profiles_books(client, books) -> None:
    mine, other = books
    pages = [
        r.path
        for r in _routes()
        if "GET" in (r.methods or set()) and "{" not in r.path and not r.path.startswith(HOUSEHOLD)
    ]
    assert {"/", "/transactions", "/accounts", "/bills", "/rules", "/reports"} <= set(pages)
    for path in pages:
        page = client.get(path)
        assert page.status_code < 500, path
        assert OTHER not in page.text, path
    assert MINE in client.get("/transactions").text  # the walk really sees the books
    assert MINE in client.get("/ai/review", params={"show": "all"}).text

    settings = client.get("/settings").text
    assert f"{MINE} Checking" in settings and f"{OTHER} Checking" in settings

    draft = client.get(f"/transactions/{other.transaction}/bill-draft")
    assert OTHER not in draft.text and "no longer exists" in draft.text


def test_another_profiles_ids_change_nothing(client, run, provider, books) -> None:
    mine, other = books
    posts = _foreign_posts(other, mine)
    by_id = {
        r.path
        for r in _routes()
        if "POST" in (r.methods or set()) and "{" in r.path and not r.path.startswith(HOUSEHOLD)
    }
    assert by_id == set(posts), "a new action that takes an id needs a line here"
    before = (run(_snapshot, provider, OWNER_USER_ID), run(_snapshot, provider, other.profile))

    for url, form in posts.values():
        assert client.post(url, data=form).status_code < 500, url
    for path in ("/ai/accept", "/ai/undo"):
        assert client.post(path, data={"ids": str(other.suggestion)}).status_code < 500

    after = (run(_snapshot, provider, OWNER_USER_ID), run(_snapshot, provider, other.profile))
    assert after == before


def test_forms_cannot_point_at_another_profiles_rows(client, run, provider, books) -> None:
    mine, other = books
    before = run(_snapshot, provider, other.profile)

    client.post("/categories/new", data={"name": "Sneaky", "group_id": str(other.group)})
    client.post(
        "/transactions/new",
        data={
            "date": str(TODAY),
            "description": "Sneaky",
            "amount": "-1",
            "account_id": str(other.account),
        },
    )
    client.post("/budget/set", data={"category_id": str(other.category), "amount": "999"})
    client.post(
        "/bills/new",
        data={"name": "Sneaky bill", "expected_amount": "5", "category_id": str(other.category)},
    )
    client.post(
        "/rules/new",
        data={"name": "Sneaky rule", "val": "coffee", "action_val": str(other.category)},
    )
    client.post(
        f"/transactions/{mine.transaction}/category", data={"category_id": str(other.category)}
    )
    client.post(
        f"/categories/{mine.category}/update",
        data={"name": f"{MINE} Category", "group_id": str(other.group)},
    )

    assert run(_snapshot, provider, other.profile) == before
    mine_now = run(_snapshot, provider, OWNER_USER_ID)
    assert "Sneaky" not in {c["name"] for c in mine_now["categories"]}
    assert "Sneaky" not in {t["clean_description"] for t in mine_now["transactions"]}
    assert other.category not in {b["category_id"] for b in mine_now["budgets"]}
    sneaky_bill = next(b for b in mine_now["bills"] if b["name"] == "Sneaky bill")
    assert sneaky_bill["category_id"] is None
    sneaky_rule = next(r for r in mine_now["rules"] if r["name"] == "Sneaky rule")
    assert sneaky_rule["actions"] == []
    tx = next(t for t in mine_now["transactions"] if t["id"] == mine.transaction)
    assert tx["category_id"] is None
    category = next(c for c in mine_now["categories"] if c["id"] == mine.category)
    assert category["group_id"] == mine.group


def test_the_other_profile_sees_and_changes_only_its_own(client, run, provider, books) -> None:
    mine, other = books
    app.dependency_overrides[current_profile] = lambda: other.profile
    for path in ("/", "/transactions", "/accounts", "/bills", "/categories", "/rules"):
        page = client.get(path)
        assert page.status_code == 200, path
        assert MINE not in page.text, path
    assert OTHER in client.get("/transactions").text

    client.post(
        f"/accounts/{other.account}/update", data={"name": "Renamed", "account_type": "checking"}
    )
    client.post(
        f"/accounts/{mine.account}/update", data={"name": "Hijacked", "account_type": "loan"}
    )
    assert run(provider.accounts.get_account, other.account).name == "Renamed"
    assert run(provider.accounts.get_account, mine.account).name == f"{MINE} Checking"


def test_background_work_covers_every_profile(client, run, provider, books) -> None:
    mine, other = books
    assert run(household_profile_ids, provider) == [OWNER_USER_ID, other.profile]
    assert {mine.account, other.account} <= {a.id for a in run(household_accounts, provider)}

    facts = alert_rules.Facts(
        provider, Schedule(enabled=False, hours=[], timezone="UTC"), datetime.now(UTC)
    )
    assert {mine.account, other.account} <= {a.id for a in run(facts.accounts)}
    assert {mine.bill, other.bill} <= {bill.id for bill, _ in run(facts.bills)}


def test_profiles_list_personal_first_and_hide_archived(client, run, provider) -> None:
    def add(name: str, **extra: Any) -> Profile:
        profile = Profile(
            kind=ProfileKind.BUSINESS, name=name, owner_user_id=OWNER_USER_ID, **extra
        )
        return run(provider.profiles.create_profile, profile)

    add("Zebra", sort_order=1)
    aardvark = add("Aardvark", sort_order=1)
    add("Moose", sort_order=0)
    add("Closed", archived_at=datetime.now(UTC))

    listed = run(provider.profiles.list_profiles, OWNER_USER_ID)
    assert [p.name for p in listed] == ["Personal", "Moose", "Aardvark", "Zebra"]
    assert listed[0].id == OWNER_USER_ID and listed[0].kind == ProfileKind.PERSONAL
    everything = run(provider.profiles.list_profiles, OWNER_USER_ID, include_archived=True)
    assert "Closed" in [p.name for p in everything]
    assert run(provider.profiles.get_profile, aardvark.id).name == "Aardvark"
