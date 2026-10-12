"""Display settings: currency, number/date format, theme."""

from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from kash.owner import OWNER_USER_ID
from kash.services import formatting
from kash.services.formatting import DisplaySettings, clock, day, fulldate, money

TEMPLATES = Path(__file__).resolve().parents[1] / "src" / "kash" / "web" / "templates"
SEP27 = date(2026, 9, 27)


def test_us_defaults() -> None:
    assert money(Decimal("1234.5")) == "$1,234.50"
    assert money(-1234.5) == "-$1,234.50"
    assert money(89.45, sign=True) == "+$89.45"
    assert money(0, sign=True) == "$0.00"
    assert money(-0.004) == "$0.00"  # rounds to zero: no "-"
    assert money(1234.56, 0) == "$1,235"
    assert money(None) == "$0.00"
    assert (day(SEP27), fulldate(SEP27)) == ("Sep 27", "Sep 27, 2026")
    assert clock(datetime(2026, 9, 27, 15, 5)) == "3:05 PM"


def test_other_locales_and_currencies() -> None:
    formatting.configure(DisplaySettings(currency="EUR", locale="de_DE"))
    assert money(-1234.5) == "-1.234,50 €"
    assert money(12, sign=True) == "+12,00 €"
    assert (day(SEP27), fulldate(SEP27)) == ("27 Sep", "27 Sep 2026")
    assert clock(datetime(2026, 9, 27, 15, 5)) == "15:05"

    formatting.configure(DisplaySettings(currency="GBP", locale="en_GB"))
    assert money(1234.5) == "£1,234.50" and fulldate(SEP27) == "27 Sep 2026"

    formatting.configure(DisplaySettings(currency="JPY", locale="ja_JP"))
    assert money(1234.5) == "¥1,235"  # yen has no decimals
    assert (day(SEP27), fulldate(SEP27)) == ("09-27", "2026-09-27")

    formatting.configure(DisplaySettings(currency="EUR", locale="fr_FR"))
    assert money(1234.5) == "1 234,50 €"

    formatting.configure(DisplaySettings(currency="BRL", locale="pt_BR"))
    assert money(1234.5) == "R$ 1.234,50"


def test_templates_do_not_hardcode_dollars() -> None:
    offenders = [
        f"{path.name}:{n}"
        for path in TEMPLATES.rglob("*.html")
        for n, line in enumerate(path.read_text().splitlines(), 1)
        if "${{" in line or "$${" in line
    ]
    assert not offenders, "use the money filter: " + ", ".join(offenders)


def test_save_settings_applies_everywhere(client, run, provider) -> None:
    html = client.get("/settings").text
    assert "Appearance" in html and "English (US)" in html and "-$1,234.56" in html

    resp = client.post(
        "/settings",
        data={"currency": "EUR", "locale": "de_DE", "theme": "dark"},
        follow_redirects=False,
    )
    assert "notice=Settings+saved" in resp.headers["location"]
    saved = run(provider.settings.get_settings, OWNER_USER_ID)  # the household's
    assert (saved.currency_code, saved.currency_symbol, saved.locale) == ("EUR", "€", "de_DE")
    assert run(provider.users.get_user, OWNER_USER_ID).theme == "dark"  # the person's

    page = client.get("/bills").text
    assert 'data-theme="dark"' in page and "0,00 €" in page and '"de-DE"' in page

    bad = client.post(
        "/settings", data={"currency": "XXX", "locale": "de_DE"}, follow_redirects=False
    )
    assert "error=" in bad.headers["location"]
    assert run(provider.settings.get_settings, OWNER_USER_ID).currency_code == "EUR"


def test_theme_switch_and_follow_system(client, run, provider) -> None:
    assert 'data-theme="light"' in client.get("/").text
    assert client.post("/settings/theme", data={"theme": "dark"}).status_code == 204
    assert 'data-theme="dark"' in client.get("/").text
    assert client.post("/settings/theme", data={"theme": "neon"}).status_code == 400

    client.post("/settings/theme", data={"theme": "system"})
    html = client.get("/").text
    assert 'data-theme-setting="system"' in html and "prefers-color-scheme" in html
    assert run(provider.users.get_user, OWNER_USER_ID).theme == "system"


def test_saved_settings_load_at_startup(client, run, provider) -> None:
    from kash.web.routes.settings import load_display_settings

    saved = run(provider.settings.get_settings, OWNER_USER_ID)
    run(
        provider.settings.save_settings,
        saved.model_copy(update={"currency_code": "GBP", "locale": "en_GB"}),
    )
    run(load_display_settings)
    assert money(5) == "£5.00" and formatting.current().locale == "en_GB"


def test_day_heading() -> None:
    from kash.services.formatting import dayheading

    formatting.configure(DisplaySettings())
    today = date(2026, 10, 1)
    assert dayheading(today, today=today) == "Today"
    assert dayheading(date(2026, 9, 30), today=today) == "Yesterday"
    assert dayheading(SEP27, today=today) == "Sun, Sep 27"
    assert dayheading(date(2025, 12, 31), today=today) == "Wed, Dec 31, 2025"
