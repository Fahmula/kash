"""Bank connection pages and routes (bank sync uses the in-test fake provider)."""

from decimal import Decimal

from kash.owner import OWNER_USER_ID
from tests.fakes import MOCK_BALANCE_AS_OF


def test_connections_page_renders(client):
    resp = client.get("/connections")
    assert resp.status_code == 200
    assert "Bank Connections" in resp.text
    assert "Connect Institution" in resp.text
    assert "add-connection-modal" in resp.text
    assert "Mock" not in resp.text
    assert "Demo" not in resp.text


def test_more_page_links_to_connections(client):
    resp = client.get("/more")
    assert resp.status_code == 200
    assert 'href="/connections"' in resp.text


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
    assert resp.headers["location"] == "/connections?synced=1"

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

    page = client.get("/connections").text
    assert "Balance as of" in page and "Balance date unknown" in page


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
    assert location.startswith("/connections?error=")
    assert " " not in location


def test_redirect_url_must_be_local(client):
    resp = client.post(
        "/connections/create",
        data={"token": "", "redirect_url": "https://evil.example.com/"},
        follow_redirects=False,
    )
    assert resp.headers["location"].startswith("/connections?")


def test_sync_and_delete_connection(client, run, provider):
    client.post("/connections/create", data={"token": "mock_token_chase", "provider_type": "mock"})
    conn = run(provider.bank_connections.list_connections, OWNER_USER_ID)[0]

    sync_resp = client.post(f"/connections/{conn.id}/sync", follow_redirects=False)
    assert sync_resp.status_code == 303
    assert sync_resp.headers["location"] == "/connections?synced=1"

    del_resp = client.post(f"/connections/{conn.id}/delete", follow_redirects=False)
    assert del_resp.status_code == 303
    assert run(provider.bank_connections.list_connections, OWNER_USER_ID) == []
    # Accounts and history are kept after removing the connection
    assert run(provider.accounts.list_accounts, OWNER_USER_ID)


def test_demo_endpoint_is_gone(client):
    assert client.post("/demo/clear").status_code in (404, 405)
