"""Custom (cron) schedules for automatic bank sync."""

import asyncio
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest

from kash.config import Settings
from kash.domain.models import UserSettings
from kash.owner import OWNER_USER_ID
from kash.services import scheduler
from kash.services.cron import CronError, CronExpression, validate_for_sync

NY = ZoneInfo("America/New_York")
TOKYO = ZoneInfo("Asia/Tokyo")


def at(*args, tz=NY, fold=0):
    return datetime(*args, tzinfo=tz, fold=fold)


def runs(expr: str, start: datetime, count: int = 6) -> list[str]:
    return [f"{d:%Y-%m-%d %H:%M %Z}" for d in CronExpression.parse(expr).upcoming(start, count)]


# --- Parsing and validation ---------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "minutes", "hours", "weekdays"),
    [
        ("0 4-8 * * *", {0}, {4, 5, 6, 7, 8}, set(range(7))),
        ("*/15 6 * * mon-fri", {0, 15, 30, 45}, {6}, {1, 2, 3, 4, 5}),
        ("5/20 0,12 * * 7", {5, 25, 45}, {0, 12}, {0}),  # 7 is Sunday too
        ("  0   9  * * SUN,sat ", {0}, {9}, {0, 6}),
        ("0 0-23/6 * * *", {0}, {0, 6, 12, 18}, set(range(7))),
    ],
)
def test_parse(text, minutes, hours, weekdays) -> None:
    expr = CronExpression.parse(text)
    assert (set(expr.minutes), set(expr.hours), set(expr.weekdays)) == (minutes, hours, weekdays)
    assert expr.source == " ".join(text.split())


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("", "five fields"),
        ("0 4-8 * *", "five fields"),
        ("0 4 * * * *", "five fields"),
        ("@daily", "five fields"),
        ("60 * * * *", "minute must be 0–59"),
        ("0 24 * * *", "hour must be 0–23"),
        ("0 8-4 * * *", "runs backwards"),
        ("*/0 * * * *", "valid step"),
        ("0 4,,5 * * *", "empty value"),
        ("0 0 * * funday", "day of week"),
        ("0 0 31 2 *", "never runs"),
        ("0 0 0 * *", "day of month must be 1–31"),
    ],
)
def test_invalid_expressions_say_why(text, reason) -> None:
    with pytest.raises(CronError, match=reason):
        CronExpression.parse(text)


def test_sync_schedules_are_capped_at_24_a_day() -> None:
    assert validate_for_sync("0 * * * *").runs_per_day == 24
    with pytest.raises(CronError, match="48 syncs a day"):
        validate_for_sync("*/30 * * * *")


def test_descriptions() -> None:
    assert (
        validate_for_sync("0 4-8 * * *").describe()
        == "Every day at 4:00 AM, 5:00 AM, 6:00 AM, 7:00 AM and 8:00 AM"
    )
    assert validate_for_sync("30 6 * * 1-5").describe(clock24=True) == "On weekdays at 06:30"
    assert (
        validate_for_sync("0 */2 * * *").describe() == "Every 2 hours at :00, 12:00 AM to 10:00 PM"
    )
    assert validate_for_sync("0 9 1,15 jan,jul *").describe() == (
        "On day 1 and 15 of the month in January and July at 9:00 AM"
    )


# --- When it runs ---------------------------------------------------------------------


def test_early_morning_window() -> None:
    assert runs("0 4-8 * * *", at(2026, 10, 8, 3, 59)) == [
        "2026-10-08 04:00 EDT",
        "2026-10-08 05:00 EDT",
        "2026-10-08 06:00 EDT",
        "2026-10-08 07:00 EDT",
        "2026-10-08 08:00 EDT",
        "2026-10-09 04:00 EDT",
    ]
    expr = CronExpression.parse("0 4-8 * * *")
    assert expr.next_after(at(2026, 10, 8, 8, 0)) == at(2026, 10, 9, 4, 0)  # not "now" again
    assert expr.next_after(at(2026, 10, 8, 12, 0)) == at(2026, 10, 9, 4, 0)
    assert expr.next_after(at(2026, 12, 31, 9, 0)) == at(2027, 1, 1, 4, 0)


def test_day_of_month_or_weekday() -> None:
    # Both restricted: the 1st of the month OR any Monday (standard cron)
    assert runs("0 9 1 * mon", at(2026, 10, 25, 0, 0), 3) == [
        "2026-10-26 09:00 EDT",  # Monday
        "2026-11-01 09:00 EST",  # the 1st (a Sunday)
        "2026-11-02 09:00 EST",  # Monday
    ]
    # One restricted: both must match (Mondays in December only)
    assert runs("0 9 * 12 mon", at(2026, 10, 25, 0, 0), 2) == [
        "2026-12-07 09:00 EST",
        "2026-12-14 09:00 EST",
    ]


