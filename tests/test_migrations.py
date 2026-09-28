"""Tests for Alembic migration execution."""

import tempfile

from alembic import command
from alembic.config import Config


def test_alembic_upgrade_and_downgrade():
    """Verify that Alembic can apply all migrations to head and revert to base cleanly."""
    with tempfile.NamedTemporaryFile(suffix=".db") as tmp:
        db_path = tmp.name
        sqlite_url = f"sqlite+aiosqlite:///{db_path}"

        alembic_cfg = Config("alembic.ini")
        alembic_cfg.set_main_option("sqlalchemy.url", sqlite_url)

        # Upgrade to head
        command.upgrade(alembic_cfg, "head")

        # Downgrade to base
        command.downgrade(alembic_cfg, "base")

        # Upgrade again to ensure re-application works
        command.upgrade(alembic_cfg, "head")
