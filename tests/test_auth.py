"""Login for the instance owner, sessions, CSRF check, and production secrets."""

import pytest

from kash.config import Settings, check_production_secrets
from kash.owner import OWNER_USER_ID
from kash.services import auth
from tests.conftest import TEST_EMAIL, TEST_PASSWORD

SECRET = "s" * 40


def test_passwords_and_sessions() -> None:
    hashed = auth.hash_password("correct horse")
    assert auth.verify_password(hashed, "correct horse")
    assert not auth.verify_password(hashed, "wrong")
    assert not auth.verify_password(auth.UNSET_PASSWORD, "")
    assert not auth.has_account(auth.UNSET_PASSWORD)
    assert not auth.has_account("kash_local_placeholder")  # older installs' seed value

    token = auth.make_session(SECRET, OWNER_USER_ID, hashed, 3600, now=1000)
    assert auth.session_valid(SECRET, token, hashed, now=2000) == OWNER_USER_ID
    assert auth.session_valid(SECRET, token, hashed, now=5000) is None  # expired
    assert auth.session_valid("x" * 40, token, hashed, now=2000) is None  # other secret
    assert auth.session_valid(SECRET, token, auth.hash_password("new"), now=2000) is None
    tampered = token[:-1] + ("1" if token.endswith("0") else "0")  # always a real change
    assert auth.session_valid(SECRET, tampered, hashed, now=2000) is None
    assert auth.session_valid(SECRET, "garbage", hashed) is None


def test_throttle() -> None:
    throttle = auth.LoginThrottle(limit=2, window=60)
    throttle.failed("1.2.3.4", now=0)
    throttle.failed("1.2.3.4", now=1)
    assert throttle.blocked("1.2.3.4", now=2) and not throttle.blocked("5.6.7.8", now=2)
    assert not throttle.blocked("1.2.3.4", now=62)  # window passed
    throttle.failed("1.2.3.4", now=70)
    throttle.succeeded("1.2.3.4")
    assert not throttle.blocked("1.2.3.4", now=71)


def test_first_run_setup(fresh_client) -> None:
    # Every page goes to setup until an account exists; static files still load.
    resp = fresh_client.get("/bills", follow_redirects=False)
    assert resp.status_code == 303 and resp.headers["location"] == "/setup"
    assert fresh_client.get("/login", follow_redirects=False).headers["location"] == "/setup"
    assert fresh_client.get("/static/css/app.css").status_code == 200
    assert fresh_client.get("/healthz").status_code == 200

    short = fresh_client.post(
        "/setup", data={"email": "me@x.test", "password": "short", "confirm": "short"},
        follow_redirects=False,
    )  # fmt: skip
    assert "error=Use+at+least+10" in short.headers["location"]
    mismatch = fresh_client.post(
        "/setup",
        data={"email": "me@x.test", "password": "long-enough-1", "confirm": "long-enough-2"},
        follow_redirects=False,
    )
    assert "match" in mismatch.headers["location"]

    ok = fresh_client.post(
        "/setup",
        data={"email": " Me@X.test ", "password": "long-enough-1", "confirm": "long-enough-1"},
        follow_redirects=False,
    )
    assert ok.headers["location"] == "/" and "kash_session" in ok.headers["set-cookie"]
    assert (
        "HttpOnly" in ok.headers["set-cookie"]
        and "samesite=lax" in ok.headers["set-cookie"].lower()
    )
    assert fresh_client.get("/").status_code == 200
    # Setup can't be used again to take over the instance.
    again = fresh_client.post(
        "/setup",
        data={"email": "evil@x.test", "password": "long-enough-9", "confirm": "long-enough-9"},
        follow_redirects=False,
    )
    assert again.headers["location"] == "/login"


