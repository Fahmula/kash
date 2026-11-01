"""The hourly check: who gets what, when, and that nothing is repeated or lost."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest

from kash.config import get_settings
from kash.domain.models import BankConnectionStatus, BillOccurrenceStatus, User
from kash.owner import OWNER_USER_ID
from kash.services import scheduler
from kash.services.notifications import checker, push
from kash.services.notifications.prefs import NotificationPrefs, to_stored
from tests.fakes import FakePushService
from tests.test_notifications_push import Device
from tests.test_notifications_rules import _bill, _connection, _due
from tests.test_ui import _account

MORNING = datetime.now(UTC).replace(hour=9, minute=15, second=0, microsecond=0)
EARLY = MORNING.replace(hour=6)
EVENING = MORNING.replace(hour=20)
TOMORROW = MORNING + timedelta(days=1)


@pytest.fixture
def household(client, run, provider):
    """A device for the owner, in UTC, with no bills yet; returns what can be sent to it."""
    saved = run(provider.settings.get_settings, OWNER_USER_ID)
    run(provider.settings.save_settings, saved.model_copy(update={"sync_timezone": "UTC"}))
    device = Device()
    run(provider.notifications.save_subscription, device.subscription)
    return device


def _check(run, provider, service, now=MORNING) -> None:
    run(checker.check, provider, get_settings(), now=now, http=service.client)


def _titles(device: Device, service: FakePushService) -> list[str]:
    return [device.read(r.content)["title"] for r in service.requests]


def _overdue_bill(run, provider, name="Netflix", days=5):
    return _due(run, provider, _bill(run, provider, name, due=date.today() + timedelta(9)), days)


def test_no_devices_no_work(client, run, provider) -> None:
    _overdue_bill(run, provider)
    service = FakePushService()
    _check(run, provider, service)
    assert service.requests == []


def test_daily_alerts_wait_for_the_chosen_hour(client, run, provider, household) -> None:
    _overdue_bill(run, provider)
    service = FakePushService()
    _check(run, provider, service, EARLY)
    assert service.requests == []
    _check(run, provider, service)
    assert _titles(household, service) == ["Bill overdue"]


def test_a_day_is_caught_up_after_downtime(client, run, provider, household) -> None:
    """The app was down at 8: the first check after it still sends."""
    _overdue_bill(run, provider)
    service = FakePushService()
    _check(run, provider, service, EVENING)
    assert _titles(household, service) == ["Bill overdue"]


def test_nothing_repeats_later_or_after_a_restart(client, run, provider, household) -> None:
    _overdue_bill(run, provider)
    service = FakePushService()
    _check(run, provider, service)
    _check(run, provider, service, MORNING + timedelta(hours=1))
    _check(run, provider, service, TOMORROW)
    assert len(service.requests) == 1


def test_daily_alerts_run_once_a_day(client, run, provider, household) -> None:
    service = FakePushService()
    _check(run, provider, service)  # nothing to say, but the day's check is done
    _overdue_bill(run, provider)
    _check(run, provider, service, MORNING + timedelta(hours=1))
    assert service.requests == []
    _check(run, provider, service, TOMORROW)
    assert _titles(household, service) == ["Bill overdue"]


def test_sync_problems_dont_wait_for_the_chosen_hour(client, run, provider, household) -> None:
    _connection(run, provider, status=BankConnectionStatus.REAUTH_REQUIRED)
    service = FakePushService()
    _check(run, provider, service, EARLY)
    assert _titles(household, service) == ["Bank sync problem"]
    _check(run, provider, service, EARLY + timedelta(hours=1))
    assert len(service.requests) == 1


def test_each_kind_is_one_message(client, run, provider, household) -> None:
    _overdue_bill(run, provider, "Netflix")
    _overdue_bill(run, provider, "Rent")
    _bill(run, provider, "Water", due=MORNING.date())
    service = FakePushService()
    _check(run, provider, service)
    assert sorted(_titles(household, service)) == ["2 bills overdue", "Bill due soon"]


def test_turned_off_alerts_stay_off(client, run, provider, household) -> None:
    prefs = to_stored(NotificationPrefs(bill_overdue=False))
    run(provider.users.save_notification_prefs, OWNER_USER_ID, prefs)
    _overdue_bill(run, provider)
    service = FakePushService()
    _check(run, provider, service)
    assert service.requests == []


def test_a_message_no_device_took_is_tried_again(client, run, provider, household) -> None:
    _overdue_bill(run, provider)
    down = FakePushService(503)
    _check(run, provider, down)
    assert len(down.requests) == 1

    up = FakePushService()
    _check(run, provider, up, MORNING + timedelta(hours=1))
    assert _titles(household, up) == ["Bill overdue"]


def test_a_second_device_failing_doesnt_resend_to_the_first(client, run, provider, household):
    """One device took it, so it counts as told."""
    run(
        provider.notifications.save_subscription,
        Device("https://push.example.com/send/second").subscription,
    )
    _overdue_bill(run, provider)

    service = FakePushService()
    first_try = iter([201, 503])
    original = service._handle

    def one_of_each(request):
        service.status = next(first_try)
        return original(request)

    service.client._transport.handler = one_of_each
    _check(run, provider, service)
    assert len(service.requests) == 2

    again = FakePushService()
    _check(run, provider, again, MORNING + timedelta(hours=1))
    assert again.requests == []


def test_a_device_that_is_gone_is_removed(client, run, provider, household) -> None:
    _overdue_bill(run, provider)
    _check(run, provider, FakePushService(410))
    assert run(provider.notifications.list_all_subscriptions) == []


def _second_person(run, provider, **prefs) -> tuple[User, Device]:
    person = run(
        provider.users.create_user,
        User(email="partner@example.com", hashed_password="x", display_name="Jordan"),
    )
    run(provider.users.save_notification_prefs, person.id, to_stored(NotificationPrefs(**prefs)))
    device = Device("https://push.example.com/send/partner")
    device.subscription.user_id = person.id
    run(provider.notifications.save_subscription, device.subscription)
    return person, device


def test_everyone_chooses_their_own_alerts(client, run, provider, household) -> None:
    _second_person(run, provider, bill_overdue=False)
    _overdue_bill(run, provider)
    service = FakePushService()
    _check(run, provider, service)
    assert [str(r.url) for r in service.requests] == [household.subscription.endpoint]


def test_everyone_chooses_their_own_hour(client, run, provider, household) -> None:
    _second_person(run, provider, hour=18)
    _overdue_bill(run, provider)
    service = FakePushService()
    _check(run, provider, service)
    assert len(service.requests) == 1
    _check(run, provider, service, EVENING)
    assert len(service.requests) == 2
    assert str(service.requests[1].url).endswith("/partner")


def test_each_person_is_told_separately(client, run, provider, household) -> None:
    _second_person(run, provider)
    _overdue_bill(run, provider)
    service = FakePushService()
    _check(run, provider, service)
    assert len(service.requests) == 2


def test_one_persons_failure_doesnt_stop_the_next(
    client, run, provider, household, monkeypatch
) -> None:
    _, partner = _second_person(run, provider)
    _overdue_bill(run, provider)
    deliver = push.deliver

    async def fail_for_owner(provider, keys, devices, message, http):
        if devices[0].user_id == OWNER_USER_ID:
            raise RuntimeError("boom")
        return await deliver(provider, keys, devices, message, http)

    monkeypatch.setattr(push, "deliver", fail_for_owner)
    service = FakePushService()
    _check(run, provider, service)
    assert [str(r.url) for r in service.requests] == [partner.subscription.endpoint]


def test_an_inactive_person_gets_nothing(client, run, provider, household) -> None:
    person, _ = _second_person(run, provider)
    _overdue_bill(run, provider)

    async def deactivate() -> None:
        from kash.db.models import UserModel
        from kash.db.session import get_session_factory

        async with get_session_factory()() as session:
            (await session.get(UserModel, person.id)).is_active = False
            await session.commit()

    run(deactivate)
    service = FakePushService()
    _check(run, provider, service)
    assert [str(r.url) for r in service.requests] == [household.subscription.endpoint]


def test_bills_are_brought_up_to_date_first(client, run, provider, household) -> None:
    """Nothing else may have refreshed them: no page view and no sync with new transactions."""
    bill = _bill(run, provider, due=date.today() - timedelta(days=30))
    service = FakePushService()
    _check(run, provider, service)
    assert "Bill overdue" in _titles(household, service)
    statuses = [o.status for o in run(provider.bills.list_occurrences, bill.id)]
    assert BillOccurrenceStatus.MISSED in statuses


def test_the_household_time_zone_decides_the_day(client, run, provider, household) -> None:
    saved = run(provider.settings.get_settings, OWNER_USER_ID)
    zone = "America/New_York"
    run(provider.settings.save_settings, saved.model_copy(update={"sync_timezone": zone}))
    # 03:15 UTC tomorrow is still this evening in New York
    now = TOMORROW.replace(hour=3)
    _check(run, provider, FakePushService(), now)
    local_day = now.astimezone(ZoneInfo(zone)).date()
    assert run(provider.notifications.list_claimed, OWNER_USER_ID, checker.DAILY) == [
        str(local_day)
    ]
    assert local_day == now.date() - timedelta(days=1)


def test_the_check_waits_out_a_sync(client, run, provider, household, monkeypatch) -> None:
    _overdue_bill(run, provider)
    monkeypatch.setattr(checker, "SYNC_WAIT_SECONDS", 0)
    monkeypatch.setattr(scheduler, "sync_all_running", True)
    service = FakePushService()
    _check(run, provider, service)
    assert service.requests == []  # still going: the next tick will do

    monkeypatch.setattr(scheduler, "sync_all_running", False)
    _check(run, provider, service)
    assert len(service.requests) == 1


def test_sync_all_clears_its_flag_when_it_fails(client, run, provider) -> None:
    async def boom(*_) -> int:
        assert scheduler.sync_all_running
        raise RuntimeError("boom")

    original = scheduler._sync_all
    scheduler._sync_all = boom
    try:
        with pytest.raises(RuntimeError):
            run(scheduler.sync_all, provider, {})
    finally:
        scheduler._sync_all = original
    assert scheduler.sync_all_running is False


def test_unreadable_keys_stop_sending_but_lose_nothing(
    client, run, provider, household, monkeypatch
) -> None:
    run(push.get_keys, provider)
    _overdue_bill(run, provider)

    def wrong_key(_: str) -> str:
        raise ValueError("tag mismatch")

    monkeypatch.setattr(push, "decrypt_credentials", wrong_key)
    service = FakePushService()
    _check(run, provider, service)
    assert service.requests == []
    assert run(provider.notifications.list_all_subscriptions)

    monkeypatch.undo()
    _check(run, provider, service)
    assert len(service.requests) == 1


def _low_balance(run, provider, device, balance="50.00"):
    account = _account(run, provider, name="Checking", balance=balance)
    prefs = NotificationPrefs(
        bill_overdue=False,
        bill_due=False,
        needs_category=False,
        budget=False,
        low_balance=True,
        balance_limits={str(account.id): Decimal("200")},
    )
    run(provider.users.save_notification_prefs, OWNER_USER_ID, to_stored(prefs))
    return account


def test_low_balance_goes_out_within_the_hour(client, run, provider, household) -> None:
    _low_balance(run, provider, household)
    service = FakePushService()
    _check(run, provider, service, MORNING.replace(hour=7))  # before the daily hour
    assert _titles(household, service) == ["Low balance"]


@pytest.mark.parametrize(
    ("hour", "held"), [(22, True), (3, True), (6, True), (7, False), (21, False)]
)
def test_news_from_overnight_syncs_waits_for_the_morning(
    client, run, provider, household, hour, held
) -> None:
    _low_balance(run, provider, household)
    service = FakePushService()
    _check(run, provider, service, MORNING.replace(hour=hour))
    assert bool(service.requests) is not held


def test_sync_problems_dont_wait_for_the_morning(client, run, provider, household) -> None:
    _connection(run, provider, status=BankConnectionStatus.REAUTH_REQUIRED)
    service = FakePushService()
    _check(run, provider, service, MORNING.replace(hour=3))
    assert len(service.requests) == 1


def test_low_balance_says_so_once_until_it_recovers(client, run, provider, household) -> None:
    account = _low_balance(run, provider, household)
    service = FakePushService()
    _check(run, provider, service)
    _check(run, provider, service, MORNING + timedelta(hours=1))
    assert len(service.requests) == 1  # still low: no nagging

    account.current_balance = Decimal("900")
    run(provider.accounts.update_account, account)
    _check(run, provider, service, MORNING + timedelta(hours=2))
    assert len(service.requests) == 1

    account.current_balance = Decimal("50")
    run(provider.accounts.update_account, account)
    _check(run, provider, service, MORNING + timedelta(hours=3))
    assert len(service.requests) == 2


def test_old_sent_marks_are_pruned(client, run, provider, household) -> None:
    run(provider.notifications.claim, OWNER_USER_ID, "bill_due", ["old"])
    long_after = MORNING + timedelta(days=checker.KEEP_SENT_DAYS + 1)
    _check(run, provider, FakePushService(), long_after)
    assert run(provider.notifications.list_claimed, OWNER_USER_ID, "bill_due") == []


def test_claiming_twice_only_gives_the_new_ones(client, run, provider) -> None:
    claim = provider.notifications.claim
    assert run(claim, OWNER_USER_ID, "bill_due", ["a", "b"]) == ["a", "b"]
    assert run(claim, OWNER_USER_ID, "bill_due", ["b", "c", "c"]) == ["c"]
    assert run(claim, OWNER_USER_ID, "bill_overdue", ["a"]) == ["a"]  # per kind


def test_a_key_someone_else_just_took_is_skipped(client, run, provider, monkeypatch) -> None:
    """Two processes at once: the database's unique key decides."""
    repo = provider.notifications
    run(repo.claim, OWNER_USER_ID, "bill_due", ["taken"])

    async def nothing_seen(*_) -> list[str]:
        return []

    monkeypatch.setattr(repo, "list_claimed", nothing_seen)
    assert run(repo.claim, OWNER_USER_ID, "bill_due", ["taken", "free"]) == ["free"]


@pytest.mark.parametrize(
    ("minute", "second", "seconds"),
    [(0, 0, 900), (14, 59, 1), (15, 0, 3600), (30, 0, 2700)],
)
def test_the_next_tick_is_at_a_quarter_past(minute, second, seconds) -> None:
    now = datetime(2026, 11, 1, 10, minute, second, tzinfo=UTC)
    assert checker._seconds_to_next_tick(now) == seconds
