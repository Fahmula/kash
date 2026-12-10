"""Receivables: money customers owe a business, and the deposits that pay it (ADR-024,
docs/BUSINESS_PROFILE.md section 5).

Every run scores each candidate deposit against each unpaid receivable (and against
2 to 4 of one customer's receivables whose amounts add up to it exactly), caps scores
that a near rival makes doubtful, then takes the best first so each deposit and each
receivable is in at most one match. A match at the business's threshold with the exact
amount pays without asking; one at 50 or more waits for review. Suggestions are scored
again every run and replaced (superseded) when something better takes their place; a
pair you turned down is never suggested again.
"""

from collections.abc import Collection, Iterable, Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from itertools import combinations
from uuid import UUID

from kash.domain.models import (
    Account,
    AccountType,
    ApiClient,
    DecidedBy,
    MatchStatus,
    PaidBy,
    Profile,
    Receivable,
    ReceivableMatch,
    ReceivableStatus,
    Transaction,
    VoidReason,
)
from kash.domain.protocols import DataProvider
from kash.services import formatting
from kash.services import profiles as profile_service
from kash.services.bills.merchant import (
    merchant_tokens,
    normalize_merchant,
    same_merchant,
    transaction_merchant,
)
from kash.services.ledger import income_category_ids
from kash.services.matching import names_payee

# Scoring (out of 100)
EXACT, UNDER_FEE, SHORT_PAY = 60, 30, 10  # amount
LEARNED, NAMED = 30, 20  # payer
IN_WINDOW, IN_RANGE = 10, 5  # timing
FEE_SHARE, SHORT_SHARE = Decimal("0.05"), Decimal("0.20")  # how far under still counts
SUGGEST_AT = 50  # below this it isn't worth asking about
RIVAL_POINTS = 10  # a rival this close makes a match doubtful...
DOUBTFUL_CAP = 89  # ...so it waits for review

WINDOW_DAYS = 7  # either side of the expected date
LATE_DAYS = 60  # after the due date, a deposit can still pay
BATCH_SIZES = (2, 3, 4)
BATCH_POOL = 16  # a customer's open receivables tried in batches, nearest first
SCAN_LIMIT = 100_000
DEPOSIT_ACCOUNTS = {AccountType.CHECKING, AccountType.SAVINGS, AccountType.CASH}
CENT = Decimal("0.01")

UNPAID = (ReceivableStatus.OPEN, ReceivableStatus.NEEDS_REVIEW)
LIVE = (MatchStatus.SUGGESTED, MatchStatus.APPLIED)


def customer_key(receivable: Receivable) -> str:
    """Who pays: the app's customer id if it sent one, else the customer's name."""
    if receivable.customer_ref:
        return f"ref:{receivable.customer_ref.strip()}"
    return normalize_merchant(receivable.customer_name) or receivable.customer_name.upper().strip()


def payer_key(tx: Transaction) -> str:
    """The name a deposit came under, as a merchant key ("" when the bank gives none)."""
    return normalize_merchant(transaction_merchant(tx))


def _cents(value: Decimal) -> Decimal:
    return value.quantize(CENT)


def _days(n: int) -> str:
    return f"{n} day{'s' if n != 1 else ''}"


# --- candidates -------------------------------------------------------------------------


@dataclass
class Books:
    """What a run needs from one business's books."""

    profile: Profile
    accounts: dict[UUID, Account]
    revenue: set[UUID]  # categories in an income group
    deposits: list[Transaction]  # candidate deposits, oldest first
    receivables: list[Receivable]  # every receivable of the profile
    matches: list[ReceivableMatch]  # every match of the profile
    payer_names: dict[str, set[str]]


def is_candidate_deposit(
    tx: Transaction, accounts: dict[UUID, Account], revenue: set[UUID]
) -> bool:
    """Posted money in, not a transfer or ignored, on an active checking, savings or
    cash account, and uncategorized or in a revenue category: a deposit you filed as a
    refund, a loan or a contribution is left alone."""
    account = accounts.get(tx.account_id)
    return (
        account is not None
        and account.is_active
        and account.account_type in DEPOSIT_ACCOUNTS
        and tx.amount > 0
        and not tx.is_pending
        and not tx.is_transfer
        and not tx.is_ignored
        and tx.matched_transfer_id is None
        and (tx.category_id is None or tx.category_id in revenue)
    )