def test_spring_forward_skipped_time_runs_an_hour_later() -> None:
    # 2026-03-08: 2:00-2:59 AM doesn't exist in New York
    assert runs("30 2 * * *", at(2026, 3, 8, 0, 0), 2) == [
        "2026-03-08 03:30 EDT",
        "2026-03-09 02:30 EDT",
    ]
    # Never twice when the shifted time is also scheduled
    assert runs("30 2,3 * * *", at(2026, 3, 8, 0, 0), 3) == [
        "2026-03-08 03:30 EDT",
        "2026-03-09 02:30 EDT",
        "2026-03-09 03:30 EDT",
    ]


def test_fall_back_repeated_time_runs_once() -> None:
    # 2026-11-01: 1:00-1:59 AM happens twice in New York
    assert runs("30 1 * * *", at(2026, 11, 1, 0, 0), 2) == [
        "2026-11-01 01:30 EDT",
        "2026-11-02 01:30 EST",
    ]
    assert runs("0 * * * *", at(2026, 11, 1, 0, 30), 3) == [
        "2026-11-01 01:00 EDT",
        "2026-11-01 02:00 EST",  # the second 1:00 (EST) is not run again
        "2026-11-01 03:00 EST",
    ]
    # Restarted during the repeated hour (after 1:30 EDT already ran): not again
    expr = CronExpression.parse("30 1 * * *")
    assert expr.next_after(at(2026, 11, 1, 1, 10, fold=1)) == at(2026, 11, 2, 1, 30)


def test_time_zone_boundaries() -> None:
    expr = CronExpression.parse("0 4 * * *")
    now = datetime(2026, 10, 8, 18, 0, tzinfo=UTC)
    # 4 AM in Tokyo is 19:00 UTC the day before
    assert expr.next_after(now.astimezone(TOKYO)) == datetime(2026, 10, 8, 19, 0, tzinfo=UTC)
    assert expr.next_after(now.astimezone(NY)) == datetime(2026, 10, 9, 8, 0, tzinfo=UTC)
    # A weekday is the weekday where the schedule lives: Monday 4 AM Tokyo is Sunday in UTC
    monday = CronExpression.parse("0 4 * * mon")
    due = monday.next_after(datetime(2026, 10, 11, 12, 0, tzinfo=UTC).astimezone(TOKYO))
    assert (due.strftime("%a %H:%M"), due.astimezone(UTC).strftime("%a %H:%M")) == (
        "Mon 04:00",
        "Sun 19:00",
    )


# --- The scheduler ---------------------------------------------------------------------


def _env(**values):
    return Settings(_env_file=None, **values)


def _saved(**changes):
    return UserSettings(user_id=OWNER_USER_ID, sync_enabled=True, **changes)


def test_cron_mode_replaces_the_interval() -> None:
    s = scheduler.effective_schedule(
        _saved(sync_interval_hours=1, sync_mode="cron", sync_cron="0 4-8 * * *"), _env()
    )
    assert (s.mode, s.runs, s.hours) == ("cron", True, list(range(24)))  # hourly kept, unused
    # Only the cron times: nothing at 9 AM although "every hour" is still saved
    assert s.next_after(at(2026, 10, 8, 8, 30)) == at(2026, 10, 9, 4, 0)
    back = scheduler.effective_schedule(
        _saved(sync_interval_hours=1, sync_mode=None, sync_cron="0 4-8 * * *"), _env()
    )
    assert back.mode == "interval" and back.next_after(at(2026, 10, 8, 8, 30)) == at(
        2026, 10, 8, 9, 0
    )
    assert back.cron_text == "0 4-8 * * *"  # kept for switching back


def test_invalid_saved_cron_pauses_sync_without_crashing() -> None:
    s = scheduler.effective_schedule(_saved(sync_mode="cron", sync_cron="0 25 * * *"), _env())
    assert s.mode == "cron" and not s.runs
    assert "can't be used" in s.error and "hour must be 0–23" in s.error


