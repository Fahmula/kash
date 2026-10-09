"""Income/spending exclude transfers; dashboard period selector and transaction modal."""

from datetime import date, timedelta
from decimal import Decimal

from kash.domain.models import AccountType
from kash.owner import OWNER_USER_ID
from kash.services.ledger import calculate_cashflow, counts_as_cash_flow
from kash.services.transfers import link_transfers
from kash.web.deps import dashboard_range
from tests.test_ui import _account, _tx


def _category(run, provider, name):
    cats = run(provider.categories.list_categories, OWNER_USER_ID, include_hidden=True)
    return next(c for c in cats if c.name == name)


def test_default_transfer_categories_are_flagged(client, run, provider) -> None:
    assert _category(run, provider, "Transfers").is_transfer
    assert _category(run, provider, "Credit Card Payment").is_transfer
    assert not _category(run, provider, "Groceries").is_transfer


def test_transfer_category_is_not_income(client, run, provider) -> None:
    acc = _account(run, provider)
    transfers = _category(run, provider, "Transfers")
    salary = _tx(run, provider, acc, "Payroll", "2000.00")
    moved = _tx(run, provider, acc, "Transfer from savings", "500.00", category_id=transfers.id)

    assert counts_as_cash_flow(salary, {transfers.id})
    assert not counts_as_cash_flow(moved, {transfers.id})
    flow = calculate_cashflow([salary, moved], transfer_category_ids={transfers.id})
    assert flow.income == Decimal("2000.00")

    summary = run(provider.dashboard.get_summary, OWNER_USER_ID)
    assert summary.monthly_income == Decimal("2000.00")


def test_link_transfers_pairs_legs_across_accounts(client, run, provider) -> None:
    checking = _account(run, provider, name="Checking")
    savings = _account(run, provider, name="Savings", account_type=AccountType.SAVINGS)
    out_leg = _tx(run, provider, checking, "Online transfer", "-500.00")
    in_leg = _tx(run, provider, savings, "Deposit", "500.00", when=date.today() - timedelta(days=1))
    other = _tx(run, provider, savings, "Interest", "1.25")

    assert run(link_transfers, provider, OWNER_USER_ID) == 1
    out_leg = run(provider.transactions.get_transaction, out_leg.id)
    in_leg = run(provider.transactions.get_transaction, in_leg.id)
    other = run(provider.transactions.get_transaction, other.id)
    assert out_leg.is_transfer and out_leg.matched_transfer_id == in_leg.id
    assert in_leg.is_transfer and in_leg.matched_transfer_id == out_leg.id
    assert not other.is_transfer

    summary = run(provider.dashboard.get_summary, OWNER_USER_ID)
    assert summary.monthly_income == Decimal("1.25")
    assert summary.monthly_expenses == Decimal("0")

    # Running it again links nothing new.
    assert run(link_transfers, provider, OWNER_USER_ID) == 0


def test_same_account_amounts_are_not_paired(client, run, provider) -> None:
    acc = _account(run, provider)
    _tx(run, provider, acc, "Refund", "20.00")
    _tx(run, provider, acc, "Purchase", "-20.00")
    assert run(link_transfers, provider, OWNER_USER_ID) == 0


def test_dashboard_range() -> None:
    today = date(2026, 9, 28)
    this = dashboard_range(None, today)
    assert this.is_current and (this.start, this.end) == (date(2026, 9, 1), today)
    assert (this.compare_start, this.compare_end) == (date(2026, 8, 1), date(2026, 8, 28))

    past = dashboard_range("2026-07", today)
    assert not past.is_current
    assert (past.start, past.end) == (date(2026, 7, 1), date(2026, 7, 31))
    assert (past.compare_start, past.compare_end) == (date(2026, 6, 1), date(2026, 6, 30))
    assert past.compare_label == "vs June"

    assert dashboard_range("garbage", today).month.period == "2026-09"
    assert dashboard_range(None, date(2026, 3, 31)).compare_end == date(2026, 2, 28)