async def load_books(provider: DataProvider, profile: Profile) -> Books:
    accounts = {a.id: a for a in await provider.accounts.list_accounts(profile.id)}
    groups = await provider.categories.list_groups(profile.id)
    categories = await provider.categories.list_categories(profile.id, include_hidden=True)
    revenue = income_category_ids(groups, categories)
    receivables = await provider.receivables.list_receivables(profile.id)
    unpaid = [r for r in receivables if r.is_unpaid]
    deposits: list[Transaction] = []
    if unpaid:
        start = min(r.issued_on for r in unpaid)
        end = max(r.due_on for r in unpaid) + timedelta(days=LATE_DAYS)
        txs = await provider.transactions.list_transactions(
            profile.id, start_date=start, end_date=end, limit=SCAN_LIMIT
        )
        deposits = sorted(
            (t for t in txs if is_candidate_deposit(t, accounts, revenue)), key=lambda t: t.date
        )
    return Books(
        profile=profile,
        accounts=accounts,
        revenue=revenue,
        deposits=deposits,
        receivables=receivables,
        matches=await provider.receivables.list_matches(profile.id),
        payer_names=await provider.receivables.list_payer_names(profile.id),
    )


# --- scoring ----------------------------------------------------------------------------


@dataclass
class Candidate:
    """A deposit that may pay one receivable or a batch of one customer's."""

    tx: Transaction
    receivables: tuple[Receivable, ...]
    score: int
    reasons: list[str]
    exact: bool
    distance: int  # days from the expected date (a batch: its farthest)

    @property
    def receivable_ids(self) -> frozenset[UUID]:
        return frozenset(r.id for r in self.receivables)


def _in_range(tx: Transaction, receivable: Receivable) -> bool:
    return receivable.issued_on <= tx.date <= receivable.due_on + timedelta(days=LATE_DAYS)


def _timing(tx: Transaction, receivables: Sequence[Receivable]) -> tuple[int, int, str]:
    """Points, days from the expected date and the reason, for the weakest member."""
    worst = max(receivables, key=lambda r: abs((tx.date - r.expected).days))
    gap = (tx.date - worst.expected).days
    if gap == 0:
        reason = "Arrived on the expected day"
    else:
        reason = f"Arrived {_days(abs(gap))} {'after' if gap > 0 else 'before'} the expected date"
    points = IN_WINDOW if abs(gap) <= WINDOW_DAYS else IN_RANGE
    return points, abs(gap), reason


def _payer(
    tx: Transaction, receivable: Receivable, payer_names: dict[str, set[str]]
) -> tuple[int, str]:
    key = payer_key(tx)
    if key:
        learned = payer_names.get(customer_key(receivable), set())
        if any(same_merchant(key, name) for name in learned):
            return LEARNED, "Paid under a name this customer used before"
        for hint in receivable.payer_hints:
            if same_merchant(key, normalize_merchant(hint)):
                return LEARNED, f"Paid under {hint}, a name this customer pays as"
    if names_payee(tx, merchant_tokens(receivable.customer_name), leading=1):
        return NAMED, f"The bank text names {receivable.customer_name}"
    return 0, ""


def _amount(paid: Decimal, total: Decimal, batch: bool) -> tuple[int, str] | None:
    """Points and the reason; None when the amount rules the deposit out."""
    paid, total = _cents(paid), _cents(total)
    what = "the invoices' total" if batch else "the invoice amount"
    if paid == total:
        return EXACT, f"Exactly {what}"
    if batch or paid > total:
        return None
    short = total - paid
    if short <= total * FEE_SHARE:
        return UNDER_FEE, f"{formatting.money(short)} under {what} (a fee or discount)"
    if short <= total * SHORT_SHARE:
        return SHORT_PAY, f"{formatting.money(short)} under {what} (a short pay)"
    return None


