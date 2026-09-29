"""Tests for application health and static asset serving."""

from fastapi.testclient import TestClient


def test_healthz_endpoint(client: TestClient) -> None:
    response = client.get("/healthz")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "ok"
    assert data["app"] == "Kash"


def test_readyz_endpoint(client: TestClient) -> None:
    response = client.get("/readyz")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "ready"
    from tests.conftest import POSTGRES_URL

    assert data["database"] == ("postgresql" if POSTGRES_URL else "sqlite")


def test_static_assets_serving(client: TestClient) -> None:
    # Test HTMX static file
    response = client.get("/static/js/htmx.min.js")
    assert response.status_code == 200
    assert "javascript" in response.headers.get("content-type", "")

    # Test DaisyUI CSS static file
    response = client.get("/static/css/daisyui.min.css")
    assert response.status_code == 200
    assert "css" in response.headers.get("content-type", "")

    # Test App CSS custom file
    response = client.get("/static/css/app.css")
    assert response.status_code == 200
    assert "kash-bottom-nav" in response.text
