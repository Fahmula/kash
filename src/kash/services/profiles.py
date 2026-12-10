"""Profiles: the household's sets of books (ADR-022, docs/BUSINESS_PROFILE.md).

Work that isn't started from a page (after a sync, snapshots, alerts) runs once for each
profile. ``OWNER_USER_ID`` is the household and also the id of its personal profile.
"""

from uuid import UUID

from kash.domain.models import Account
from kash.domain.protocols import DataProvider
from kash.owner import OWNER_USER_ID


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