def score(
    tx: Transaction, receivables: Sequence[Receivable], payer_names: dict[str, set[str]]
) -> Candidate | None:
    """How likely ``tx`` pays ``receivables`` (one, or a batch of one customer's)."""
    if not receivables or not all(_in_range(tx, r) for r in receivables):
        return None
    batch = len(receivables) > 1
    amount = _amount(tx.amount, sum((r.amount for r in receivables), Decimal("0")), batch)
    if amount is None:
        return None
    payer_points, payer_reason = max(
        (_payer(tx, r, payer_names) for r in receivables), key=lambda p: p[0]
    )
    timing_points, distance, timing_reason = _timing(tx, receivables)
    reasons = [amount[1]]
    if batch:
        names = ", ".join(r.reference or formatting.money(r.amount) for r in receivables)
        reasons[0] = f"{reasons[0]}: {names}"
    if payer_reason:
        reasons.append(payer_reason)
    reasons.append(timing_reason)
    return Candidate(
        tx=tx,
        receivables=tuple(receivables),
        score=amount[0] + payer_points + timing_points,
        reasons=reasons,
        exact=amount[0] == EXACT,
        distance=distance,
    )


def _batches(
    tx: Transaction, unpaid: Sequence[Receivable], payer_names: dict[str, set[str]]
) -> list[Candidate]:
    """2 to 4 of one customer's receivables whose amounts add up to the deposit exactly.
    A batch keeps to one source (one app, or added in Kash): an app is told which of its
    receivables were paid together, never about receivables it didn't send."""
    found: list[Candidate] = []
    by_customer: dict[tuple[UUID | None, str], list[Receivable]] = {}
    for r in unpaid:
        if r.amount < tx.amount and _in_range(tx, r):
            by_customer.setdefault((r.client_id, customer_key(r)), []).append(r)
    target = _cents(tx.amount)
    for group in by_customer.values():
        if len(group) < 2:
            continue
        pool = sorted(group, key=lambda r: abs((tx.date - r.expected).days))[:BATCH_POOL]
        for size in BATCH_SIZES:
            for combo in combinations(pool, size):
                if _cents(sum((r.amount for r in combo), Decimal("0"))) == target:
                    candidate = score(tx, sorted(combo, key=lambda r: r.issued_on), payer_names)
                    if candidate is not None:
                        found.append(candidate)
    return found


def candidates(books: Books) -> list[Candidate]:
    """Every deposit × unpaid receivable (and exact batch) worth considering, with the
    doubt cap applied. Deposits and receivables in an applied match are taken; pairs
    you turned down are left out."""
    applied = [m for m in books.matches if m.status == MatchStatus.APPLIED]
    taken_tx = {m.transaction_id for m in applied}
    taken_r = {r for m in applied for r in m.receivable_ids}
    rejected: dict[UUID, list[frozenset[UUID]]] = {}
    for m in books.matches:
        if m.status == MatchStatus.REJECTED:
            rejected.setdefault(m.transaction_id, []).append(frozenset(m.receivable_ids))
    unpaid = [r for r in books.receivables if r.is_unpaid and r.id not in taken_r]

    found: list[Candidate] = []
    for tx in books.deposits:
        if tx.id in taken_tx:
            continue
        options = [score(tx, [r], books.payer_names) for r in unpaid]
        options += _batches(tx, unpaid, books.payer_names)
        for c in options:
            if c is None:
                continue
            if any(no <= c.receivable_ids for no in rejected.get(tx.id, [])):
                continue
            found.append(c)

    # A rival within RIVAL_POINTS for the same deposit or receivables makes it doubtful
    raw = [c.score for c in found]
    for i, c in enumerate(found):
        for j, other in enumerate(found):
            if i == j or raw[j] < raw[i] - RIVAL_POINTS:
                continue
            if other.tx.id == c.tx.id or other.receivable_ids & c.receivable_ids:
                if c.score > DOUBTFUL_CAP:
                    c.score = DOUBTFUL_CAP
                    c.reasons.append("Another deposit or invoice fits almost as well")
                break
    return found


def assign(found: Iterable[Candidate]) -> list[Candidate]:
    """Best first (ties: nearer the expected date, then the older receivable); each
    deposit and each receivable once; nothing under SUGGEST_AT."""
    chosen: list[Candidate] = []
    used_tx: set[UUID] = set()
    used_r: set[UUID] = set()
    ranked = sorted(
        (c for c in found if c.score >= SUGGEST_AT),
        key=lambda c: (-c.score, c.distance, min(r.issued_on for r in c.receivables)),
    )
    for c in ranked:
        if c.tx.id in used_tx or c.receivable_ids & used_r:
            continue
        chosen.append(c)
        used_tx.add(c.tx.id)
        used_r |= c.receivable_ids
    return chosen


