"""The API as its own FastAPI app, mounted at /api/v1: its own errors, its own OpenAPI
(shown to logged-in people at Settings → Connected apps → API reference), no cookies.

The session cookie never works here, so there's nothing for CSRF to abuse; the web
app's middleware lets /api/ through without its login redirect or same-origin check.
"""

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from kash.api import reports, routes
from kash.api.errors import ApiError, body, http_error, validation_error

PREFIX = "/api/v1"
MAX_BODY = 64 * 1024

DESCRIPTION = """Send a business's invoices (receivables) to Kash by your own ids, and read
back whether they've been paid. Kash matches them to the deposits in the business's bank
accounts; it never sends bank text, accounts or other transactions. An app given the
reports scope can also read the business's profit and loss.

Every request needs `Authorization: Bearer <token>`. Make the token in Kash under
Settings → Connected apps. Money is a string with up to two decimals (`"3350.00"`),
dates are `YYYY-MM-DD`, and timestamps are RFC 3339 in UTC."""


class BodyLimit:
    """Refuse request bodies over ``limit`` bytes with 413 body_too_large."""

    def __init__(self, app: ASGIApp, limit: int = MAX_BODY) -> None:
        self.app, self.limit = app, limit

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        length = dict(scope.get("headers") or []).get(b"content-length")
        if length is not None and (not length.isdigit() or int(length) > self.limit):
            await JSONResponse(self._error(), status_code=413)(scope, receive, send)
            return
        seen = 0

        async def limited() -> Message:
            nonlocal seen
            message = await receive()
            if message["type"] == "http.request":
                seen += len(message.get("body", b""))
                if seen > self.limit:  # sent without a length, or longer than it said
                    raise ApiError(413, "body_too_large", self._message())
            return message

        await self.app(scope, limited, send)

    def _message(self) -> str:
        return f"The body is over {self.limit // 1024} KB."

    def _error(self) -> dict[str, object]:
        return body("body_too_large", self._message())


def create_api() -> FastAPI:
    api = FastAPI(
        title="Kash API",
        version="1",
        description=DESCRIPTION,
        openapi_url=None,  # served behind the login, in Settings
        docs_url=None,
        redoc_url=None,
        servers=[{"url": PREFIX}],
    )
    api.add_exception_handler(StarletteHTTPException, http_error)
    api.add_exception_handler(RequestValidationError, validation_error)
    api.add_middleware(BodyLimit)
    api.include_router(routes.router)
    api.include_router(reports.router)
    return api


api = create_api()
