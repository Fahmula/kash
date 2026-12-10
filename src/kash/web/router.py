"""Top-level HTML router: combines the per-feature route modules."""

from fastapi import APIRouter

from kash.web.deps import get_bank_providers, get_data_provider
from kash.web.routes import (
    accounts,
    ai,
    auth,
    bills,
    budget,
    categories,
    connected_apps,
    connections,
    dashboard,
    goals,
    merchant_icons,
    notifications,
    pages,
    people,
    profiles,
    profit_and_loss,
    pwa,
    receivables,
    reports,
    rules,
    settings,
    transactions,
)

__all__ = ["get_bank_providers", "get_data_provider", "router"]

router = APIRouter()
for module in (
    auth,
    people,
    dashboard,
    accounts,
    transactions,
    bills,
    receivables,
    budget,
    goals,
    categories,
    rules,
    profit_and_loss,
    reports,
    connections,
    settings,
    profiles,
    connected_apps,
    ai,
    notifications,
    merchant_icons,
    pwa,
    pages,
):
    router.include_router(module.router)
