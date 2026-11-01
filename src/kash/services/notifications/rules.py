"""What each alert watches for, and the words it uses.

Each rule looks at the household's data as it is now and lists everything that
qualifies; the checker works out what's new for each person. A rule's key decides when it
can fire again, so a rule never needs to remember anything. Text names a bill or account
but never an amount: notifications can appear on a locked phone (ADR-021).
"""

from collections import defaultdict
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

from kash.domain.models import (
    Account,
    BankConnection,
    BankConnectionStatus,
    Bill,
    BillOccurrence,
    BillOccurrenceStatus,
    BillStatus,
)
from kash.domain.protocols import DataProvider
from kash.owner import OWNER_USER_ID
from kash.services.ledger import as_counted, income_category_ids, needs_category
from kash.services.notifications.prefs import NotificationPrefs
from kash.services.notifications.push import Message
from kash.services.scheduler import Schedule

BILL_LOOKBACK_DAYS = 60  # older missed bills stay quiet, so turning this on doesn't flood
CATEGORY_LOOKBACK_DAYS = 30
STALL_DAYS = 3  # a bank's data this old means it stopped updating (see stalled_banks)
MIN_SYNC_GRACE = timedelta(hours=6)
UNSCHEDULED_SYNC_GRACE = timedelta(hours=24)
MAX_TRANSACTIONS = 100_000
MAX_NAMES = 3
TTL_DAILY = 24 * 3600
TTL_SYNC = 6 * 3600


@dataclass(frozen=True)
class Alert:
    key: str  # told once per key (see Rule)
    name: str  # what a grouped message lists
    text: str  # the message when this is the only one


class Facts:
    """The household's data during one check, read once however many people want it."""

    def __init__(self, provider: DataProvider, schedule: Schedule, now: datetime):
        self.provider = provider
        self.schedule = schedule
        self.now = now
        self.today = now.date()
        self._loaded: dict[str, Any] = {}

    async def _once(self, name: str, load: Callable[[], Awaitable[Any]]) -> Any:
        if name not in self._loaded:
            self._loaded[name] = await load()
        return self._loaded[name]

    async def bills(self) -> list[tuple[Bill, list[BillOccurrence]]]:
        async def load() -> list[tuple[Bill, list[BillOccurrence]]]:
            bills = await self.provider.bills.list_bills(OWNER_USER_ID, status=BillStatus.ACTIVE)
            return [(b, await self.provider.bills.list_occurrences(b.id)) for b in bills]

        result: list[tuple[Bill, list[BillOccurrence]]] = await self._once("bills", load)
        return result

    async def accounts(self) -> list[Account]:
        result: list[Account] = await self._once(
            "accounts", lambda: self.provider.accounts.list_accounts(OWNER_USER_ID)
        )
        return result

    async def connections(self) -> list[BankConnection]:
        result: list[BankConnection] = await self._once(
            "connections",
            lambda: self.provider.bank_connections.list_connections(OWNER_USER_ID),
        )
        return result


def _aware(value: datetime) -> datetime:
    """SQLite gives back UTC times without a zone."""
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _days(count: int) -> str:
    return "1 day" if count == 1 else f"{count} days"


# --- Bills ---------------------------------------------------------------------------


def _reported_on(account: Account, connection: BankConnection | None) -> datetime | None:
    """When the bank last spoke for this account: its own date, else our last sync."""
    return account.balance_as_of or (connection.last_synced_at if connection else None)


async def _bank_data_reaches(facts: Facts, bill: Bill, day: date) -> bool:
    """Whether a payment made by ``day`` could have been seen. If the bank stopped
    updating, "no payment" means nothing, so the alert waits rather than cry wolf.
    Banks report once a day at a time of their choosing, so yesterday's data will do."""
    linked = [a for a in await facts.accounts() if a.connection_id is not None]
    if bill.account_id is not None:
        account = next((a for a in await facts.accounts() if a.id == bill.account_id), None)
        if account is None or account.connection_id is None:
            return True  # kept by hand, so there's nothing to wait for
        linked = [account]
    connections = {c.id: c for c in await facts.connections()}
    for account in linked:
        reported = _reported_on(account, connections.get(account.connection_id))  # type: ignore[arg-type]
        if reported is None or _aware(reported).date() < day - timedelta(days=1):
            return False
    return True


