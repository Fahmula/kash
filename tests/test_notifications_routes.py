"""Turning notifications on and off on a device, the test button, and Settings."""

import base64
import os
import re
from decimal import Decimal

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

from kash.db.models import PushSubscriptionModel
from kash.domain.models import AccountType
from kash.owner import OWNER_USER_ID
from kash.services.notifications import prefs as notification_prefs
from kash.services.notifications import push
from kash.services.notifications.prefs import NotificationPrefs
from kash.web.routes.notifications import get_push_http
from tests.fakes import FakePushService
from tests.test_ui import _account

ENDPOINT = "https://push.example.com/send/abc"
_DEVICE_KEY = (
    ec.generate_private_key(ec.SECP256R1())
    .public_key()
    .public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
)
P256DH = base64.urlsafe_b64encode(_DEVICE_KEY).rstrip(b"=").decode()
AUTH = base64.urlsafe_b64encode(os.urandom(16)).rstrip(b"=").decode()
DEVICE = {"endpoint": ENDPOINT, "p256dh": P256DH, "auth": AUTH}
NEW_PASSWORD = "correct-horse-9"


def _join(client) -> None:
    """Invite a second person and log in as them."""
    created = client.post(
        "/settings/people", data={"email": "partner@example.com"}, follow_redirects=True
    )
    link = re.search(r'value="http://testserver(/join/[^"]+)"', created.text).group(1)
    client.post(
        link,
        data={"name": "Jordan", "password": NEW_PASSWORD, "confirm": NEW_PASSWORD},
    )


def _partner(run, provider):
    return run(provider.users.get_user_by_email, "partner@example.com")


def test_subscribing_saves_the_device_for_who_is_logged_in(client, run, provider) -> None:
    assert client.post("/notifications/subscribe", data=DEVICE).status_code == 204
    saved = run(provider.notifications.list_subscriptions, OWNER_USER_ID)
    assert [(s.endpoint, s.p256dh, s.auth) for s in saved] == [(ENDPOINT, P256DH, AUTH)]


def test_subscribing_twice_keeps_one_row(client, run, provider) -> None:
    client.post("/notifications/subscribe", data=DEVICE)
    client.post("/notifications/subscribe", data=DEVICE)
    assert len(run(provider.notifications.list_subscriptions, OWNER_USER_ID)) == 1


def test_a_bad_endpoint_is_refused(client, run, provider) -> None:
    bad = {**DEVICE, "endpoint": "https://192.168.1.1/internal"}
    assert client.post("/notifications/subscribe", data=bad).status_code == 400
    assert run(provider.notifications.list_subscriptions, OWNER_USER_ID) == []


def test_subscribing_needs_a_login(fresh_client) -> None:
    response = fresh_client.post("/notifications/subscribe", data=DEVICE, follow_redirects=False)
    assert response.status_code == 303


def test_a_device_moves_to_the_next_person_who_logs_in(client, run, provider) -> None:
    client.post("/notifications/subscribe", data=DEVICE)
    _join(client)
    assert client.post("/notifications/subscribe", data=DEVICE).status_code == 204

    partner = _partner(run, provider)
    assert run(provider.notifications.list_subscriptions, OWNER_USER_ID) == []
    assert len(run(provider.notifications.list_subscriptions, partner.id)) == 1


def test_unsubscribing_only_touches_your_own_device(client, run, provider) -> None:
    client.post("/notifications/subscribe", data=DEVICE)
    _join(client)  # now logged in as someone else
    assert client.post("/notifications/unsubscribe", data={"endpoint": ENDPOINT}).status_code == 204
    assert len(run(provider.notifications.list_subscriptions, OWNER_USER_ID)) == 1


def test_unsubscribing_removes_the_device(client, run, provider) -> None:
    client.post("/notifications/subscribe", data=DEVICE)
    client.post("/notifications/unsubscribe", data={"endpoint": ENDPOINT})
    assert run(provider.notifications.list_subscriptions, OWNER_USER_ID) == []


