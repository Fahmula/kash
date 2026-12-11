"""Apps connected to a business through the API: their tokens and limits (ADR-025,
docs/API.md).

A token is ``kash_`` and 32 random bytes in base64url; Kash keeps only its SHA-256 hash
(random enough that a slow hash adds nothing, as for invite links) and shows the token
once. The app, not the token, owns its receivables: a new token keeps them, and
removing the app leaves them in Kash as if added by hand.

Limits live in memory (one worker, ADR-016): 60 requests a minute per app, and wrong
tokens per address like failed logins.
"""

import hashlib
import secrets
import time
from collections import defaultdict, deque
from collections.abc import Collection
from datetime import UTC, datetime, timedelta
from uuid import UUID

from kash.domain.models import ApiClient, ApiScope, Profile
from kash.domain.protocols import DataProvider
from kash.services import auth
from kash.services import profiles as profile_service

TOKEN_PREFIX = "kash_"
TOKEN_MAX_LENGTH = 100  # anything longer isn't one of ours
HINT_LENGTH = len(TOKEN_PREFIX) + 4
NAME_LENGTH = 100
MAX_APPS = 20  # per business
REQUESTS_PER_MINUTE = 60
TOUCH_EVERY = timedelta(minutes=1)  # how often last_used_at is written
# The scopes an app can be given, as Settings words them. A new app gets only receivables:
# the profit and loss shows the business's category names and totals, so it's asked for.
SCOPES: dict[str, str] = {
    ApiScope.RECEIVABLES.value: "Send invoices and read whether they're paid",
    ApiScope.REPORTS.value: "Read the profit and loss: totals by category and period",
}
DEFAULT_SCOPES = [ApiScope.RECEIVABLES.value]


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def new_token() -> tuple[str, str, str]:
    """A new token, its hash and the hint shown in Settings ("kash_7Hq2…")."""
    token = TOKEN_PREFIX + secrets.token_urlsafe(32)
    return token, token_hash(token), token[:HINT_LENGTH] + "…"


def clean_scopes(wanted: Collection[str]) -> list[str]:
    """The known scopes among ``wanted``, in a fixed order."""
    return [scope for scope in SCOPES if scope in wanted]


class RequestLimit:
    """At most ``limit`` requests per app in ``window`` seconds."""

    def __init__(self, limit: int = REQUESTS_PER_MINUTE, window: float = 60.0):
        self.limit, self.window = limit, window
        self._hits: dict[UUID, deque[float]] = defaultdict(deque)

    def take(self, app_id: UUID, now: float | None = None) -> float:
        """Count a request: 0 when it may go ahead, else seconds to wait."""
        at = time.time() if now is None else now
        hits = self._hits[app_id]
        while hits and hits[0] <= at - self.window:
            hits.popleft()
        if len(hits) >= self.limit:
            return hits[0] + self.window - at
        hits.append(at)
        return 0.0


requests = RequestLimit()
wrong_tokens = auth.LoginThrottle(limit=10)  # per address, in 15 minutes


def reset_limits() -> None:
    """Forget every count (tests start clean)."""
    global requests, wrong_tokens
    requests = RequestLimit()
    wrong_tokens = auth.LoginThrottle(limit=10)


async def authenticate(provider: DataProvider, token: str) -> tuple[ApiClient, Profile] | None:
    """The app and business a token is for; None when it's unknown, replaced, turned off,
    or its business is gone."""
    if not token.startswith(TOKEN_PREFIX) or len(token) > TOKEN_MAX_LENGTH:
        return None
    app = await provider.api_clients.get_client_by_token(token_hash(token))
    if app is None or not app.enabled:
        return None
    profile = await provider.profiles.get_profile(app.user_id)
    if profile is None or profile.archived_at is not None:
        return None
    if not profile_service.is_business(profile):
        return None
    return app, profile


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


async def touch(provider: DataProvider, app: ApiClient, now: datetime | None = None) -> None:
    """Note that the app used its token, at most once a minute."""
    at = now or datetime.now(UTC)
    if app.last_used_at is None or at - _aware(app.last_used_at) >= TOUCH_EVERY:
        await provider.api_clients.touch_client(app.id, at)


# --- Settings → Connected apps ----------------------------------------------------------


async def create(
    provider: DataProvider,
    profile: Profile,
    name: str,
    scopes: Collection[str],
    revenue_category_id: UUID | None,
    created_by: UUID | None,
) -> tuple[ApiClient, str]:
    """Connect an app; returns it and its token, which is never shown again."""
    token, hashed, hint = new_token()
    app = await provider.api_clients.create_client(
        ApiClient(
            user_id=profile.id,
            name=name.strip()[:NAME_LENGTH],
            scopes=clean_scopes(scopes),
            revenue_category_id=revenue_category_id,
            token_hash=hashed,
            token_hint=hint,
            created_by=created_by,
        )
    )
    return app, token


async def rotate(provider: DataProvider, app: ApiClient) -> str:
    """A new token; the old one stops working at once."""
    token, hashed, hint = new_token()
    app.token_hash, app.token_hint = hashed, hint
    app.token_created_at = datetime.now(UTC)
    await provider.api_clients.update_client(app)
    return token


async def set_enabled(provider: DataProvider, app: ApiClient, enabled: bool) -> None:
    app.disabled_at = None if enabled else (app.disabled_at or datetime.now(UTC))
    await provider.api_clients.update_client(app)
