"""Settings → AI categorization (optional, off by default; docs/AI_PLAN.md phase A)."""

import json
from dataclasses import dataclass, field
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from kash.domain.models import AISuggestion, SuggestionStatus, Transaction, UserSettings
from kash.services.ai.categorize import (
    BATCH_SIZE,
    MAX_GROUPS_PER_RUN,
    connection_for,
    find_candidates,
    group_key,
    remaining_this_month,
    saved_key,
)
from kash.services.ai.categorize import decide as decide_suggestions
from kash.services.ai.categorize import run as run_categorization
from kash.services.ai.categorize import undo as undo_suggestions
from kash.services.ai.prompt import build_request
from kash.services.ai.providers import (
    PRESETS,
    AIClient,
    AIProviderError,
    Connection,
    check_connection,
    is_plain_http_to_remote,
)
from kash.services.security import encrypt_credentials
from kash.web.deps import OWNER_USER_ID, Provider, get_templates, redirect_to, rule_choices

router = APIRouter()

# Settings → "Apply categories automatically": form value -> threshold (None = never).
AUTO_APPLY_LEVELS: dict[str, float | None] = {
    "never": None,
    "95": 0.95,
    "90": 0.90,
    "85": 0.85,
    "80": 0.80,
    "70": 0.70,
    # Older form values (phase A) keep working.
    "very_sure": 0.95,
    "fairly_sure": 0.85,
}
AUTO_APPLY_CHOICES = [
    ("never", "Never: always ask me"),
    ("95", "When at least 95% sure (recommended)"),
    ("90", "When at least 90% sure"),
    ("85", "When at least 85% sure"),
    ("80", "When at least 80% sure"),
    ("70", "When at least 70% sure"),
]
DEFAULT_MONTHLY_LIMIT = 500
MAX_EXCLUDED_SHOWN = 50
MAX_APPLIED_SHOWN = 200  # most recent auto-applied transactions listed for Undo
MAX_MONTHLY_LIMIT = 100_000