def test_dashboard_month_selector_and_balance_only(client, run, provider) -> None:
    acc = _account(run, provider)
    last_month = date.today().replace(day=1) - timedelta(days=5)
    _tx(run, provider, acc, "Old paycheck", "900.00", when=last_month)
    _account(run, provider, name="Brokerage", balance="50000", account_type=AccountType.INVESTMENT)
    _account(run, provider, name="Visa", balance="1200", account_type=AccountType.CREDIT_CARD)

    html = client.get("/").text
    assert "Total Banking Balance" in html
    for gone in ("Net Worth", "Investments:", "Debt:", "Last 3 months"):
        assert gone not in html
    assert f'value="{last_month:%Y-%m}"' in html  # month dropdown lists months with data

    past = client.get(f"/?period={last_month:%Y-%m}")
    assert past.status_code == 200
    assert f'<option value="{last_month:%Y-%m}" selected' in past.text
    assert "$900.00" in past.text
    assert f"start={last_month.replace(day=1).isoformat()}" in past.text


def test_income_split_and_refunds(client, run, provider) -> None:
    """Salary vs other income; paybacks in a spending category reduce spending."""
    acc = _account(run, provider)
    salary = _category(run, provider, "Salary & Income")
    groceries = _category(run, provider, "Groceries")
    _tx(run, provider, acc, "ACME PAYROLL", "3000.00", category_id=salary.id)
    _tx(run, provider, acc, "Zelle from brother", "580.00")  # uncategorized -> other income
    _tx(run, provider, acc, "Grocery run", "-575.00", category_id=groceries.id)
    _tx(run, provider, acc, "Zelle from roommate", "100.00", category_id=groceries.id)  # payback

    summary = run(provider.dashboard.get_summary, OWNER_USER_ID)
    assert summary.monthly_earned == Decimal("3000.00")
    assert summary.monthly_other_income == Decimal("580.00")
    assert summary.monthly_income == Decimal("3580.00")
    assert summary.monthly_refunds == Decimal("100.00")
    assert summary.monthly_expenses == Decimal("475.00")
    assert summary.monthly_surplus == Decimal("3105.00")  # same as all money in minus out

    html = client.get("/").text
    assert "$3,580.00" in html  # one Income number on the card
    assert "Salary $3,000" not in html
    assert "1 deposit needs a category" in html
    assert "after $100 refunds" in html

    earned = client.get("/transactions?type=earned").text
    assert "ACME PAYROLL" in earned and "Zelle from brother" not in earned
    other = client.get("/transactions?type=other_income").text
    assert "Zelle from brother" in other and "ACME PAYROLL" not in other
    expenses = client.get("/transactions?type=expense").text
    assert "Grocery run" in expenses and "Zelle from roommate" in expenses


def test_p2p_payments_are_not_transfers(client, run, provider) -> None:
    from kash.services.rules.default_rules import UNIVERSAL_DEFAULT_RULES

    transfers = next(r for r in UNIVERSAL_DEFAULT_RULES if r["name"] == "Transfers")
    assert "Zelle" not in transfers["conditions"][0]["value"]

    acc = _account(run, provider)
    rules = run(provider.rules.list_rules, OWNER_USER_ID)
    assert any(r.name == "Person to Person" for r in rules)
    p2p = _category(run, provider, "Person to Person")
    assert not p2p.is_transfer

    sent = _tx(run, provider, acc, "Zelle payment to John", "-40.00")
    received = _tx(run, provider, acc, "Zelle payment from Mike", "580.00")
    run(provider.rules.apply_all_rules, OWNER_USER_ID)
    assert run(provider.transactions.get_transaction, sent.id).category_id == p2p.id
    assert run(provider.transactions.get_transaction, received.id).category_id is None

    summary = run(provider.dashboard.get_summary, OWNER_USER_ID)
    assert summary.monthly_other_income == Decimal("580.00")
    assert summary.monthly_expenses == Decimal("40.00")


def test_dashboard_recent_transactions_open_modal(client, run, provider) -> None:
    acc = _account(run, provider, name="Joe's Checking")
    _tx(run, provider, acc, "Trader Joe's", "-12.00")
    html = client.get("/").text
    assert 'id="tx-modal"' in html or "function openTxModal" in html
    assert "openTxModal(" in html
    assert "Trader Joe\\u0027s" in html
    assert "Joe\\u0027s Checking" in html
    assert 'id="tx_rule_section"' in html


