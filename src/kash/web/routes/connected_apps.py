"""Settings → Connected apps: apps that send a business's receivables through the API
(ADR-025, docs/API.md), and the API reference.

Kash keeps only a token's hash, so a new token is shown once, right after it's made (a
short-lived cookie carries it to the Settings page, as for invite links).
"""

from typing import Annotated, Any
from urllib.parse import urlencode
from uuid import UUID

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

from kash.api.app import PREFIX, api
from kash.config import get_settings
from kash.domain.models import ApiClient, Profile, ProfileKind
from kash.domain.protocols import DataProvider
from kash.owner import OWNER_USER_ID
from kash.services import connected_apps
from kash.services import profiles as profile_service
from kash.web.deps import Provider, get_templates
from kash.web.routes.profiles import revenue_category_ids

router = APIRouter()

TOKEN_COOKIE = "kash_new_token"  # the token just made, shown once on Settings


def _to_apps(**params: str) -> RedirectResponse:
    return RedirectResponse(url=f"/settings?section=apps&{urlencode(params)}#apps", status_code=303)


def _with_token(response: RedirectResponse, token: str) -> RedirectResponse:
    response.set_cookie(
        TOKEN_COOKIE,
        token,
        max_age=600,
        path="/settings",
        httponly=True,
        samesite="lax",
        secure=get_settings().secure_cookies,
    )
    return response


async def _businesses(provider: DataProvider) -> list[Profile]:
    return [
        p
        for p in await provider.profiles.list_profiles(OWNER_USER_ID)
        if p.kind == ProfileKind.BUSINESS
    ]


def kash_address(request: Request) -> str:
    """The address an app reaches this Kash at, as this page was opened."""
    return str(request.base_url).rstrip("/")


async def apps_context(request: Request, provider: DataProvider) -> dict[str, Any]:
    """Each business's connected apps, and a token made a moment ago."""
    businesses = await _businesses(provider)
    apps = {b.id: await provider.api_clients.list_clients(b.id) for b in businesses}
    new_token = None
    token = request.cookies.get(TOKEN_COOKIE)
    if token:
        app = await provider.api_clients.get_client_by_token(connected_apps.token_hash(token))
        if app is not None and app.user_id in apps:
            new_token = {"app": app, "token": token}
    default_revenue = {}
    for b in businesses:
        category_id = profile_service.revenue_category(b)
        category = await provider.categories.get_category(category_id) if category_id else None
        default_revenue[b.id] = category.name if category else "its revenue category"
    return {
        "app_businesses": businesses,
        "app_default_revenue": default_revenue,
        "apps": apps,
        "app_count": sum(len(found) for found in apps.values()),
        "app_scopes": connected_apps.SCOPES,
        "app_default_scopes": connected_apps.DEFAULT_SCOPES,
        "new_token": new_token,
        "kash_address": kash_address(request),
        "api_insecure": request.url.scheme != "https",
    }


async def _app(provider: DataProvider, app_id: UUID) -> ApiClient | None:
    """An app of one of this household's businesses."""
    app = await provider.api_clients.get_client(app_id)
    if app is None:
        return None
    profile = await provider.profiles.get_profile(app.user_id)
    if profile is None or profile.owner_user_id != OWNER_USER_ID:
        return None
    return app


async def _category(provider: DataProvider, profile_id: UUID, value: str) -> UUID | None:
    """A revenue category of this business, or None (the business's own)."""
    if value and value in await revenue_category_ids(provider, profile_id):
        return UUID(value)
    return None


@router.post("/settings/apps")
async def add_app(
    request: Request,
    provider: Provider,
    profile_id: Annotated[UUID, Form()],
    name: Annotated[str, Form()] = "",
    scopes: Annotated[list[str] | None, Form()] = None,
    revenue_category_id: Annotated[str, Form()] = "",
) -> RedirectResponse:
    """Connect an app to a business and make its token."""
    profile = next((b for b in await _businesses(provider) if b.id == profile_id), None)
    if profile is None:
        return _to_apps(error="That business no longer exists.")
    if not name.strip():
        return _to_apps(error="Give the app a name.")
    if not connected_apps.clean_scopes(scopes or []):
        return _to_apps(error="Choose what the app may do.")
    if len(await provider.api_clients.list_clients(profile.id)) >= connected_apps.MAX_APPS:
        return _to_apps(error=f"A business can have up to {connected_apps.MAX_APPS} apps.")
    app, token = await connected_apps.create(
        provider,
        profile,
        name,
        scopes or [],
        await _category(provider, profile.id, revenue_category_id),
        request.state.user_id,
    )
    return _with_token(_to_apps(notice=f"Connected {app.name}. Copy its token now."), token)


@router.post("/settings/apps/{app_id}/update")
async def update_app(
    app_id: UUID,
    provider: Provider,
    name: Annotated[str, Form()] = "",
    scopes: Annotated[list[str] | None, Form()] = None,
    revenue_category_id: Annotated[str, Form()] = "",
) -> RedirectResponse:
    """Rename an app, or change what it may do and where its payments are filed."""
    app = await _app(provider, app_id)
    if app is None:
        return _to_apps(error="That app is no longer connected.")
    if not connected_apps.clean_scopes(scopes or []):
        return _to_apps(error="Choose what the app may do.")
    app.name = name.strip()[: connected_apps.NAME_LENGTH] or app.name
    app.scopes = connected_apps.clean_scopes(scopes or [])
    app.revenue_category_id = await _category(provider, app.user_id, revenue_category_id)
    await provider.api_clients.update_client(app)
    return _to_apps(notice=f"Saved {app.name}.")


