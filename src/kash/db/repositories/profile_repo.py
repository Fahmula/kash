"""Database repository for profiles: the sets of books (ADR-022)."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from kash.db.models import ProfileModel
from kash.domain.models import Profile, ProfileKind


def _to_domain(model: ProfileModel) -> Profile:
    return Profile(
        id=model.id,
        kind=ProfileKind(model.kind),
        name=model.name,
        owner_user_id=model.owner_user_id,
        settings=model.settings or {},
        sort_order=model.sort_order,
        archived_at=model.archived_at,
    )


class SqlProfileRepository:
    """SQL-backed implementation of ProfileRepository protocol."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]):
        self._session_factory = session_factory

    async def get_profile(self, profile_id: UUID) -> Profile | None:
        async with self._session_factory() as session:
            model = await session.get(ProfileModel, profile_id)
            return _to_domain(model) if model else None

    async def list_profiles(
        self, owner_user_id: UUID, include_archived: bool = False
    ) -> list[Profile]:
        """The household's profiles, personal first, then in the owner's order."""
        async with self._session_factory() as session:
            stmt = select(ProfileModel).where(ProfileModel.owner_user_id == owner_user_id)
            if not include_archived:
                stmt = stmt.where(ProfileModel.archived_at.is_(None))
            rows = (await session.execute(stmt)).scalars().all()
        profiles = [_to_domain(m) for m in rows]
        return sorted(
            profiles,
            key=lambda p: (p.kind != ProfileKind.PERSONAL, p.sort_order, p.name.lower()),
        )

    async def create_profile(self, profile: Profile) -> Profile:
        async with self._session_factory() as session:
            model = ProfileModel(
                id=profile.id,
                kind=profile.kind.value,
                name=profile.name,
                owner_user_id=profile.owner_user_id,
                settings=profile.settings or None,
                sort_order=profile.sort_order,
                archived_at=profile.archived_at,
            )
            session.add(model)
            await session.commit()
            await session.refresh(model)
            return _to_domain(model)

    async def update_profile(self, profile: Profile) -> Profile:
        """Save the name, settings, order and archive date (the kind never changes)."""
        async with self._session_factory() as session:
            model = await session.get(ProfileModel, profile.id)
            if model is None:
                raise ValueError(f"Profile {profile.id} not found")
            model.name = profile.name
            model.settings = profile.settings or None
            model.sort_order = profile.sort_order
            model.archived_at = profile.archived_at
            await session.commit()
            await session.refresh(model)
            return _to_domain(model)
