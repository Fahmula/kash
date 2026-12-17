"""Page rendering and form workflows against a fresh database."""

from datetime import date, timedelta
from decimal import Decimal
from uuid import uuid4

from kash.domain.models import Account, AccountType, Transaction, TransactionType
from kash.owner import OWNER_USER_ID

# The transactions filter form's live update (HTMX, aimed at the list)
LIST_UPDATE = {"HX-Request": "true", "HX-Target": "tx-table-container"}


def _account(run, provider, name="Everyday Checking", balance="1000.00", **extra) -> Account:
    return run(
        provider.accounts.create_account,
        Account(
            user_id=OWNER_USER_ID,
            name=name,
            account_type=extra.pop("account_type", AccountType.CHECKING),
            current_balance=Decimal(balance),
            **extra,
        ),
    )


def _tx(run, provider, account: Account, description: str, amount: str, when=None, **extra):
    amt = Decimal(amount)
    return run(
        provider.transactions.create_transaction,
        Transaction(
            user_id=OWNER_USER_ID,
            account_id=account.id,
            date=when or date.today(),
            amount=amt,
            type=TransactionType.DEBIT if amt < 0 else TransactionType.CREDIT,
            original_description=description,
            clean_description=description,
            **extra,
        ),
    )


def test_all_pages_render_on_empty_database(client) -> None:
    for route in (
        "/",
        "/accounts",
        "/transactions",
        "/bills",
        "/budget",
        "/goals",
        "/categories",
        "/rules",
        "/reports",
        "/settings",
        "/more",
    ):
        response = client.get(route)
        assert response.status_code == 200, route


def test_dashboard_shows_real_data_only(client, run, provider) -> None:
    acc = _account(run, provider, balance="2500.00")
    _tx(run, provider, acc, "Grocery Store", "-86.24")
    _tx(run, provider, acc, "Payroll Deposit", "3000.00")

    html = client.get("/").text
    assert "Grocery Store" in html
    assert "Payroll Deposit" in html
    # Balance = 2500 + 3000 - 86.24 (manual account keeps a running balance)
    assert "$5,413.76" in html
    for fake in ("Alex", "Whole Foods", "Netflix", "$12,482.36", "Housing</span>"):
        assert fake not in html
    assert "Good morning" in html or "Good afternoon" in html or "Good evening" in html


def test_name_from_signup_in_greeting_and_settings(client) -> None:
    html = client.get("/").text
    assert ">Sam</div>" in html  # entered on "Create your account" (conftest)
    assert 'title="Sam">\n          S\n' in html  # header avatar shows the name's initial
    assert 'value="Sam"' in client.get("/settings").text

    resp = client.post("/settings/account", data={"name": "  Alex  "}, follow_redirects=False)
    assert "notice=Name+saved" in resp.headers["location"]
    assert ">Alex</div>" in client.get("/").text

    client.post("/settings/account", data={"name": ""})  # no name: plain greeting
    html = client.get("/").text
    assert ">Alex</div>" not in html and ("Good morning" in html or "Good" in html)


def test_transactions_search_and_htmx_partial(client, run, provider) -> None:
    acc = _account(run, provider)
    _tx(run, provider, acc, "Corner Coffee", "-4.50")
    _tx(run, provider, acc, "Hardware Store", "-40.00")

    full = client.get("/transactions?search=Coffee").text
    assert "Corner Coffee" in full
    assert "Hardware Store" not in full

    partial = client.get("/transactions?search=Hardware", headers=LIST_UPDATE)
    assert partial.status_code == 200
    assert 'id="tx-table-container"' in partial.text
    assert "Hardware Store" in partial.text
    assert "<!DOCTYPE html>" not in partial.text


