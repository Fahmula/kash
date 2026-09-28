"""Database Rule repository for categorization rules."""

from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from kash.db.models import RuleModel
from kash.db.repositories.mappers import rule_to_domain
from kash.domain.models import Rule


class SqlRuleRepository:
    """SQL-backed implementation of RuleRepository protocol."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]):
        self._session_factory = session_factory

    async def list_rules(self, user_id: UUID) -> list[Rule]:
        async with self._session_factory() as session:
            stmt = (
                select(RuleModel)
                .where(RuleModel.user_id == user_id)
                .order_by(RuleModel.priority.asc())
            )
            result = await session.execute(stmt)
            return [rule_to_domain(row) for row in result.scalars().all()]

    async def get_rule(self, rule_id: UUID) -> Rule | None:
        async with self._session_factory() as session:
            stmt = select(RuleModel).where(RuleModel.id == rule_id)
            result = await session.execute(stmt)
            row = result.scalar_one_or_none()
            return rule_to_domain(row) if row else None

    async def create_rule(self, rule: Rule) -> Rule:
        async with self._session_factory() as session:
            model = RuleModel(
                id=rule.id,
                user_id=rule.user_id,
                name=rule.name,
                priority=rule.priority,
                is_active=rule.is_active,
                conditions_op=rule.conditions_op,
                conditions=[c.model_dump() for c in rule.conditions],
                actions=[a.model_dump() for a in rule.actions],
            )
            session.add(model)
            await session.commit()
            await session.refresh(model)
            return rule_to_domain(model)

    async def update_rule(self, rule: Rule) -> Rule:
        async with self._session_factory() as session:
            model = await session.get(RuleModel, rule.id)
            if not model:
                raise ValueError(f"Rule {rule.id} not found")

            model.name = rule.name
            model.priority = rule.priority
            model.is_active = rule.is_active
            model.conditions_op = rule.conditions_op
            model.conditions = [c.model_dump() for c in rule.conditions]
            model.actions = [a.model_dump() for a in rule.actions]

            await session.commit()
            await session.refresh(model)
            return rule_to_domain(model)

    async def delete_rule(self, rule_id: UUID) -> bool:
        async with self._session_factory() as session:
            stmt = delete(RuleModel).where(RuleModel.id == rule_id)
            result = await session.execute(stmt)
            await session.commit()
            return bool(result.rowcount and result.rowcount > 0)