def test_category_endpoint_sets_transfer_and_clears(client, run, provider) -> None:
    acc = _account(run, provider)
    groceries = _category(run, provider, "Groceries")
    tx = _tx(run, provider, acc, "Venmo from roommate", "300.00")

    resp = client.post(
        f"/transactions/{tx.id}/category",
        data={"category_id": str(groceries.id), "is_transfer": "on", "next": "/"},
        follow_redirects=False,
    )
    assert resp.status_code == 303 and resp.headers["location"] == "/"
    saved = run(provider.transactions.get_transaction, tx.id)
    assert saved.category_id == groceries.id and saved.is_transfer
    assert run(provider.dashboard.get_summary, OWNER_USER_ID).monthly_income == Decimal("0")

    client.post(f"/transactions/{tx.id}/category", data={"category_id": ""})
    saved = run(provider.transactions.get_transaction, tx.id)
    assert saved.category_id is None and not saved.is_transfer

    # External redirect targets are ignored.
    resp = client.post(
        f"/transactions/{tx.id}/category",
        data={"next": "https://evil.example"},
        follow_redirects=False,
    )
    assert resp.headers["location"] == "/transactions"


def test_create_rule_recategorizes_existing_matches(client, run, provider) -> None:
    acc = _account(run, provider)
    dining = _category(run, provider, "Groceries")
    first = _tx(run, provider, acc, "ZZ Local Cafe 123", "-8.00")
    second = _tx(run, provider, acc, "ZZ Local Cafe 456", "-9.00")
    unrelated = _tx(run, provider, acc, "Hardware", "-40.00")

    resp = client.post(
        f"/transactions/{first.id}/create-rule",
        data={
            "name": "Cafe",
            "category_id": str(dining.id),
            "field": "description",
            "op": "contains",
            "value": "ZZ Local Cafe",
            "apply_to_existing": "true",
            "next": "/",
        },
        follow_redirects=False,
    )
    assert resp.status_code == 303 and resp.headers["location"] == "/"
    assert run(provider.transactions.get_transaction, first.id).category_id == dining.id
    assert run(provider.transactions.get_transaction, second.id).category_id == dining.id
    assert run(provider.transactions.get_transaction, unrelated.id).category_id != dining.id


def test_needs_category_banner_and_filter(client, run, provider) -> None:
    acc = _account(run, provider)
    groceries = _category(run, provider, "Groceries")
    transfers = _category(run, provider, "Transfers")
    _tx(run, provider, acc, "Mystery shop", "-12.00")
    _tx(run, provider, acc, "Mystery deposit", "50.00")
    _tx(run, provider, acc, "Known shop", "-20.00", category_id=groceries.id)
    _tx(run, provider, acc, "Move to savings", "-100.00", category_id=transfers.id)
    _tx(run, provider, acc, "Flagged transfer", "-30.00", is_transfer=True)

    html = client.get("/").text
    assert "2 transactions this month need a category" in html
    assert "/transactions?category_id=none&start=" in html
    assert "1 deposit needs a category" in html

    listed = client.get("/transactions?category_id=none").text
    assert "Mystery shop" in listed and "Mystery deposit" in listed
    for hidden in ("Known shop", "Move to savings", "Flagged transfer"):
        assert hidden not in listed
    assert "Needs a category (2 transactions)" in listed
    assert '<option value="none" selected' in listed

    # Searching keeps the filters that came from a dashboard link.
    kept = client.get("/transactions?type=expense&start=2026-01-01").text
    assert '<input type="hidden" name="type" value="expense">' in kept
    assert '<input type="hidden" name="start" value="2026-01-01">' in kept


def test_no_banner_when_everything_is_categorized(client, run, provider) -> None:
    acc = _account(run, provider)
    groceries = _category(run, provider, "Groceries")
    _tx(run, provider, acc, "Known shop", "-20.00", category_id=groceries.id)
    html = client.get("/").text
    assert "need a category" not in html and "needs a category" not in html


