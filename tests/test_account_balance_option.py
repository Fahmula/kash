"""Hide an account from the dashboard balance; it still counts as an asset."""

from decimal import Decimal

from kash.owner import OWNER_USER_ID
from tests.test_ui import _account


def _update(client, acc, **fields):
    data = {"name": acc.name, "account_type": acc.account_type.value} | fields
    return client.post(f"/accounts/{acc.id}/update", data=data, follow_redirects=False)


def test_hidden_account_leaves_the_dashboard_balance_but_not_net_worth(
    client, run, provider
) -> None:
    everyday = _account(run, provider, name="Everyday Checking", balance="1000.00")
    goal = _account(run, provider, name="House Fund", balance="5000.00")

    summary = run(provider.dashboard.get_summary, OWNER_USER_ID)
    assert summary.total_banking_balance == Decimal("6000.00")

    _update(client, goal, balance_option="1")  # box unticked
    assert run(provider.accounts.get_account, goal.id).show_in_balance is False
    assert run(provider.accounts.get_account, everyday.id).show_in_balance is True

    summary = run(provider.dashboard.get_summary, OWNER_USER_ID)
    assert summary.total_banking_balance == Decimal("1000.00")
    assert summary.available_funds == Decimal("1000.00")
    assert summary.total_net_worth == Decimal("6000.00")  # still an asset

    dashboard = client.get("/").text
    assert "$1,000.00" in dashboard and "$6,000.00" not in dashboard
    accounts = client.get("/accounts").text
    assert "Hidden on dashboard" in accounts and "$5,000.00" in accounts


def test_ticking_it_again_brings_it_back_and_other_edits_keep_it(client, run, provider) -> None:
    goal = _account(run, provider, name="House Fund", balance="5000.00")
    _update(client, goal, balance_option="1")
    _update(client, goal, name="Renamed")  # a form without the option doesn't change it
    assert run(provider.accounts.get_account, goal.id).show_in_balance is False
    _update(client, goal, name="Renamed", balance_option="1", show_in_balance="1")
    acc = run(provider.accounts.get_account, goal.id)
    assert acc.show_in_balance is True and acc.name == "Renamed"
    assert run(provider.dashboard.get_summary, OWNER_USER_ID).total_banking_balance == Decimal(
        "5000.00"
    )
