"""Install as an app (PWA) and the text size setting."""

import re

from kash.owner import OWNER_USER_ID


def test_manifest_and_service_worker_are_public(fresh_client) -> None:
    manifest = fresh_client.get("/manifest.webmanifest")
    assert manifest.status_code == 200
    assert manifest.headers["content-type"].startswith("application/manifest+json")
    data = manifest.json()
    assert data["name"] == "Kash" and data["display"] == "standalone"
    assert {icon["sizes"] for icon in data["icons"]} == {"192x192", "512x512"}
    assert any(icon.get("purpose") == "maskable" for icon in data["icons"])
    for icon in data["icons"]:
        assert fresh_client.get(icon["src"]).status_code == 200

    worker = fresh_client.get("/sw.js")
    assert worker.status_code == 200
    assert worker.headers["content-type"].startswith("text/javascript")
    assert "kash-static-" in worker.text and "You're offline" in worker.text
    assert 'addEventListener("push"' in worker.text
    assert 'addEventListener("notificationclick"' in worker.text
    badge = fresh_client.get(re.search(r'const BADGE = "([^"]+)"', worker.text).group(1))
    assert badge.status_code == 200 and badge.headers["content-type"] == "image/png"


# One app client per test: two at once don't share a PostgreSQL pool across event loops.
def _links_manifest_and_icons(html: str) -> None:
    assert '<link rel="manifest" href="/manifest.webmanifest">' in html
    assert "apple-touch-icon" in html and 'name="theme-color"' in html


def test_app_pages_link_the_manifest_and_icons(client) -> None:
    _links_manifest_and_icons(client.get("/").text)


def test_setup_page_links_the_manifest_and_icons(fresh_client) -> None:
    _links_manifest_and_icons(fresh_client.get("/setup").text)


def test_text_size_setting_scales_every_page(client, run, provider) -> None:
    resp = client.post(
        "/settings",
        data={"currency": "USD", "locale": "en_US", "theme": "light", "font_scale": "125"},
        follow_redirects=False,
    )
    assert resp.status_code == 303
    assert run(provider.users.get_user, OWNER_USER_ID).font_scale == 125  # per person
    assert 'style="font-size: 125%"' in client.get("/").text
    form = client.get("/settings?section=display").text
    assert re.search(r'name="font_scale" value="125" [^>]*checked', form)
    assert "Larger · 125%" in form

    bad = client.post(
        "/settings",
        data={"currency": "USD", "locale": "en_US", "theme": "light", "font_scale": "300"},
        follow_redirects=False,
    )
    assert "error" in bad.headers["location"]
    assert run(provider.users.get_user, OWNER_USER_ID).font_scale == 125


def test_templates_use_scalable_text_sizes() -> None:
    """Pixel text sizes don't follow the text size setting; use rem."""
    import re
    from pathlib import Path

    templates = Path(__file__).resolve().parents[1] / "src" / "kash" / "web" / "templates"
    offenders = [
        f"{path.name}: {match}"
        for path in templates.rglob("*.html")
        for match in re.findall(r"text-\[\d+px\]", path.read_text())
    ]
    assert not offenders, offenders
