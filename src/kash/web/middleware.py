"""Login required for every page, and a same-origin check on form posts (ADR-016)."""

from urllib.parse import quote, urlsplit

from fastapi import Request
from fastapi.responses import RedirectResponse, Response
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint

from kash.config import get_settings
from kash.services import auth
from kash.web.deps import OWNER_USER_ID, get_data_provider

# The PWA manifest and service worker are fetched without the login cookie
PUBLIC_PATHS = {"/login", "/setup", "/healthz", "/readyz", "/manifest.webmanifest", "/sw.js"}
PUBLIC_PREFIXES = ("/static/",)
UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def _same_origin(request: Request) -> bool:
    """Browsers send Origin (or Referer) on form posts; it must be this site.

    Requests without either header (curl, tests) are allowed: without the
    session cookie they are refused anyway, and the cookie is SameSite=Lax.
    """
    source = request.headers.get("origin") or request.headers.get("referer")
    if source == "null":  # sandboxed or privacy-stripped origin: can't be ours
        return False
    if not source:
        return True
    host = request.headers.get("x-forwarded-host") or request.headers.get("host", "")
    return urlsplit(source).netloc.lower() == host.split(",")[0].strip().lower()


def _to(request: Request, path: str) -> Response:
    """Redirect, or tell HTMX to navigate (it would otherwise swap the login page in)."""
    if request.headers.get("hx-request"):
        return Response(status_code=204, headers={"HX-Redirect": path})
    return RedirectResponse(url=path, status_code=303)


class AuthMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        path = request.url.path
        if request.method in UNSAFE_METHODS and not _same_origin(request):
            return Response("Cross-site request refused.", status_code=403)
        if path in PUBLIC_PATHS or path.startswith(PUBLIC_PREFIXES):
            return await call_next(request)

        user = await get_data_provider().users.get_user(OWNER_USER_ID)
        if user is None or not auth.has_account(user.hashed_password):
            return _to(request, "/setup")
        settings = get_settings()
        token = request.cookies.get(settings.session_cookie_name)
        if (
            not user.is_active
            or auth.session_valid(settings.secret_key, token, user.hashed_password) is None
        ):
            target = path + (f"?{request.url.query}" if request.url.query else "")
            next_part = "" if target == "/" else f"?next={quote(target, safe='')}"
            return _to(request, f"/login{next_part}")
        request.state.user_id = user.id
        request.state.user_name = user.display_name  # greeting and sidebar
        saved = await get_data_provider().settings.get_settings(user.id)
        request.state.ai_enabled = saved.ai_enabled  # sidebar link
        return await call_next(request)
