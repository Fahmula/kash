"""Several logins in one household: invites, join links, owner-only management (ADR-019)."""

import re
from datetime import UTC, datetime, timedelta

import pytest

from kash.owner import OWNER_USER_ID
from kash.reset_password import ResetError, reset_password
from kash.services import auth
from tests.conftest import TEST_EMAIL, TEST_PASSWORD
from tests.test_ui import _account

PARTNER = "partner@example.test"
PARTNER_PASSWORD = "partner-password-1"


def _invite(client, email=PARTNER, name="Jo") -> str:
    """Invite someone as the owner; returns the join path shown on Settings."""
    resp = client.post("/settings/people", data={"name": name, "email": email})
    assert resp.status_code == 200 and "Invite link for" in resp.text
    assert "Kash shows it only now" in resp.text
    match = re.search(
        r'id="new-link" type="text" readonly value="http://testserver(/join/[^"]+)"', resp.text
    )
    assert match, "the new link is shown on Settings"
    return match.group(1)


def _join(client, link: str, password: str = PARTNER_PASSWORD, name: str = "Jo"):
    return client.post(
        link, data={"name": name, "password": password, "confirm": password}, follow_redirects=False
    )


def _login(client, email: str, password: str):
    return client.post(
        "/login", data={"email": email, "password": password}, follow_redirects=False
    )


def test_invited_person_joins_and_shares_the_household(client, run, provider) -> None:
    _account(run, provider, name="Joint Checking")
    link = _invite(client)
    assert 'id="new-link"' not in client.get("/settings").text  # shown once

    page = client.get(link).text
    assert "Join Sam's Kash" in page and PARTNER in page

    joined = _join(client, link, name="Jordan")
    assert joined.headers["location"] == "/" and "kash_session" in joined.headers["set-cookie"]

    dashboard = client.get("/").text  # now logged in as the partner
    assert ">Jordan</div>" in dashboard  # their own name in the greeting
    assert "Joint Checking" in client.get("/accounts").text  # the same data

    settings = client.get("/settings").text
    assert "Only Sam can add or remove people." in settings
    assert 'action="/settings/people"' not in settings  # no invite form for them
    assert "Jordan" in settings and "(you)" in settings

    # The link is used up.
    assert "doesn't work anymore" in client.get(link).text
    assert _join(client, link, password="another-pass-1").headers["location"] == link
    assert _login(client, PARTNER, PARTNER_PASSWORD).headers["location"] == "/"


def test_only_the_owner_manages_people(client, run, provider) -> None:
    _join(client, _invite(client))  # now the partner
    partner = run(provider.users.get_user_by_email, PARTNER)

    refused = client.post(
        "/settings/people", data={"email": "x@example.test"}, follow_redirects=False
    )
    assert "Only+the+owner" in refused.headers["location"]
    assert run(provider.users.get_user_by_email, "x@example.test") is None
    for action in ("link", "remove"):
        resp = client.post(f"/settings/people/{OWNER_USER_ID}/{action}", follow_redirects=False)
        assert "error=" in resp.headers["location"]
    assert client.post(f"/settings/people/{partner.id}/remove").status_code == 200
    assert run(provider.users.get_user, partner.id) is not None  # not removed by themselves

    _login(client, TEST_EMAIL, TEST_PASSWORD)  # the owner can't remove themselves either
    resp = client.post(f"/settings/people/{OWNER_USER_ID}/remove", follow_redirects=False)
    assert "error=" in resp.headers["location"]
    assert run(provider.users.get_user, OWNER_USER_ID) is not None


def test_removed_person_is_logged_out(client, run, provider) -> None:
    _join(client, _invite(client))
    partner_cookie = client.cookies.get("kash_session")
    partner = run(provider.users.get_user_by_email, PARTNER)

    _login(client, TEST_EMAIL, TEST_PASSWORD)
    resp = client.post(f"/settings/people/{partner.id}/remove", follow_redirects=False)
    assert "notice=Removed+Jo" in resp.headers["location"]
    assert run(provider.users.get_user, partner.id) is None

    client.cookies.set("kash_session", partner_cookie)
    assert client.get("/", follow_redirects=False).headers["location"] == "/login"
    assert "error=" in _login(client, PARTNER, PARTNER_PASSWORD).headers["location"]