async def test_loop_after_restart_uses_the_saved_cron(monkeypatch) -> None:
    """A fresh process reads the schedule from the database and waits for its next time."""

    class FakeProvider:
        class settings:  # noqa: N801
            @staticmethod
            async def get_settings(user_id):
                return _saved(sync_mode="cron", sync_cron="15 4-8 * * *", sync_timezone="UTC")

    task = asyncio.create_task(scheduler.run_forever(FakeProvider, dict, _env))
    try:
        for _ in range(50):
            if scheduler.next_run_at is not None:
                break
            await asyncio.sleep(0.01)
        due = scheduler.next_run_at
        assert due is not None and due.minute == 15 and 4 <= due.hour <= 8
        assert due.tzinfo is not None and due.utcoffset().total_seconds() == 0
    finally:
        task.cancel()
        scheduler.next_run_at = None


async def test_loop_runs_once_per_due_time_and_survives_errors(monkeypatch) -> None:
    calls: list[datetime] = []
    reads = {"n": 0}

    class FakeProvider:
        class settings:  # noqa: N801
            @staticmethod
            async def get_settings(user_id):
                reads["n"] += 1
                if reads["n"] == 1:
                    raise ConnectionError("database restarting")
                return _saved()

    soon = {"used": False}

    def next_after(self, now):
        if not soon["used"]:
            soon["used"] = True
            return datetime.fromtimestamp(now.timestamp() + 0.05, tz=now.tzinfo)
        return datetime(2099, 1, 1, tzinfo=UTC)

    async def fake_sync_all(provider, banks):
        calls.append(datetime.now(UTC))
        return 1

    real_wait_for = asyncio.wait_for

    async def no_wait(awaitable, timeout):
        if timeout == 60:  # skip the retry pause after the failed read
            awaitable.close()
            raise TimeoutError
        return await real_wait_for(awaitable, timeout)

    monkeypatch.setattr(scheduler.Schedule, "next_after", next_after)
    monkeypatch.setattr(scheduler, "sync_all", fake_sync_all)
    monkeypatch.setattr(scheduler.asyncio, "wait_for", no_wait)
    task = asyncio.create_task(scheduler.run_forever(FakeProvider, dict, _env))
    try:
        await asyncio.sleep(0.3)
    finally:
        task.cancel()
        scheduler.next_run_at = None
    assert reads["n"] >= 2  # the failed read was retried, the loop kept going
    assert len(calls) == 1


# --- Settings ----------------------------------------------------------------------------


def test_settings_save_switch_and_validate(client, run, provider) -> None:
    ok = client.post(
        "/settings/sync",
        data={"enabled": "1", "interval": "cron", "cron": " 0  4-8 * * * ", "timezone": "UTC"},
        follow_redirects=False,
    )
    assert "notice=Sync+settings+saved" in ok.headers["location"]
    saved = run(provider.settings.get_settings, OWNER_USER_ID)
    assert (saved.sync_mode, saved.sync_cron, saved.sync_timezone) == ("cron", "0 4-8 * * *", "UTC")
    page = client.get("/settings").text
    assert 'value="cron" selected' in page and "Every day at 4:00 AM" in page

    bad = client.post(
        "/settings/sync",
        data={"enabled": "1", "interval": "cron", "cron": "*/5 * * * *", "timezone": "UTC"},
        follow_redirects=False,
    )
    assert "error=Custom+schedule" in bad.headers["location"]
    assert "cron_draft=" in bad.headers["location"]
    unchanged = run(provider.settings.get_settings, OWNER_USER_ID)
    assert unchanged.sync_cron == "0 4-8 * * *"  # the invalid one wasn't saved
    shown = client.get(bad.headers["location"]).text
    assert 'value="*/5 * * * *"' in shown and "288 syncs a day" in shown

    back = client.post(
        "/settings/sync",
        data={"enabled": "1", "interval": "6", "cron": "0 4-8 * * *", "timezone": "UTC"},
        follow_redirects=False,
    )
    assert "notice=" in back.headers["location"]
    saved = run(provider.settings.get_settings, OWNER_USER_ID)
    assert (saved.sync_mode, saved.sync_interval_hours, saved.sync_cron) == (None, 6, "0 4-8 * * *")


def test_cron_preview_while_typing(client) -> None:
    good = client.get("/settings/sync/preview", params={"cron": "0 4-8 * * *", "timezone": "UTC"})
    assert "Every day at 4:00 AM" in good.text and "Next:" in good.text
    bad = client.get("/settings/sync/preview", params={"cron": "0 4-8 * *", "timezone": "UTC"})
    assert "five fields" in bad.text
    assert client.get("/settings/sync/preview", params={"cron": ""}).text.strip() == ""
