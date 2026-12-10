"""Profiles: the household's sets of books (ADR-022, docs/BUSINESS_PROFILE.md).

Work that isn't started from a page (after a sync, snapshots, alerts) runs once for each
profile. ``OWNER_USER_ID`` is the household and also the id of its personal profile.
A business profile keeps a few choices in ``profiles.settings`` (keys below).
"""

from typing import Any
from uuid import UUID

from kash.domain.models import Account, Profile, ProfileKind
from kash.domain.protocols import DataProvider
from kash.owner import OWNER_USER_ID

# profiles.settings keys
DEPOSIT_DEFAULT = "deposit_default"  # bool, on unless turned off: deposits are revenue
DEPOSIT_CATEGORY = "deposit_category_id"  # where those deposits go (Sales & services)
DRAW_CATEGORY = "draw_category_id"  # business -> owner (Owner draws)
CONTRIBUTION_CATEGORY = "contribution_category_id"  # owner -> business
MATCH_THRESHOLD = "match_threshold"  # score at which a deposit pays a receivable unasked
ALWAYS_ASK = "ask"  # MATCH_THRESHOLD's value when every match waits for review
DEFAULT_MATCH_THRESHOLD = 90
MATCH_THRESHOLDS = (90, 95, 100)

NAME_LENGTH = 100


async def household_profile_ids(
    provider: DataProvider, household: UUID = OWNER_USER_ID
) -> list[UUID]:
    """Every open profile of the household, personal first. A database with no profile
    rows yet (nothing seeded) has only the personal books, under the household's id."""
    profiles = await provider.profiles.list_profiles(household)
    return [p.id for p in profiles] or [household]


async def household_accounts(
    provider: DataProvider, household: UUID = OWNER_USER_ID
) -> list[Account]:
    """Every profile's accounts: alerts are per person and cover all of the books."""
    return [
        account
        for profile_id in await household_profile_ids(provider, household)
        for account in await provider.accounts.list_accounts(profile_id)
    ]


async def household_of(provider: DataProvider, profile_id: UUID) -> UUID:
    """The household whose settings (AI, display, alerts) a profile's books use:
    ``user_settings`` belongs to the household, not to a set of books."""
    profile = await provider.profiles.get_profile(profile_id)
    return profile.owner_user_id if profile else profile_id


def _setting_id(profile: Profile, key: str) -> UUID | None:
    try:
        value = profile.settings.get(key)
        return UUID(str(value)) if value else None
    except ValueError:
        return None


def is_business(profile: Profile | None) -> bool:
    return profile is not None and profile.kind == ProfileKind.BUSINESS


def revenue_category(profile: Profile | None) -> UUID | None:
    """The revenue category a business files a deposit that paid a receivable under
    (Sales & services unless changed), whether or not the deposit default is on."""
    if not is_business(profile) or profile is None:
        return None
    return _setting_id(profile, DEPOSIT_CATEGORY)


def match_threshold(profile: Profile | None) -> int | None:
    """The score at which a deposit with the exact amount pays a receivable without
    asking; None when every match waits for review (ADR-024)."""
    value = profile.settings.get(MATCH_THRESHOLD) if profile else None
    if value == ALWAYS_ASK:
        return None
    return value if value in MATCH_THRESHOLDS else DEFAULT_MATCH_THRESHOLD


def deposit_category(profile: Profile | None) -> UUID | None:
    """Where a business files the deposits nothing else claimed; None when it doesn't."""
    if not is_business(profile) or profile is None:
        return None
    if not profile.settings.get(DEPOSIT_DEFAULT, True):
        return None
    return _setting_id(profile, DEPOSIT_CATEGORY)


def owner_categories(profile: Profile | None) -> tuple[UUID | None, UUID | None]:
    """A business's (Owner draws, Owner contributions) categories."""
    if not is_business(profile) or profile is None:
        return None, None
    return _setting_id(profile, DRAW_CATEGORY), _setting_id(profile, CONTRIBUTION_CATEGORY)


async def create_business_profile(
    provider: DataProvider,
    name: str,
    household: UUID = OWNER_USER_ID,
    session_factory: Any = None,
) -> Profile:
    """A new business profile with its own categories and rules, after the others
    (``session_factory``: the database to seed, the app's by default)."""
    from kash.db.session import seed_business_defaults
    from kash.services.rules.default_rules import (
        OWNER_CONTRIBUTIONS,
        OWNER_DRAWS,
        SALES_CATEGORY,
    )

    existing = await provider.profiles.list_profiles(household, include_archived=True)
    profile = await provider.profiles.create_profile(
        Profile(
            kind=ProfileKind.BUSINESS,
            name=name.strip()[:NAME_LENGTH] or "Business",
            owner_user_id=household,
            sort_order=max((p.sort_order for p in existing), default=0) + 1,
        )
    )
    names = await seed_business_defaults(profile.id, session_factory)
    profile.settings = {
        DEPOSIT_DEFAULT: True,
        DEPOSIT_CATEGORY: str(names[SALES_CATEGORY]),
        DRAW_CATEGORY: str(names[OWNER_DRAWS]),
        CONTRIBUTION_CATEGORY: str(names[OWNER_CONTRIBUTIONS]),
    }
    return await provider.profiles.update_profile(profile)
