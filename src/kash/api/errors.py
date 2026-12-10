"""The API's one error shape (docs/API.md):
``{"error": {"code": "invalid_field", "message": "…", "field": "due_on"}}``."""

from typing import Any

from fastapi import HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

# Codes for errors FastAPI or Starlette raise themselves
_CODES = {
    401: "unauthorized",
    403: "insufficient_scope",
    404: "not_found",
    405: "method_not_allowed",
    413: "body_too_large",
    429: "rate_limited",
}
_MESSAGES = {404: "Nothing here.", 405: "This endpoint doesn't take that method."}
_PATTERNS = {
    "external_id": "external_id must be 1 to 200 of A-Z a-z 0-9 . _ : ~ - (no spaces).",
}


class ApiError(HTTPException):
    """An error with its API code (and, for 422, the field at fault)."""

    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        field: str | None = None,
        headers: dict[str, str] | None = None,
    ):
        super().__init__(status_code=status, detail=message, headers=headers)
        self.code, self.field = code, field


def unauthorized(message: str) -> ApiError:
    return ApiError(401, "unauthorized", message, headers={"WWW-Authenticate": "Bearer"})


def invalid(field: str, message: str) -> ApiError:
    return ApiError(422, "invalid_field", message, field=field)


def body(code: str, message: str, field: str | None = None) -> dict[str, Any]:
    error: dict[str, Any] = {"code": code, "message": message}
    if field is not None:
        error["field"] = field
    return {"error": error}


async def http_error(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, StarletteHTTPException)
    if isinstance(exc, ApiError):
        code, field, message = exc.code, exc.field, str(exc.detail)
    else:
        code, field = _CODES.get(exc.status_code, "error"), None
        message = _MESSAGES.get(exc.status_code) or str(exc.detail)
    headers = dict(exc.headers or {})
    if exc.status_code == 401:
        headers.setdefault("WWW-Authenticate", "Bearer")
    return JSONResponse(body(code, message, field), status_code=exc.status_code, headers=headers)


def _field(loc: tuple[Any, ...]) -> str:
    """("body", "customer", "name") → "customer.name"; ("query", "limit") → "limit"."""
    parts = loc[1:] if loc and loc[0] in ("body", "query", "path", "header") else loc
    return ".".join(str(p) for p in parts)


async def validation_error(request: Request, exc: Exception) -> JSONResponse:
    """FastAPI's validation errors, reshaped: the first problem, by field."""
    assert isinstance(exc, RequestValidationError)
    errors = list(exc.errors())
    if any(e.get("type") == "json_invalid" for e in errors):
        return JSONResponse(body("invalid_json", "The body isn't valid JSON."), status_code=422)
    first = errors[0] if errors else {}
    loc = tuple(first.get("loc", ()))
    if loc == ("body",):
        return JSONResponse(
            body("invalid_json", "The body must be a JSON object."), status_code=422
        )
    field = _field(loc)
    kind, msg = first.get("type", ""), str(first.get("msg", "is not valid"))
    if kind == "missing":
        message = f"{field} is required."
    elif field in _PATTERNS and kind == "string_pattern_mismatch":
        message = _PATTERNS[field]
    elif kind == "value_error":
        message = f"{field} {msg.removeprefix('Value error, ').rstrip('.')}."
    else:
        message = f"{field}: {msg.rstrip('.')}."
    return JSONResponse(body("invalid_field", message, field), status_code=422)
