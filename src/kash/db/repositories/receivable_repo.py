"""Database repository for receivables, the deposits matched to them, and the names
customers pay under (0024, ADR-024)."""

from collections.abc import Collection, Iterable
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import and_, delete, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from kash.db.models import (
    CustomerPayerNameModel,
    ReceivableMatchItemModel,
    ReceivableMatchModel,
    ReceivableModel,
)
from kash.domain.models import (
    DecidedBy,
    MatchStatus,
    PaidBy,
    Receivable,
    ReceivableMatch,
    ReceivableStatus,
    VoidReason,
)

# Fields a receivable's owner (or the matcher) may change; id, user_id, client_id and
# external_id are fixed once it exists.
_FIELDS = (
    "customer_name",
    "customer_ref",
    "reference",
    "source_url",
    "amount",
    "issued_on",
    "due_on",
    "expected_on",
    "payer_hints",
    "status",
    "paid_on",
    "paid_amount",
    "paid_by",
    "match_id",
    "void_reason",
    "voided_at",
    "notes",
)


def _now() -> datetime:
    """Set here rather than by the database, so every receivable's timestamps carry
    microseconds on SQLite too: the API's ``updated_since`` and cursors compare them."""
    return datetime.now(UTC)


def _receivable(model: ReceivableModel) -> Receivable:
    return Receivable(
        id=model.id,
        user_id=model.user_id,
        client_id=model.client_id,
        external_id=model.external_id,
        customer_name=model.customer_name,
        customer_ref=model.customer_ref,
        reference=model.reference,
        source_url=model.source_url,
        amount=model.amount,
        issued_on=model.issued_on,
        due_on=model.due_on,
        expected_on=model.expected_on,
        payer_hints=list(model.payer_hints or []),
        status=ReceivableStatus(model.status),
        paid_on=model.paid_on,
        paid_amount=model.paid_amount,
        paid_by=PaidBy(model.paid_by) if model.paid_by else None,
        match_id=model.match_id,
        void_reason=VoidReason(model.void_reason) if model.void_reason else None,
        voided_at=model.voided_at,
        notes=model.notes,
        created_at=model.created_at,
        updated_at=model.updated_at,
    )


def _column_value(receivable: Receivable, name: str) -> Any:
    value = getattr(receivable, name)
    if name in ("status", "paid_by", "void_reason") and value is not None:
        return value.value
    if name == "payer_hints":
        return list(value)
    return value


def _match(model: ReceivableMatchModel, receivable_ids: list[UUID]) -> ReceivableMatch:
    return ReceivableMatch(
        id=model.id,
        user_id=model.user_id,
        transaction_id=model.transaction_id,
        receivable_ids=receivable_ids,
        score=model.score,
        reasons=list(model.reasons or []),
        status=MatchStatus(model.status),
        decided_by=DecidedBy(model.decided_by) if model.decided_by else None,
        previous_category_id=model.previous_category_id,
        created_at=model.created_at,
        updated_at=model.updated_at,
    )


