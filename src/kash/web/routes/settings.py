"""Settings: display currency, number/date format, and theme."""

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from kash.domain.models import UserSettings
from kash.services import formatting
from kash.web.deps import OWNER_USER_ID, Provider, get_data_provider, get_templates, redirect_to

router = APIRouter()


def _display(saved: UserSettings) -> formatting.DisplaySettings:
    return formatting.DisplaySettings(
        currency=saved.currency_code if saved.currency_code in formatting.CURRENCIES else "USD",
        locale=saved.locale if saved.locale in formatting.LOCALES else "en_US",
        theme=saved.theme if saved.theme in formatting.THEMES else "light",
    )


async def load_display_settings() -> None:
    """Read the saved settings and use them for all formatting (at startup)."""
    provider = get_data_provider()
    formatting.configure(_display(await provider.settings.get_settings(OWNER_USER_ID)))


@router.get("/settings", response_class=HTMLResponse)
async def settings_page(request: Request, provider: Provider) -> HTMLResponse:
    """Application preferences."""
    user = await provider.users.get_user(OWNER_USER_ID)
    return get_templates(request).TemplateResponse(
        request=request,
        name="pages/settings.html",
        context={
            "active_page": "settings",
            "account_email": user.email if user else "",
            "current": formatting.current(),
            "currencies": formatting.CURRENCIES,
            "locales": formatting.LOCALES,
            "today_example": date.today(),
            "sample": {
                "money": formatting.money(-1234.56),
                "income": formatting.money(1234.5, sign=True),
            },
        },
    )


async def _save(provider: Provider, **changes: str) -> formatting.DisplaySettings:
    saved = await provider.settings.get_settings(OWNER_USER_ID)
    updated = saved.model_copy(update=changes)
    updated.currency_symbol = formatting.CURRENCIES.get(updated.currency_code, ("$", 2))[0]
    display = _display(await provider.settings.save_settings(updated))
    formatting.configure(display)
    return display


@router.post("/settings")
async def save_settings(
    provider: Provider,
    currency: Annotated[str, Form()],
    locale: Annotated[str, Form()],
    theme: Annotated[str, Form()] = "light",
) -> RedirectResponse:
    """Save display preferences; they apply to every page right away."""
    if (
        currency not in formatting.CURRENCIES
        or locale not in formatting.LOCALES
        or theme not in formatting.THEMES
    ):
        return redirect_to("/settings", error="Unknown currency, format, or theme.")
    await _save(provider, currency_code=currency, locale=locale, theme=theme)
    return redirect_to("/settings", notice="Settings saved.")


@router.post("/settings/theme")
async def save_theme(provider: Provider, theme: Annotated[str, Form()]) -> Response:
    """The sidebar light/dark switch (called in the background, no page reload)."""
    if theme not in formatting.THEMES:
        return Response(status_code=400)
    await _save(provider, theme=theme)
    return Response(status_code=204)
