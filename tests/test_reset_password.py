"""Password reset from the server console (python -m kash.reset_password)."""

import io

import pytest

from kash.owner import OWNER_USER_ID
from kash.reset_password import ResetError, _read_password, main, reset_password
from kash.services import auth
from tests.conftest import TEST_EMAIL, TEST_PASSWORD

NEW = "a-brand-new-password"


def test_reset_logs_out_old_sessions_and_new_password_works(client, run, provider) -> None:
    assert client.get("/", follow_redirects=False).status_code == 200
    assert run(reset_password, provider, NEW) == TEST_EMAIL

    assert client.get("/", follow_redirects=False).status_code == 303  # old cookie is dead
    old = client.post(
        "/login", data={"email": TEST_EMAIL, "password": TEST_PASSWORD}, follow_redirects=False
    )
    assert "error=" in old.headers["location"]
    ok = client.post("/login", data={"email": TEST_EMAIL, "password": NEW}, follow_redirects=False)
    assert ok.headers["location"] == "/"


def test_reset_can_change_email(client, run, provider) -> None:
    assert run(reset_password, provider, NEW, " New@Example.TEST ") == "new@example.test"
    user = run(provider.users.get_user, OWNER_USER_ID)
    assert user.email == "new@example.test" and auth.verify_password(user.hashed_password, NEW)


def test_reset_refuses_bad_input(client, run, provider) -> None:
    with pytest.raises(ResetError, match="at least"):
        run(reset_password, provider, "short")
    with pytest.raises(ResetError, match="email"):
        run(reset_password, provider, NEW, "not-an-email")
    user = run(provider.users.get_user, OWNER_USER_ID)
    assert auth.verify_password(user.hashed_password, TEST_PASSWORD)  # unchanged


def test_reset_before_any_account(fresh_client) -> None:
    from kash.web.deps import get_data_provider

    with pytest.raises(ResetError, match="No account yet"):
        fresh_client.portal.call(reset_password, get_data_provider(), NEW)


def test_password_prompt_must_match() -> None:
    answers = iter(["one-password-xx", "two-password-xx"])
    with pytest.raises(ResetError, match="match"):
        _read_password(False, ask=lambda _prompt: next(answers))
    same = iter([NEW, NEW])
    assert _read_password(False, ask=lambda _prompt: next(same)) == NEW


def test_command_line(client, run, provider, monkeypatch, capsys) -> None:
    """The real entry point, against the same database the app uses."""
    monkeypatch.setattr("sys.stdin", io.StringIO(NEW + "\n"))
    assert main(["--password-stdin"]) == 0
    assert f"Log in as {TEST_EMAIL}" in capsys.readouterr().out
    user = run(provider.users.get_user, OWNER_USER_ID)
    assert auth.verify_password(user.hashed_password, NEW)

    monkeypatch.setattr("sys.stdin", io.StringIO("short\n"))
    assert main(["--password-stdin"]) == 1
    assert "Not changed" in capsys.readouterr().err
