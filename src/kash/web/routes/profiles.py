"""Settings → Books: the household's profiles (ADR-022, docs/BUSINESS_PROFILE.md).

Every login sees every profile (decision 2). A new business gets its own categories and
rules, and the page switches to it.
"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Form
from fastapi.responses import RedirectResponse

from kash.domain.models import GroupKind, ProfileKind
from kash.domain.protocols import DataProvider
from kash.owner import OWNER_USER_ID
from kash.services import profiles as profile_service
from kash.web.deps import Provider, redirect_to

router = APIRouter()

SECTION = "/settings?section=books"
MAX_PROFILES = 20


async def _revenue_categories(provider: DataProvider, profile_id: UUID) -> list[tuple[str, str]]:
    """(id, name) of a profile's categories in income groups."""
    groups = {
        g.id
        for g in await provider.categories.list_groups(profile_id)
        if g.kind == GroupKind.INCOME
    }
    return [
        (str(c.id), c.name)
        for c in await provider.categories.list_categories(profile_id)
        if c.group_id in groups
    ]


async def _revenue_category_ids(provider: DataProvider, profile_id: UUID) -> set[str]:
    return {cat_id for cat_id, _ in await _revenue_categories(provider, profile_id)}


async def books_context(provider: DataProvider) -> dict[str, object]:
    """Each profile, and for a business the revenue categories its deposits can go to."""
    profiles = await provider.profiles.list_profiles(OWNER_USER_ID)
    revenue = {
        p.id: await _revenue_categories(provider, p.id)
        for p in profiles
        if p.kind == ProfileKind.BUSINESS
    }
    return {
        "books": profiles,
        "books_revenue": revenue,
        "books_deposit_category": {
            p.id: str(profile_service.deposit_category(p) or "") for p in profiles
        },
        "books_deposit_on": {
            p.id: bool(p.settings.get(profile_service.DEPOSIT_DEFAULT, True)) for p in profiles
        },
        "books_threshold": {
            p.id: str(profile_service.match_threshold(p) or profile_service.ALWAYS_ASK)
            for p in profiles
        },
        "match_thresholds": profile_service.MATCH_THRESHOLDS,
        "can_add_books": len(profiles) < MAX_PROFILES,
    }


@router.post("/settings/profiles")
async def create_profile(provider: Provider, name: Annotated[str, Form()] = "") -> RedirectResponse:
    """Add a business profile and open it."""
    if not name.strip():
        return redirect_to(SECTION, error="Give the business a name.")
    existing = await provider.profiles.list_profiles(OWNER_USER_ID, include_archived=True)
    if len(existing) >= MAX_PROFILES:
        return redirect_to(SECTION, error=f"Kash keeps up to {MAX_PROFILES} sets of books.")
    profile = await profile_service.create_business_profile(provider, name)
    return redirect_to("/", profile=str(profile.id), notice=f"Added {profile.name}.")


@router.post("/settings/profiles/{profile_id}/update")
async def update_profile(
    profile_id: UUID,
    provider: Provider,
    name: Annotated[str, Form()] = "",
    deposit_default: Annotated[str, Form()] = "",
    deposit_category_id: Annotated[str, Form()] = "",
    match_threshold: Annotated[str, Form()] = "",
) -> RedirectResponse:
    """Rename a profile; for a business, where deposits go when nothing else claims them
    and how sure a payment match must be to mark a receivable paid without asking."""
    profile = await provider.profiles.get_profile(profile_id)
    if profile is None or profile.owner_user_id != OWNER_USER_ID:
        return redirect_to(SECTION, error="Those books no longer exist.")
    profile.name = name.strip()[: profile_service.NAME_LENGTH] or profile.name
    if profile.kind == ProfileKind.BUSINESS:
        settings = dict(profile.settings)
        settings[profile_service.DEPOSIT_DEFAULT] = bool(deposit_default)
        if deposit_category_id in await _revenue_category_ids(provider, profile.id):
            settings[profile_service.DEPOSIT_CATEGORY] = deposit_category_id
        if match_threshold == profile_service.ALWAYS_ASK:
            settings[profile_service.MATCH_THRESHOLD] = profile_service.ALWAYS_ASK
        elif match_threshold.isdigit() and int(match_threshold) in profile_service.MATCH_THRESHOLDS:
            settings[profile_service.MATCH_THRESHOLD] = int(match_threshold)
        profile.settings = settings
    await provider.profiles.update_profile(profile)
    return redirect_to(SECTION, notice=f"Saved {profile.name}.")
