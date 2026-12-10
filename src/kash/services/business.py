"""Money between a business and its owner, and deposits as revenue
(docs/BUSINESS_PROFILE.md, sections 2 and 3; ADR-023).

- **Draws and contributions.** Money moved between a personal and a business account
  is the owner taking money out (a draw) or putting it in (a contribution): a transfer in
  both profiles. The two legs are paired like any transfer; the business leg is filed
  under Owner draws or Owner contributions, the personal leg under Transfers.
- **Wages stay unpaired.** A business payment already in an expense or cost-of-goods
  category (Wages & payroll) is never paired, so the owner's paycheck stays income at home.
  Neither is a personal deposit already in an income category.
- **The deposit default.** In a business, a posted deposit nothing else claimed (no
  rule, transfer, debt payment or contribution) is revenue: Sales & services.
- **Moving an account** to other books (``move_account``) moves its whole history; the
  new books' rules, pairing and deposit default then file what they can.
"""

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from uuid import UUID

from kash.domain.models import Account, Category, CategoryGroup, Profile, Transaction
from kash.domain.protocols import DataProvider
from kash.owner import OWNER_USER_ID
from kash.services import profiles as profile_service
from kash.services import receivables
from kash.services.rules.engine import RuleEngine
from kash.services.rules.matching import evaluate_transfer_rules
from kash.services.transfers import MAX_SCAN

PERSONAL_TRANSFER_CATEGORY = "Transfers"


@dataclass
class _Books:
    """What pairing needs to know about one profile."""

    profile: Profile
    accounts: dict[UUID, Account]
    categories: dict[UUID, Category]
    groups: dict[UUID, CategoryGroup]

    def is_transfer_category(self, category_id: UUID | None) -> bool:
        category = self.categories.get(category_id) if category_id else None
        return bool(category and category.is_transfer)

    def transfer_category(self) -> UUID | None:
        return next(
            (
                c.id
                for c in self.categories.values()
                if c.name == PERSONAL_TRANSFER_CATEGORY and c.is_transfer
            ),
            None,
        )


async def _books(provider: DataProvider, profile: Profile) -> _Books:
    return _Books(
        profile=profile,
        accounts={a.id: a for a in await provider.accounts.list_accounts(profile.id)},
        categories={c.id: c for c in await provider.categories.list_categories(profile.id)},
        groups={g.id: g for g in await provider.categories.list_groups(profile.id)},
    )


def _business_leg_pairs(books: _Books, tx: Transaction) -> bool:
    """A business transaction that may be the owner's money: uncategorized, in a
    transfer category, or a deposit the deposit default filed as revenue. A payment in
    an expense or cost-of-goods category (wages) never is."""
    if tx.category_id is None or books.is_transfer_category(tx.category_id):
        return True
    return tx.amount > 0 and tx.category_id == profile_service.deposit_category(books.profile)


def _personal_leg_pairs(books: _Books, tx: Transaction) -> bool:
    """A personal transaction that may be money to or from the business: uncategorized
    or in a transfer category (a paycheck in Salary stays income)."""
    return tx.category_id is None or books.is_transfer_category(tx.category_id)


def _unpaired(txs: Iterable[Transaction], accounts: dict[UUID, Account]) -> list[Transaction]:
    return [
        t
        for t in txs
        if t.matched_transfer_id is None
        and not t.is_pending
        and not t.is_ignored
        and t.account_id in accounts
    ]


def _file_pair(business: _Books, personal: _Books, biz: Transaction, own: Transaction) -> None:
    """File a business ↔ personal pair: Owner draws or contributions on the business
    leg, Transfers on an uncategorized personal leg."""
    draw, contribution = profile_service.owner_categories(business.profile)
    owner_category = draw if biz.amount < 0 else contribution
    if owner_category and _business_leg_pairs(business, biz):
        biz.category_id = owner_category
    if own.category_id is None:
        own.category_id = personal.transfer_category()


