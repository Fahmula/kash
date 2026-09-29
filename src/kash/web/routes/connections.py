"""Bank connections (SimpleFIN) and sync."""

import logging
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, BackgroundTasks, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from kash.domain.models import BankConnection, BankConnectionStatus
from kash.services.ai.categorize import run_after_sync
from kash.services.bank import BankProviderError, BankSyncService
from kash.services.bills.service import after_import_hook
from kash.services.reports import record_snapshots
from kash.services.security import encrypt_credentials
from kash.web.deps import (
    OWNER_USER_ID,
    BankProviders,
    Provider,
    get_templates,
    redirect_to,
    safe_local_path,
)

logger = logging.getLogger(__name__)

router = APIRouter()

DEFAULT_PROVIDER = "simplefin"


@router.get("/connections", response_class=HTMLResponse)
async def connections_page(request: Request, provider: Provider) -> HTMLResponse:
    """Linked institutions and their accounts."""
    return get_templates(request).TemplateResponse(
        request=request,
        name="pages/connections.html",
        context={
            "active_page": "connections",
            "connections": await provider.bank_connections.list_connections(OWNER_USER_ID),
            "accounts": await provider.accounts.list_accounts(OWNER_USER_ID),
        },
    )


@router.post("/connections/create")
async def create_connection(
    provider: Provider,
    bank_providers: BankProviders,
    background: BackgroundTasks,
    token: Annotated[str, Form()] = "",
    provider_type: Annotated[str, Form()] = DEFAULT_PROVIDER,
    redirect_url: Annotated[str, Form()] = "/connections",
) -> RedirectResponse:
    """Claim a setup token, store the encrypted credentials, and run the first sync."""
    target = safe_local_path(redirect_url, "/connections")
    token = token.strip()
    if not token:
        return redirect_to(target, error="Setup token cannot be empty.")

    provider_name = provider_type if provider_type in bank_providers else DEFAULT_PROVIDER
    bank_provider = bank_providers.get(provider_name)
    if bank_provider is None:
        return redirect_to(target, error=f"Bank provider '{provider_name}' is not available.")

    try:
        institution_name, credentials = await bank_provider.exchange_token(token)
    except BankProviderError as exc:
        return redirect_to(target, error=str(exc))
    except Exception:
        logger.exception("Token exchange failed")
        return redirect_to(target, error="Connection failed. Check the setup token and try again.")

    saved = await provider.bank_connections.create_connection(
        BankConnection(
            id=uuid4(),
            user_id=OWNER_USER_ID,
            provider_name=provider_name,
            institution_name=institution_name,
            encrypted_credentials=encrypt_credentials(credentials),
            status=BankConnectionStatus.ACTIVE,
        )
    )
    result = await BankSyncService(
        provider, providers=bank_providers, on_transactions_imported=after_import_hook(provider)
    ).sync_connection(saved.id, OWNER_USER_ID)
    await record_snapshots(provider, OWNER_USER_ID)  # balances just came from the bank
    background.add_task(run_after_sync, provider, OWNER_USER_ID)  # after the redirect
    if result.errors:
        return redirect_to(target, error="; ".join(result.errors))
    return redirect_to(target, synced="1")


@router.post("/connections/{connection_id}/sync")
async def sync_connection(
    connection_id: UUID,
    provider: Provider,
    bank_providers: BankProviders,
    background: BackgroundTasks,
    redirect_url: Annotated[str, Form()] = "/connections",
) -> RedirectResponse:
    """Sync one connection now."""
    target = safe_local_path(redirect_url, "/connections")
    try:
        result = await BankSyncService(
            provider, providers=bank_providers, on_transactions_imported=after_import_hook(provider)
        ).sync_connection(connection_id, OWNER_USER_ID)
    except ValueError as exc:
        return redirect_to(target, error=str(exc))
    await record_snapshots(provider, OWNER_USER_ID)  # balances just came from the bank
    background.add_task(run_after_sync, provider, OWNER_USER_ID)  # after the redirect
    if result.errors:
        return redirect_to(target, error="; ".join(result.errors))
    return redirect_to(target, synced="1")


@router.post("/connections/{connection_id}/delete")
async def delete_connection(connection_id: UUID, provider: Provider) -> RedirectResponse:
    """Remove a connection. Its accounts and transaction history are kept as manual accounts."""
    await provider.bank_connections.delete_connection(connection_id)
    return redirect_to("/connections")