def test_transaction_names_with_quotes_are_safe_in_js(client, run, provider) -> None:
    acc = _account(run, provider, name="Joe's Checking")
    _tx(run, provider, acc, "Trader Joe's", "-12.00")
    html = client.get("/transactions").text
    # Apostrophes must be JSON-escaped inside onclick handlers, never raw.
    assert "openTxModal(" in html
    assert "Trader Joe\\u0027s" in html
    accounts_html = client.get("/accounts").text
    assert "Joe\\u0027s Checking" in accounts_html


def test_create_transaction_post(client, run, provider) -> None:
    acc = _account(run, provider)
    cats = run(provider.categories.list_categories, OWNER_USER_ID)
    resp = client.post(
        "/transactions/new",
        data={
            "date": "2026-04-15",
            "description": "Phone Test Coffee",
            "amount": "-6.75",
            "account_id": str(acc.id),
            "category_id": str(cats[0].id),
        },
        headers={"HX-Request": "true"},
    )
    assert resp.status_code == 200
    assert "Phone Test Coffee" in resp.text
    assert "-$6.75" in resp.text


def test_create_account_post(client, run, provider) -> None:
    resp = client.post(
        "/accounts/new",
        data={"name": "Rainy Day", "account_type": "savings", "starting_balance": "5000.00"},
        follow_redirects=False,
    )
    assert resp.status_code == 303
    assert resp.headers["location"] == "/accounts"
    names = [a.name for a in run(provider.accounts.list_accounts, OWNER_USER_ID)]
    assert "Rainy Day" in names


def test_invalid_account_type_shows_error(client) -> None:
    resp = client.post(
        "/accounts/new",
        data={"name": "Weird", "account_type": "spaceship"},
        follow_redirects=True,
    )
    assert resp.status_code == 200
    assert "valid account type" in resp.text


def test_toggle_account_keeps_transactions(client, run, provider) -> None:
    acc = _account(run, provider)
    _tx(run, provider, acc, "Keep Me", "-10.00")

    client.post(f"/accounts/{acc.id}/toggle-sync")
    assert run(provider.accounts.get_account, acc.id).is_active is False
    assert "Keep Me" not in client.get("/transactions").text  # hidden while excluded

    client.post(f"/accounts/{acc.id}/toggle-sync")
    assert run(provider.accounts.get_account, acc.id).is_active is True
    assert "Keep Me" in client.get("/transactions").text  # history is back


def test_edit_account(client, run, provider) -> None:
    acc = _account(run, provider)
    resp = client.post(
        f"/accounts/{acc.id}/update",
        data={"name": "Brokerage", "account_type": "investment"},
        follow_redirects=True,
    )
    assert resp.status_code == 200
    edited = run(provider.accounts.get_account, acc.id)
    assert edited.name == "Brokerage"
    assert edited.account_type == AccountType.INVESTMENT


def test_bills_page_and_create_bill(client) -> None:
    html = client.get("/bills").text
    assert "No bills yet" in html
    due = (date.today() + timedelta(days=3)).isoformat()
    resp = client.post(
        "/bills/new",
        data={
            "name": "Water Utility",
            "expected_amount": "49.99",
            "frequency": "monthly",
            "next_due_date": due,
        },
        follow_redirects=True,
    )
    assert resp.status_code == 200
    assert "Water Utility" in resp.text
    assert "$49.99" in resp.text


def test_bill_candidate_actions_do_not_crash(client) -> None:
    candidate_id = uuid4()
    assert client.post(f"/bills/candidates/{candidate_id}/dismiss").status_code == 200
    resp = client.post(f"/bills/candidates/{candidate_id}/accept")
    assert resp.status_code == 200


def test_budget_set_and_progress(client, run, provider) -> None:
    acc = _account(run, provider)
    cats = {c.name: c for c in run(provider.categories.list_categories, OWNER_USER_ID)}
    groceries = cats["Groceries"]
    _tx(run, provider, acc, "Market", "-120.00", category_id=groceries.id)

    period = date.today().strftime("%Y-%m")
    resp = client.post(
        "/budget/set",
        data={"category_id": str(groceries.id), "amount": "400.00", "period": period},
        follow_redirects=False,
    )
    assert resp.status_code == 303
    assert resp.headers["location"] == f"/budget?month={period}"

    html = client.get(f"/budget?month={period}").text
    assert "Groceries" in html
    assert "$120.00" in html

    # Income categories are never offered as spending budgets
    assert "Salary &amp; Income</option>" not in html