def settings_context(saved: UserSettings) -> dict[str, Any]:
    """What the Settings page needs to show the AI card (never the key itself)."""
    key, unreadable = saved_key(saved)
    provider = saved.ai_provider or "openai"
    preset = PRESETS.get(provider, PRESETS["openai"])
    base_url = (saved.ai_base_url or preset.base_url) if preset.custom_url else ""
    threshold = saved.ai_auto_apply_threshold
    level = "never" if threshold is None else str(round(threshold * 100))
    return {
        "ai": saved,
        "ai_presets": PRESETS,
        "ai_provider": provider,
        "ai_base_url": base_url,
        "ai_key_hint": f"••••{key[-4:]}" if len(key) >= 8 else ("saved" if key else ""),
        "ai_key_unreadable": unreadable,
        "ai_auto_apply": level,
        "ai_auto_apply_choices": AUTO_APPLY_CHOICES,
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
    after_sync: Annotated[str, Form()] = "",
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
            "ai_run_after_sync": bool(after_sync),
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


# --- Review page (phase B: suggestions only) -----------------------------------------


@dataclass
class ReviewGroup:
    """Pending suggestions for one merchant, shown and decided together."""

    category_id: UUID | None
    confidence: float
    reason: str | None
    suggestions: list[AISuggestion] = field(default_factory=list)
    transactions: list[Transaction] = field(default_factory=list)

    @property
    def ids(self) -> str:
        return ",".join(str(s.id) for s in self.suggestions)

    @property
    def likely(self) -> bool:
        return self.confidence >= 0.8

    @property
    def percent(self) -> int:
        return round(self.confidence * 100)


async def _review_groups(
    provider: Provider, status: SuggestionStatus = SuggestionStatus.PENDING, limit: int = 0
) -> list[ReviewGroup]:
    """Suggestions with ``status`` grouped by merchant. Pending ones whose transaction
    got a category some other way, and applied ones the user changed, are left out."""
    groups: dict[tuple[str, UUID | None], ReviewGroup] = {}
    rows = await provider.ai.list_suggestions(OWNER_USER_ID, status.value)
    for s in rows[:limit] if limit else rows:
        tx = await provider.transactions.get_transaction(s.transaction_id)
        expected = None if status == SuggestionStatus.PENDING else s.category_id
        if tx is None or tx.category_id != expected:
            continue
        key = (group_key(tx), s.category_id)
        group = groups.setdefault(key, ReviewGroup(s.category_id, s.confidence, s.reason))
        group.confidence = min(group.confidence, s.confidence)
        group.suggestions.append(s)
        group.transactions.append(tx)
    ordered = sorted(groups.values(), key=lambda g: (-len(g.transactions), -g.confidence))
    for g in ordered:
        g.transactions.sort(key=lambda t: t.date, reverse=True)
    return ordered


@router.get("/ai/review", response_class=HTMLResponse)
async def ai_review(request: Request, provider: Provider) -> HTMLResponse:
    """Suggestions to accept, change or skip; ambiguous payments to do by hand."""
    saved = await provider.settings.get_settings(OWNER_USER_ID)
    candidates = await find_candidates(provider, OWNER_USER_ID)
    categories = await provider.categories.list_categories(OWNER_USER_ID)
    accounts = await provider.accounts.list_accounts(OWNER_USER_ID, include_inactive=True)
    return get_templates(request).TemplateResponse(
        request=request,
        name="pages/ai_review.html",
        context={
            "active_page": "ai_review",
            "ai_ready": connection_for(saved) is not None,
            "groups": await _review_groups(provider),
            "applied": await _review_groups(
                provider, SuggestionStatus.AUTO_APPLIED, MAX_APPLIED_SHOWN
            ),
            "auto_apply_percent": (
                round(saved.ai_auto_apply_threshold * 100)
                if saved.ai_auto_apply_threshold is not None
                else None
            ),
            "candidates": candidates,
            "excluded": candidates.excluded[:MAX_EXCLUDED_SHOWN],
            "remaining": await remaining_this_month(provider, OWNER_USER_ID, saved),
            "per_run": MAX_GROUPS_PER_RUN,
            "runs": await provider.ai.list_runs(OWNER_USER_ID, limit=5),
            "category_map": {c.id: c for c in categories},
            # For the transaction pop-up
            "categories": [c for c in categories if not c.is_hidden],
            "accounts": accounts,
            "account_names": {a.id: a.name for a in accounts},
            "rule_choices": await rule_choices(provider, categories),
        },
    )


@router.get("/ai/run/preview", response_class=HTMLResponse)
async def ai_run_preview(request: Request, provider: Provider) -> HTMLResponse:
    """Exactly what the next request would contain (nothing is sent)."""
    candidates = await find_candidates(provider, OWNER_USER_ID)
    batch = candidates.groups[:BATCH_SIZE]
    payload = (
        build_request(
            batch,
            candidates.categories,
            candidates.income_ids,
            candidates.account_types,
            candidates.examples,
        ).payload
        if batch
        else None
    )
    return get_templates(request).TemplateResponse(
        request=request,
        name="components/ai_preview.html",
        context={
            "payload": json.dumps(payload, indent=2, ensure_ascii=False) if payload else "",
            "groups": len(batch),
            "total_groups": len(candidates.groups),
        },
    )


@router.post("/ai/run")
async def ai_run(provider: Provider) -> RedirectResponse:
    """Ask the AI about the next batch of uncategorized transactions."""
    conn = connection_for(await provider.settings.get_settings(OWNER_USER_ID))
    if conn is None:
        return redirect_to("/ai/review", error="Turn on AI categorization in Settings first.")
    summary = await run_categorization(provider, OWNER_USER_ID, AIClient(conn))
    if summary.error and not summary.groups_sent:
        return redirect_to("/ai/review", error=f"AI request failed: {summary.error}")
    if summary.groups_sent == 0:
        message = "Monthly AI limit reached." if summary.limit_reached else "Nothing to categorize."
        return redirect_to("/ai/review", notice=message)
    parts = [f"{summary.suggestions} suggestion{'s' if summary.suggestions != 1 else ''}"]
    if summary.applied:
        parts.insert(0, f"{summary.applied} categorized automatically")
    if summary.unknown:
        parts.append(f"{summary.unknown} the AI wasn't sure about")
    if summary.error:
        parts.append(f"stopped early: {summary.error}")
    return redirect_to("/ai/review", notice="AI done: " + ", ".join(parts) + ".")


@router.post("/ai/decide")
async def ai_decide(request: Request, provider: Provider) -> RedirectResponse:
    """Accept or skip one merchant's suggestions, or accept every card at once.

    The form holds ``ids_<n>`` and ``category_<n>`` per card; the pressed button
    sends ``decide`` = "accept:<n>", "skip:<n>" or "accept:all". Accepting uses
    the category chosen on the card, so changes made before "Accept all" count.
    """
    form = await request.form()
    action, _, which = str(form.get("decide", "")).partition(":")
    if action not in ("accept", "skip"):
        return redirect_to("/ai/review", error="Unknown action.")
    cards = sorted(
        {key.removeprefix("ids_") for key in form if key.startswith("ids_")}
        if which == "all" and action == "accept"
        else {which}
    )
    try:  # read every card before changing anything
        decisions = [
            (
                [UUID(part) for part in str(form.get(f"ids_{card}", "")).split(",") if part],
                UUID(str(form.get(f"category_{card}", ""))) if action == "accept" else None,
            )
            for card in cards
        ]
    except ValueError:
        return redirect_to("/ai/review", error="Choose a category.")
    applied = 0
    try:
        for suggestion_ids, chosen in decisions:
            applied += await decide_suggestions(provider, OWNER_USER_ID, suggestion_ids, chosen)
    except ValueError as exc:
        return redirect_to("/ai/review", error=str(exc))
    if action == "skip":
        return redirect_to("/ai/review", notice="Skipped.")
    return redirect_to(
        "/ai/review", notice=f"Categorized {applied} transaction{'s' if applied != 1 else ''}."
    )


@router.post("/ai/undo")
async def ai_undo(provider: Provider, ids: Annotated[str, Form()]) -> RedirectResponse:
    """Take back categories the AI applied; they go back to "To review"."""
    try:
        suggestion_ids = [UUID(part) for part in ids.split(",") if part]
    except ValueError:
        return redirect_to("/ai/review", error="Unknown suggestion.")
    undone = await undo_suggestions(provider, OWNER_USER_ID, suggestion_ids)
    noun = "transaction" if undone == 1 else "transactions"
    return redirect_to("/ai/review", notice=f"Undone for {undone} {noun}; back in To review.")
