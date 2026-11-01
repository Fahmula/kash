"""Sending Web Push: the keys, the encryption, and what each push service answer does."""

import base64
import json
import os
import time

import http_ece
import httpx
import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

from kash.domain.models import PushSubscription
from kash.owner import OWNER_USER_ID
from kash.services.notifications import push
from tests.fakes import FakePushService

ENDPOINT = "https://push.example.com/send/abc"


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


class Device:
    """The browser's side of a subscription, able to read what it's sent."""

    def __init__(self, endpoint: str = ENDPOINT):
        self.private_key = ec.generate_private_key(ec.SECP256R1())
        self.auth = os.urandom(16)
        public = self.private_key.public_key().public_bytes(
            serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
        )
        self.subscription = PushSubscription(
            user_id=OWNER_USER_ID, endpoint=endpoint, p256dh=_b64(public), auth=_b64(self.auth)
        )

    def read(self, body: bytes) -> dict:
        plain = http_ece.decrypt(
            body, private_key=self.private_key, auth_secret=self.auth, version="aes128gcm"
        )
        return json.loads(plain)


def _send(run, provider, device: Device, service: FakePushService, **kwargs):
    message = push.Message(title="Kash", body="Netflix is 3 days overdue", **kwargs)
    keys = run(push.get_keys, provider)
    return run(push.deliver, provider, keys, [device.subscription], message, service.client)


def test_keys_are_made_once(client, run, provider) -> None:
    first = run(push.get_keys, provider)
    assert run(push.get_keys, provider) == first
    assert "PRIVATE KEY" in first.private_pem
    stored = run(provider.settings.get_vapid_keys, OWNER_USER_ID)
    assert stored[0] == first.public and "PRIVATE" not in stored[1]  # encrypted at rest


def test_keys_survive_saving_settings(client, run, provider) -> None:
    keys = run(push.get_keys, provider)
    settings = run(provider.settings.get_settings, OWNER_USER_ID)
    run(provider.settings.save_settings, settings.model_copy(update={"theme": "dark"}))
    assert run(push.get_keys, provider) == keys


def test_a_second_claim_keeps_the_first_keys(client, run, provider) -> None:
    keys = run(push.get_keys, provider)
    stored = run(provider.settings.claim_vapid_keys, OWNER_USER_ID, "other", "other")
    assert stored[0] == keys.public


def test_unreadable_keys_are_reported_and_kept(client, run, provider, monkeypatch) -> None:
    run(push.get_keys, provider)
    stored = run(provider.settings.get_vapid_keys, OWNER_USER_ID)

    def wrong_key(_: str) -> str:
        raise ValueError("tag mismatch")

    monkeypatch.setattr(push, "decrypt_credentials", wrong_key)
    with pytest.raises(push.KeysUnreadable):
        run(push.get_keys, provider)
    assert run(provider.settings.get_vapid_keys, OWNER_USER_ID) == stored


def test_the_device_can_read_the_message_and_the_service_cannot(client, run, provider) -> None:
    device, service = Device(), FakePushService()
    result = _send(run, provider, device, service, url="/bills", tag="bills", ttl=600)
    assert (result.accepted, result.removed, result.failed) == (1, 0, 0)

    request = service.requests[0]
    assert b"Netflix" not in request.content
    assert device.read(request.content) == {
        "title": "Kash",
        "body": "Netflix is 3 days overdue",
        "url": "/bills",
        "tag": "bills",
    }
    assert request.headers["content-encoding"] == "aes128gcm"
    assert request.headers["ttl"] == "600"
    assert request.headers["urgency"] == "normal"


