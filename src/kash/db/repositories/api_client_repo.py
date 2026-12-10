"""Database repository for the apps connected through the API (0025, ADR-025)."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from kash.db.models import ApiClientModel, ReceivableModel
from kash.domain.models import ApiClient

# What can change once an app exists; id, user_id and created_by can't.
_FIELDS = (
    "name",
    "scopes",
    "revenue_category_id",
    "token_hash",
    "token_hint",
    "token_created_at",
    "disabled_at",
)


def _to_domain(model: ApiClientModel) -> ApiClient:
    return ApiClient(
        id=model.id,
        user_id=model.user_id,
        name=model.name,
        scopes=list(model.scopes or []),
        revenue_category_id=model.revenue_category_id,
        token_hash=model.token_hash,
        token_hint=model.token_hint,
        token_created_at=model.token_created_at,
        last_used_at=model.last_used_at,
        disabled_at=model.disabled_at,
        created_by=model.created_by,
        created_at=model.created_at,
        updated_at=model.updated_at,
    )


class SqlApiClientRepository:
    """SQL-backed implementation of the ApiClientRepository protocol."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]):
        self._session_factory = session_factory

    async def list_clients(self, user_id: UUID) -> list[ApiClient]:
        async with self._session_factory() as session:
            rows = await session.execute(
                select(ApiClientModel)
                .where(ApiClientModel.user_id == user_id)
                .order_by(ApiClientModel.created_at, ApiClientModel.name)
            )
            return [_to_domain(m) for m in rows.scalars()]

    async def get_client(self, client_id: UUID) -> ApiClient | None:
        async with self._session_factory() as session:
            model = await session.get(ApiClientModel, client_id)
            return _to_domain(model) if model else None

    async def get_client_by_token(self, token_hash: str) -> ApiClient | None:
        async with self._session_factory() as session:
            rows = await session.execute(
                select(ApiClientModel).where(ApiClientModel.token_hash == token_hash)
            )
            model = rows.scalars().first()
            return _to_domain(model) if model else None

    async def create_client(self, client: ApiClient) -> ApiClient:
        async with self._session_factory() as session:
            model = ApiClientModel(
                id=client.id,
                user_id=client.user_id,
                created_by=client.created_by,
                last_used_at=client.last_used_at,
                **{name: getattr(client, name) for name in _FIELDS},
            )
            model.scopes = list(client.scopes)
            session.add(model)
            await session.commit()
            await session.refresh(model)
            return _to_domain(model)

    async def update_client(self, client: ApiClient) -> ApiClient:
        async with self._session_factory() as session:
            model = await session.get(ApiClientModel, client.id)
            if model is None:
                raise ValueError(f"API client {client.id} not found")
            for name in _FIELDS:
                setattr(model, name, getattr(client, name))
            model.scopes = list(client.scopes)
            await session.commit()
            await session.refresh(model)
            return _to_domain(model)

    async def touch_client(self, client_id: UUID, at: datetime) -> None:
        """Note when the app last used its token (``updated_at`` stays)."""
        async with self._session_factory() as session:
            await session.execute(
                update(ApiClientModel)
                .where(ApiClientModel.id == client_id)
                .values(last_used_at=at, updated_at=ApiClientModel.updated_at)
            )
            await session.commit()

    async def delete_client(self, client_id: UUID) -> bool:
        """Remove the app. Its receivables stay, as if added by hand."""
        async with self._session_factory() as session:
            model = await session.get(ApiClientModel, client_id)
            if model is None:
                return False
            # The foreign key does this too; doing it here doesn't depend on SQLite's
            # foreign keys being on.
            await session.execute(
                update(ReceivableModel)
                .where(ReceivableModel.client_id == client_id)
                .values(client_id=None, updated_at=ReceivableModel.updated_at)
            )
            await session.delete(model)
            await session.commit()
            return True
