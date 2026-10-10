"""Versioned static URLs (browsers refetch CSS/JS after an update)."""

import os
import re

from kash.web import static_files


def test_version_follows_file_contents(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(static_files, "STATIC_DIR", tmp_path)
    monkeypatch.setattr(static_files, "_cache", {})
    css = tmp_path / "css" / "app.css"
    css.parent.mkdir()
    css.write_text("body { color: red; }")

    first = static_files.static_url("css/app.css")
    assert re.fullmatch(r"/static/css/app\.css\?v=[0-9a-f]{8}", first)
    assert static_files.static_url("css/app.css") == first  # stable while unchanged

    css.write_text("body { color: blue; }")
    stat = css.stat()
    os.utime(css, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))
    assert static_files.static_url("css/app.css") != first  # new contents, new URL


def test_missing_or_outside_files_are_not_hashed(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(static_files, "STATIC_DIR", tmp_path)
    assert static_files.static_url("css/missing.css") == "/static/css/missing.css"
    (tmp_path.parent / "secret.txt").write_text("x")
    assert static_files.static_url("../secret.txt") == "/static/../secret.txt"


def _versioned_links(html: str) -> list[str]:
    links = re.findall(r'(?:href|src)="(/static/[^"]+)"', html)
    assert links and all("?v=" in link for link in links)
    return links


def test_app_pages_link_versioned_assets(client) -> None:
    for link in _versioned_links(client.get("/").text):
        assert client.get(link).status_code == 200  # the query string is ignored


def test_login_pages_link_versioned_assets(fresh_client) -> None:
    for link in _versioned_links(fresh_client.get("/setup").text):
        assert fresh_client.get(link).status_code == 200


def test_versioned_files_are_cached_for_good_others_are_checked(client) -> None:
    versioned = client.get(static_files.static_url("css/app.css"))
    assert versioned.headers["cache-control"] == "public, max-age=31536000, immutable"
    plain = client.get("/static/css/app.css")
    assert "immutable" not in plain.headers.get("cache-control", "")
    assert plain.headers.get("etag")


def test_responses_are_compressed(client) -> None:
    css = client.get("/static/css/daisyui.min.css", headers={"Accept-Encoding": "gzip"})
    assert css.headers.get("content-encoding") == "gzip"
    page = client.get("/settings", headers={"Accept-Encoding": "gzip"})
    assert page.headers.get("content-encoding") == "gzip"


def test_fonts_are_served_by_kash(client) -> None:
    css = client.get("/static/css/app.css").text
    assert "fonts.googleapis.com" not in css
    font = client.get("/static/fonts/plus-jakarta-sans-latin.woff2?v=12")
    assert font.status_code == 200 and font.content[:4] == b"wOF2"
