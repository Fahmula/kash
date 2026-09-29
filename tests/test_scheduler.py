"""Automatic bank sync at fixed hours."""

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from kash.domain.models import BankConnection, BankConnectionStatus
from kash.owner import OWNER_USER_ID
from kash.services.scheduler import next_run, parse_hours, sync_all
from kash.services.security import encrypt_credentials
from tests.fakes import MockBankProvider

NY = ZoneInfo("America/New_York")
EVERY_4 = [0, 4, 8, 12, 16, 20]


def test_parse_hours() -> None:
    assert parse_hours("0,4,8,12,16,20") == EVERY_4
    assert parse_hours(" 12, 0 ,12") == [0, 12]
    assert parse_hours("") == []
    for bad in ("24", "-1", "noon"):
        with pytest.raises(ValueError):
            parse_hours(bad)


def test_next_run_is_the_next_boundary() -> None:
    at = lambda *a: datetime(*a, tzinfo=NY)  # noqa: E731
    assert next_run(at(2026, 9, 29, 11, 59), EVERY_4) == at(2026, 9, 29, 12, 0)
    assert next_run(at(2026, 9, 29, 12, 0), EVERY_4) == at(2026, 9, 29, 16, 0)  # not "now"
    assert next_run(at(2026, 9, 29, 21, 30), EVERY_4) == at(2026, 9, 30, 0, 0)
    assert next_run(at(2026, 12, 31, 23, 0), [6]) == at(2027, 1, 1, 6, 0)
    # Across the November DST change the wall-clock hours stay the same.
    assert next_run(at(2026, 11, 1, 0, 30), EVERY_4) == at(2026, 11, 1, 4, 0)


def test_sync_all_syncs_active_connections(client, run, provider) -> None:
    def _connection(name: str, status: BankConnectionStatus) -> BankConnection:
        return run(
            provider.bank_connections.create_connection,
            BankConnection(
                user_id=OWNER_USER_ID,
                provider_name="mock",
                institution_name=name,
                encrypted_credentials=encrypt_credentials("mock-access-url"),
                status=status,
            ),
        )

    _connection("Active Bank", BankConnectionStatus.ACTIVE)
    failed = _connection("Failed Last Time", BankConnectionStatus.ERROR)  # e.g. a DNS blip
    _connection("Paused Bank", BankConnectionStatus.PAUSED)
    _connection("Needs New Token", BankConnectionStatus.REAUTH_REQUIRED)
    assert run(sync_all, provider, {"mock": MockBankProvider()}) == 2
    recovered = run(provider.bank_connections.get_connection, failed.id)
    assert recovered.status == BankConnectionStatus.ACTIVE  # retried and healthy again
    assert run(provider.accounts.list_accounts, OWNER_USER_ID)  # accounts were imported
    assert run(provider.accounts.list_balance_snapshots, OWNER_USER_ID)  # and snapshotted


# --- Settings-driven schedule (P8-09) ---


def _env(**values):
    from kash.config import Settings

    return Settings(_env_file=None, **values)


def test_effective_schedule_env_defaults_and_overrides() -> None:
    from kash.domain.models import UserSettings
    from kash.services.scheduler import effective_schedule

    blank = UserSettings(user_id=OWNER_USER_ID)
    # Nothing set anywhere: off (local development), default interval shown.
    s = effective_schedule(blank, _env())
    assert (s.enabled, s.hours, s.interval, s.timezone) == (
        False,
        EVERY_4,
        4,
        "America/New_York",
    )
    # Docker image defaults via env.
    s = effective_schedule(blank, _env(sync_schedule_hours="0,4,8,12,16,20"))
    assert s.enabled and s.interval == 4
    # Custom env hours that aren't an interval are kept as they are.
    s = effective_schedule(blank, _env(sync_schedule_hours="6,18"))
    assert s.hours == [6, 18] and s.interval is None
    # Settings saved in the app win over env.
    saved = blank.model_copy(
        update={"sync_enabled": False, "sync_interval_hours": 6, "sync_timezone": "UTC"}
    )
    s = effective_schedule(saved, _env(sync_schedule_hours="0,4,8,12,16,20"))
    assert (s.enabled, s.hours, s.timezone) == (False, [0, 6, 12, 18], "UTC")
    # Bad values fall back safely.
    s = effective_schedule(blank, _env(sync_schedule_hours="noon", sync_timezone="Mars/Base"))
    assert (s.enabled, s.timezone) == (False, "UTC")


def test_sync_settings_form(client, run, provider) -> None:
    html = client.get("/settings").text
    assert "Bank sync" in html and "Every 4 hours" in html and "No bank connected yet" in html

    bad = client.post(
        "/settings/sync", data={"interval": "5", "timezone": "UTC"}, follow_redirects=False
    )
    assert "error=" in bad.headers["location"]
    ok = client.post(
        "/settings/sync",
        data={"enabled": "1", "interval": "6", "timezone": "America/Chicago"},
        follow_redirects=False,
    )
    assert "notice=Sync+settings+saved" in ok.headers["location"]
    saved = run(provider.settings.get_settings, OWNER_USER_ID)
    assert (saved.sync_enabled, saved.sync_interval_hours, saved.sync_timezone) == (
        True,
        6,
        "America/Chicago",
    )


def test_running_scheduler_picks_up_new_settings(client) -> None:
    """The scheduler started with the app re-reads settings when they are saved."""
    import time

    from kash.services import scheduler

    def wait_for(check) -> bool:
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            if check():
                return True
            time.sleep(0.02)
        return False

    assert wait_for(lambda: scheduler.next_run_at is None)  # off in tests (no env)
    client.post("/settings/sync", data={"enabled": "1", "interval": "4", "timezone": "UTC"})
    assert wait_for(lambda: scheduler.next_run_at is not None)
    due = scheduler.next_run_at
    assert due.tzinfo is not None and due.hour % 4 == 0 and due.minute == 0
    client.post("/settings/sync", data={"interval": "4", "timezone": "UTC"})  # unticked = off
    assert wait_for(lambda: scheduler.next_run_at is None)
