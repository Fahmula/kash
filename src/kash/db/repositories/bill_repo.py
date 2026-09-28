"""Database Bill, Occurrence, and Detection Candidate repository."""

from datetime import date, timedelta
from uuid import UUID, uuid4

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from kash.db.models import BillDetectionCandidateModel, BillModel, BillOccurrenceModel
from kash.db.repositories.mappers import (
    bill_occurrence_to_domain,
    bill_to_domain,
    candidate_to_domain,
)
from kash.domain.models import (
    Bill,
    BillDetectionCandidate,
    BillOccurrence,
    BillOccurrenceStatus,
    BillStatus,
    CandidateStatus,
)


class SqlBillRepository:
    """SQL-backed implementation of BillRepository protocol."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]):
        self._session_factory = session_factory

    async def list_bills(self, user_id: UUID, status: BillStatus | None = None) -> list[Bill]:
        async with self._session_factory() as session:
            stmt = select(BillModel).where(BillModel.user_id == user_id)
            if status is not None:
                stmt = stmt.where(BillModel.status == status.value)
            stmt = stmt.order_by(BillModel.next_due_date.asc())

            result = await session.execute(stmt)
            return [bill_to_domain(row) for row in result.scalars().all()]

    async def get_bill(self, bill_id: UUID) -> Bill | None:
        async with self._session_factory() as session:
            stmt = select(BillModel).where(BillModel.id == bill_id)
            result = await session.execute(stmt)
            row = result.scalar_one_or_none()
            return bill_to_domain(row) if row else None

    async def create_bill(self, bill: Bill) -> Bill:
        async with self._session_factory() as session:
            model = BillModel(
                id=bill.id,
                user_id=bill.user_id,
                account_id=bill.account_id,
                category_id=bill.category_id,
                name=bill.name,
                merchant_name=bill.merchant_name,
                expected_amount=bill.expected_amount,
                is_variable_amount=bill.is_variable_amount,
                frequency=bill.frequency.value,
                due_day=bill.due_day,
                next_due_date=bill.next_due_date,
                status=bill.status.value,
                detected_automatically=bill.detected_automatically,
            )
            session.add(model)

            # Automatically create the next upcoming occurrence
            occurrence = BillOccurrenceModel(
                id=uuid4(),
                bill_id=bill.id,
                due_date=bill.next_due_date,
                expected_amount=bill.expected_amount,
                status=BillOccurrenceStatus.UPCOMING.value,
            )
            session.add(occurrence)

            await session.commit()
            await session.refresh(model)
            return bill_to_domain(model)

    async def update_bill(self, bill: Bill) -> Bill:
        async with self._session_factory() as session:
            model = await session.get(BillModel, bill.id)
            if not model:
                raise ValueError(f"Bill {bill.id} not found")

            model.account_id = bill.account_id
            model.category_id = bill.category_id
            model.name = bill.name
            model.merchant_name = bill.merchant_name
            model.expected_amount = bill.expected_amount
            model.is_variable_amount = bill.is_variable_amount
            model.frequency = bill.frequency.value
            model.due_day = bill.due_day
            model.next_due_date = bill.next_due_date
            model.status = bill.status.value

            await session.commit()
            await session.refresh(model)
            return bill_to_domain(model)

    async def delete_bill(self, bill_id: UUID) -> bool:
        async with self._session_factory() as session:
            stmt = delete(BillModel).where(BillModel.id == bill_id)
            result = await session.execute(stmt)
            await session.commit()
            return bool(result.rowcount and result.rowcount > 0)

    async def list_upcoming_occurrences(
        self, user_id: UUID, days_ahead: int = 14
    ) -> list[tuple[Bill, BillOccurrence]]:
        cutoff_date = date.today() + timedelta(days=days_ahead)
        async with self._session_factory() as session:
            stmt = (
                select(BillModel, BillOccurrenceModel)
                .join(BillOccurrenceModel, BillModel.id == BillOccurrenceModel.bill_id)
                .where(
                    BillModel.user_id == user_id,
                    BillModel.status == BillStatus.ACTIVE.value,
                    BillOccurrenceModel.status == BillOccurrenceStatus.UPCOMING.value,
                    BillOccurrenceModel.due_date <= cutoff_date,
                )
                .order_by(BillOccurrenceModel.due_date.asc())
            )
            result = await session.execute(stmt)
            rows = result.all()
            return [
                (bill_to_domain(bill_model), bill_occurrence_to_domain(occ_model))
                for bill_model, occ_model in rows
            ]

    async def list_detection_candidates(
        self,
        user_id: UUID,
        status: CandidateStatus = CandidateStatus.PENDING_REVIEW,
    ) -> list[BillDetectionCandidate]:
        async with self._session_factory() as session:
            stmt = (
                select(BillDetectionCandidateModel)
                .where(
                    BillDetectionCandidateModel.user_id == user_id,
                    BillDetectionCandidateModel.status == status.value,
                )
                .order_by(BillDetectionCandidateModel.confidence_score.desc())
            )
            result = await session.execute(stmt)
            return [candidate_to_domain(row) for row in result.scalars().all()]

    async def update_candidate_status(self, candidate_id: UUID, status: CandidateStatus) -> bool:
        async with self._session_factory() as session:
            model = await session.get(BillDetectionCandidateModel, candidate_id)
            if not model:
                return False
            model.status = status.value
            await session.commit()
            return True
