"""Tests for application health and static asset serving."""

import tomllib
from pathlib import Path

from fastapi.testclient import TestClient

import kash
from kash.main import app

PYPROJECT = Path(__file__).resolve().parents[1] / "pyproject.toml"


def test_version_comes_from_pyproject(client: TestClient) -> None:
    # A release tags the number in pyproject.toml; the app, API and Settings show the same.
    expected = tomllib.loads(PYPROJECT.read_text())["project"]["version"]
    assert kash.__version__ == app.version == expected
    assert f"Kash {expected}" in client.get("/settings").text


def test_healthz_endpoint(client: TestClient) -> None:
    response = client.get("/healthz")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "ok"
    assert data["app"] == "Kash"
    assert data["version"] == kash.__version__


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