def test_budget_month_navigation(client) -> None:
    resp = client.get("/budget?month=2025-04")
    assert resp.status_code == 200
    assert "April 2025" in resp.text
    assert client.get("/budget?month=garbage").status_code == 200


def test_reports_use_only_selected_month(client, run, provider) -> None:
    acc = _account(run, provider)
    _tx(run, provider, acc, "Old Paycheck", "1000.00", when=date(2025, 1, 15))
    html = client.get("/reports?period=2025-02").text
    assert "$1,000.00" not in html  # no fallback to other months' numbers
    html_jan = client.get("/reports?period=2025-01").text
    assert "$1,000.00" in html_jan


def test_goals_screen_and_creation(client) -> None:
    resp = client.post(
        "/goals/new",
        data={
            "name": "House Downpayment",
            "target_amount": "50000.00",
            "current_amount": "12000.00",
            "target_date": "2027-06-30",
        },
        follow_redirects=True,
    )
    assert resp.status_code == 200
    assert "House Downpayment" in resp.text


def test_transactions_csv_export(client, run, provider) -> None:
    acc = _account(run, provider)
    _tx(run, provider, acc, "Bookshop", "-15.00")
    resp = client.get("/transactions/export.csv")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/csv")
    assert "Bookshop" in resp.text
    assert "-15.00" in resp.text


def test_mobile_income_expense_cards_expand_to_details(client, run, provider) -> None:
    cats = {c.name: c for c in run(provider.categories.list_categories, OWNER_USER_ID)}
    acc = _account(run, provider)
    _tx(run, provider, acc, "Payroll", "2000", category_id=cats["Salary & Income"].id)
    _tx(run, provider, acc, "Market", "-300", category_id=cats["Groceries"].id)
    _tx(run, provider, acc, "Store refund", "25", category_id=cats["Groceries"].id)

    mobile = client.get("/").text.split("DESKTOP VIEW")[0]
    assert "net cash flow" not in mobile  # the Surplus/Deficit pill covers it
    assert mobile.count('class="kash-card-details') == 2
    assert 'aria-label="Income details"' in mobile and 'aria-label="Expense details"' in mobile
    assert "Last month" in mobile and "Salary" in mobile
    assert "Refunds" in mobile and "-$25.00" in mobile and "Before refunds" in mobile
    assert "Top category" in mobile and "Groceries" in mobile

    past = client.get("/?period=2020-01").text.split("DESKTOP VIEW")[0]
    assert "December" in past  # a past month names the month it is compared with


def test_negative_net_flow_is_called_a_deficit(client, run, provider) -> None:
    acc = _account(run, provider)
    _tx(run, provider, acc, "Payroll", "1200")
    _tx(run, provider, acc, "Rent", "-1433.44")

    mobile, desktop = client.get("/").text.split("DESKTOP VIEW")
    assert "↓ $233.44 Deficit" in mobile
    assert ">Deficit</span>" in desktop and "Net deficit" in desktop
    assert ">Surplus</span>" not in desktop and "Net surplus" not in desktop
    reports = client.get("/reports").text
    assert "Net deficit" in reports and "Deficit: $233.44" in reports and "Surplus:" not in reports