def test_removing_a_person_removes_their_devices(client, run, provider) -> None:
    _join(client)
    client.post("/notifications/subscribe", data=DEVICE)
    partner = _partner(run, provider)
    assert run(provider.notifications.list_subscriptions, partner.id)
    run(provider.users.delete_user, partner.id)

    async def rows() -> int:
        from sqlalchemy import func, select

        from kash.db.session import get_session_factory

        async with get_session_factory()() as session:
            return await session.scalar(select(func.count()).select_from(PushSubscriptionModel))

    assert run(rows) == 0


ALERTS = {
    "hour": "21",
    "overdue_days": "7",
    "due_days": "2",
    "budget_percent": "80",
    "large_amount": "250.50",
    "bill_overdue": "1",
    "needs_category": "1",
    # With no business these are hidden fields, so saving keeps them for when there is one
    "receivable_review": "1",
    "receivable_overdue": "1",
}


def test_alert_choices_are_saved_and_shown(client, run, provider) -> None:
    response = client.post("/settings/notifications", data=ALERTS, follow_redirects=False)
    assert response.headers["location"].startswith("/settings?section=notifications")

    stored = run(provider.users.get_user, OWNER_USER_ID).notification_prefs
    assert notification_prefs.from_stored(stored) == NotificationPrefs(
        hour=21,
        overdue_days=7,
        due_days=2,
        budget_percent=80,
        bill_due=False,
        sync=False,
        budget=False,
        large_amount=Decimal("250.50"),
    )
    html = client.get("/settings?section=notifications").text
    assert '<option value="21" selected>9 PM</option>' in html
    assert re.search(r'name="bill_overdue"[^>]*checked', html)
    assert not re.search(r'name="bill_due"[^>]*checked', html)
    assert '<option value="80" selected>' in html
    assert 'name="large_amount" value="250.50"' in html
    assert '<input type="hidden" name="receivable_review" value="1" />' in html


def test_defaults_show_before_anything_is_saved(client) -> None:
    html = client.get("/settings?section=notifications").text
    assert '<option value="8" selected>8 AM</option>' in html
    assert re.search(r'name="sync"[^>]*checked', html)


def test_alert_times_follow_the_clock_format(client, run, provider) -> None:
    client.post("/settings", data={"currency": "EUR", "locale": "de_DE", "theme": "light"})
    assert '<option value="8" selected>08:00</option>' in client.get("/settings").text


def test_saving_from_a_phone_screen_stays_on_it(client) -> None:
    here = "http://testserver/settings?section=notifications"
    response = client.post(
        "/settings/notifications",
        data=ALERTS,
        headers={"HX-Request": "true", "HX-Current-URL": here},
        follow_redirects=False,
    )
    assert "section=notifications" in response.headers["location"]


def test_unknown_alert_values_are_refused(client, run, provider) -> None:
    for bad in ({"hour": "24"}, {"overdue_days": "4"}, {"due_days": "9"}, {"budget_percent": "1"}):
        response = client.post(
            "/settings/notifications", data={**ALERTS, **bad}, follow_redirects=False
        )
        assert "error=" in response.headers["location"]
    assert run(provider.users.get_user, OWNER_USER_ID).notification_prefs == {}


def test_each_account_gets_its_own_limit(client, run, provider) -> None:
    checking = _account(run, provider, name="Checking")
    savings = _account(run, provider, name="Savings", account_type=AccountType.SAVINGS)
    card = _account(run, provider, name="Visa", account_type=AccountType.CREDIT_CARD)
    html = client.get("/settings?section=notifications").text
    assert f'name="limit_{checking.id}"' in html and f'name="limit_{savings.id}"' in html
    assert f'name="limit_{card.id}"' not in html  # owed amounts have no fixed sign

    data = {
        **ALERTS,
        "low_balance": "1",
        f"limit_{checking.id}": "200",
        f"limit_{savings.id}": "",
        f"limit_{card.id}": "100",  # not offered, so not kept
    }
    client.post("/settings/notifications", data=data)
    stored = run(provider.users.get_user, OWNER_USER_ID).notification_prefs
    prefs = notification_prefs.from_stored(stored)
    assert prefs.low_balance and prefs.balance_limits == {str(checking.id): Decimal("200")}
    html = client.get("/settings?section=notifications").text
    assert f'name="limit_{checking.id}" value="200"' in html


