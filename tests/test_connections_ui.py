"""Bank connection pages and routes (bank sync uses the in-test fake provider)."""

import re
from decimal import Decimal

from kash.owner import OWNER_USER_ID
from tests.fakes import MOCK_BALANCE_AS_OF


def test_connections_are_managed_on_accounts(client):
    resp = client.get("/accounts")
    assert resp.status_code == 200
    assert "Connect SimpleFIN" in resp.text
    assert "add-connection-modal" in resp.text
    assert "AES-256-GCM" in resp.text  # the encryption note
    assert "Mock" not in resp.text
    assert "Demo" not in resp.text


def test_old_connections_page_goes_to_accounts(client):
    resp = client.get("/connections", follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"] == "/accounts"


def test_nothing_links_to_the_old_connections_page(client):
    for route in ("/more", "/settings", "/accounts"):
        assert 'href="/connections"' not in client.get(route).text, route


def test_settings_page_has_no_bank_sync_form(client):
    """Bank connections are managed from Accounts, not Settings."""
    resp = client.get("/settings")
    assert resp.status_code == 200
    assert 'action="/connections/create"' not in resp.text
    assert "Bank Synchronization" not in resp.text
    assert 'href="/transactions/export.csv"' in resp.text


def test_create_connection_and_sync(client, run, provider):
    resp = client.post(
        "/connections/create",
        data={"token": "mock_token_fidelity", "provider_type": "mock"},
        follow_redirects=False,
    )
    assert resp.status_code == 303
    assert resp.headers["location"] == "/accounts?synced=1"

    conns = run(provider.bank_connections.list_connections, OWNER_USER_ID)
    assert len(conns) == 1
    accounts = run(provider.accounts.list_accounts, OWNER_USER_ID)
    assert accounts, "sync should have created the linked accounts"


def test_synced_balances_are_not_double_counted(client, run, provider):
    """Linked accounts must show the bank's balance, not bank balance + imported transactions."""
    client.post("/connections/create", data={"token": "mock_token_chase", "provider_type": "mock"})
    accounts = {a.name: a for a in run(provider.accounts.list_accounts, OWNER_USER_ID)}
    checking = accounts["Mock Premier Checking"]
    assert checking.current_balance == Decimal("5432.1000")

    conn = run(provider.bank_connections.list_connections, OWNER_USER_ID)[0]
    client.post(f"/connections/{conn.id}/sync")
    again = run(provider.accounts.get_account, checking.id)
    assert again.current_balance == Decimal("5432.1000")


def test_balance_date_is_stored_and_shown_per_account(client, run, provider):
    client.post("/connections/create", data={"token": "mock_token_chase", "provider_type": "mock"})
    accounts = {a.name: a for a in run(provider.accounts.list_accounts, OWNER_USER_ID)}
    stored = accounts["Mock Premier Checking"].balance_as_of
    assert stored is not None and stored.replace(tzinfo=None) == MOCK_BALANCE_AS_OF.replace(
        tzinfo=None
    )
    assert accounts["Mock High Yield Savings"].balance_as_of is None  # bank gave none

    page = client.get("/accounts").text
    assert "as of " in page and "balance date unknown" in page
    as_of = re.search(r"as of (.*?)</div>", page).group(1)
    assert re.search(r"\d{1,2}:\d{2}", as_of), as_of  # the time, not just the date
    assert "hidden" not in as_of  # on phones too


def test_accounts_shows_every_connection_and_its_error(client, run, provider):
    from kash.domain.models import BankConnectionStatus

    for token in ("mock_token_chase", "mock_token_fidelity"):
        client.post("/connections/create", data={"token": token, "provider_type": "mock"})
    conns = run(provider.bank_connections.list_connections, OWNER_USER_ID)
    assert len(conns) == 2
    broken = conns[1].model_copy(
        update={
            "status": BankConnectionStatus.REAUTH_REQUIRED,
            "last_error_message": "Access revoked at the bank",
        }
    )
    run(provider.bank_connections.update_connection, broken)

    page = client.get("/accounts").text
    for conn in conns:
        assert f'action="/connections/{conn.id}/delete"' in page
    assert "Re-auth required" in page and "Access revoked at the bank" in page


def test_create_connection_empty_token(client):
    resp = client.post(
        "/connections/create",
        data={"token": "", "provider_type": "mock"},
        follow_redirects=False,
    )
    assert resp.status_code == 303
    assert "error=" in resp.headers["location"]


def test_error_messages_are_url_encoded(client):
    resp = client.post(
        "/connections/create",
        data={"token": "mock_invalid_token", "provider_type": "mock"},
        follow_redirects=False,
    )
    assert resp.status_code == 303
    location = resp.headers["location"]
    assert location.startswith("/accounts?error=")
    assert " " not in location


def test_redirect_url_must_be_local(client):
    resp = client.post(
        "/connections/create",
        data={"token": "", "redirect_url": "https://evil.example.com/"},
        follow_redirects=False,
    )
    assert resp.headers["location"].startswith("/accounts?")


def test_sync_and_delete_connection(client, run, provider):
    client.post("/connections/create", data={"token": "mock_token_chase", "provider_type": "mock"})
    conn = run(provider.bank_connections.list_connections, OWNER_USER_ID)[0]

    sync_resp = client.post(f"/connections/{conn.id}/sync", follow_redirects=False)
    assert sync_resp.status_code == 303
    assert sync_resp.headers["location"] == "/accounts?synced=1"

    del_resp = client.post(f"/connections/{conn.id}/delete", follow_redirects=False)
    assert del_resp.status_code == 303
    assert run(provider.bank_connections.list_connections, OWNER_USER_ID) == []
    # Accounts and history are kept after removing the connection
    assert run(provider.accounts.list_accounts, OWNER_USER_ID)


def test_demo_endpoint_is_gone(client):
    assert client.post("/demo/clear").status_code in (404, 405)


def test_reconnected_bank_and_replaced_card_through_the_pages(client, run, provider):
    """Connect (no questions), re-add the bank in SimpleFIN (recognized, no questions),
    then a replaced card: asked on the page, answered with one click."""
    import re

    from kash.domain.models import AccountType, ExternalAccount, ExternalAccountSet
    from kash.main import app
    from kash.web.deps import get_bank_providers
    from tests.fakes import ScriptedBankProvider

    def checking(ext_id):
        return ExternalAccount(external_id=ext_id, name="Checking 0001", mask="0001")

    def visa(ext_id, mask):
        return ExternalAccount(
            external_id=ext_id,
            name=f"Visa {mask}",
            mask=mask,
            account_type=AccountType.CREDIT_CARD,
            current_balance=Decimal("-5.00"),
        )

    def accounts():
        return {a.external_id: a for a in run(provider.accounts.list_accounts, OWNER_USER_ID)}

    bank = ScriptedBankProvider(
        ExternalAccountSet(accounts=[checking("ACT-c"), visa("ACT-v", "1234")])
    )
    app.dependency_overrides[get_bank_providers] = lambda: {"scripted": bank}
    client.post("/connections/create", data={"token": "t", "provider_type": "scripted"})
    (conn,) = run(provider.bank_connections.list_connections, OWNER_USER_ID)
    first = accounts()
    assert set(first) == {"ACT-c", "ACT-v"}
    assert "New account from your bank" not in client.get("/accounts").text

    # Removed and re-added in SimpleFIN: new ids, recognized, nothing asked
    bank.answer = ExternalAccountSet(accounts=[checking("ACT-c2"), visa("ACT-v2", "1234")])
    client.post(f"/connections/{conn.id}/sync")
    after = accounts()
    assert set(after) == {"ACT-c2", "ACT-v2"}
    assert after["ACT-v2"].id == first["ACT-v"].id
    assert "New account from your bank" not in client.get("/accounts").text

    # The card is replaced: a new account with a new number. Asked, nothing created yet
    bank.answer = ExternalAccountSet(accounts=[checking("ACT-c2"), visa("ACT-v3", "5678")])
    client.post(f"/connections/{conn.id}/sync")
    page = client.get("/accounts").text
    assert "New account from your bank" in page and "Visa 5678" in page
    options = re.findall(r'<option value="([0-9a-f-]+)"', page)
    assert options[0] == str(first["ACT-v"].id)  # the old Visa is preselected
    assert set(accounts()) == {"ACT-c2", "ACT-v2"}

    resp = client.post(
        f"/connections/{conn.id}/accounts/link",
        data={"external_id": "ACT-v3", "account_id": options[0]},
        follow_redirects=False,
    )
    assert resp.headers["location"] == "/accounts?synced=1"
    final = accounts()
    assert set(final) == {"ACT-c2", "ACT-v3"}
    assert (final["ACT-v3"].id, final["ACT-v3"].name) == (first["ACT-v"].id, "Visa 5678")
    assert "New account from your bank" not in client.get("/accounts").text

    stale = client.post(
        f"/connections/{conn.id}/accounts/add",
        data={"external_id": "ACT-v3"},
        follow_redirects=False,
    )
    assert "error=" in stale.headers["location"]  # already answered