# --- running ----------------------------------------------------------------------------


@dataclass
class MatchRun:
    applied: int = 0
    suggested: int = 0
    reopened: int = 0
    paid: list[UUID] = field(default_factory=list)  # receivables paid without asking


async def _set_unpaid_status(
    provider: DataProvider, receivable: Receivable, status: ReceivableStatus
) -> None:
    if receivable.status != status:
        receivable.status = status
        await provider.receivables.update_receivable(receivable)


async def _heal(provider: DataProvider, books: Books) -> int:
    """Reopen receivables whose deposit is gone (deleted with its account, or moved to
    other books): their match no longer stands."""
    applied = {m.id for m in books.matches if m.status == MatchStatus.APPLIED}
    reopened = 0
    for r in books.receivables:
        if (
            r.status == ReceivableStatus.PAID
            and r.paid_by != PaidBy.MANUAL
            and r.match_id not in applied
        ):
            _clear_payment(r)
            await provider.receivables.update_receivable(r)
            reopened += 1
    return reopened


def _clear_payment(receivable: Receivable) -> None:
    receivable.status = ReceivableStatus.OPEN
    receivable.paid_on = None
    receivable.paid_amount = None
    receivable.paid_by = None
    receivable.match_id = None


async def run_matching(provider: DataProvider, profile: Profile | None) -> MatchRun:
    """Look for the deposits that pay this business's unpaid receivables; pay the sure
    ones, suggest the likely ones. Safe to run any time; personal books have none."""
    result = MatchRun()
    if not profile_service.is_business(profile) or profile is None:
        return result
    books = await load_books(provider, profile)
    result.reopened = await _heal(provider, books)
    if result.reopened:
        books = await load_books(provider, profile)
    chosen = assign(candidates(books))
    threshold = profile_service.match_threshold(profile)

    suggested = [m for m in books.matches if m.status == MatchStatus.SUGGESTED]
    by_pair = {(m.transaction_id, frozenset(m.receivable_ids)): m for m in suggested}
    kept: set[UUID] = set()
    reviewing: set[UUID] = set()
    receivables = {r.id: r for r in books.receivables}

    for c in chosen:
        existing = by_pair.get((c.tx.id, c.receivable_ids))
        match = existing or ReceivableMatch(
            user_id=profile.id,
            transaction_id=c.tx.id,
            receivable_ids=sorted(c.receivable_ids),
            score=c.score,
        )
        match.score, match.reasons = c.score, c.reasons
        if existing is not None:
            kept.add(existing.id)
        sure = threshold is not None and c.score >= threshold and c.exact
        if sure:
            await _apply(provider, profile, match, c.tx, DecidedBy.AUTO, PaidBy.AUTO, receivables)
            result.applied += 1
            result.paid.extend(c.receivable_ids)
            continue
        await provider.receivables.save_match(match)
        reviewing |= c.receivable_ids
        result.suggested += 1

    for m in suggested:
        if m.id not in kept:
            m.status = MatchStatus.SUPERSEDED
            await provider.receivables.save_match(m)
    for r in receivables.values():
        if r.is_unpaid:
            wanted = ReceivableStatus.NEEDS_REVIEW if r.id in reviewing else ReceivableStatus.OPEN
            await _set_unpaid_status(provider, r, wanted)
    return result


async def revenue_for(
    provider: DataProvider, profile: Profile, receivables: Sequence[Receivable]
) -> UUID | None:
    """Where the deposit that pays these receivables is filed: their app's revenue
    category when they all came from one app that has one, else the business's."""
    apps = {r.client_id for r in receivables}
    if len(apps) == 1 and (app_id := next(iter(apps))) is not None:
        app = await provider.api_clients.get_client(app_id)
        if app is not None and app.user_id == profile.id and app.revenue_category_id:
            return app.revenue_category_id
    return profile_service.revenue_category(profile)


