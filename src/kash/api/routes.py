"""/api/v1: an app's receivables, by the app's own ids (ADR-025, docs/API.md).

A token decides the app and the business; nothing else appears in a URL. An app sees
only the receivables it sent, and of their payments only the date, the amount, how they
matched, the score and fixed reasons: never bank text, accounts or other transactions.
"""

import asyncio
import base64
import binascii
import math
from collections import defaultdict
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Body, Depends, Path, Query, Request, Response

from kash.api import schemas
from kash.api.errors import ApiError, invalid, unauthorized
from kash.domain.models import (
    ApiClient,
    ApiScope,
    MatchStatus,
    PaidBy,
    Profile,
    Receivable,
    ReceivableMatch,
    ReceivableStatus,
    VoidReason,
)
from kash.domain.protocols import DataProvider
from kash.services import connected_apps, formatting
from kash.services import profiles as profile_service
from kash.services import receivables as receivable_service
from kash.web.deps import Provider

ERRORS: dict[int | str, dict[str, Any]] = {
    status: {"model": schemas.ErrorOut, "description": text}
    for status, text in (
        (401, "unauthorized: the token is missing, wrong, replaced, or its app is off"),
        (403, "insufficient_scope"),
        (422, "invalid_field or invalid_json"),
        (429, "rate_limited (see Retry-After)"),
    )
}
NOT_FOUND: dict[int | str, dict[str, Any]] = {
    404: {"model": schemas.ErrorOut, "description": "not_found"}
}
CONFLICT: dict[int | str, dict[str, Any]] = {
    409: {"model": schemas.ErrorOut, "description": "receivable_paid or receivable_void"}
}

router = APIRouter(responses=ERRORS)
CENT = Decimal("0.01")
MAX_LIMIT = 500
# One write at a time per business: two sends of a new id can't both create it, and
# matching runs don't overlap (one worker, ADR-016).
_writing: defaultdict[UUID, asyncio.Lock] = defaultdict(asyncio.Lock)


@dataclass
class Caller:
    app: ApiClient
    profile: Profile


async def caller(request: Request, provider: Provider) -> Caller:
    """The app a request's token is for. Wrong tokens count against the address like
    failed logins; each app may make 60 requests a minute."""
    address = request.client.host if request.client else "unknown"
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    token = token.strip()
    if scheme.lower() != "bearer" or not token:
        raise unauthorized("Send the token in the header Authorization: Bearer <token>.")
    if connected_apps.wrong_tokens.blocked(address):
        wait = connected_apps.wrong_tokens.retry_after(address)
        raise ApiError(
            429,
            "rate_limited",
            "Too many wrong tokens from this address. Try again later.",
            headers={"Retry-After": str(max(1, math.ceil(wait)))},
        )
    found = await connected_apps.authenticate(provider, token)
    if found is None:
        connected_apps.wrong_tokens.failed(address)
        raise unauthorized(
            "This token isn't valid: it's wrong, was replaced, or its app was turned off"
            " or removed in Kash."
        )
    app, profile = found
    wait = connected_apps.requests.take(app.id)
    if wait:
        raise ApiError(
            429,
            "rate_limited",
            f"More than {connected_apps.REQUESTS_PER_MINUTE} requests a minute.",
            headers={"Retry-After": str(max(1, math.ceil(wait)))},
        )
    await connected_apps.touch(provider, app)
    return Caller(app=app, profile=profile)


AnyScope = Annotated[Caller, Depends(caller)]


def needs(scope: ApiScope) -> Callable[[Caller], Awaitable[Caller]]:
    """A dependency that lets through only apps given ``scope`` in Settings."""

    async def check(who: AnyScope) -> Caller:
        if scope.value not in who.app.scopes:
            raise ApiError(
                403,
                "insufficient_scope",
                f"This app's token doesn't have the {scope.value} scope: give it in Kash under"
                " Settings → Connected apps.",
            )
        return who

    return check


Receivables = Annotated[Caller, Depends(needs(ApiScope.RECEIVABLES))]
ExternalId = Annotated[
    str,
    Path(
        pattern=schemas.EXTERNAL_ID,
        description="Your own id: 1 to 200 of A-Z a-z 0-9 . _ : ~ - (case-sensitive).",
    ),
]


# --- what a receivable looks like ---------------------------------------------------------


def money(value: Decimal) -> str:
    """Exactly two decimals; a zero is never "-0.00"."""
    return format(value.quantize(CENT) + 0, "f")