@router.post("/settings/apps/{app_id}/token")
async def new_token(app_id: UUID, provider: Provider) -> RedirectResponse:
    """A new token; the old one stops working at once. The app keeps its receivables."""
    app = await _app(provider, app_id)
    if app is None:
        return _to_apps(error="That app is no longer connected.")
    token = await connected_apps.rotate(provider, app)
    return _with_token(
        _to_apps(notice=f"New token for {app.name}. The old one no longer works."), token
    )


@router.post("/settings/apps/{app_id}/disable")
async def disable_app(app_id: UUID, provider: Provider) -> RedirectResponse:
    app = await _app(provider, app_id)
    if app is None:
        return _to_apps(error="That app is no longer connected.")
    await connected_apps.set_enabled(provider, app, False)
    return _to_apps(notice=f"Turned {app.name} off. Its token is refused until you turn it on.")


@router.post("/settings/apps/{app_id}/enable")
async def enable_app(app_id: UUID, provider: Provider) -> RedirectResponse:
    app = await _app(provider, app_id)
    if app is None:
        return _to_apps(error="That app is no longer connected.")
    await connected_apps.set_enabled(provider, app, True)
    return _to_apps(notice=f"Turned {app.name} on.")


@router.post("/settings/apps/{app_id}/remove")
async def remove_app(app_id: UUID, provider: Provider) -> RedirectResponse:
    """Disconnect an app. Its receivables stay in Kash, as if added by hand."""
    app = await _app(provider, app_id)
    if app is None:
        return _to_apps(error="That app is no longer connected.")
    await provider.api_clients.delete_client(app.id)
    return _to_apps(notice=f"Removed {app.name}. Its receivables stay in Kash.")


# --- API reference ----------------------------------------------------------------------


def _paragraphs(text: str) -> list[str]:
    """Docstrings and descriptions wrap lines in the source; keep only blank-line breaks."""
    return [" ".join(part.split()) for part in text.split("\n\n") if part.strip()]


def _ref(node: dict[str, Any]) -> str:
    """The schema a node points at ("ReceivableIn"), also inside an optional anyOf."""
    if "$ref" in node:
        return str(node["$ref"]).rsplit("/", 1)[-1]
    return next((_ref(option) for option in node.get("anyOf", []) if "$ref" in option), "")


def _operations(schema: dict[str, Any]) -> list[dict[str, Any]]:
    """The endpoints in page order, with what the reference page shows of each."""
    found = []
    for path, methods in schema.get("paths", {}).items():
        for method, op in methods.items():
            found.append(
                {
                    "method": method.upper(),
                    "path": PREFIX + path,
                    "summary": op.get("summary", ""),
                    "description": _paragraphs(op.get("description", "")),
                    "parameters": op.get("parameters", []),
                    "body": _ref(
                        op.get("requestBody", {})
                        .get("content", {})
                        .get("application/json", {})
                        .get("schema", {})
                    ),
                    "responses": {
                        code: op["responses"][code].get("description", "")
                        for code in sorted(op["responses"])
                    },
                }
            )
    return found


def _type(prop: dict[str, Any]) -> str:
    if "$ref" in prop:
        return _ref(prop)
    if "anyOf" in prop:
        return " or ".join(_type(p) for p in prop["anyOf"])
    if prop.get("type") == "array":
        return f"list of {_type(prop.get('items', {}))}"
    if "enum" in prop:
        return " | ".join(f'"{v}"' for v in prop["enum"])
    if "const" in prop:
        return f'"{prop["const"]}"'
    kind = prop.get("type", "any")
    return f"{kind} ({prop['format']})" if "format" in prop else str(kind)


def _schemas(schema: dict[str, Any]) -> list[dict[str, Any]]:
    found = []
    for name, model in schema.get("components", {}).get("schemas", {}).items():
        if name in ("HTTPValidationError", "ValidationError"):
            continue
        required = set(model.get("required", []))
        found.append(
            {
                "name": name,
                "description": " ".join(_paragraphs(model.get("description", ""))),
                "fields": [
                    {
                        "name": field,
                        "type": _type(prop),
                        "required": field in required,
                        "description": prop.get("description", ""),
                    }
                    for field, prop in model.get("properties", {}).items()
                ],
            }
        )
    return found


@router.get("/settings/api", response_class=HTMLResponse)
async def api_reference(request: Request) -> HTMLResponse:
    """The API's own OpenAPI description, readable (logged-in people only)."""
    schema = api.openapi()
    return get_templates(request).TemplateResponse(
        request=request,
        name="pages/api_reference.html",
        context={
            "active_page": "settings",
            "api_info": schema.get("info", {}),
            "api_about": _paragraphs(schema.get("info", {}).get("description", "")),
            "operations": _operations(schema),
            "schemas": _schemas(schema),
            "kash_address": kash_address(request),
            "prefix": PREFIX,
        },
    )


@router.get("/settings/api/openapi.json")
async def api_openapi() -> JSONResponse:
    return JSONResponse(
        api.openapi(), headers={"Content-Disposition": "attachment; filename=kash-api.json"}
    )
