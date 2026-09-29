"""Settings → AI categorization (optional, off by default; docs/AI_PLAN.md phase A)."""

from typing import Annotated, Any

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from kash.domain.models import UserSettings
from kash.services.ai.providers import (
    PRESETS,
    AIProviderError,
    Connection,
    check_connection,
    is_plain_http_to_remote,
)
from kash.services.security import decrypt_credentials, encrypt_credentials
from kash.web.deps import OWNER_USER_ID, Provider, get_templates, redirect_to

router = APIRouter()

AUTO_APPLY_LEVELS = {"never": None, "very_sure": 0.95, "fairly_sure": 0.85}
DEFAULT_MONTHLY_LIMIT = 500
MAX_MONTHLY_LIMIT = 100_000


def saved_key(saved: UserSettings) -> tuple[str, bool]:
    """(decrypted key or "", whether a stored key can't be read anymore)."""
    if not saved.ai_api_key_encrypted:
        return "", False
    try:
        return decrypt_credentials(saved.ai_api_key_encrypted), False
    except ValueError:
        return "", True  # DATA_ENCRYPTION_KEY / SECRET_KEY changed since it was saved


def settings_context(saved: UserSettings) -> dict[str, Any]:
    """What the Settings page needs to show the AI card (never the key itself)."""
    key, unreadable = saved_key(saved)
    provider = saved.ai_provider or "openai"
    preset = PRESETS.get(provider, PRESETS["openai"])
    base_url = (saved.ai_base_url or preset.base_url) if preset.custom_url else ""
    level = next(
        (
            name
            for name, value in AUTO_APPLY_LEVELS.items()
            if value == saved.ai_auto_apply_threshold
        ),
        "never",
    )
    return {
        "ai": saved,
        "ai_presets": PRESETS,
        "ai_provider": provider,
        "ai_base_url": base_url,
        "ai_key_hint": f"••••{key[-4:]}" if len(key) >= 8 else ("saved" if key else ""),
        "ai_key_unreadable": unreadable,
        "ai_auto_apply": level,
        "ai_monthly_limit": saved.ai_monthly_limit or DEFAULT_MONTHLY_LIMIT,
        "ai_http_warning": preset.custom_url and is_plain_http_to_remote(base_url),
    }


def _limit(value: str) -> int | None:
    try:
        number = int(value)
    except ValueError:
        return None
    return number if 1 <= number <= MAX_MONTHLY_LIMIT else None


@router.post("/settings/ai")
async def save_ai_settings(
    provider: Provider,
    ai_provider: Annotated[str, Form()],
    model: Annotated[str, Form()] = "",
    base_url: Annotated[str, Form()] = "",
    api_key: Annotated[str, Form()] = "",
    auto_apply: Annotated[str, Form()] = "never",
    monthly_limit: Annotated[str, Form()] = str(DEFAULT_MONTHLY_LIMIT),
    enabled: Annotated[str, Form()] = "",
) -> RedirectResponse:
    """Save the AI settings. An empty key field keeps the saved key."""
    saved = await provider.settings.get_settings(OWNER_USER_ID)
    if ai_provider not in PRESETS or auto_apply not in AUTO_APPLY_LEVELS:
        return redirect_to("/settings", error="Unknown AI provider or auto-apply level.")
    limit = _limit(monthly_limit.strip())
    if limit is None:
        return redirect_to("/settings", error=f"Monthly limit must be 1–{MAX_MONTHLY_LIMIT:,}.")
    key = api_key.strip() or saved_key(saved)[0]
    preset = PRESETS[ai_provider]
    if enabled:  # only a complete setup can be switched on
        try:
            conn = Connection.build(ai_provider, base_url, model, key)
        except AIProviderError as exc:
            return redirect_to("/settings", error=f"AI not enabled: {exc}")
        if not conn.model:
            return redirect_to("/settings", error="AI not enabled: choose a model.")
    updated = saved.model_copy(
        update={
            "ai_enabled": bool(enabled),
            "ai_provider": ai_provider,
            "ai_base_url": base_url.strip().rstrip("/") if preset.custom_url else None,
            "ai_model": model.strip() or None,
            "ai_api_key_encrypted": encrypt_credentials(key) if key else None,
            "ai_auto_apply_threshold": AUTO_APPLY_LEVELS[auto_apply],
            "ai_monthly_limit": limit,
        }
    )
    await provider.settings.save_settings(updated)
    state = "on" if enabled else "off"
    return redirect_to("/settings", notice=f"AI settings saved (AI categorization is {state}).")


@router.post("/settings/ai/test", response_class=HTMLResponse)
async def test_ai_connection(
    request: Request,
    provider: Provider,
    ai_provider: Annotated[str, Form()] = "",
    model: Annotated[str, Form()] = "",
    base_url: Annotated[str, Form()] = "",
    api_key: Annotated[str, Form()] = "",
) -> HTMLResponse:
    """Check the values currently in the form (before saving). No transaction data is sent."""
    saved = await provider.settings.get_settings(OWNER_USER_ID)
    key = api_key.strip() or saved_key(saved)[0]
    try:
        conn = Connection.build(ai_provider, base_url, model, key)
        result = await check_connection(conn)
        ok, message, models, seconds = result.ok, result.message, result.models, result.seconds
    except AIProviderError as exc:
        ok, message, models, seconds = False, str(exc), [], 0.0
    return get_templates(request).TemplateResponse(
        request=request,
        name="components/ai_test_result.html",
        context={"ok": ok, "message": message, "models": models, "seconds": seconds},
    )


@router.post("/settings/ai/key/remove")
async def remove_ai_key(provider: Provider) -> RedirectResponse:
    """Forget the API key (and turn AI off if the provider needs one)."""
    saved = await provider.settings.get_settings(OWNER_USER_ID)
    preset = PRESETS.get(saved.ai_provider or "")
    enabled = saved.ai_enabled and not (preset and preset.needs_key)
    await provider.settings.save_settings(
        saved.model_copy(update={"ai_api_key_encrypted": None, "ai_enabled": enabled})
    )
    return redirect_to("/settings", notice="API key removed.")