def timestamp(value: datetime | None) -> str:
    """RFC 3339 in UTC with microseconds. SQLite hands back naive UTC times."""
    value = value or datetime.now(UTC)
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _view(
    r: Receivable,
    app_id: UUID,
    applied: dict[UUID, ReceivableMatch],
    suggested: dict[UUID, ReceivableMatch],
    known: dict[UUID, Receivable],
) -> schemas.ReceivableOut:
    payment = review = void = None
    if r.status == ReceivableStatus.PAID:
        manual = r.paid_by in (None, PaidBy.MANUAL)
        match = None if manual or r.match_id is None else applied.get(r.match_id)
        together = [
            known[i].external_id or ""
            for i in (match.receivable_ids if match else [])
            if i != r.id and i in known and known[i].client_id == app_id and known[i].external_id
        ]
        payment = schemas.Payment(
            paid_on=r.paid_on or r.due_on,
            amount=money(r.paid_amount if r.paid_amount is not None else r.amount),
            matched_by=(r.paid_by or PaidBy.MANUAL).value,
            score=match.score if match else None,
            reasons=list(match.reasons) if match else [],
            paid_together_with=sorted(together),
        )
    elif r.status == ReceivableStatus.NEEDS_REVIEW and r.id in suggested:
        found = suggested[r.id]
        review = schemas.Review(score=found.score, reasons=list(found.reasons))
    elif r.status == ReceivableStatus.VOID:
        void = schemas.Void(
            reason=(r.void_reason or VoidReason.CANCELLED).value,
            voided_at=timestamp(r.voided_at or r.updated_at),
        )
    return schemas.ReceivableOut(
        external_id=r.external_id or "",
        status=r.status.value,
        customer=schemas.Customer(name=r.customer_name, id=r.customer_ref),
        amount=money(r.amount),
        issued_on=r.issued_on,
        due_on=r.due_on,
        expected_on=r.expected_on,
        payer_hints=list(r.payer_hints),
        reference=r.reference,
        source_url=r.source_url,
        payment=payment,
        review=review,
        void=void,
        created_at=timestamp(r.created_at),
        updated_at=timestamp(r.updated_at),
    )


async def views(
    provider: DataProvider, who: Caller, receivables: Sequence[Receivable]
) -> list[schemas.ReceivableOut]:
    """The receivables as the API returns them, with their payments or suggestions."""
    profile_id = who.profile.id
    match_ids = {r.match_id for r in receivables if r.match_id is not None}
    applied = {
        m.id: m
        for m in (
            await provider.receivables.list_matches(
                profile_id, [MatchStatus.APPLIED], match_ids=match_ids
            )
            if match_ids
            else []
        )
    }
    suggested: dict[UUID, ReceivableMatch] = {}
    if any(r.status == ReceivableStatus.NEEDS_REVIEW for r in receivables):
        for m in await provider.receivables.list_matches(profile_id, [MatchStatus.SUGGESTED]):
            for receivable_id in m.receivable_ids:
                best = suggested.get(receivable_id)
                if best is None or m.score > best.score:
                    suggested[receivable_id] = m
    known = {r.id: r for r in receivables}
    others = {i for m in applied.values() for i in m.receivable_ids} - set(known)
    known |= {r.id: r for r in await provider.receivables.get_receivables(others)}
    return [_view(r, who.app.id, applied, suggested, known) for r in receivables]


async def _one(provider: DataProvider, who: Caller, external_id: str) -> Receivable:
    found = await provider.receivables.get_by_external(who.app.id, external_id)
    if found is None or found.user_id != who.profile.id:
        raise ApiError(404, "not_found", f"No receivable {external_id} from this app.")
    return found


# --- the endpoints ------------------------------------------------------------------------


@router.get("/me", tags=["connection"], summary="Test the connection")
async def me(who: AnyScope) -> schemas.Me:
    """Which app and business the token is for: for a "Test connection" button."""
    return schemas.Me(
        app=who.app.name,
        profile=who.profile.name,
        scopes=list(who.app.scopes),
        currency=formatting.current().currency,
        match_threshold=profile_service.match_threshold(who.profile),
    )


def _sent(data: schemas.ReceivableIn) -> receivable_service.AppReceivable:
    """Check what the body says as a whole, and turn it into what Kash stores."""
    currency = formatting.current().currency
    if data.currency and data.currency.upper() != currency:
        raise invalid("currency", f"currency must be {currency}, Kash's currency.")
    if data.due_on < data.issued_on:
        raise invalid("due_on", "due_on is before issued_on.")
    if data.expected_on and data.expected_on < data.issued_on:
        raise invalid("expected_on", "expected_on is before issued_on.")
    hints = list(dict.fromkeys(h for h in data.payer_hints if h))
    return receivable_service.AppReceivable(
        customer_name=data.customer.name,
        customer_ref=data.customer.id or None,
        amount=data.amount,
        issued_on=data.issued_on,
        due_on=data.due_on,
        expected_on=data.expected_on,
        payer_hints=hints,
        reference=data.reference or None,
        source_url=data.source_url or None,
    )