def test_balance_card_shows_change_since_last_month(client, run, provider) -> None:
    acc = _account(run, provider, balance="1000")
    _tx(run, provider, acc, "Paycheck", "250", when=date.today())

    mobile = client.get("/").text.split("DESKTOP VIEW")[0]
    assert "$1,250.00" in mobile
    assert "↑ $250.00 (25.0%)" in mobile and "this month" in mobile
    assert '<svg viewBox="0 0 100 40"' in mobile  # the trend line

    last = (date.today().replace(day=1) - timedelta(days=1)).strftime("%Y-%m")
    past = client.get(f"/?period={last}").text.split("DESKTOP VIEW")[0]
    assert "Total Banking Balance ·" in past and "$1,000.00" in past  # that month's closing balance


def test_transactions_grouped_by_day_newest_first(client, run, provider) -> None:
    from datetime import timedelta

    acc = _account(run, provider)
    _tx(run, provider, acc, "Old Lunch", "-12.00", when=date.today() - timedelta(days=5))
    _tx(run, provider, acc, "Today Coffee", "-4.50")
    _tx(run, provider, acc, "Today Gas", "-30.00")

    html = client.get("/transactions", headers=LIST_UPDATE).text
    assert html.count("<section") == 2  # one card per day
    assert html.index("Today") < html.index("Today Coffee") < html.index("Old Lunch")
    assert "> · 2</span>" in html and "> · 1</span>" in html  # count after the date
    assert "-$34.50" in html and "-$12.00" in html  # each day's total


def test_pending_transactions_show_a_pill(client, run, provider) -> None:
    acc = _account(run, provider)
    _tx(run, provider, acc, "YMCA", "-112.00", is_pending=True)
    html = client.get("/transactions", headers=LIST_UPDATE).text
    assert "Pending: not posted by the bank yet" in html


def test_transactions_month_picker(client, run, provider) -> None:
    acc = _account(run, provider)
    _tx(run, provider, acc, "August Rent", "-900.00", when=date(2026, 8, 3))
    _tx(run, provider, acc, "September Rent", "-900.00", when=date(2026, 9, 3))

    html = client.get("/transactions?month=2026-09").text
    assert "September Rent" in html and "August Rent" not in html
    assert '<option value="2026-09" selected>Sep 2026</option>' in html
    assert '<option value="2026-08" >Aug 2026</option>' in html  # months with data are listed
    assert "kashTxMonth('2026-08')" in html and "kashTxMonth('2026-10')" in html
    assert "Filtered by" not in html  # the picker shows the month; no banner

    everything = client.get("/transactions").text
    assert "August Rent" in everything and "September Rent" in everything
    assert '<option value="" selected>All months</option>' in everything
    assert "Previous month" not in everything


def test_dashboard_month_range_shows_in_month_picker(client, run, provider) -> None:
    acc = _account(run, provider)
    _tx(run, provider, acc, "September Rent", "-900.00", when=date(2026, 9, 3))

    html = client.get("/transactions?type=expense&start=2026-09-01&end=2026-09-30").text
    assert '<option value="2026-09" selected>Sep 2026</option>' in html
    assert 'name="start"' not in html  # the month picker carries the range
    assert "September 2026: Expenses" in html  # the type filter banner names the month

    partial = client.get("/transactions?start=2026-09-05&end=2026-09-20").text
    assert 'name="start" value="2026-09-05"' in partial  # not a whole month: range kept


def test_new_transaction_button_has_a_label_even_when_icon_only(client) -> None:
    html = client.get("/transactions").text
    assert 'class="kash-action kash-add" onclick="add_tx_modal.showModal()"' in html
    assert 'aria-label="New Transaction"' in html
    assert "<span>New Transaction</span>" in html


def test_transaction_filters_open_for_filtered_links(client) -> None:
    for query, expanded in [("", "false"), ("?category_id=none", "true")]:
        html = client.get(f"/transactions{query}").text
        toggle = html.split('aria-controls="tx-filters"', 1)[1].split(">", 1)[0]
        assert f'aria-expanded="{expanded}"' in toggle
        filters = html.split('id="tx-filters"', 1)[1].split("</form>", 1)[0]
        assert 'name="category_id"' in filters
        assert 'name="account_id"' in filters
