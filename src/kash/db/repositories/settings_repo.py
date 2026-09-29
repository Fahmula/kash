"""Database repository for the owner's display settings (``user_settings``)."""

from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from kash.db.models import UserSettingsModel
from kash.domain.models import UserSettings


def _to_domain(m: UserSettingsModel) -> UserSettings:
    return UserSettings(
        user_id=m.user_id,
        theme=m.theme,
        currency_code=m.currency_code,
        currency_symbol=m.currency_symbol,
        locale=m.locale,
        sync_enabled=m.sync_enabled,
        sync_interval_hours=m.sync_interval_hours,
        sync_timezone=m.sync_timezone,
    )


class SqlSettingsRepository:
    """SQL-backed implementation of SettingsRepository protocol."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]):
        self._session_factory = session_factory

    async def _model(self, session: AsyncSession, user_id: UUID) -> UserSettingsModel | None:
        result = await session.execute(
            select(UserSettingsModel).where(UserSettingsModel.user_id == user_id)
        )
        return result.scalar_one_or_none()

    async def get_settings(self, user_id: UUID) -> UserSettings:
        """Saved settings, or the defaults if there is no row yet."""
        async with self._session_factory() as session:
            model = await self._model(session, user_id)
            return _to_domain(model) if model else UserSettings(user_id=user_id)

    async def save_settings(self, settings: UserSettings) -> UserSettings:
        async with self._session_factory() as session:
            model = await self._model(session, settings.user_id)
            if model is None:
                model = UserSettingsModel(id=uuid4(), user_id=settings.user_id)
                session.add(model)
            model.theme = settings.theme
            model.currency_code = settings.currency_code
            model.currency_symbol = settings.currency_symbol
            model.locale = settings.locale
            model.sync_enabled = settings.sync_enabled
            model.sync_interval_hours = settings.sync_interval_hours
            model.sync_timezone = settings.sync_timezone
            await session.commit()
            return _to_domain(model)
