"""Settings: display currency, number/date format, theme, and automatic bank sync."""

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from kash.config import get_settings
from kash.domain.models import UserSettings
from kash.services import formatting, scheduler
from kash.web.deps import OWNER_USER_ID, Provider, get_data_provider, get_templates, redirect_to
from kash.web.routes.ai import settings_context as ai_settings_context
from kash.web.routes.people import LINK_COOKIE, people_context

router = APIRouter()

# Offered in the sync time zone list (the saved one is always included).
COMMON_TIMEZONES = (
    "America/New_York",
    "America/Chicago",
    "America/Denver",
    "America/Phoenix",
    "America/Los_Angeles",
    "America/Anchorage",
    "Pacific/Honolulu",
    "America/Toronto",
    "America/Vancouver",
    "Europe/London",
    "Europe/Paris",
    "Europe/Berlin",
    "Asia/Tokyo",
    "Australia/Sydney",
    "UTC",
)


def _display(saved: UserSettings) -> formatting.DisplaySettings:
    return formatting.DisplaySettings(
        currency=saved.currency_code if saved.currency_code in formatting.CURRENCIES else "USD",
        locale=saved.locale if saved.locale in formatting.LOCALES else "en_US",
        theme=saved.theme if saved.theme in formatting.THEMES else "light",
        font_scale=saved.font_scale if saved.font_scale in formatting.FONT_SCALES else 100,
        timezone=scheduler.effective_schedule(saved, get_settings()).timezone,
    )


async def load_display_settings() -> None:
    """Read the saved settings and use them for all formatting (at startup)."""
    provider = get_data_provider()
    formatting.configure(_display(await provider.settings.get_settings(OWNER_USER_ID)))


@router.get("/settings", response_class=HTMLResponse)
async def settings_page(request: Request, provider: Provider) -> HTMLResponse:
    """Application preferences."""
    user = await provider.users.get_user(request.state.user_id)
    saved = await provider.settings.get_settings(OWNER_USER_ID)
    schedule = scheduler.effective_schedule(saved, get_settings())
    connections = await provider.bank_connections.list_connections(OWNER_USER_ID)
    timezones = list(COMMON_TIMEZONES)
    if schedule.timezone not in timezones:
        timezones.insert(0, schedule.timezone)
    response = get_templates(request).TemplateResponse(
        request=request,
        name="pages/settings.html",
        context={
            "active_page": "settings",
            "account_email": user.email if user else "",
            "account_name": user.display_name if user else "",
            "current": formatting.current(),
            "my_theme": request.state.theme,
            "my_font_scale": request.state.font_scale,
            "currencies": formatting.CURRENCIES,
            "locales": formatting.LOCALES,
            "font_scales": formatting.FONT_SCALES,
            "today_example": date.today(),
            "sync": schedule,
            "sync_intervals": scheduler.INTERVALS,
            "sync_timezones": timezones,
            "sync_next": scheduler.next_run_at if schedule.enabled else None,
            "connections": connections,
            **ai_settings_context(saved),
            **await people_context(request, provider),
            "sample": {
                "money": formatting.money(-1234.56),
                "income": formatting.money(1234.5, sign=True),
            },
        },
    )
    response.delete_cookie(LINK_COOKIE, path="/settings")  # a new link is shown only once
    return response


async def _save(provider: Provider, **changes: str | int) -> formatting.DisplaySettings:
    saved = await provider.settings.get_settings(OWNER_USER_ID)
    updated = saved.model_copy(update=changes)
    updated.currency_symbol = formatting.CURRENCIES.get(updated.currency_code, ("$", 2))[0]
    display = _display(await provider.settings.save_settings(updated))
    formatting.configure(display)
    return display


@router.post("/settings")
async def save_settings(
    request: Request,
    provider: Provider,
    currency: Annotated[str, Form()],
    locale: Annotated[str, Form()],
    theme: Annotated[str, Form()] = "light",
    font_scale: Annotated[int, Form()] = 100,
) -> RedirectResponse:
    """Save display preferences: currency and format for the household, theme and text
    size for the person saving. They apply to every page right away."""
    if (
        currency not in formatting.CURRENCIES
        or locale not in formatting.LOCALES
        or theme not in formatting.THEMES
        or font_scale not in formatting.FONT_SCALES
    ):
        return redirect_to("/settings", error="Unknown currency, format, theme, or text size.")
    await _save(provider, currency_code=currency, locale=locale)
    await provider.users.save_preferences(request.state.user_id, theme, font_scale)
    return redirect_to("/settings", notice="Settings saved.")


@router.post("/settings/theme")
async def save_theme(
    request: Request, provider: Provider, theme: Annotated[str, Form()]
) -> Response:
    """The sidebar light/dark switch (called in the background, no page reload)."""
    if theme not in formatting.THEMES:
        return Response(status_code=400)
    await provider.users.save_preferences(request.state.user_id, theme, request.state.font_scale)
    return Response(status_code=204)


@router.post("/settings/sync")
async def save_sync(
    provider: Provider,
    interval: Annotated[int, Form()],
    timezone: Annotated[str, Form()],
    enabled: Annotated[str, Form()] = "",
) -> RedirectResponse:
    """Automatic bank sync: on/off, every N hours from midnight, and time zone."""
    if interval not in scheduler.INTERVALS or not scheduler.valid_timezone(timezone):
        return redirect_to("/settings", error="Unknown sync interval or time zone.")
    saved = await provider.settings.get_settings(OWNER_USER_ID)
    updated = await provider.settings.save_settings(
        saved.model_copy(
            update={
                "sync_enabled": bool(enabled),
                "sync_interval_hours": interval,
                "sync_timezone": timezone,
            }
        )
    )
    formatting.configure(_display(updated))  # times are shown in this zone too
    scheduler.notify_schedule_changed()
    return redirect_to("/settings", notice="Sync settings saved.")