def test_settings_without_accounts_says_how_to_set_a_limit(client) -> None:
    assert "Add a checking, savings or cash account" in client.get("/settings").text


def test_bad_amounts_are_refused(client, run, provider) -> None:
    account = _account(run, provider)
    for bad in ("0", "-5", "lots", "NaN", "Infinity"):
        for field in ("large_amount", f"limit_{account.id}"):
            response = client.post(
                "/settings/notifications", data={**ALERTS, field: bad}, follow_redirects=False
            )
            assert "error=" in response.headers["location"], (field, bad)
    assert run(provider.users.get_user, OWNER_USER_ID).notification_prefs == {}


def test_everyone_saves_their_own_alerts(client, run, provider) -> None:
    _join(client)  # now logged in as someone who isn't the owner
    assert client.post("/settings/notifications", data=ALERTS).status_code == 200
    assert run(provider.users.get_user, OWNER_USER_ID).notification_prefs == {}
    partner = _partner(run, provider)
    assert notification_prefs.from_stored(partner.notification_prefs).hour == 21


def _use_service(client, service: FakePushService) -> None:
    client.app.dependency_overrides[get_push_http] = lambda: service.client


def test_the_test_button_reports_how_many_devices_got_it(client, run, provider) -> None:
    service = FakePushService()
    _use_service(client, service)
    assert client.post("/notifications/test").json() == {"sent": 0}  # nothing to send to

    client.post("/notifications/subscribe", data=DEVICE)
    assert client.post("/notifications/test").json() == {"sent": 1}
    assert len(service.requests) == 1


def test_the_test_button_goes_only_to_your_own_devices(client, run, provider) -> None:
    service = FakePushService()
    _use_service(client, service)
    client.post("/notifications/subscribe", data=DEVICE)
    _join(client)
    assert client.post("/notifications/test").json() == {"sent": 0}
    assert service.requests == []


def test_settings_shows_the_section_and_the_public_key_only(client, run, provider) -> None:
    html = client.get("/settings?section=notifications").text
    keys = run(push.get_keys, provider)
    assert f'data-push-key="{keys.public}"' in html
    assert keys.private_pem not in html
    for state in ("https", "install", "unsupported", "denied", "unreadable", "off", "on"):
        assert f'data-push-state="{state}"' in html
    assert "Off" in html


def test_settings_counts_your_devices(client) -> None:
    client.post("/notifications/subscribe", data=DEVICE)
    assert "On · 1 device" in client.get("/settings").text


def test_unreadable_keys_offer_a_reset_and_it_starts_over(
    client, run, provider, monkeypatch
) -> None:
    client.post("/notifications/subscribe", data=DEVICE)
    old = run(push.get_keys, provider)

    def wrong_key(_: str) -> str:
        raise ValueError("tag mismatch")

    monkeypatch.setattr(push, "decrypt_credentials", wrong_key)
    html = client.get("/settings").text
    assert 'data-push-key=""' in html and 'action="/notifications/reset"' in html
    assert client.post("/notifications/test").status_code == 409
    assert run(provider.notifications.list_subscriptions, OWNER_USER_ID)  # nothing lost yet
    monkeypatch.undo()

    response = client.post("/notifications/reset", follow_redirects=False)
    assert response.headers["location"].startswith("/settings?section=notifications")
    assert run(provider.notifications.list_subscriptions, OWNER_USER_ID) == []
    assert run(push.get_keys, provider).public != old.public


def test_only_the_owner_can_reset(client, run, provider) -> None:
    keys = run(push.get_keys, provider)
    _join(client)
    assert 'action="/notifications/reset"' not in client.get("/settings").text
    response = client.post("/notifications/reset", follow_redirects=False)
    assert "error=" in response.headers["location"]
    assert run(push.get_keys, provider) == keys