class SqlReceivableRepository:
    """SQL-backed implementation of the ReceivableRepository protocol."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]):
        self._session_factory = session_factory

    # --- receivables ------------------------------------------------------------------

    async def list_receivables(
        self, user_id: UUID, statuses: Collection[ReceivableStatus] | None = None
    ) -> list[Receivable]:
        async with self._session_factory() as session:
            stmt = select(ReceivableModel).where(ReceivableModel.user_id == user_id)
            if statuses is not None:
                stmt = stmt.where(ReceivableModel.status.in_([s.value for s in statuses]))
            stmt = stmt.order_by(ReceivableModel.due_on, ReceivableModel.created_at)
            rows = (await session.execute(stmt)).scalars().all()
            return [_receivable(m) for m in rows]

    async def get_receivable(self, receivable_id: UUID) -> Receivable | None:
        async with self._session_factory() as session:
            model = await session.get(ReceivableModel, receivable_id)
            return _receivable(model) if model else None

    async def get_receivables(self, receivable_ids: Collection[UUID]) -> list[Receivable]:
        if not receivable_ids:
            return []
        async with self._session_factory() as session:
            rows = await session.execute(
                select(ReceivableModel).where(ReceivableModel.id.in_(list(receivable_ids)))
            )
            return [_receivable(m) for m in rows.scalars()]

    async def get_by_external(self, client_id: UUID, external_id: str) -> Receivable | None:
        """An app's receivable by the app's own id."""
        async with self._session_factory() as session:
            rows = await session.execute(
                select(ReceivableModel).where(
                    ReceivableModel.client_id == client_id,
                    ReceivableModel.external_id == external_id,
                )
            )
            model = rows.scalars().first()
            return _receivable(model) if model else None

    async def list_for_client(
        self,
        client_id: UUID,
        since: datetime | None = None,
        after: tuple[datetime, UUID] | None = None,
        statuses: Collection[ReceivableStatus] | None = None,
        limit: int = 100,
    ) -> list[Receivable]:
        """An app's receivables, oldest change first (then by id): changed at or after
        ``since``, and past ``after`` (the last one of the previous page)."""
        async with self._session_factory() as session:
            stmt = select(ReceivableModel).where(ReceivableModel.client_id == client_id)
            if since is not None:
                stmt = stmt.where(ReceivableModel.updated_at >= since)
            if after is not None:
                at, last_id = after
                stmt = stmt.where(
                    or_(
                        ReceivableModel.updated_at > at,
                        and_(ReceivableModel.updated_at == at, ReceivableModel.id > last_id),
                    )
                )
            if statuses is not None:
                stmt = stmt.where(ReceivableModel.status.in_([s.value for s in statuses]))
            stmt = stmt.order_by(ReceivableModel.updated_at, ReceivableModel.id).limit(limit)
            return [_receivable(m) for m in (await session.execute(stmt)).scalars()]

    async def create_receivable(self, receivable: Receivable) -> Receivable:
        async with self._session_factory() as session:
            now = _now()
            model = ReceivableModel(
                id=receivable.id,
                user_id=receivable.user_id,
                client_id=receivable.client_id,
                external_id=receivable.external_id,
                **{name: _column_value(receivable, name) for name in _FIELDS},
                created_at=now,
                updated_at=now,
            )
            session.add(model)
            await session.commit()
            await session.refresh(model)
            return _receivable(model)

    async def update_receivable(self, receivable: Receivable) -> Receivable:
        """Save what changed; a receivable saved unchanged keeps its ``updated_at``."""
        async with self._session_factory() as session:
            model = await session.get(ReceivableModel, receivable.id)
            if model is None:
                raise ValueError(f"Receivable {receivable.id} not found")
            changed = False
            for name in _FIELDS:
                value = _column_value(receivable, name)
                if getattr(model, name) != value:
                    setattr(model, name, value)
                    changed = True
            if changed:
                model.updated_at = _now()
            await session.commit()
            await session.refresh(model)
            return _receivable(model)

    async def delete_receivable(self, receivable_id: UUID) -> bool:
        async with self._session_factory() as session:
            model = await session.get(ReceivableModel, receivable_id)
            if model is None:
                return False
            await session.delete(model)
            await session.commit()
            return True

    # --- matches ----------------------------------------------------------------------

    async def _items(
        self, session: AsyncSession, match_ids: Iterable[UUID]
    ) -> dict[UUID, list[UUID]]:
        ids = list(match_ids)
        items: dict[UUID, list[UUID]] = {i: [] for i in ids}
        if not ids:
            return items
        rows = await session.execute(
            select(ReceivableMatchItemModel).where(ReceivableMatchItemModel.match_id.in_(ids))
        )
        for item in rows.scalars():
            items[item.match_id].append(item.receivable_id)
        return items

    async def list_matches(
        self,
        user_id: UUID,
        statuses: Collection[MatchStatus] | None = None,
        transaction_ids: Collection[UUID] | None = None,
        match_ids: Collection[UUID] | None = None,
    ) -> list[ReceivableMatch]:
        async with self._session_factory() as session:
            stmt = select(ReceivableMatchModel).where(ReceivableMatchModel.user_id == user_id)
            if statuses is not None:
                stmt = stmt.where(ReceivableMatchModel.status.in_([s.value for s in statuses]))
            if transaction_ids is not None:
                stmt = stmt.where(ReceivableMatchModel.transaction_id.in_(list(transaction_ids)))
            if match_ids is not None:
                stmt = stmt.where(ReceivableMatchModel.id.in_(list(match_ids)))
            models = (
                (await session.execute(stmt.order_by(ReceivableMatchModel.created_at)))
                .scalars()
                .all()
            )
            items = await self._items(session, (m.id for m in models))
            return [_match(m, items[m.id]) for m in models]

    async def get_match(self, match_id: UUID) -> ReceivableMatch | None:
        async with self._session_factory() as session:
            model = await session.get(ReceivableMatchModel, match_id)
            if model is None:
                return None
            items = await self._items(session, [model.id])
            return _match(model, items[model.id])

    async def save_match(self, match: ReceivableMatch) -> ReceivableMatch:
        """Create the match, or save its score, reasons, status and receivables."""
        async with self._session_factory() as session:
            model = await session.get(ReceivableMatchModel, match.id)
            if model is None:
                model = ReceivableMatchModel(
                    id=match.id, user_id=match.user_id, transaction_id=match.transaction_id
                )
                session.add(model)
            model.score = match.score
            model.reasons = list(match.reasons)
            model.status = match.status.value
            model.decided_by = match.decided_by.value if match.decided_by else None
            model.previous_category_id = match.previous_category_id
            await session.flush()
            await session.execute(
                delete(ReceivableMatchItemModel).where(
                    ReceivableMatchItemModel.match_id == match.id
                )
            )
            for receivable_id in dict.fromkeys(match.receivable_ids):
                session.add(
                    ReceivableMatchItemModel(match_id=match.id, receivable_id=receivable_id)
                )
            await session.commit()
            await session.refresh(model)
            items = await self._items(session, [model.id])
            return _match(model, items[model.id])

    # --- the names customers pay under ------------------------------------------------

    async def list_payer_names(self, user_id: UUID) -> dict[str, set[str]]:
        """customer key → the merchant keys of deposits that paid them."""
        async with self._session_factory() as session:
            rows = await session.execute(
                select(CustomerPayerNameModel).where(CustomerPayerNameModel.user_id == user_id)
            )
            names: dict[str, set[str]] = {}
            for row in rows.scalars():
                names.setdefault(row.customer_key, set()).add(row.payer_key)
            return names

    async def add_payer_name(self, user_id: UUID, customer_key: str, payer_key: str) -> None:
        if not customer_key or not payer_key:
            return
        async with self._session_factory() as session:
            exists = await session.execute(
                select(CustomerPayerNameModel.id).where(
                    CustomerPayerNameModel.user_id == user_id,
                    CustomerPayerNameModel.customer_key == customer_key,
                    CustomerPayerNameModel.payer_key == payer_key,
                )
            )
            if exists.first() is not None:
                return
            session.add(
                CustomerPayerNameModel(
                    user_id=user_id, customer_key=customer_key, payer_key=payer_key
                )
            )
            try:
                await session.commit()
            except IntegrityError:  # learned at the same moment elsewhere
                await session.rollback()