async def _apply(
    provider: DataProvider,
    profile: Profile,
    match: ReceivableMatch,
    tx: Transaction,
    decided_by: DecidedBy,
    paid_by: PaidBy,
    receivables: dict[UUID, Receivable],
) -> None:
    """Pay the match's receivables with its deposit: file the deposit as revenue
    (remembering its category for undo) and learn the name the customer paid under."""
    match.status = MatchStatus.APPLIED
    match.decided_by = decided_by
    match.previous_category_id = tx.category_id
    await provider.receivables.save_match(match)

    members = [receivables[i] for i in match.receivable_ids if i in receivables]
    revenue = await revenue_for(provider, profile, members)
    default = profile_service.deposit_category(profile)
    if revenue and tx.category_id in (None, default):
        tx.category_id = revenue
        await provider.transactions.update_transaction(tx)

    single = len(members) == 1
    key = payer_key(tx)
    for r in members:
        r.status = ReceivableStatus.PAID
        r.paid_on = tx.date
        r.paid_amount = tx.amount if single else r.amount
        r.paid_by = paid_by
        r.match_id = match.id
        await provider.receivables.update_receivable(r)
        if key:
            await provider.receivables.add_payer_name(profile.id, customer_key(r), key)


# --- what you do on the Receivables page ------------------------------------------------


async def _receivable(
    provider: DataProvider, profile: Profile, receivable_id: UUID
) -> Receivable | None:
    found = await provider.receivables.get_receivable(receivable_id)
    return found if found is not None and found.user_id == profile.id else None


async def _suggestion(
    provider: DataProvider, profile: Profile, match_id: UUID
) -> ReceivableMatch | None:
    match = await provider.receivables.get_match(match_id)
    if match is None or match.user_id != profile.id or match.status != MatchStatus.SUGGESTED:
        return None
    return match


async def confirm(provider: DataProvider, profile: Profile, match_id: UUID) -> bool:
    """Yes, this deposit paid it. False when the suggestion has gone (another run
    replaced it, or it was already decided)."""
    match = await _suggestion(provider, profile, match_id)
    if match is None:
        return False
    tx = await provider.transactions.get_transaction(match.transaction_id)
    receivables = {
        r.id: r
        for r in await provider.receivables.list_receivables(profile.id, UNPAID)
        if r.id in match.receivable_ids
    }
    if tx is None or tx.user_id != profile.id or len(receivables) != len(match.receivable_ids):
        return False
    await _apply(provider, profile, match, tx, DecidedBy.YOU, PaidBy.CONFIRMED, receivables)
    await run_matching(provider, profile)
    return True


async def reject(provider: DataProvider, profile: Profile, match_id: UUID) -> bool:
    """Not this one: the pair is never suggested again, and the next best is looked for."""
    match = await _suggestion(provider, profile, match_id)
    if match is None:
        return False
    match.status = MatchStatus.REJECTED
    match.decided_by = DecidedBy.YOU
    await provider.receivables.save_match(match)
    await run_matching(provider, profile)
    return True


async def mark_unpaid(provider: DataProvider, profile: Profile, receivable_id: UUID) -> bool:
    """Undo a payment. A matched deposit gets its old category back (unless you changed
    it since) and isn't matched to these receivables again."""
    receivable = await _receivable(provider, profile, receivable_id)
    if receivable is None or receivable.status != ReceivableStatus.PAID:
        return False
    members = [receivable]
    if receivable.match_id is not None:
        match = await provider.receivables.get_match(receivable.match_id)
        if match is not None and match.status == MatchStatus.APPLIED:
            match.status = MatchStatus.REJECTED
            match.decided_by = DecidedBy.YOU
            await provider.receivables.save_match(match)
            others = await provider.receivables.list_receivables(profile.id)
            members = [r for r in others if r.id in match.receivable_ids]
            tx = await provider.transactions.get_transaction(match.transaction_id)
            revenue = await revenue_for(provider, profile, members)
            if tx is not None and tx.user_id == profile.id and tx.category_id == revenue:
                tx.category_id = match.previous_category_id
                await provider.transactions.update_transaction(tx)
    for r in members:
        _clear_payment(r)
        await provider.receivables.update_receivable(r)
    await run_matching(provider, profile)
    return True


def likely_in(books: Books, receivable: Receivable, limit: int = 8) -> list[Transaction]:
    """Deposits that could have paid ``receivable``, closest in amount and date first
    (for marking it paid by hand)."""
    taken = {m.transaction_id for m in books.matches if m.status == MatchStatus.APPLIED}
    options = [t for t in books.deposits if t.id not in taken and _in_range(t, receivable)]
    options.sort(
        key=lambda t: (abs(t.amount - receivable.amount), abs((t.date - receivable.expected).days))
    )
    return options[:limit]