async def link_owner_transfers(
    provider: DataProvider, since: date | None = None, household: UUID = OWNER_USER_ID
) -> int:
    """Pair money moved between a business and a personal account (dated on/after
    ``since``). Uses each business's own transfer rules ("links" mode). Returns the
    number of pairs linked."""
    profiles = await provider.profiles.list_profiles(household)
    businesses = [p for p in profiles if profile_service.is_business(p)]
    personals = [p for p in profiles if not profile_service.is_business(p)]
    if not businesses or not personals:
        return 0
    personal_books = [await _books(provider, p) for p in personals]
    personal_txs = {
        b.profile.id: [
            t
            for t in _unpaired(
                await provider.transactions.list_transactions(
                    b.profile.id, start_date=since, limit=MAX_SCAN
                ),
                b.accounts,
            )
            if _personal_leg_pairs(b, t)
        ]
        for b in personal_books
    }

    linked = 0
    for business in businesses:
        rules = [
            r
            for r in await provider.rules.list_rules(business.id, rule_type="transfer")
            if r.is_active and r.action_mode == "links"
        ]
        if not rules:
            continue
        books = await _books(provider, business)
        biz_txs = [
            t
            for t in _unpaired(
                await provider.transactions.list_transactions(
                    business.id, start_date=since, limit=MAX_SCAN
                ),
                books.accounts,
            )
            if _business_leg_pairs(books, t)
        ]
        for personal in personal_books:
            own_txs = personal_txs[personal.profile.id]
            # Only cross pairs: each amount bucket needs a leg on both sides
            buckets: dict[object, list[Transaction]] = defaultdict(list)
            for tx in biz_txs + own_txs:
                if tx.matched_transfer_id is None:
                    buckets[abs(tx.amount)].append(tx)
            accounts = {**books.accounts, **personal.accounts}
            for group in buckets.values():
                sides = {t.user_id for t in group}
                if len(sides) < 2:
                    continue
                for match in evaluate_transfer_rules(rules, group, accounts):
                    out_tx, in_tx = match.tx_out, match.tx_in
                    if out_tx.user_id == in_tx.user_id:
                        continue  # same books: the profile's own pairing handles those
                    biz, own = (out_tx, in_tx) if out_tx.user_id == business.id else (in_tx, out_tx)
                    out_tx.is_transfer = in_tx.is_transfer = True
                    out_tx.matched_transfer_id = in_tx.id
                    in_tx.matched_transfer_id = out_tx.id
                    _file_pair(books, personal, biz, own)
                    await provider.transactions.update_transaction(out_tx)
                    await provider.transactions.update_transaction(in_tx)
                    linked += 1
    return linked


async def file_moved_pairs(provider: DataProvider, moved: list[Transaction]) -> int:
    """After a move: pairs that now cross a business and a personal profile become
    draws or contributions. Returns how many were filed."""
    filed = 0
    cache: dict[UUID, _Books] = {}

    async def books_of(profile_id: UUID) -> _Books | None:
        if profile_id not in cache:
            profile = await provider.profiles.get_profile(profile_id)
            if profile is None:
                return None
            cache[profile_id] = await _books(provider, profile)
        return cache[profile_id]

    for tx in moved:
        if tx.matched_transfer_id is None:
            continue
        other = await provider.transactions.get_transaction(tx.matched_transfer_id)
        if other is None or other.user_id == tx.user_id:
            continue
        mine, theirs = await books_of(tx.user_id), await books_of(other.user_id)
        if mine is None or theirs is None:
            continue
        mine_biz = profile_service.is_business(mine.profile)
        if mine_biz == profile_service.is_business(theirs.profile):
            continue
        business, personal = (mine, theirs) if mine_biz else (theirs, mine)
        biz, own = (tx, other) if mine_biz else (other, tx)
        before = (biz.category_id, own.category_id)
        _file_pair(business, personal, biz, own)
        if (biz.category_id, own.category_id) != before:
            await provider.transactions.update_transaction(biz)
            await provider.transactions.update_transaction(own)
            filed += 1
    return filed


def takes_deposit_default(tx: Transaction) -> bool:
    return (
        tx.amount > 0
        and not tx.is_pending
        and tx.category_id is None
        and not tx.is_transfer
        and not tx.is_ignored
        and tx.matched_transfer_id is None
    )


async def apply_deposit_default(
    provider: DataProvider, profile: Profile | None, tx_ids: Iterable[UUID]
) -> int:
    """File a business's unclaimed posted deposits under its revenue category. Runs
    after rules and pairing, before the AI. Returns how many were filed."""
    category = profile_service.deposit_category(profile)
    if category is None or profile is None:
        return 0
    filed = 0
    for tx_id in tx_ids:
        tx = await provider.transactions.get_transaction(tx_id)
        if tx is not None and tx.user_id == profile.id and takes_deposit_default(tx):
            tx.category_id = category
            await provider.transactions.update_transaction(tx)
            filed += 1
    return filed


@dataclass
class MoveResult:
    moved: int = 0
    categorized: int = 0  # by the new books' rules, pairing or deposit default


async def move_account(provider: DataProvider, account: Account, profile: Profile) -> MoveResult:
    """Move ``account`` with its whole history to ``profile``, then let that profile's
    rules, owner pairing, receivable matching and deposit default file what they can.
    The AI runs after (the caller schedules it). Receivables its deposits paid in the
    old books reopen there."""
    await receivables.release_account(provider, account.user_id, account.id)
    result = MoveResult(moved=await provider.accounts.move_account(account.id, profile.id))
    if not result.moved:
        return result
    moved = await provider.transactions.list_transactions(
        profile.id, account_id=account.id, limit=MAX_SCAN
    )
    rules = [r for r in await provider.rules.list_rules(profile.id) if r.is_active]
    for tx in moved:
        if tx.category_id is not None or not rules:
            continue
        filed, applied = RuleEngine.evaluate_and_apply(tx, rules)
        if applied and filed.category_id is not None:
            await provider.transactions.update_transaction(filed)
            result.categorized += 1
    result.categorized += await file_moved_pairs(provider, moved)
    result.categorized += (await receivables.run_matching(provider, profile)).applied
    result.categorized += await apply_deposit_default(provider, profile, (t.id for t in moved))
    return result
