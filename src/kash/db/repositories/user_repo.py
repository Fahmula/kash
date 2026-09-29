"""Database repository for login accounts (``users``)."""

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from kash.db.models import UserModel
from kash.domain.models import User


class SqlUserRepository:
    """SQL-backed implementation of UserRepository protocol."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]):
        self._session_factory = session_factory

    async def get_user(self, user_id: UUID) -> User | None:
        async with self._session_factory() as session:
            model = await session.get(UserModel, user_id)
            if model is None:
                return None
            return User(
                id=model.id,
                email=model.email,
                hashed_password=model.hashed_password,
                is_active=model.is_active,
                display_name=model.display_name or "",
            )

    async def save_credentials(self, user_id: UUID, email: str, hashed_password: str) -> None:
        async with self._session_factory() as session:
            model = await session.get(UserModel, user_id)
            if model is None:
                raise ValueError(f"User {user_id} not found")
            model.email = email
            model.hashed_password = hashed_password
            await session.commit()

    async def save_display_name(self, user_id: UUID, display_name: str) -> None:
        async with self._session_factory() as session:
            model = await session.get(UserModel, user_id)
            if model is None:
                raise ValueError(f"User {user_id} not found")
            model.display_name = display_name or None
            await session.commit()