def test_the_message_is_signed_with_the_household_key(client, run, provider) -> None:
    device, service = Device(), FakePushService()
    _send(run, provider, device, service)
    token = service.requests[0].headers["authorization"].removeprefix("vapid t=").split(",")[0]
    keys = run(push.get_keys, provider)

    _, claims, signature = token.split(".")
    claims = json.loads(base64.urlsafe_b64decode(claims + "=" * (-len(claims) % 4)))
    assert claims["aud"] == "https://push.example.com"  # the origin, no path
    assert claims["sub"] == push.SUBJECT  # a project URL, not anyone's email
    assert time.time() < claims["exp"] <= time.time() + 24 * 3600  # services refuse over 24h
    signed = token.rsplit(".", 1)[0].encode()
    raw = base64.urlsafe_b64decode(signature + "=" * (-len(signature) % 4))
    public = ec.EllipticCurvePublicKey.from_encoded_point(
        ec.SECP256R1(), base64.urlsafe_b64decode(keys.public + "=" * (-len(keys.public) % 4))
    )
    r, s = int.from_bytes(raw[:32]), int.from_bytes(raw[32:])
    public.verify(encode_dss_signature(r, s), signed, ec.ECDSA(hashes.SHA256()))  # or raises


@pytest.mark.parametrize(
    ("status", "accepted", "removed", "failed", "kept"),
    [
        (201, 1, 0, 0, True),
        (404, 0, 1, 0, False),  # the device is gone
        (410, 0, 1, 0, False),
        (429, 0, 0, 1, True),  # try again later
        (500, 0, 0, 1, True),
        (403, 0, 0, 1, True),
    ],
)
def test_each_answer_from_the_push_service(
    client, run, provider, status, accepted, removed, failed, kept
) -> None:
    device = Device()
    run(provider.notifications.save_subscription, device.subscription)
    result = _send(run, provider, device, FakePushService(status))
    assert (result.accepted, result.removed, result.failed) == (accepted, removed, failed)
    assert bool(run(provider.notifications.list_subscriptions, OWNER_USER_ID)) is kept


@pytest.mark.parametrize("error", [httpx.ConnectError("no route"), httpx.ReadTimeout("slow")])
def test_an_unreachable_push_service_is_a_failure_not_an_exception(
    client, run, provider, error
) -> None:
    device = Device()
    run(provider.notifications.save_subscription, device.subscription)
    result = _send(run, provider, device, FakePushService(error=error))
    assert (result.accepted, result.failed) == (0, 1)
    assert run(provider.notifications.list_subscriptions, OWNER_USER_ID)


def test_a_device_with_bad_keys_is_a_failure_not_an_exception(client, run, provider) -> None:
    device = Device()
    device.subscription.p256dh = _b64(b"\x04" + b"\x00" * 64)  # not a point on the curve
    result = _send(run, provider, device, FakePushService())
    assert (result.accepted, result.failed) == (0, 1)


def test_endpoints_never_appear_in_logs(client, run, provider, caplog) -> None:
    _send(run, provider, Device(), FakePushService(500))
    assert "push.example.com" in caplog.text
    assert "/send/abc" not in caplog.text


@pytest.mark.parametrize(
    ("endpoint", "ok"),
    [
        (ENDPOINT, True),
        ("https://fcm.googleapis.com/fcm/send/abc", True),
        ("https://web.push.apple.com/abc", True),
        ("http://push.example.com/abc", False),
        ("ftp://push.example.com/abc", False),
        ("https://localhost/abc", False),
        ("https://foo.localhost/abc", False),
        ("https://kash.local/abc", False),
        ("https://127.0.0.1/abc", False),
        ("https://192.168.1.20:8000/abc", False),
        ("https://[::1]/abc", False),
        ("https://nas/abc", False),
        ("not a url", False),
        ("https://[bad/abc", False),
        ("https://push.example.com/" + "a" * 2048, False),
    ],
)
def test_only_public_https_endpoints_are_accepted(endpoint, ok) -> None:
    device = Device()
    subscription = device.subscription
    assert push.valid_subscription(endpoint, subscription.p256dh, subscription.auth) is ok


def test_malformed_device_keys_are_refused() -> None:
    subscription = Device().subscription
    assert not push.valid_subscription(ENDPOINT, "short", subscription.auth)
    assert not push.valid_subscription(ENDPOINT, subscription.p256dh, "short")
    assert not push.valid_subscription(ENDPOINT, "%%%", subscription.auth)