def test_login_logout_and_next(client) -> None:
    client.post("/logout")
    resp = client.get("/reports?range=3m", follow_redirects=False)
    assert resp.headers["location"] == "/login?next=%2Freports%3Frange%3D3m"
    htmx = client.get("/transactions", headers={"HX-Request": "true"}, follow_redirects=False)
    assert htmx.status_code == 204 and htmx.headers["HX-Redirect"].startswith("/login")

    bad = client.post(
        "/login", data={"email": TEST_EMAIL, "password": "nope"}, follow_redirects=False
    )
    assert "error=Wrong+email+or+password" in bad.headers["location"]
    good = client.post(
        "/login",
        data={"email": TEST_EMAIL.upper(), "password": TEST_PASSWORD, "next": "/reports"},
        follow_redirects=False,
    )
    assert good.headers["location"] == "/reports"
    evil = client.post(
        "/login",
        data={"email": TEST_EMAIL, "password": TEST_PASSWORD, "next": "https://evil.test/"},
        follow_redirects=False,
    )
    assert evil.headers["location"] == "/"
    assert client.get("/").status_code == 200


def test_login_is_throttled(client) -> None:
    client.post("/logout")
    for _ in range(5):
        client.post("/login", data={"email": TEST_EMAIL, "password": "wrong"})
    blocked = client.post(
        "/login", data={"email": TEST_EMAIL, "password": TEST_PASSWORD}, follow_redirects=False
    )
    assert "Too+many+attempts" in blocked.headers["location"]


def test_change_password_logs_out_other_sessions(client, run, provider) -> None:
    old_cookie = client.cookies.get("kash_session")
    wrong = client.post(
        "/settings/password",
        data={"current": "nope", "password": "brand-new-pass", "confirm": "brand-new-pass"},
        follow_redirects=False,
    )
    assert "error=" in wrong.headers["location"]
    ok = client.post(
        "/settings/password",
        data={"current": TEST_PASSWORD, "password": "brand-new-pass", "confirm": "brand-new-pass"},
        follow_redirects=False,
    )
    assert "Password+changed" in ok.headers["location"]
    assert client.get("/settings").status_code == 200  # this device got a new cookie

    client.cookies.set("kash_session", old_cookie)
    assert client.get("/", follow_redirects=False).status_code == 303  # old one is dead
    user = run(provider.users.get_user, OWNER_USER_ID)
    assert auth.verify_password(user.hashed_password, "brand-new-pass")


def test_cross_site_posts_are_refused(client) -> None:
    form = {"theme": "dark"}
    assert (
        client.post("/settings/theme", data=form, headers={"Origin": "https://evil.test"})
    ).status_code == 403
    assert (
        client.post("/settings/theme", data=form, headers={"Origin": "null"})
    ).status_code == 403
    assert (
        client.post("/settings/theme", data=form, headers={"Origin": "http://testserver"})
    ).status_code == 204
    assert (
        client.post("/settings/theme", data=form, headers={"Referer": "http://testserver/settings"})
    ).status_code == 204


def test_production_requires_a_real_secret_key() -> None:
    with pytest.raises(RuntimeError, match="SECRET_KEY"):
        check_production_secrets(Settings(environment="production"))
    with pytest.raises(RuntimeError):
        check_production_secrets(Settings(environment="production", secret_key="short"))
    check_production_secrets(Settings(environment="production", secret_key="k" * 48))
    check_production_secrets(Settings(environment="development"))  # dev default is fine


def test_setup_token_protects_first_run(fresh_client, monkeypatch) -> None:
    from kash.config import get_settings

    monkeypatch.setattr(get_settings(), "setup_token", "let-me-in")
    assert "Setup token" in fresh_client.get("/setup").text
    form = {"email": "me@x.test", "password": "long-enough-1", "confirm": "long-enough-1"}
    wrong = fresh_client.post(
        "/setup", data=form | {"setup_token": "guess"}, follow_redirects=False
    )
    assert "token+is+wrong" in wrong.headers["location"]
    ok = fresh_client.post(
        "/setup", data=form | {"setup_token": "let-me-in"}, follow_redirects=False
    )
    assert ok.headers["location"] == "/"


def test_older_install_placeholder_goes_to_setup(fresh_client) -> None:
    from kash.web.deps import get_data_provider

    fresh_client.portal.call(
        get_data_provider().users.save_credentials, OWNER_USER_ID, "owner@kash.local", "kash_x"
    )
    assert fresh_client.get("/", follow_redirects=False).headers["location"] == "/setup"
