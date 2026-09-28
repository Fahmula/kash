"""Unit tests for DemoDataProvider."""

from decimal import Decimal

import pytest

from kash.domain.models import CandidateStatus
from kash.services import DEMO_USER_ID, DemoDataProvider


@pytest.fixture
def provider() -> DemoDataProvider:
    return DemoDataProvider()


@pytest.mark.asyncio
async def test_accounts_consistency(provider: DemoDataProvider) -> None:
    accounts = await provider.accounts.list_accounts(DEMO_USER_ID)
    assert len(accounts) == 5

    # Sum of balances should match total net worth
    total = sum(acc.current_balance for acc in accounts)
    summary = await provider.dashboard.get_summary(DEMO_USER_ID)
    assert total == summary.total_net_worth
    assert summary.total_net_worth == Decimal("12482.3600")


@pytest.mark.asyncio
async def test_transactions_queries(provider: DemoDataProvider) -> None:
    txs = await provider.transactions.list_transactions(DEMO_USER_ID, limit=200)
    assert len(txs) >= 80

    # Search query
    amazon_txs = await provider.transactions.list_transactions(DEMO_USER_ID, search="Amazon")
    assert len(amazon_txs) >= 1
    assert "Amazon" in amazon_txs[0].clean_description


@pytest.mark.asyncio
async def test_bills_and_candidates(provider: DemoDataProvider) -> None:
    bills = await provider.bills.list_bills(DEMO_USER_ID)
    assert len(bills) == 7  # 5 bills + 2 subscriptions

    candidates = await provider.bills.list_detection_candidates(DEMO_USER_ID)
    assert len(candidates) == 2

    # Dismiss candidate
    candidate_id = candidates[0].id
    dismissed = await provider.bills.update_candidate_status(
        candidate_id, CandidateStatus.DISMISSED
    )
    assert dismissed is True

    pending = await provider.bills.list_detection_candidates(
        DEMO_USER_ID, CandidateStatus.PENDING_REVIEW
    )
    assert len(pending) == 1


@pytest.mark.asyncio
async def test_budget_progress(provider: DemoDataProvider) -> None:
    progress = await provider.budgets.get_budget_progress(DEMO_USER_ID, "2025-04")
    assert len(progress) == 5
    housing = next(p for p in progress if p.category_name == "Housing")
    assert housing.pct_used == Decimal("100.0")