async def likely_deposits(
    provider: DataProvider, profile: Profile, receivable: Receivable, limit: int = 8
) -> list[Transaction]:
    return likely_in(await load_books(provider, profile), receivable, limit)


def label(receivables: Sequence[Receivable]) -> str:
    """ "INV-1013 · Northwind Client", or "INV-1013, INV-1019 · Northwind Client"."""
    refs = ", ".join(r.reference or formatting.money(r.amount) for r in receivables)
    return f"{refs} · {receivables[0].customer_name}" if receivables else ""


async def paid_by_transactions(
    provider: DataProvider, profile_id: UUID, transaction_ids: Collection[UUID]
) -> dict[UUID, tuple[str, Receivable]]:
    """For deposits that paid receivables: what they paid ("INV-1013 · Northwind
    Client") and the first receivable, to link to it."""
    if not transaction_ids:
        return {}
    matches = await provider.receivables.list_matches(
        profile_id, [MatchStatus.APPLIED], transaction_ids=transaction_ids
    )
    if not matches:
        return {}
    receivables = {r.id: r for r in await provider.receivables.list_receivables(profile_id)}
    found: dict[UUID, tuple[str, Receivable]] = {}
    for m in matches:
        members = sorted(
            (receivables[i] for i in m.receivable_ids if i in receivables),
            key=lambda r: r.issued_on,
        )
        if members:
            found[m.transaction_id] = (label(members), members[0])
    return found


async def mark_paid(
    provider: DataProvider,
    profile: Profile,
    receivable_id: UUID,
    transaction_id: UUID | None = None,
    paid_on: date | None = None,
) -> bool:
    """Paid, by a deposit you chose from the likely ones, or with none (cash, or into
    an account Kash doesn't see)."""
    receivable = await _receivable(provider, profile, receivable_id)
    if receivable is None or not receivable.is_unpaid:
        return False
    if transaction_id is None:
        receivable.status = ReceivableStatus.PAID
        receivable.paid_on = paid_on or date.today()
        receivable.paid_amount = receivable.amount
        receivable.paid_by = PaidBy.MANUAL
        receivable.match_id = None
        await provider.receivables.update_receivable(receivable)
        await run_matching(provider, profile)
        return True
    if transaction_id not in {
        t.id for t in await likely_deposits(provider, profile, receivable, limit=SCAN_LIMIT)
    }:
        return False
    tx = await provider.transactions.get_transaction(transaction_id)
    if tx is None:
        return False
    found = score(tx, [receivable], {})
    match = ReceivableMatch(
        user_id=profile.id,
        transaction_id=tx.id,
        receivable_ids=[receivable.id],
        score=found.score if found else 0,
        reasons=["You chose this deposit"],
    )
    await _apply(
        provider, profile, match, tx, DecidedBy.YOU, PaidBy.CONFIRMED, {receivable.id: receivable}
    )
    await run_matching(provider, profile)
    return True


async def void(
    provider: DataProvider, profile: Profile, receivable_id: UUID, reason: VoidReason
) -> bool:
    """Cancelled, paid elsewhere or written off: final for this receivable."""
    receivable = await _receivable(provider, profile, receivable_id)
    if receivable is None or not receivable.is_unpaid:
        return False
    receivable.status = ReceivableStatus.VOID
    receivable.void_reason = reason
    receivable.voided_at = datetime.now(UTC)
    await provider.receivables.update_receivable(receivable)
    await run_matching(provider, profile)  # its suggestion, if any, is superseded
    return True


# --- what a connected app sends (the API, ADR-025) --------------------------------------