async def bills_overdue(facts: Facts, prefs: NotificationPrefs) -> list[Alert]:
    alerts = []
    for bill, occurrences in await facts.bills():
        for occ in occurrences:
            if occ.status not in (BillOccurrenceStatus.UPCOMING, BillOccurrenceStatus.MISSED):
                continue
            late = (facts.today - occ.due_date).days
            if not prefs.overdue_days <= late <= BILL_LOOKBACK_DAYS:
                continue
            if await _bank_data_reaches(facts, bill, occ.due_date + timedelta(prefs.overdue_days)):
                text = f"{bill.name} is {_days(late)} overdue"
                alerts.append((occ.due_date, Alert(f"{bill.id}:{occ.due_date}", bill.name, text)))
    # Newest first: a bill overdue twice is described by its latest due date.
    return [alert for _, alert in sorted(alerts, key=lambda a: a[0], reverse=True)]


async def bills_due(facts: Facts, prefs: NotificationPrefs) -> list[Alert]:
    alerts = []
    for bill, occurrences in await facts.bills():
        for occ in occurrences:
            left = (occ.due_date - facts.today).days
            if occ.status != BillOccurrenceStatus.UPCOMING or not 0 <= left <= prefs.due_days:
                continue
            when = {0: "today", 1: "tomorrow"}.get(left, f"in {left} days")
            alerts.append(
                Alert(f"{bill.id}:{occ.due_date}", bill.name, f"{bill.name} is due {when}")
            )
    return alerts


# --- Sync ----------------------------------------------------------------------------


def _sync_grace(schedule: Schedule) -> timedelta:
    """How long a failure may last before it's worth a buzz: long enough for scheduled
    syncs to fix a passing fault, since a failed run is retried."""
    if schedule.runs and schedule.mode != "cron" and schedule.interval:
        return max(MIN_SYNC_GRACE, 2 * timedelta(hours=schedule.interval))
    return UNSCHEDULED_SYNC_GRACE


async def stalled_banks(facts: Facts) -> list[Alert]:
    """Banks whose data stopped moving while syncs still succeed.

    SimpleFIN can stop refreshing one bank and report no error at all, so the connection
    stays healthy; only the date the bank last reported gives it away. A bank counts when
    all its accounts have gone quiet, so one dormant account at a working bank doesn't.
    """
    healthy = {
        c.id: c for c in await facts.connections() if c.status == BankConnectionStatus.ACTIVE
    }
    banks: dict[str, list[Account]] = defaultdict(list)
    for account in await facts.accounts():
        connection = healthy.get(account.connection_id) if account.connection_id else None
        if connection is None or account.balance_as_of is None:
            continue
        if account.external_id in connection.retired_account_ids:
            continue
        banks[account.institution_id or str(connection.id)].append(account)

    alerts = []
    for bank, accounts in banks.items():
        reported = max(_aware(a.balance_as_of) for a in accounts if a.balance_as_of)
        quiet = (facts.now - reported).days
        if quiet < STALL_DAYS:
            continue
        name = accounts[0].name
        subject = f"{name} and {len(accounts) - 1} more" if len(accounts) > 1 else name
        verb = "haven't" if len(accounts) > 1 else "hasn't"
        key = f"stall:{bank}:{reported:%Y%m%d%H%M}"[:120]
        alerts.append(Alert(key, name, f"{subject} {verb} updated in {_days(quiet)}"))
    return alerts


async def sync_problems(facts: Facts, prefs: NotificationPrefs) -> list[Alert]:
    """Never reads ``last_error_message``: a healthy sync with warnings has one too. Each
    key holds the last good sync, so the next failure after a recovery alerts again."""
    grace = _sync_grace(facts.schedule)
    alerts = []
    for connection in await facts.connections():
        status = connection.status
        last_good = connection.last_synced_at or connection.created_at
        age = facts.now - _aware(last_good)
        text = None
        if status == BankConnectionStatus.REAUTH_REQUIRED:
            text = f"{connection.institution_name} needs you to reconnect"
        elif status == BankConnectionStatus.ERROR and age >= grace:
            text = f"{connection.institution_name} can't sync"
        elif status == BankConnectionStatus.ACTIVE and facts.schedule.runs and age >= 2 * grace:
            text = f"{connection.institution_name} can't sync"  # e.g. stuck at a rate limit
        if text:
            key = f"{connection.id}:{status.value}:{last_good:%Y%m%d%H%M}"
            alerts.append(Alert(key, connection.institution_name, text))
    return alerts + await stalled_banks(facts)


