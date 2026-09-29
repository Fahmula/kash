"""Automatic bank sync at fixed hours."""

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from kash.domain.models import BankConnection, BankConnectionStatus
from kash.owner import OWNER_USER_ID
from kash.services.scheduler import next_run, parse_hours, sync_all
from kash.services.security import encrypt_credentials
from tests.fakes import MockBankProvider

NY = ZoneInfo("America/New_York")
EVERY_4 = [0, 4, 8, 12, 16, 20]


def test_parse_hours() -> None:
    assert parse_hours("0,4,8,12,16,20") == EVERY_4
    assert parse_hours(" 12, 0 ,12") == [0, 12]
    assert parse_hours("") == []
    for bad in ("24", "-1", "noon"):
        with pytest.raises(ValueError):
            parse_hours(bad)


def test_next_run_is_the_next_boundary() -> None:
    at = lambda *a: datetime(*a, tzinfo=NY)  # noqa: E731
    assert next_run(at(2026, 9, 29, 11, 59), EVERY_4) == at(2026, 9, 29, 12, 0)
    assert next_run(at(2026, 9, 29, 12, 0), EVERY_4) == at(2026, 9, 29, 16, 0)  # not "now"
    assert next_run(at(2026, 9, 29, 21, 30), EVERY_4) == at(2026, 9, 30, 0, 0)
    assert next_run(at(2026, 12, 31, 23, 0), [6]) == at(2027, 1, 1, 6, 0)
    # Across the November DST change the wall-clock hours stay the same.
    assert next_run(at(2026, 11, 1, 0, 30), EVERY_4) == at(2026, 11, 1, 4, 0)


def test_sync_all_syncs_active_connections(client, run, provider) -> None:
    def _connection(name: str, status: BankConnectionStatus) -> BankConnection:
        return run(
            provider.bank_connections.create_connection,
            BankConnection(
                user_id=OWNER_USER_ID,
                provider_name="mock",
                institution_name=name,
                encrypted_credentials=encrypt_credentials("mock-access-url"),
                status=status,
            ),
        )

    _connection("Active Bank", BankConnectionStatus.ACTIVE)
    _connection("Paused Bank", BankConnectionStatus.PAUSED)
    assert run(sync_all, provider, {"mock": MockBankProvider()}) == 1
    assert run(provider.accounts.list_accounts, OWNER_USER_ID)  # accounts were imported
    assert run(provider.accounts.list_balance_snapshots, OWNER_USER_ID)  # and snapshotted