class AppConflict(Exception):
    """A change an app asked for that the receivable's state doesn't allow."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


@dataclass
class AppReceivable:
    """Everything an app sends for one receivable; what it leaves out is cleared."""

    customer_name: str
    customer_ref: str | None
    amount: Decimal
    issued_on: date
    due_on: date
    expected_on: date | None
    payer_hints: list[str]
    reference: str | None
    source_url: str | None


# A paid receivable keeps these: the payment was matched against them.
PAYMENT_FIELDS = ("amount", "issued_on", "due_on", "expected_on")


async def save_from_app(
    provider: DataProvider,
    profile: Profile,
    app: ApiClient,
    external_id: str,
    sent: AppReceivable,
) -> tuple[Receivable, bool]:
    """Create or replace an app's receivable by the app's own id. Returns it, and
    whether it's new. Sending the same thing again changes nothing, not even
    ``updated_at``. Raises AppConflict for a void receivable, and for a paid one whose
    amount or dates would change."""
    values = asdict(sent)
    existing = await provider.receivables.get_by_external(app.id, external_id)
    if existing is None:
        created = await provider.receivables.create_receivable(
            Receivable(user_id=profile.id, client_id=app.id, external_id=external_id, **values)
        )
        await run_matching(provider, profile)
        return await provider.receivables.get_receivable(created.id) or created, True
    if existing.status == ReceivableStatus.VOID:
        raise AppConflict(
            "receivable_void", "This receivable is void. A reissued invoice needs a new id."
        )
    if existing.status == ReceivableStatus.PAID and any(
        getattr(existing, name) != values[name] for name in PAYMENT_FIELDS
    ):
        raise AppConflict(
            "receivable_paid",
            "This receivable is paid. Undo the payment in Kash before changing its amount"
            " or dates.",
        )
    if all(getattr(existing, name) == value for name, value in values.items()):
        return existing, False
    saved = await provider.receivables.update_receivable(existing.model_copy(update=values))
    if saved.is_unpaid:  # scored again: its suggestions may no longer fit
        await run_matching(provider, profile)
        saved = await provider.receivables.get_receivable(saved.id) or saved
    return saved, False


async def void_from_app(
    provider: DataProvider, profile: Profile, receivable: Receivable, reason: VoidReason
) -> Receivable:
    """Stop expecting payment. Voiding again changes nothing; a paid receivable can't be."""
    if receivable.status == ReceivableStatus.VOID:
        return receivable
    if receivable.status == ReceivableStatus.PAID:
        raise AppConflict(
            "receivable_paid", "This receivable is paid. Undo the payment in Kash to void it."
        )
    await void(provider, profile, receivable.id, reason)
    return await provider.receivables.get_receivable(receivable.id) or receivable


async def release_account(provider: DataProvider, profile_id: UUID, account_id: UUID) -> int:
    """Before an account moves to other books: its deposits stop paying this business's
    receivables, which reopen. Returns how many reopened."""
    matches = await provider.receivables.list_matches(profile_id, LIVE)
    if not matches:
        return 0
    tx_ids = {
        t.id
        for t in await provider.transactions.list_transactions(
            profile_id, account_id=account_id, limit=SCAN_LIMIT
        )
    }
    reopened = 0
    for m in matches:
        if m.transaction_id not in tx_ids:
            continue
        was_applied = m.status == MatchStatus.APPLIED
        m.status = MatchStatus.SUPERSEDED
        await provider.receivables.save_match(m)
        for receivable_id in m.receivable_ids:
            r = await provider.receivables.get_receivable(receivable_id)
            if r is None:
                continue
            if was_applied and r.status == ReceivableStatus.PAID and r.match_id == m.id:
                _clear_payment(r)
                await provider.receivables.update_receivable(r)
                reopened += 1
            elif r.status == ReceivableStatus.NEEDS_REVIEW:
                await _set_unpaid_status(provider, r, ReceivableStatus.OPEN)
    return reopened


def overdue(receivable: Receivable, today: date) -> bool:
    return receivable.is_unpaid and receivable.due_on < today


@dataclass
class Summary:
    """What's owed, what's late, and how many payments wait for you (dashboard card)."""

    open_total: Decimal = Decimal("0")
    open_count: int = 0
    overdue_total: Decimal = Decimal("0")
    overdue_count: int = 0
    review_count: int = 0


def summarize(receivables: Iterable[Receivable], today: date) -> Summary:
    found = Summary()
    for r in receivables:
        if not r.is_unpaid:
            continue
        found.open_total += r.amount
        found.open_count += 1
        if overdue(r, today):
            found.overdue_total += r.amount
            found.overdue_count += 1
        if r.status == ReceivableStatus.NEEDS_REVIEW:
            found.review_count += 1
    return found
