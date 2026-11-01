"""Push notifications: turning them on or off on a device, and a test message."""

from typing import Annotated, Any

import httpx
from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response

from kash.domain.models import PushSubscription
from kash.domain.protocols import DataProvider
from kash.services.notifications import push
from kash.web.deps import Provider, redirect_to

router = APIRouter()

SECTION = "/settings?section=notifications"


def get_push_http() -> httpx.AsyncClient | None:
    """The client for push services; None makes a real one. Tests replace this."""
    return None


PushHttp = Annotated[httpx.AsyncClient | None, Depends(get_push_http)]


async def settings_context(request: Request, provider: DataProvider) -> dict[str, Any]:
    """For Settings. Keys are made here, not on the button: browsers only allow the
    permission prompt straight after a tap, with nothing awaited before it."""
    subscriptions = await provider.notifications.list_subscriptions(request.state.user_id)
    try:
        public_key = (await push.get_keys(provider)).public
    except push.KeysUnreadable:
        public_key = ""
    return {"push_public_key": public_key, "push_devices": len(subscriptions)}


@router.post("/notifications/subscribe")
async def subscribe(
    request: Request,
    provider: Provider,
    endpoint: Annotated[str, Form()],
    p256dh: Annotated[str, Form()],
    auth: Annotated[str, Form()],
) -> Response:
    """This device accepts notifications for whoever is logged in."""
    if not push.valid_subscription(endpoint, p256dh, auth):
        return Response(status_code=400)
    await provider.notifications.save_subscription(
        PushSubscription(user_id=request.state.user_id, endpoint=endpoint, p256dh=p256dh, auth=auth)
    )
    return Response(status_code=204)


@router.post("/notifications/unsubscribe")
async def unsubscribe(
    request: Request, provider: Provider, endpoint: Annotated[str, Form()]
) -> Response:
    await provider.notifications.delete_subscription(request.state.user_id, endpoint)
    return Response(status_code=204)


@router.post("/notifications/test")
async def send_test(request: Request, provider: Provider, http: PushHttp) -> JSONResponse:
    """A sample to this person's devices; the page says how it went."""
    try:
        keys = await push.get_keys(provider)
    except push.KeysUnreadable:
        return JSONResponse({"sent": 0}, status_code=409)
    result = await push.send_test(provider, keys, request.state.user_id, http)
    return JSONResponse({"sent": result.accepted})


@router.post("/notifications/reset")
async def reset(request: Request, provider: Provider) -> RedirectResponse:
    """After the encryption key changed: new keys, and everyone turns them on again."""
    if not request.state.is_owner:
        return redirect_to(SECTION, error="Only the owner can reset notifications.")
    await push.reset_keys(provider)
    return redirect_to(SECTION, notice="Notifications reset. Turn them on again on each device.")