def test_invite_checks(client, run, provider) -> None:
    resp = client.post("/settings/people", data={"email": "nope"}, follow_redirects=False)
    assert "error=Enter+their+email" in resp.headers["location"]
    resp = client.post("/settings/people", data={"email": TEST_EMAIL}, follow_redirects=False)
    assert "already+has+a+login" in resp.headers["location"]

    _invite(client)
    resp = client.post("/settings/people", data={"email": PARTNER.upper()}, follow_redirects=False)
    assert "already+has+a+login" in resp.headers["location"]  # emails ignore case
    settings = client.get("/settings").text
    assert "Invited · until" in settings and "New link" in settings

    # Not joined yet: can't log in.
    assert "error=" in _login(client, PARTNER, "any-password-1").headers["location"]


def test_join_link_rules(client, run, provider) -> None:
    link = _invite(client)
    assert "at+least" in _join(client, link, password="short").headers["location"]
    mismatch = client.post(
        link, data={"password": "long-enough-1", "confirm": "long-enough-2"}, follow_redirects=False
    )
    assert "match" in mismatch.headers["location"]

    # A new link replaces the old one.
    partner = run(provider.users.get_user_by_email, PARTNER)
    client.post(f"/settings/people/{partner.id}/link")
    assert "doesn't work anymore" in client.get(link).text

    # An expired link doesn't work.
    token, token_hash, _ = auth.new_invite()
    run(provider.users.save_invite, partner.id, token_hash, datetime.now(UTC) - timedelta(hours=1))
    assert "doesn't work anymore" in client.get(f"/join/{token}").text
    assert "Invite expired" in client.get("/settings").text
    assert "doesn't work anymore" in client.get("/join/made-up-token").text


def test_password_link_for_someone_who_forgot(client, run, provider) -> None:
    _join(client, _invite(client))
    partner = run(provider.users.get_user_by_email, PARTNER)
    _login(client, TEST_EMAIL, TEST_PASSWORD)

    resp = client.post(f"/settings/people/{partner.id}/link")
    assert "Password link for Jo" in resp.text
    link = re.search(r'value="http://testserver(/join/[^"]+)"', resp.text).group(1)
    page = client.get(link).text
    assert "Set a new password" in page and 'name="name"' not in page

    _join(client, link, password="a-new-password-2")
    assert _login(client, PARTNER, "a-new-password-2").headers["location"] == "/"
    assert "error=" in _login(client, PARTNER, PARTNER_PASSWORD).headers["location"]
    assert _login(client, TEST_EMAIL, TEST_PASSWORD).headers["location"] == "/"  # owner unchanged


def test_name_password_and_theme_are_per_person(client, run, provider) -> None:
    client.post("/settings/theme", data={"theme": "dark"})  # the owner's choice
    _join(client, _invite(client))

    assert 'data-theme="light"' in client.get("/").text  # the partner keeps the default
    client.post(
        "/settings",
        data={"currency": "EUR", "locale": "en_US", "theme": "light", "font_scale": "125"},
    )
    client.post("/settings/account", data={"name": "Jordan"})
    client.post(
        "/settings/password",
        data={
            "current": PARTNER_PASSWORD,
            "password": "partner-new-pass",
            "confirm": "partner-new-pass",
        },
    )

    _login(client, TEST_EMAIL, TEST_PASSWORD)
    home = client.get("/").text
    assert 'data-theme="dark"' in home and "font-size: 125%" not in home  # owner's own look
    assert ">Sam</div>" in home
    assert "€" in client.get("/accounts").text  # currency is the household's
    assert run(provider.users.get_user, OWNER_USER_ID).display_name == "Sam"
    assert _login(client, PARTNER, "partner-new-pass").headers["location"] == "/"


def test_console_reset_for_another_person(client, run, provider) -> None:
    _join(client, _invite(client))
    assert run(reset_password, provider, "console-new-pass", None, PARTNER) == PARTNER
    assert _login(client, PARTNER, "console-new-pass").headers["location"] == "/"
    assert _login(client, TEST_EMAIL, TEST_PASSWORD).headers["location"] == "/"  # owner unchanged

    with pytest.raises(ResetError, match="No one logs in as"):
        run(reset_password, provider, "console-new-pass", None, "nobody@example.test")
    with pytest.raises(ResetError, match="someone else's login"):
        run(reset_password, provider, "console-new-pass", TEST_EMAIL, PARTNER)