# --- Categories and budgets ----------------------------------------------------------


async def transactions_needing_a_category(facts: Facts, prefs: NotificationPrefs) -> list[Alert]:
    """One key per transaction, so this only comes back when there's something new."""
    provider = facts.provider
    categories = await provider.categories.list_categories(OWNER_USER_ID, include_hidden=True)
    groups = await provider.categories.list_groups(OWNER_USER_ID)
    income = income_category_ids(groups, categories)
    transfers = {c.id for c in categories if c.is_transfer}
    accounts: dict[UUID, Account] = {a.id: a for a in await facts.accounts()}
    start = facts.today - timedelta(days=CATEGORY_LOOKBACK_DAYS)
    transactions = await provider.transactions.list_transactions(
        OWNER_USER_ID, start_date=start, limit=MAX_TRANSACTIONS
    )
    waiting = [
        t
        for t in transactions
        if as_counted(t, accounts.get(t.account_id), income) is not None
        and needs_category(t, transfers)
    ]
    count = len(waiting)
    text = (
        "1 transaction needs a category" if count == 1 else f"{count} transactions need a category"
    )
    return [Alert(str(t.id), "transactions", text) for t in waiting]


async def budgets_exceeded(facts: Facts, prefs: NotificationPrefs) -> list[Alert]:
    """Once a month per category, and again if one that got close then goes over."""
    period = f"{facts.today:%Y-%m}"
    alerts = []
    for line in await facts.provider.budgets.get_budget_progress(OWNER_USER_ID, period):
        over = line.pct_used > Decimal(100)
        if not over and (prefs.budget_percent >= 100 or line.pct_used < prefs.budget_percent):
            continue
        name = line.category_name
        text = (
            f"{name} is over budget"
            if over
            else f"{name} is past {prefs.budget_percent}% of its budget"
        )
        state = "over" if over else "near"
        alerts.append(Alert(f"{line.category_id}:{period}:{state}", name, text))
    return alerts


# --- Putting a message together ------------------------------------------------------


@dataclass(frozen=True)
class Rule:
    kind: str
    find: Callable[[Facts, NotificationPrefs], Awaitable[list[Alert]]]
    enabled: Callable[[NotificationPrefs], bool]
    title: str  # for one thing
    grouped_title: str  # for several
    url: str  # {start}: the first day a rule looks at
    daily: bool = True  # else: every hour, with the check
    ttl: int = TTL_DAILY


RULES = (
    Rule(
        "bill_overdue",
        bills_overdue,
        lambda p: p.bill_overdue,
        "Bill overdue",
        "{count} bills overdue",
        "/bills",
    ),
    Rule(
        "bill_due",
        bills_due,
        lambda p: p.bill_due,
        "Bill due soon",
        "{count} bills due soon",
        "/bills",
    ),
    Rule(
        "needs_category",
        transactions_needing_a_category,
        lambda p: p.needs_category,
        "Transactions to review",
        "Transactions to review",
        "/transactions?category_id=none&start={start}",
    ),
    Rule(
        "budget",
        budgets_exceeded,
        lambda p: p.budget,
        "Budget alert",
        "{count} budget alerts",
        "/budget",
    ),
    Rule(
        "sync",
        sync_problems,
        lambda p: p.sync,
        "Bank sync problem",
        "{count} bank sync problems",
        "/accounts",
        daily=False,
        ttl=TTL_SYNC,
    ),
)


def _list_names(names: list[str]) -> str:
    """``Netflix, Rent and 1 more``."""
    shown = names[:MAX_NAMES]
    if len(names) > MAX_NAMES:
        return f"{', '.join(shown)} and {len(names) - MAX_NAMES} more"
    return f"{', '.join(shown[:-1])} and {shown[-1]}"


def build_message(rule: Rule, alerts: Iterable[Alert], today: date) -> Message:
    """One notification per kind: specific for one thing, a count and names for several."""
    new = list(alerts)
    names = list(dict.fromkeys(a.name for a in new))
    if len(names) == 1:
        title, body = rule.title, new[0].text
    else:
        title, body = rule.grouped_title.format(count=len(names)), _list_names(names)
    start = today - timedelta(days=CATEGORY_LOOKBACK_DAYS)
    return Message(
        title=title,
        body=body,
        url=rule.url.format(start=start),
        tag=f"{rule.kind}-{today}",
        ttl=rule.ttl,
    )