@router.put(
    "/receivables/{external_id}",
    tags=["receivables"],
    summary="Create or replace a receivable",
    status_code=200,
    responses={201: {"model": schemas.ReceivableOut, "description": "Created"}, **CONFLICT},
)
async def put_receivable(
    external_id: ExternalId,
    data: schemas.ReceivableIn,
    who: Receivables,
    provider: Provider,
    response: Response,
) -> schemas.ReceivableOut:
    """Create or replace one receivable by your own id. Idempotent: sending the same
    thing again changes nothing, not even updated_at. 201 when it's new, else 200.

    On a paid receivable a different amount or dates gets 409 receivable_paid (undo the
    payment in Kash first); anything on a void one gets 409 receivable_void."""
    sent = _sent(data)
    async with _writing[who.profile.id]:
        try:
            saved, created = await receivable_service.save_from_app(
                provider, who.profile, who.app, external_id, sent
            )
        except receivable_service.AppConflict as conflict:
            raise ApiError(409, conflict.code, conflict.message) from None
    if created:
        response.status_code = 201
    return (await views(provider, who, [saved]))[0]


@router.get(
    "/receivables/{external_id}",
    tags=["receivables"],
    summary="Get a receivable",
    responses=NOT_FOUND,
)
async def get_receivable(
    external_id: ExternalId, who: Receivables, provider: Provider
) -> schemas.ReceivableOut:
    """One of your receivables."""
    return (await views(provider, who, [await _one(provider, who, external_id)]))[0]


def _cursor(r: Receivable) -> str:
    raw = f"{timestamp(r.updated_at)}|{r.id}".encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _read_cursor(value: str) -> tuple[datetime, UUID]:
    try:
        raw = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4)).decode()
        at, _, last_id = raw.partition("|")
        return datetime.fromisoformat(at).astimezone(UTC), UUID(last_id)
    except (binascii.Error, UnicodeDecodeError, ValueError):
        raise invalid("cursor", "cursor isn't one Kash gave out.") from None


def _since(value: str) -> datetime:
    try:
        at = datetime.fromisoformat(value.strip())
    except ValueError:
        raise invalid(
            "updated_since", "updated_since must be a time like 2026-12-29T14:02:11.482113Z."
        ) from None
    return (at if at.tzinfo else at.replace(tzinfo=UTC)).astimezone(UTC)


def _statuses(value: str) -> list[ReceivableStatus]:
    wanted = [s.strip() for s in value.split(",") if s.strip()]
    if not wanted or any(s not in schemas.STATUSES for s in wanted):
        raise invalid("status", f"status must be one or more of {', '.join(schemas.STATUSES)}.")
    return [ReceivableStatus(s) for s in wanted]


@router.get("/receivables", tags=["receivables"], summary="List what changed")
async def list_receivables(
    who: Receivables,
    provider: Provider,
    updated_since: Annotated[
        str | None,
        Query(description="Changed at or after this time (RFC 3339). Inclusive."),
    ] = None,
    status: Annotated[
        str | None, Query(description="Comma-separated: open, needs_review, paid, void.")
    ] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = 100,
    cursor: Annotated[str | None, Query(description="next_cursor from the last page.")] = None,
) -> schemas.ReceivableList:
    """What changed, oldest change first, in pages. Keep the largest updated_at you've
    handled and pass it as updated_since next time: you may see the last one again,
    which changes nothing if you handle each by external_id. Without updated_since you
    get everything your app sent."""
    found = await provider.receivables.list_for_client(
        who.app.id,
        since=_since(updated_since) if updated_since else None,
        after=_read_cursor(cursor) if cursor else None,
        statuses=_statuses(status) if status is not None else None,
        limit=limit + 1,
    )
    page = [r for r in found[:limit] if r.user_id == who.profile.id]
    return schemas.ReceivableList(
        receivables=await views(provider, who, page),
        next_cursor=_cursor(found[limit - 1]) if len(found) > limit else None,
    )


@router.post(
    "/receivables/{external_id}/void",
    tags=["receivables"],
    summary="Void a receivable",
    responses={**NOT_FOUND, **CONFLICT},
)
async def void_receivable(
    external_id: ExternalId,
    who: Receivables,
    provider: Provider,
    data: Annotated[schemas.VoidIn | None, Body()] = None,
) -> schemas.ReceivableOut:
    """Stop expecting payment. Final: a reissued invoice needs a new id. Voiding again
    changes nothing; a paid receivable gets 409 receivable_paid. paid_elsewhere is how
    you say you marked it paid by hand in your app."""
    reason = VoidReason((data or schemas.VoidIn()).reason)
    async with _writing[who.profile.id]:
        receivable = await _one(provider, who, external_id)
        try:
            receivable = await receivable_service.void_from_app(
                provider, who.profile, receivable, reason
            )
        except receivable_service.AppConflict as conflict:
            raise ApiError(409, conflict.code, conflict.message) from None
    return (await views(provider, who, [receivable]))[0]