def test_investment_account_counts_by_its_income_and_spending_setting(
    client, run, provider
) -> None:
    from kash.domain.models import AccountCashFlow

    checking = _account(run, provider, name="Checking")
    brokerage = _account(run, provider, name="Brokerage", account_type=AccountType.INVESTMENT)
    dividends = _category(run, provider, "Investments & Dividends")
    groceries = _category(run, provider, "Groceries")

    _tx(run, provider, checking, "Payroll", "2000.00")
    _tx(run, provider, brokerage, "DIVIDEND RECEIVED SPAXX", "205.85", category_id=dividends.id)
    # A rule gave the core purchase the dividends category too: still not income
    _tx(
        run, provider, brokerage, "PURCHASE INTO CORE ACCOUNT", "-2400.00", category_id=dividends.id
    )
    _tx(run, provider, brokerage, "YOU SOLD VTI", "300.00")  # uncategorized money in
    _tx(run, provider, brokerage, "Odd charge", "-5.00", category_id=groceries.id)

    def income_and_spending():
        summary = run(provider.dashboard.get_summary, OWNER_USER_ID)
        return summary.monthly_income, summary.monthly_expenses

    def set_mode(mode):
        acc = run(provider.accounts.get_account, brokerage.id)
        acc.cash_flow = mode
        run(provider.accounts.update_account, acc)

    # A new investment account starts at "Don't count"
    assert brokerage.cash_flow == AccountCashFlow.NONE
    assert income_and_spending() == (Decimal("2000.00"), Decimal("0"))

    set_mode(AccountCashFlow.INCOME)  # only money in with an Income category
    assert income_and_spending() == (Decimal("2205.85"), Decimal("0"))
    income = client.get(
        "/transactions?type=income",
        headers={"HX-Request": "true", "HX-Target": "tx-table-container"},
    ).text
    assert "DIVIDEND RECEIVED SPAXX" in income and "YOU SOLD VTI" not in income
    assert "PURCHASE INTO CORE" not in income

    # Everything; categories decide, so the purchase a rule put in an Income
    # category reduces income (fix the rule, or mark it Transfer)
    set_mode(AccountCashFlow.ALL)
    assert income_and_spending() == (Decimal("105.85"), Decimal("5.00"))


def test_account_income_and_spending_setting_is_saved_from_the_edit_form(
    client, run, provider
) -> None:
    from kash.domain.models import AccountCashFlow

    brokerage = _account(run, provider, name="Brokerage", account_type=AccountType.INVESTMENT)
    resp = client.post(
        f"/accounts/{brokerage.id}/update",
        data={"name": "Brokerage", "account_type": "investment", "cash_flow": "income"},
        follow_redirects=False,
    )
    assert resp.status_code == 303
    assert run(provider.accounts.get_account, brokerage.id).cash_flow == AccountCashFlow.INCOME

    page = client.get("/accounts").text
    assert "Income only" in page and 'name="cash_flow"' in page


def test_new_manual_accounts_get_a_default_setting(client, run, provider) -> None:
    from kash.domain.models import AccountCashFlow

    for kind in ("investment", "checking"):
        client.post("/accounts/new", data={"name": kind, "account_type": kind})
    accounts = {a.name: a for a in run(provider.accounts.list_accounts, OWNER_USER_ID)}
    assert accounts["investment"].cash_flow == AccountCashFlow.NONE
    assert accounts["checking"].cash_flow == AccountCashFlow.ALL


def test_income_card_breaks_income_down_by_category(client, run, provider) -> None:
    """Every Income-group category counts as income; the card lists each one."""
    from kash.services.ledger import income_by_category

    acc = _account(run, provider)
    salary = _category(run, provider, "Salary & Income")
    dividends = _category(run, provider, "Investments & Dividends")
    _tx(run, provider, acc, "ACME PAYROLL", "3000.00", category_id=salary.id)
    divi = _tx(run, provider, acc, "DIVIDEND", "205.85", category_id=dividends.id)
    gift = _tx(run, provider, acc, "Zelle from brother", "50.00")

    summary = run(provider.dashboard.get_summary, OWNER_USER_ID)
    assert summary.monthly_income == Decimal("3255.85")
    assert income_by_category([divi, gift], income_category_ids={dividends.id}) == {
        dividends.id: Decimal("205.85"),
        None: Decimal("50.00"),
    }

    html = client.get("/").text
    salary_at = html.index(">Salary &amp; Income</a>")
    dividends_at = html.index(">Investments &amp; Dividends</a>")
    uncategorized_at = html.index(">Uncategorized</a>")
    assert salary_at < dividends_at < uncategorized_at  # largest first, uncategorized last
    assert "$205.85" in html
    assert f"category_id={dividends.id}" in html
