"""A business profile: its own books, the switcher, moving accounts, sync per account,
owner draws and contributions, and the deposit default (ADR-023,
docs/BUSINESS_PROFILE.md, sections 1 to 4)."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from kash.domain.models import (
    Account,
    AccountType,
    AISuggestion,
    BankConnection,
    Bill,
    BillFrequency,
    BillOccurrence,
    BillOccurrenceStatus,
    ExternalAccountSet,
    GroupKind,
    PendingAccount,
    Profile,
    ProfileKind,
    SuggestionStatus,
    Transaction,
    TransactionType,
)
from kash.owner import OWNER_USER_ID
from kash.services import business
from kash.services import profiles as profile_service
from kash.services.ai.prompt import BUSINESS_NOTE, system_prompt
from kash.services.ledger import cost_of_sales_category_ids, income_category_ids
from kash.services.security import encrypt_credentials
from kash.web.middleware import PROFILE_COOKIE
from tests.test_sync_reliability import account, env, tx  # noqa: F401 (env: a fixture)

TODAY = date.today()


# --- helpers ---------------------------------------------------------------------------


def _add_business(client: Any, name: str = "Northwind Studio") -> Any:
    """Add a business from Settings → Books; the page switches to it."""
    return client.post("/settings/profiles", data={"name": name})


def _business(run: Any, provider: Any) -> Profile:
    return next(
        p
        for p in run(provider.profiles.list_profiles, OWNER_USER_ID)
        if p.kind == ProfileKind.BUSINESS
    )


async def _categories(provider: Any, profile_id: UUID) -> dict[str, UUID]:
    return {
        c.name: c.id
        for c in await provider.categories.list_categories(profile_id, include_hidden=True)
    }


async def _account(provider: Any, profile_id: UUID, name: str) -> Account:
    return await provider.accounts.create_account(
        Account(user_id=profile_id, name=name, account_type=AccountType.CHECKING)
    )


async def _tx(
    provider: Any,
    acc: Account,
    amount: str,
    desc: str,
    days_ago: int = 1,
    **extra: Any,
) -> Transaction:
    value = Decimal(amount)
    return await provider.transactions.create_transaction(
        Transaction(
            user_id=acc.user_id,
            account_id=acc.id,
            date=TODAY - timedelta(days=days_ago),
            amount=value,
            type=TransactionType.DEBIT if value < 0 else TransactionType.CREDIT,
            original_description=desc,
            clean_description=desc,
            **extra,
        )
    )


async def _get(provider: Any, tx_id: UUID) -> Transaction:
    found = await provider.transactions.get_transaction(tx_id)
    assert found is not None
    return found


# --- creating a business, the switcher, the menus -------------------------------------


def test_a_new_business_gets_its_own_categories_rules_and_settings(client, run, provider) -> None:
    page = _add_business(client)
    assert page.status_code == 200
    assert "Added Northwind Studio." in page.text
    biz = _business(run, provider)
    assert client.cookies.get(PROFILE_COOKIE) == str(biz.id)  # switched to it

    groups = {g.name: g.kind for g in run(provider.categories.list_groups, biz.id)}
    assert groups == {
        "Revenue": GroupKind.INCOME,
        "Cost of goods sold": GroupKind.COST_OF_SALES,
        "Operating expenses": GroupKind.EXPENSE,
        "Owner & financing": GroupKind.EXPENSE,
    }
    names = run(_categories, provider, biz.id)
    assert {"Sales & services", "Wages & payroll", "Owner draws", "Owner contributions"} <= set(
        names
    )
    assert biz.settings == {
        profile_service.DEPOSIT_DEFAULT: True,
        profile_service.DEPOSIT_CATEGORY: str(names["Sales & services"]),
        profile_service.DRAW_CATEGORY: str(names["Owner draws"]),
        profile_service.CONTRIBUTION_CATEGORY: str(names["Owner contributions"]),
    }
    rules = run(provider.rules.list_rules, biz.id)
    assert {"Transfer Exact Match", "Fuel", "Payroll"} <= {r.name for r in rules}
    assert not [r for r in rules if r.rule_type == "recurring"]  # no bills in a business

    # The personal books are as they were
    personal = run(_categories, provider, OWNER_USER_ID)
    assert "Sales & services" not in personal and "Groceries" in personal


def test_the_switcher_shows_with_two_profiles_and_switches(client, run, provider) -> None:
    assert "Switch books" not in client.get("/").text
    _add_business(client)
    biz = _business(run, provider)

    page = client.get("/").text
    assert "Switch books" in page and "Northwind Studio" in page and "Personal" in page
    assert f'data-kash-profile="{biz.id}"' in page

    # A link with ?profile= (an alert, the switcher) switches this browser
    client.get("/", params={"profile": str(OWNER_USER_ID)})
    assert client.cookies.get(PROFILE_COOKIE) == str(OWNER_USER_ID)
    assert 'data-kash-profile="00000000-0000-0000-0000-000000000001"' in client.get("/").text


def test_unknown_profiles_mean_personal(client) -> None:
    client.cookies.set(PROFILE_COOKIE, str(uuid4()))
    page = client.get("/", params={"profile": "not-a-profile"})
    assert page.status_code == 200
    assert f'data-kash-profile="{OWNER_USER_ID}"' in page.text


def test_a_business_has_no_bills_budget_or_goals(client) -> None:
    personal = client.get("/").text
    assert 'href="/bills"' in personal and 'href="/budget"' in personal

    _add_business(client)
    page = client.get("/").text
    for path in ("/bills", "/budget", "/goals"):
        assert f'href="{path}"' not in page, path
        landed = client.get(path)
        assert landed.url.path == "/", path
    assert 'href="/reports"' in page and "kash-business" in page  # bottom bar
    more = client.get("/more").text
    assert 'href="/goals"' not in more and 'href="/categories"' in more


def test_a_save_from_a_tab_showing_other_books_is_refused(client, run, provider) -> None:
    _add_business(client)  # this browser now shows the business
    biz = _business(run, provider)
    group = next(g for g in run(provider.categories.list_groups, biz.id) if g.name == "Revenue")

    stale = client.post(
        "/categories/new",
        data={"name": "Wrong books", "group_id": str(group.id)},
        headers={"X-Kash-Profile": str(OWNER_USER_ID)},
    )
    assert "You switched to Northwind Studio in another tab" in stale.text
    assert "Wrong books" not in run(_categories, provider, biz.id)
    assert "Wrong books" not in run(_categories, provider, OWNER_USER_ID)

    client.post(
        "/categories/new",
        data={"name": "Right books", "group_id": str(group.id)},
        headers={"X-Kash-Profile": str(biz.id)},
    )
    client.post("/categories/new", data={"name": "No script", "group_id": str(group.id)})
    assert {"Right books", "No script"} <= set(run(_categories, provider, biz.id))

    # Logging out still works from a stale tab
    out = client.post(
        "/logout", headers={"X-Kash-Profile": str(OWNER_USER_ID)}, follow_redirects=False
    )
    assert out.headers["location"] == "/login"


def test_rename_and_deposit_default_settings(client, run, provider) -> None:
    _add_business(client)
    biz = _business(run, provider)
    other = run(_categories, provider, biz.id)["Other business income"]
    wages = run(_categories, provider, biz.id)["Wages & payroll"]

    client.post(
        f"/settings/profiles/{biz.id}/update",
        data={"name": "Northwind LLC", "deposit_category_id": str(other)},
    )
    saved = run(provider.profiles.get_profile, biz.id)
    assert saved.name == "Northwind LLC"
    assert profile_service.deposit_category(saved) is None  # the box was unticked
    assert saved.settings[profile_service.DEPOSIT_CATEGORY] == str(other)

    client.post(
        f"/settings/profiles/{biz.id}/update",
        data={"name": "Northwind LLC", "deposit_default": "1", "deposit_category_id": str(wages)},
    )
    saved = run(provider.profiles.get_profile, biz.id)
    assert profile_service.deposit_category(saved) == other  # an expense is refused
    assert "Northwind LLC" in client.get("/settings", params={"section": "books"}).text


def test_group_kinds_on_the_categories_page(client, run, provider) -> None:
    _add_business(client)
    biz = _business(run, provider)
    client.post("/categories/groups/new", data={"name": "Materials", "kind": "cost_of_sales"})
    groups = run(provider.categories.list_groups, biz.id)
    materials = next(g for g in groups if g.name == "Materials")
    assert materials.kind == GroupKind.COST_OF_SALES

    revenue = next(g for g in groups if g.name == "Revenue")
    client.post(f"/categories/groups/{revenue.id}/update", data={"kind": "expense"})
    groups = run(provider.categories.list_groups, biz.id)
    categories = run(provider.categories.list_categories, biz.id)
    assert next(g for g in groups if g.id == revenue.id).name == "Revenue"  # name kept
    assert not income_category_ids(groups, categories)
    inventory = run(_categories, provider, biz.id)["Inventory & materials"]
    assert cost_of_sales_category_ids(groups, categories) == {inventory}
    assert "Cost of goods sold" in client.get("/categories").text


def test_resetting_rules_in_a_business_gives_business_rules(client, run, provider) -> None:
    _add_business(client)
    biz = _business(run, provider)
    client.post("/rules/reset-defaults")
    assert "Fuel" in {r.name for r in run(provider.rules.list_rules, biz.id)}
    assert "Groceries" not in {r.name for r in run(provider.rules.list_rules, biz.id)}
    assert "Groceries" in {r.name for r in run(provider.rules.list_rules, OWNER_USER_ID)}


# --- the business dashboard ---------------------------------------------------------


def test_the_business_dashboard_speaks_of_revenue_and_profit(client, run, provider) -> None:
    _add_business(client)
    biz = _business(run, provider)
    names = run(_categories, provider, biz.id)
    checking = run(_account, provider, biz.id, "Northwind Checking")
    run(
        _tx,
        provider,
        checking,
        "1000.00",
        "CLIENT A",
        days_ago=0,
        category_id=names["Sales & services"],
    )
    run(
        _tx,
        provider,
        checking,
        "-250.00",
        "SHELL OIL",
        days_ago=0,
        category_id=names["Vehicle & fuel"],
    )
    run(
        _tx,
        provider,
        checking,
        "-400.00",
        "TO OWNER",
        days_ago=0,
        category_id=names["Owner draws"],
        is_transfer=True,
    )

    page = client.get("/").text
    for words in (
        "Revenue",
        "Operating profit",
        "Business cash",
        "75% margin",
        "Owner draws &amp; contributions",
    ):
        assert words in page, words
    assert "Upcoming bills" not in page and "Total Banking Balance" not in page

    # Its own layout: saving it leaves the personal dashboard alone
    saved = client.post(
        "/dashboard/layout", json={"device": "desktop", "cards": [{"id": "owner", "span": 12}]}
    )
    assert saved.json() == {"ok": True, "cards": 1}
    layout = run(provider.profiles.get_profile, biz.id).settings["dashboard_layout"]
    assert layout == {"desktop": [{"id": "owner", "span": 12}]}
    assert not run(provider.settings.get_settings, OWNER_USER_ID).dashboard_layout

    client.get("/", params={"profile": str(OWNER_USER_ID)})
    personal = client.get("/").text
    assert "Total Banking Balance" in personal and "Owner draws &amp;" not in personal


def test_the_ai_is_told_the_books_are_a_business(client) -> None:
    assert BUSINESS_NOTE in system_prompt(business=True)
    assert BUSINESS_NOTE not in system_prompt()


# --- moving an account --------------------------------------------------------------


async def _personal_account_with_history(provider: Any) -> dict[str, Any]:
    names = await _categories(provider, OWNER_USER_ID)
    studio = await _account(provider, OWNER_USER_ID, "Studio Checking")
    home = await _account(provider, OWNER_USER_ID, "Home Checking")
    fuel = await _tx(provider, studio, "-50.00", "SHELL OIL 1234", category_id=names["Transport"])
    pay = await _tx(provider, studio, "1200.00", "CLIENT PAYMENT ACME")
    out = await _tx(provider, studio, "-300.00", "ONLINE TRANSFER TO HOME", is_transfer=True)
    into = await _tx(provider, home, "300.00", "ONLINE TRANSFER FROM STUDIO", is_transfer=True)
    out.matched_transfer_id, into.matched_transfer_id = into.id, out.id
    await provider.transactions.update_transaction(out)
    await provider.transactions.update_transaction(into)

    bill = await provider.bills.create_bill(
        Bill(
            user_id=OWNER_USER_ID,
            account_id=studio.id,
            name="Fuel card",
            merchant_name="SHELL",
            expected_amount=Decimal("50"),
            frequency=BillFrequency.MONTHLY,
            next_due_date=TODAY + timedelta(days=29),
        )
    )
    occurrence = BillOccurrence(
        bill_id=bill.id,
        due_date=TODAY - timedelta(days=1),
        expected_amount=Decimal("50"),
        status=BillOccurrenceStatus.PAID,
        matched_transaction_id=fuel.id,
        paid_amount=Decimal("50"),
        paid_at=datetime.now(UTC),
    )
    await provider.bills.save_occurrence(occurrence)
    await provider.ai.save_suggestions(
        [
            AISuggestion(
                user_id=OWNER_USER_ID,
                transaction_id=pay.id,
                category_id=names["Salary & Income"],
                status=SuggestionStatus.PENDING,
                provider="test",
                model="test",
            )
        ]
    )
    return {
        "studio": studio,
        "fuel": fuel,
        "pay": pay,
        "out": out,
        "into": into,
        "bill": bill,
        "occurrence": occurrence,
    }


def test_moving_an_account_takes_its_history_and_refiles_it(client, run, provider) -> None:
    _add_business(client)
    biz = _business(run, provider)
    client.get("/", params={"profile": str(OWNER_USER_ID)})  # the account is in Personal
    seed = run(_personal_account_with_history, provider)

    page = client.post(f"/accounts/{seed['studio'].id}/move", data={"to_profile": str(biz.id)})
    assert "Moved Studio Checking and its 3 transactions to Northwind Studio." in page.text
    assert "Its rules filed all of them." in page.text

    assert run(provider.accounts.get_account, seed["studio"].id).user_id == biz.id
    biz_names = {v: k for k, v in run(_categories, provider, biz.id).items()}
    personal_names = {v: k for k, v in run(_categories, provider, OWNER_USER_ID).items()}
    fuel, pay = run(_get, provider, seed["fuel"].id), run(_get, provider, seed["pay"].id)
    out, into = run(_get, provider, seed["out"].id), run(_get, provider, seed["into"].id)
    assert {fuel.user_id, pay.user_id, out.user_id} == {biz.id}
    assert biz_names[fuel.category_id] == "Vehicle & fuel"  # the business's rule
    assert biz_names[pay.category_id] == "Sales & services"  # the deposit default
    # The transfer stays paired and is now a draw; the personal leg is a transfer
    assert out.matched_transfer_id == into.id and into.matched_transfer_id == out.id
    assert biz_names[out.category_id] == "Owner draws"
    assert into.user_id == OWNER_USER_ID and personal_names[into.category_id] == "Transfers"

    # The bill payment came off, the bill no longer points at the account, the AI's
    # suggestion for a moved transaction is gone
    occ = next(
        o
        for o in run(provider.bills.list_occurrences, seed["bill"].id)
        if o.id == seed["occurrence"].id
    )
    assert occ.matched_transaction_id is None and occ.status != BillOccurrenceStatus.PAID
    assert run(provider.bills.get_bill, seed["bill"].id).account_id is None
    assert run(provider.ai.list_suggestions, OWNER_USER_ID) == []

    # It now shows in the business, not at home
    assert "Studio Checking" not in client.get("/accounts").text
    client.get("/", params={"profile": str(biz.id)})
    assert "Studio Checking" in client.get("/accounts").text


def test_moving_says_how_many_need_a_category(client, run, provider) -> None:
    _add_business(client)
    biz = _business(run, provider)
    # Deposits filed by hand stay filed; a spend no rule knows waits for a category
    profile = run(provider.profiles.get_profile, biz.id)
    profile.settings = {**profile.settings, profile_service.DEPOSIT_DEFAULT: False}
    run(provider.profiles.update_profile, profile)
    client.get("/", params={"profile": str(OWNER_USER_ID)})
    acc = run(_account, provider, OWNER_USER_ID, "Side Checking")
    run(_tx, provider, acc, "-12.00", "CORNER STORE")
    run(_tx, provider, acc, "80.00", "SOMEONE PAID")

    page = client.post(f"/accounts/{acc.id}/move", data={"to_profile": str(biz.id)})
    assert "2 need a category there." in page.text


def test_moving_is_refused_for_unknown_books(client, run, provider) -> None:
    acc = run(_account, provider, OWNER_USER_ID, "Home Checking")
    page = client.post(f"/accounts/{acc.id}/move", data={"to_profile": str(uuid4())})
    assert "no longer exist" in page.text
    assert run(provider.accounts.get_account, acc.id).user_id == OWNER_USER_ID


# --- owner draws and contributions, wages, the deposit default ----------------------


async def _pairing_books(provider: Any) -> tuple[Profile, Account, Account]:
    biz = await profile_service.create_business_profile(provider, "Northwind Studio")
    return (
        biz,
        await _account(provider, biz.id, "Northwind Checking"),
        await _account(provider, OWNER_USER_ID, "Home Checking"),
    )


def test_money_between_business_and_owner_is_a_draw_or_contribution(client, run, provider) -> None:
    biz, shop, home = run(_pairing_books, provider)
    names = run(_categories, provider, biz.id)
    draw_out = run(_tx, provider, shop, "-2000.00", "TRANSFER TO OWNER")
    draw_in = run(_tx, provider, home, "2000.00", "TRANSFER FROM NORTHWIND")
    # filed as revenue by the deposit default before the owner's leg showed up
    put_in = run(_tx, provider, shop, "500.00", "DEPOSIT", category_id=names["Sales & services"])
    put_out = run(_tx, provider, home, "-500.00", "TO NORTHWIND")
    # wages paid straight to the owner: an expense in the business, income at home
    wage_out = run(
        _tx, provider, shop, "-1500.00", "OWNER PAY", category_id=names["Wages & payroll"]
    )
    wage_in = run(_tx, provider, home, "1500.00", "OWNER PAY")

    assert run(business.link_owner_transfers, provider) == 2

    out, inn = run(_get, provider, draw_out.id), run(_get, provider, draw_in.id)
    assert out.matched_transfer_id == inn.id and out.is_transfer and inn.is_transfer
    assert out.category_id == names["Owner draws"]
    assert inn.category_id == run(_categories, provider, OWNER_USER_ID)["Transfers"]
    assert run(_get, provider, put_in.id).category_id == names["Owner contributions"]
    assert run(_get, provider, put_out.id).matched_transfer_id == put_in.id
    for wage in (wage_out, wage_in):
        assert run(_get, provider, wage.id).matched_transfer_id is None
    assert run(_get, provider, wage_out.id).category_id == names["Wages & payroll"]
    assert run(business.link_owner_transfers, provider) == 0  # nothing paired twice


def test_a_paycheck_already_filed_as_salary_is_never_paired(client, run, provider) -> None:
    biz, shop, home = run(_pairing_books, provider)
    salary = run(_categories, provider, OWNER_USER_ID)["Salary & Income"]
    run(_tx, provider, shop, "-900.00", "PAY OWNER")
    paycheck = run(_tx, provider, home, "900.00", "PAY FROM NORTHWIND", category_id=salary)
    assert run(business.link_owner_transfers, provider) == 0
    assert run(_get, provider, paycheck.id).category_id == salary


def test_the_deposit_default_files_only_unclaimed_posted_deposits(client, run, provider) -> None:
    biz, shop, home = run(_pairing_books, provider)
    names = run(_categories, provider, biz.id)
    sale = run(_tx, provider, shop, "250.00", "CLIENT B")
    pending = run(_tx, provider, shop, "75.00", "CLIENT C", is_pending=True)
    refund = run(_tx, provider, shop, "20.00", "REFUND", category_id=names["Supplies"])
    transfer = run(_tx, provider, shop, "60.00", "FROM SAVINGS", is_transfer=True)
    spend = run(_tx, provider, shop, "-30.00", "SUPPLIES")
    at_home = run(_tx, provider, home, "40.00", "GIFT")
    ids = [t.id for t in (sale, pending, refund, transfer, spend, at_home)]

    profile = run(provider.profiles.get_profile, biz.id)
    assert run(business.apply_deposit_default, provider, profile, ids) == 1
    assert run(_get, provider, sale.id).category_id == names["Sales & services"]
    assert run(_get, provider, refund.id).category_id == names["Supplies"]
    for untouched in (pending, transfer, spend, at_home):
        assert run(_get, provider, untouched.id).category_id is None
    personal = run(provider.profiles.get_profile, OWNER_USER_ID)
    assert run(business.apply_deposit_default, provider, personal, ids) == 0

    profile.settings = {**profile.settings, profile_service.DEPOSIT_DEFAULT: False}
    another = run(_tx, provider, shop, "10.00", "CLIENT D")
    assert run(business.apply_deposit_default, provider, profile, [another.id]) == 0


# --- sync: each transaction to its account's books ----------------------------------


async def test_sync_files_each_account_in_its_own_books(env) -> None:  # noqa: F811
    home, shop = (
        account("ACT-home", name="Home 0001", mask="0001"),
        account("ACT-shop", name="Shop 0002", mask="0002"),
    )
    env.bank.answer = ExternalAccountSet(
        accounts=[home, shop], transactions=[tx("T0", "ACT-shop", "-1.00", "OPENING", 30)]
    )
    await env.sync()
    shop_account = next(a for a in await env.accounts() if a.external_id == "ACT-shop")
    biz = await profile_service.create_business_profile(
        env.provider,
        "Northwind",
        household=env.user_id,
        session_factory=env.provider._session_factory,
    )
    await business.move_account(env.provider, shop_account, biz)

    later = [
        tx("T0", "ACT-shop", "-1.00", "OPENING", 30),
        tx("T1", "ACT-shop", "-45.10", "SHELL OIL 5551", 2),
        tx("T2", "ACT-shop", "900.00", "STRIPE PAYOUT", 2),
        tx("T3", "ACT-shop", "-250.00", "ONLINE TRANSFER TO CHK 0001", 1),
        tx("T4", "ACT-home", "250.00", "ONLINE TRANSFER FROM CHK 0002", 1),
        tx("T5", "ACT-shop", "-1500.00", "GUSTO PAYROLL", 1),
        tx("T6", "ACT-home", "1500.00", "GUSTO PAYROLL", 1),
        tx("T7", "ACT-shop", "120.00", "CLIENT DEPOSIT", 1, pending=True),
    ]
    env.bank.answer = ExternalAccountSet(accounts=[home, shop], transactions=later)
    result = await env.sync()
    assert not result.errors and not result.warnings

    async def books(profile_id: UUID) -> dict[str, Transaction]:
        txs = await env.provider.transactions.list_transactions(profile_id, limit=100)
        return {t.original_description: t for t in txs}

    names = {v: k for k, v in (await _categories(env.provider, biz.id)).items()}
    at_shop, at_home = await books(biz.id), await books(env.user_id)
    assert set(at_shop) == {
        "OPENING",
        "SHELL OIL 5551",
        "STRIPE PAYOUT",
        "ONLINE TRANSFER TO CHK 0001",
        "GUSTO PAYROLL",
        "CLIENT DEPOSIT",
    }
    assert set(at_home) == {"ONLINE TRANSFER FROM CHK 0002", "GUSTO PAYROLL"}
    assert names[at_shop["SHELL OIL 5551"].category_id] == "Vehicle & fuel"
    assert names[at_shop["STRIPE PAYOUT"].category_id] == "Sales & services"
    draw = at_shop["ONLINE TRANSFER TO CHK 0001"]
    assert names[draw.category_id] == "Owner draws"
    assert draw.matched_transfer_id == at_home["ONLINE TRANSFER FROM CHK 0002"].id
    assert names[at_shop["GUSTO PAYROLL"].category_id] == "Wages & payroll"
    assert at_shop["GUSTO PAYROLL"].matched_transfer_id is None
    assert at_home["GUSTO PAYROLL"].matched_transfer_id is None
    assert at_shop["CLIENT DEPOSIT"].category_id is None  # pending: waits

    # It posts: now it's revenue
    later[-1] = tx("T7", "ACT-shop", "120.00", "CLIENT DEPOSIT", 1)
    env.bank.answer = ExternalAccountSet(accounts=[home, shop], transactions=later)
    await env.sync()
    deposit = (await books(biz.id))["CLIENT DEPOSIT"]
    assert names[deposit.category_id] == "Sales & services"


async def test_a_new_bank_account_can_go_straight_to_a_business(env) -> None:  # noqa: F811
    env.bank.answer = ExternalAccountSet(accounts=[account("ACT-home")], transactions=[])
    await env.sync()
    biz = await profile_service.create_business_profile(
        env.provider,
        "Northwind",
        household=env.user_id,
        session_factory=env.provider._session_factory,
    )
    connection = await env.provider.bank_connections.get_connection(env.connection.id)
    held = account("ACT-new", name="Everyday Checking 9999", mask="9999")
    connection.pending_accounts = [PendingAccount(account=held, suggested_ids=[])]
    await env.provider.bank_connections.update_connection(connection)
    env.bank.answer = ExternalAccountSet(accounts=[account("ACT-home"), held], transactions=[])

    try:
        await env.service.add_pending_account(env.connection.id, env.user_id, "ACT-new", uuid4())
    except ValueError as exc:
        assert "no longer exist" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("unknown books were accepted")

    await env.service.add_pending_account(env.connection.id, env.user_id, "ACT-new", biz.id)
    in_business = await env.provider.accounts.list_accounts(biz.id, include_inactive=True)
    assert [a.external_id for a in in_business] == ["ACT-new"]


async def test_a_connection_added_in_a_business_adds_its_new_accounts_there(env) -> None:  # noqa: F811
    home = account("ACT-home", name="Home 0001", mask="0001")
    env.bank.answer = ExternalAccountSet(accounts=[home], transactions=[])
    await env.sync()
    biz = await profile_service.create_business_profile(
        env.provider,
        "Northwind",
        household=env.user_id,
        session_factory=env.provider._session_factory,
    )

    async def connect(books: UUID) -> None:
        added = await env.provider.bank_connections.create_connection(
            BankConnection(
                user_id=env.user_id,
                provider_name="scripted",
                institution_name="SimpleFIN (bridge)",
                encrypted_credentials=encrypt_credentials(f"token-{books}"),
            )
        )
        await env.service.sync_connection(
            added.id, env.user_id, trigger="initial", new_accounts_to=books
        )

    shop = account("ACT-shop", name="Shop 0002", mask="0002")
    env.bank.answer = ExternalAccountSet(
        accounts=[home, shop], transactions=[tx("T1", "ACT-shop", "-9.00", "FUEL", 1)]
    )
    await connect(biz.id)
    assert [a.external_id for a in await env.accounts()] == ["ACT-home"]  # not doubled
    in_business = await env.provider.accounts.list_accounts(biz.id, include_inactive=True)
    assert [a.external_id for a in in_business] == ["ACT-shop"]
    (fuel,) = await env.provider.transactions.list_transactions(biz.id, limit=10)
    assert fuel.original_description == "FUEL"

    # Books that aren't the household's mean personal
    env.bank.answer = ExternalAccountSet(
        accounts=[account("ACT-x", name="Other 0003", mask="0003")]
    )
    await connect(uuid4())
    assert {a.external_id for a in await env.accounts()} == {"ACT-home", "ACT-x"}


def test_every_book_shows_the_bank_connection_and_can_add_one(client, run, provider) -> None:
    from kash.main import app
    from kash.web.deps import get_bank_providers
    from tests.fakes import ScriptedBankProvider

    home = account("ACT-home", name="Home 0001", mask="0001")
    bank = ScriptedBankProvider(ExternalAccountSet(accounts=[home]))
    app.dependency_overrides[get_bank_providers] = lambda: {"scripted": bank}
    _add_business(client)  # and switches to it
    biz = _business(run, provider)
    page = client.get("/accounts").text
    assert "Connect SimpleFIN" in page and "The accounts it finds go to" in page

    client.get("/accounts", params={"profile": str(OWNER_USER_ID)})
    client.post("/connections/create", data={"token": "t1", "provider_type": "scripted"})
    client.get("/accounts", params={"profile": str(biz.id)})
    page = client.get("/accounts").text  # Personal's connection shows in the business too
    assert "Sync with Bank" in page and "Connect SimpleFIN" not in page
    assert "You're already connected" in page

    # A second token anyway (it sees the same accounts): only what's new is added, here

    bank.answer = ExternalAccountSet(
        accounts=[home, account("ACT-shop", name="Shop 0002", mask="0002")]
    )
    client.post("/connections/create", data={"token": "t2", "provider_type": "scripted"})
    assert [a.external_id for a in run(provider.accounts.list_accounts, biz.id)] == ["ACT-shop"]
    personal = run(provider.accounts.list_accounts, OWNER_USER_ID)
    assert [a.external_id for a in personal] == ["ACT-home"]
