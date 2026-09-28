"""UI integration tests for Bank Connections screen and routing."""

import pytest
from fastapi.testclient import TestClient

from kash.main import app
from kash.services import DEMO_USER_ID
from kash.web.router import get_data_provider


@pytest.fixture
def client():
    """Create a FastAPI TestClient."""
    return TestClient(app)


@pytest.fixture(autouse=True)
def reset_provider():
    get_data_provider.cache_clear()
    yield
    get_data_provider.cache_clear()


def test_connections_page_renders(client):
    """GET /connections returns HTTP 200 with connection list and add modal."""
    resp = client.get("/connections")
    assert resp.status_code == 200
    assert "Bank Connections" in resp.text
    assert "Connect Institution" in resp.text
    assert "add-connection-modal" in resp.text


def test_more_page_links_to_connections(client):
    """GET /more contains direct link to /connections."""
    resp = client.get("/more")
    assert resp.status_code == 200
    assert 'href="/connections"' in resp.text


def test_settings_page_has_bank_sync_form(client):
    """GET /settings contains active SimpleFIN connection form and link to /connections."""
    resp = client.get("/settings")
    assert resp.status_code == 200
    assert 'action="/connections/create"' in resp.text
    assert 'href="/connections"' in resp.text


def test_create_connection_mock_flow(client):
    """POST /connections/create creates mock bank connection, syncs, and redirects."""
    resp = client.post(
        "/connections/create",
        data={
            "token": "mock_token_fidelity",
            "provider_type": "mock",
        },
        follow_redirects=False,
    )
    # Redirects to /connections?synced=1
    assert resp.status_code == 303
    assert "/connections" in resp.headers["location"]


def test_create_connection_empty_token(client):
    """POST /connections/create with empty token returns error query param."""
    resp = client.post(
        "/connections/create",
        data={
            "token": "",
            "provider_type": "mock",
        },
        follow_redirects=False,
    )
    assert resp.status_code == 303
    assert "error" in resp.headers["location"]


def test_sync_and_delete_connection_endpoint(client):
    """POST /connections/{id}/sync and POST /connections/{id}/delete workflows."""
    provider = get_data_provider()

    # Get an existing connection from the provider
    import asyncio

    conns = asyncio.run(provider.bank_connections.list_connections(DEMO_USER_ID))
    if not conns:
        # Create one if not present
        client.post(
            "/connections/create",
            data={"token": "mock_token_chase", "provider_type": "mock"},
        )
        conns = asyncio.run(provider.bank_connections.list_connections(DEMO_USER_ID))

    target_id = conns[0].id

    # Test sync
    sync_resp = client.post(f"/connections/{target_id}/sync", follow_redirects=False)
    assert sync_resp.status_code == 303
    assert "/connections" in sync_resp.headers["location"]

    # Test delete
    del_resp = client.post(f"/connections/{target_id}/delete", follow_redirects=False)
    assert del_resp.status_code == 303
    assert "/connections" in del_resp.headers["location"]


def test_clear_demo_endpoint(client):
    """POST /demo/clear purges mock demo accounts and redirects to /accounts."""
    resp = client.post("/demo/clear", follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"] == "/accounts"

    # Confirm accounts are now cleared
    accounts_resp = client.get("/accounts")
    assert accounts_resp.status_code == 200
    assert "Chase Checking" not in accounts_resp.text
