"""Bank synchronization orchestration and deduplication service."""

import hashlib
from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

from kash.domain.models import (
    Account,
    AccountType,
    BankConnection,
    BankConnectionStatus,
    BankSyncResult,
    ExternalAccount,
    ExternalTransaction,
    Transaction,
    TransactionSource,
    TransactionType,
    default_cash_flow,
)
from kash.domain.protocols import BankProvider, DataProvider
from kash.services.bank.exceptions import (
    BankAuthenticationError,
    BankProviderError,
    BankRateLimitError,
)
from kash.services.bank.simplefin import SimpleFINProvider
from kash.services.rules.engine import RuleEngine
from kash.services.security import decrypt_credentials
from kash.services.transfers import link_transfers, mark_debt_payments

# A pending transaction the bank hasn't reported for this long is gone
STALE_PENDING_DAYS = 14


def generate_transaction_fingerprint(
    account_id: UUID,
    tx_date: date,
    amount: Decimal,
    description: str,
) -> str:
    """Generate deterministic SHA-256 fingerprint for secondary deduplication."""
    norm_desc = description.strip().lower()[:60]
    payload = f"{account_id}:{tx_date.isoformat()}:{amount:.4f}:{norm_desc}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]


class BankSyncService:
    """Orchestrates bank sync, account reconciliation, deduplication, and rule application."""

    def __init__(
        self,
        data_provider: DataProvider,
        providers: dict[str, BankProvider] | None = None,
        on_transactions_imported: (
            Callable[[UUID, list[Transaction]], Awaitable[None]] | None
        ) = None,
    ):
        self.data_provider = data_provider
        self.providers: dict[str, BankProvider] = providers or {
            "simplefin": SimpleFINProvider(),
        }
        self.on_transactions_imported = on_transactions_imported

    def register_provider(self, name: str, provider: BankProvider) -> None:
        """Register a custom bank sync provider."""
        self.providers[name] = provider

    async def _reconcile_accounts(
        self,
        user_id: UUID,
        connection: BankConnection,
        ext_accounts: list[ExternalAccount],
    ) -> dict[str, UUID]:
        """Match or create local accounts from provider external accounts.

        Returns a mapping of external_id -> local account_id.
        """
        now = datetime.now(UTC)
        account_map: dict[str, UUID] = {}

        for ext_acc in ext_accounts:
            existing = await self.data_provider.accounts.get_by_external_id(
                connection.id, ext_acc.external_id
            )

            if existing:
                if not existing.is_active:
                    # User disabled syncing for this account: skip importing transactions
                    continue
                if (
                    ext_acc.account_type == AccountType.INVESTMENT
                    and existing.account_type != AccountType.INVESTMENT
                ):
                    existing.account_type = AccountType.INVESTMENT
                    existing.cash_flow = default_cash_flow(AccountType.INVESTMENT)
                # Update existing account balances and reconciliation timestamp
                existing.current_balance = ext_acc.current_balance
                if ext_acc.available_balance is not None:
                    existing.available_balance = ext_acc.available_balance
                if ext_acc.mask and not existing.mask:
                    existing.mask = ext_acc.mask
                existing.last_reconciled_at = now
                existing.last_reconciled_balance = ext_acc.current_balance
                existing.balance_as_of = ext_acc.balance_as_of or existing.balance_as_of

                await self.data_provider.accounts.update_account(existing)
                account_map[ext_acc.external_id] = existing.id
            else:
                # Create newly discovered linked account
                new_account = Account(
                    id=uuid4(),
                    user_id=user_id,
                    connection_id=connection.id,
                    name=ext_acc.name,
                    account_type=ext_acc.account_type,
                    currency=ext_acc.currency,
                    current_balance=ext_acc.current_balance,
                    available_balance=ext_acc.available_balance,
                    mask=ext_acc.mask,
                    is_active=True,
                    include_in_net_worth=True,
                    external_id=ext_acc.external_id,
                    last_reconciled_at=now,
                    last_reconciled_balance=ext_acc.current_balance,
                    balance_as_of=ext_acc.balance_as_of,
                )
                created = await self.data_provider.accounts.create_account(new_account)
                account_map[ext_acc.external_id] = created.id

        return account_map

    async def _remove_stale_pending(
        self,
        user_id: UUID,
        account_map: dict[str, UUID],
        ext_transactions: list[ExternalTransaction],
        since: datetime,
        imported: list[Transaction],
    ) -> int:
        """Delete synced pending transactions that this fetch no longer returns.

        Only pending ones dated inside the fetch window (the bank would have sent
        them) or older than ``STALE_PENDING_DAYS`` (a hold doesn't last that long)
        are removed. A category the user gave a removed one carries over to the
        posted transaction that replaced it (same account and amount, close date).
        """
        if not ext_transactions:
            return 0  # nothing came back at all: don't trust it to mean "dropped"
        returned = {
            (account_map.get(t.account_external_id), t.external_id) for t in ext_transactions
        }
        window_start = since.date()
        too_old = datetime.now(UTC).date() - timedelta(days=STALE_PENDING_DAYS)
        transactions = self.data_provider.transactions

        removed = 0
        for account_id in set(account_map.values()):
            for tx in await transactions.list_transactions(
                user_id, account_id=account_id, limit=100_000
            ):
                if (
                    not tx.is_pending
                    or tx.source != TransactionSource.SYNC
                    or (account_id, tx.external_id) in returned
                    or too_old <= tx.date < window_start
                ):
                    continue
                if tx.category_id:
                    replacement = next(
                        (
                            t
                            for t in imported
                            if t.account_id == account_id
                            and not t.is_pending
                            and t.amount == tx.amount
                            and t.category_id is None
                            and abs((t.date - tx.date).days) <= STALE_PENDING_DAYS
                        ),
                        None,
                    )
                    if replacement:
                        replacement.category_id = tx.category_id
                        await transactions.update_transaction(replacement)
                await transactions.delete_transaction(tx.id)
                removed += 1
        return removed

    async def sync_connection(
        self,
        connection_id: UUID,
        user_id: UUID,
        force_window_days: int | None = None,
    ) -> BankSyncResult:
        """Synchronize accounts and transactions for a given BankConnection."""
        connection = await self.data_provider.bank_connections.get_connection(connection_id)
        if not connection or connection.user_id != user_id:
            raise ValueError(f"Bank connection {connection_id} not found for user {user_id}")

        result = BankSyncResult(connection_id=connection_id)
        now = datetime.now(UTC)

        provider = self.providers.get(connection.provider_name)
        if not provider:
            err_msg = f"Unknown bank provider: '{connection.provider_name}'"
            result.errors.append(err_msg)
            connection.status = BankConnectionStatus.ERROR
            connection.last_error_message = err_msg
            await self.data_provider.bank_connections.update_connection(connection)
            return result

        try:
            # 1. Decrypt access credentials
            credentials = decrypt_credentials(connection.encrypted_credentials)

            # 2. Fetch and reconcile external accounts
            ext_accounts = await provider.fetch_accounts(credentials)
            account_map = await self._reconcile_accounts(user_id, connection, ext_accounts)
            result.synced_accounts_count = len(ext_accounts)

            # 3. Determine query window
            if force_window_days:
                since = now - timedelta(days=force_window_days)
            elif connection.last_synced_at:
                last_synced = connection.last_synced_at
                if last_synced.tzinfo is None:
                    last_synced = last_synced.replace(tzinfo=UTC)
                # 2-day overlap buffer to capture retroactively posted charges
                since = last_synced - timedelta(days=2)
            else:
                # Default initial 90-day window
                since = now - timedelta(days=90)

            # 4. Fetch external transactions
            ext_transactions = await provider.fetch_transactions(
                credentials, since=since, until=now
            )

            # 5. Load active categorization rules
            all_rules = await self.data_provider.rules.list_rules(user_id)
            active_rules = [r for r in all_rules if r.is_active]

            imported_txs: list[Transaction] = []

            # 6. Deduplication and transaction persistence
            for ext_tx in ext_transactions:
                local_account_id = account_map.get(ext_tx.account_external_id)
                if not local_account_id:
                    # Account might not be mapped in this sync cycle
                    continue

                tx_date = ext_tx.posted_at.date()
                tx_type = TransactionType.DEBIT if ext_tx.amount < 0 else TransactionType.CREDIT
                fingerprint = generate_transaction_fingerprint(
                    local_account_id, tx_date, ext_tx.amount, ext_tx.description
                )

                # Primary Deduplication: by external_id
                existing_tx = await self.data_provider.transactions.get_by_external_id(
                    local_account_id, ext_tx.external_id
                )

                if existing_tx:
                    # Update pending status if transition from pending to posted
                    if existing_tx.is_pending and not ext_tx.is_pending:
                        existing_tx.is_pending = False
                        existing_tx.date = tx_date
                        # The posted amount can differ from the hold (tips, fuel)
                        existing_tx.amount = ext_tx.amount
                        existing_tx.type = tx_type
                        await self.data_provider.transactions.update_transaction(existing_tx)
                        result.updated_transactions_count += 1
                    elif existing_tx.is_pending and existing_tx.date != tx_date:
                        # Still pending: keep its date current (also repairs pending
                        # rows saved as 1970-01-01 before posted=0 was handled)
                        existing_tx.date = tx_date
                        await self.data_provider.transactions.update_transaction(existing_tx)
                        result.updated_transactions_count += 1
                    else:
                        result.duplicate_transactions_count += 1
                    continue

                # Secondary Deduplication: by fuzzy fingerprint
                existing_fp = await self.data_provider.transactions.find_by_fingerprint(
                    local_account_id, fingerprint
                )
                if existing_fp:
                    result.duplicate_transactions_count += 1
                    continue

                # Create new transaction
                new_tx = Transaction(
                    id=uuid4(),
                    user_id=user_id,
                    account_id=local_account_id,
                    date=tx_date,
                    amount=ext_tx.amount,
                    type=tx_type,
                    original_description=ext_tx.description,
                    clean_description=ext_tx.description,
                    merchant_name=ext_tx.payee,
                    is_pending=ext_tx.is_pending,
                    source=TransactionSource.SYNC,
                    external_id=ext_tx.external_id,
                    fingerprint=fingerprint,
                )

                # Automatically evaluate rules on newly imported transactions
                if active_rules:
                    categorized_tx, applied = RuleEngine.evaluate_and_apply(new_tx, active_rules)
                    new_tx = categorized_tx
                    if applied:
                        result.applied_rules_count += len(applied)

                created_tx = await self.data_provider.transactions.create_transaction(new_tx)
                imported_txs.append(created_tx)
                result.new_transactions_count += 1

            # 6b. Pending transactions the bank stopped reporting were dropped, or
            # posted under a new id (imported above); remove them so they don't double up.
            result.removed_pending_count = await self._remove_stale_pending(
                user_id, account_map, ext_transactions, since, imported_txs
            )

            # 7. Pair transfer legs (e.g. checking -> savings) so they are not income/spending
            # (Settings → Bank sync → "Pair transfers between my accounts")
            settings = await self.data_provider.settings.get_settings(user_id)
            auto_transfers = settings.auto_transfers
            if imported_txs and auto_transfers:
                earliest = min(t.date for t in imported_txs)
                await link_transfers(
                    self.data_provider, user_id, since=earliest - timedelta(days=7)
                )
                # Payments into cards/loans whose other leg wasn't found (e.g. paid
                # from a bank that isn't connected) are still not income.
                new_ids = {t.id for t in imported_txs}
                for account_id in {t.account_id for t in imported_txs}:
                    await mark_debt_payments(
                        self.data_provider, user_id, account_id, since=earliest, only=new_ids
                    )

            # 8. Bill Recurrence Trigger Hook
            if imported_txs and self.on_transactions_imported:
                await self.on_transactions_imported(user_id, imported_txs)

            # 9. Mark connection as active and update timestamp
            connection.last_synced_at = now
            connection.status = BankConnectionStatus.ACTIVE
            connection.last_error_message = None
            await self.data_provider.bank_connections.update_connection(connection)

        except BankAuthenticationError as e:
            connection.status = BankConnectionStatus.REAUTH_REQUIRED
            connection.last_error_message = str(e)
            await self.data_provider.bank_connections.update_connection(connection)
            result.errors.append(str(e))
        except BankRateLimitError as e:
            connection.last_error_message = str(e)
            await self.data_provider.bank_connections.update_connection(connection)
            result.errors.append(str(e))
        except BankProviderError as e:
            connection.status = BankConnectionStatus.ERROR
            connection.last_error_message = str(e)
            await self.data_provider.bank_connections.update_connection(connection)
            result.errors.append(str(e))
        except Exception as e:
            err_msg = f"Unexpected sync error: {e}"
            connection.status = BankConnectionStatus.ERROR
            connection.last_error_message = err_msg
            await self.data_provider.bank_connections.update_connection(connection)
            result.errors.append(err_msg)

        return result
