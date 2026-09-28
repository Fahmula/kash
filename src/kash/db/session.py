"""Database engine, session factory, and transaction management."""

from collections.abc import AsyncGenerator
from typing import Any

from sqlalchemy import event
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from kash.config import get_settings
from kash.db.base import Base

_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker[AsyncSession] | None = None


def create_engine_and_factory(
    database_url: str | None = None, echo: bool = False
) -> tuple[AsyncEngine, async_sessionmaker[AsyncSession]]:
    """Create and configure a new AsyncEngine and async_sessionmaker."""
    url = database_url or get_settings().database_url

    engine_kwargs: dict[str, Any] = {
        "echo": echo,
        "future": True,
    }

    if url.startswith("sqlite"):
        # SQLite specific configuration
        engine_kwargs["connect_args"] = {"check_same_thread": False}
        engine = create_async_engine(url, **engine_kwargs)

        # Enforce foreign key constraints on SQLite connections
        @event.listens_for(engine.sync_engine, "connect")
        def _set_sqlite_pragma(dbapi_connection: Any, connection_record: Any) -> None:
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

    else:
        # PostgreSQL / asyncpg configuration
        engine_kwargs.update(
            {
                "pool_size": 10,
                "max_overflow": 20,
                "pool_pre_ping": True,
            }
        )
        engine = create_async_engine(url, **engine_kwargs)

    session_factory = async_sessionmaker(
        bind=engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autocommit=False,
        autoflush=False,
    )
    return engine, session_factory


def get_engine() -> AsyncEngine:
    """Return singleton AsyncEngine instance."""
    global _engine, _session_factory
    if _engine is None:
        _engine, _session_factory = create_engine_and_factory()
    return _engine


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    """Return singleton session factory."""
    global _engine, _session_factory
    if _session_factory is None:
        _engine, _session_factory = create_engine_and_factory()
    return _session_factory


async def get_db_session() -> AsyncGenerator[AsyncSession, None]:
    """FastAPI dependency for yielding transactional database sessions."""
    factory = get_session_factory()
    async with factory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


async def init_db(engine: AsyncEngine | None = None) -> None:
    """Initialize database schema by creating all tables."""
    import kash.db.models  # noqa: F401

    eng = engine or get_engine()
    async with eng.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


async def drop_db(engine: AsyncEngine | None = None) -> None:
    """Drop all database tables (used for testing)."""
    import kash.db.models  # noqa: F401

    eng = engine or get_engine()
    async with eng.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)


async def close_db() -> None:
    """Dispose singleton engine connections."""
    global _engine, _session_factory
    if _engine is not None:
        await _engine.dispose()
        _engine = None
        _session_factory = None


async def seed_initial_defaults(
    session_factory: async_sessionmaker[AsyncSession] | None = None,
) -> None:
    """Seed base owner user, default categories, and default rules if database is fresh."""
    import uuid

    from sqlalchemy import select

    from kash.db.models import (
        CategoryGroupModel,
        CategoryModel,
        RuleModel,
        UserModel,
        UserSettingsModel,
    )
    from kash.services.demo_provider import DEMO_USER_ID
    from kash.services.rules.default_rules import (
        DEFAULT_CATEGORY_GROUPS,
        UNIVERSAL_DEFAULT_RULES,
    )

    factory = session_factory or get_session_factory()
    async with factory() as session:
        # 1. Ensure user exists
        stmt = select(UserModel).where(UserModel.id == DEMO_USER_ID)
        res = await session.execute(stmt)
        user = res.scalar_one_or_none()
        if not user:
            user = UserModel(
                id=DEMO_USER_ID,
                email="owner@kash.local",
                hashed_password="kash_local_owner_placeholder",
                is_active=True,
            )
            session.add(user)
            settings = UserSettingsModel(
                id=uuid.uuid4(),
                user_id=DEMO_USER_ID,
                theme="light",
                currency_code="USD",
                currency_symbol="$",
                locale="en_US",
            )
            session.add(settings)
            await session.flush()

        # 2. Check if categories exist
        stmt_cat = select(CategoryModel).where(CategoryModel.user_id == DEMO_USER_ID)
        cat_res = await session.execute(stmt_cat)
        existing_cats = cat_res.scalars().all()

        category_name_map: dict[str, uuid.UUID] = {}

        if not existing_cats:
            for grp_data in DEFAULT_CATEGORY_GROUPS:
                grp_id = uuid.uuid4()
                grp = CategoryGroupModel(
                    id=grp_id,
                    user_id=DEMO_USER_ID,
                    name=grp_data["name"],
                    icon="folder",
                    color="#6366f1",
                    sort_order=grp_data["sort_order"],
                )
                session.add(grp)
                for cat_data in grp_data.get("categories", []):
                    cat_id = uuid.uuid4()
                    cat = CategoryModel(
                        id=cat_id,
                        user_id=DEMO_USER_ID,
                        group_id=grp_id,
                        name=cat_data["name"],
                        icon=cat_data.get("icon", "tag"),
                        color=cat_data.get("color", "#6366f1"),
                        sort_order=cat_data["sort_order"],
                        is_hidden=False,
                    )
                    session.add(cat)
                    category_name_map[cat.name] = cat_id
            await session.flush()
        else:
            for cat in existing_cats:
                category_name_map[cat.name] = cat.id

        # 3. Check if rules exist
        stmt_rules = select(RuleModel).where(RuleModel.user_id == DEMO_USER_ID)
        rules_res = await session.execute(stmt_rules)
        existing_rules = rules_res.scalars().all()

        if not existing_rules and category_name_map:
            for rule_dict in UNIVERSAL_DEFAULT_RULES:
                actions = []
                for act in rule_dict.get("actions", []):
                    if act["op"] == "set_category_named":
                        target_cat_id = category_name_map.get(act["value"])
                        if target_cat_id:
                            actions.append({"op": "set_category", "value": str(target_cat_id)})
                    else:
                        actions.append(act)

                rule_model = RuleModel(
                    id=uuid.uuid4(),
                    user_id=DEMO_USER_ID,
                    name=rule_dict["name"],
                    priority=rule_dict.get("priority", 100),
                    is_active=True,
                    conditions_op=rule_dict.get("conditions_op", "and"),
                    conditions=rule_dict.get("conditions", []),
                    actions=actions,
                )
                session.add(rule_model)

            from kash.services.rules.default_rules import DEFAULT_MATCHING_RULES

            for mr in DEFAULT_MATCHING_RULES:
                matching_rule_model = RuleModel(
                    id=uuid.uuid4(),
                    user_id=DEMO_USER_ID,
                    name=mr["name"],
                    priority=mr["priority"],
                    is_active=True,
                    rule_type=mr["rule_type"],
                    action_mode=mr["action_mode"],
                    config=mr["config"],
                    conditions_op="and",
                    conditions=[],
                    actions=[],
                )
                session.add(matching_rule_model)

        await session.commit()
