"""AI categorization pipeline, phase B: suggestions only (docs/AI_PLAN.md).

1. Eligible: no category, posted, not ignored, not a transfer (paired or flagged),
   amount ≠ 0, active account, never sent before. Rules and transfer linking have
   already run, so anything they could categorize never gets here.
2. Ambiguous payments (the "ai_exclusion" list) are set aside for the user.
3. The rest is grouped by merchant + money in/out; one representative per group
   is sent, in batches, within the monthly limit.
4. Every transaction gets a suggestion row: "pending" (for review) or "unknown".
   Nothing is applied without the user's click in this phase.
"""

from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from uuid import UUID

from kash.domain.models import (
    AIRun,
    AISuggestion,
    Category,
    Rule,
    SuggestionStatus,
    Transaction,
    UserSettings,
)
from kash.domain.protocols import DataProvider
from kash.services.ai.exclusions import load_exclusions, matching_exclusion
from kash.services.ai.prompt import Group, build_request, parse_reply
from kash.services.ai.providers import AIClient, AIProviderError, Connection
from kash.services.bills.merchant import normalize_merchant, transaction_merchant
from kash.services.ledger import income_category_ids
from kash.services.rules.engine import normalize_text
from kash.services.security import decrypt_credentials

SUGGEST_MIN = 0.5  # below this (or "unknown") nothing is shown for review
BATCH_SIZE = 25  # merchant groups per request
MAX_GROUPS_PER_RUN = 50  # per click; the rest waits for the next run
MAX_EXAMPLES = 30
DEFAULT_MONTHLY_LIMIT = 500
SCAN_LIMIT = 100_000


def saved_key(saved: UserSettings) -> tuple[str, bool]:
    """(decrypted key or "", whether a stored key can't be read anymore)."""
    if not saved.ai_api_key_encrypted:
        return "", False
    try:
        return decrypt_credentials(saved.ai_api_key_encrypted), False
    except ValueError:
        return "", True  # DATA_ENCRYPTION_KEY / SECRET_KEY changed since it was saved


def connection_for(saved: UserSettings) -> Connection | None:
    """The saved connection when AI is on and complete, else None."""
    if not saved.ai_enabled or not saved.ai_provider or not saved.ai_model:
        return None
    try:
        return Connection.build(
            saved.ai_provider, saved.ai_base_url or "", saved.ai_model, saved_key(saved)[0]
        )
    except AIProviderError:
        return None


def eligible(
    tx: Transaction, active_accounts: set[UUID], transfer_ids: set[UUID], sent: set[UUID]
) -> bool:
    """May this transaction be considered for AI categorization at all?"""
    return (
        tx.category_id is None
        and not tx.is_pending
        and not tx.is_ignored
        and not tx.is_transfer
        and tx.matched_transfer_id is None
        and tx.amount != 0
        and tx.account_id in active_accounts
        and tx.id not in sent
    )


def group_key(tx: Transaction) -> str:
    merchant = (
        normalize_merchant(transaction_merchant(tx))
        or normalize_text(tx.clean_description or tx.original_description)[:40]
    )
    return f"{merchant}|{'in' if tx.amount > 0 else 'out'}"


@dataclass
class Candidates:
    groups: list[Group]
    excluded: list[tuple[Transaction, Rule]]
    categories: list[Category]  # what the AI may choose from
    income_ids: set[UUID]
    account_types: dict[UUID, str]
    examples: list[tuple[str, UUID]]

    @property
    def transaction_count(self) -> int:
        return sum(len(g.transactions) for g in self.groups)


def _examples(
    txs: list[Transaction], allowed: set[UUID], transfer_ids: set[UUID]
) -> list[tuple[str, UUID]]:
    """The user's most frequent "merchant → category" pairs (decision 1 in AI_PLAN.md)."""
    pairs: Counter[tuple[str, UUID]] = Counter()
    for tx in txs:
        if tx.category_id in allowed and not tx.is_transfer and tx.category_id not in transfer_ids:
            merchant = normalize_merchant(transaction_merchant(tx))
            if merchant:
                pairs[(merchant, tx.category_id)] += 1  # type: ignore[index]
    best: dict[str, tuple[int, UUID]] = {}
    for (merchant, cat_id), n in pairs.most_common():
        best.setdefault(merchant, (n, cat_id))
    ranked = sorted(best.items(), key=lambda kv: -kv[1][0])[:MAX_EXAMPLES]
    return [(merchant, cat_id) for merchant, (_, cat_id) in ranked]


async def find_candidates(provider: DataProvider, user_id: UUID) -> Candidates:
    """Everything the AI could be asked about right now (nothing is sent here)."""
    accounts = await provider.accounts.list_accounts(user_id)
    groups_list = await provider.categories.list_groups(user_id)
    all_categories = await provider.categories.list_categories(user_id, include_hidden=True)
    transfer_ids = {c.id for c in all_categories if c.is_transfer}
    allowed = [c for c in all_categories if not c.is_hidden and not c.is_transfer]
    txs = await provider.transactions.list_transactions(user_id, limit=SCAN_LIMIT)
    sent = await provider.ai.sent_transaction_ids(user_id)
    exclusions = await load_exclusions(provider, user_id)
    active = {a.id for a in accounts if a.is_active}

    by_key: dict[str, list[Transaction]] = {}
    excluded: list[tuple[Transaction, Rule]] = []
    for tx in txs:
        if not eligible(tx, active, transfer_ids, sent):
            continue
        rule = matching_exclusion(tx, exclusions)
        if rule is not None:
            excluded.append((tx, rule))
        else:
            by_key.setdefault(group_key(tx), []).append(tx)

    groups = [Group(key, members) for key, members in by_key.items()]
    groups.sort(key=lambda g: (-len(g.transactions), -g.sample.date.toordinal()))
    excluded.sort(key=lambda pair: pair[0].date, reverse=True)
    return Candidates(
        groups=groups,
        excluded=excluded,
        categories=allowed,
        income_ids=income_category_ids(groups_list, all_categories),
        account_types={a.id: a.account_type.value for a in accounts},
        examples=_examples(txs, {c.id for c in allowed}, transfer_ids),
    )


def month_start(today: date | None = None) -> datetime:
    today = today or date.today()
    return datetime(today.year, today.month, 1, tzinfo=UTC)


async def remaining_this_month(provider: DataProvider, user_id: UUID, saved: UserSettings) -> int:
    limit = saved.ai_monthly_limit or DEFAULT_MONTHLY_LIMIT
    used = await provider.ai.items_sent_since(user_id, month_start())
    return max(0, limit - used)


@dataclass
class RunSummary:
    groups_sent: int = 0
    suggestions: int = 0  # transactions with a category to review
    unknown: int = 0
    error: str | None = None
    limit_reached: bool = False
    run: AIRun | None = None
    notes: list[str] = field(default_factory=list)


def _suggestions_for(
    results_group: Group,
    category: Category | None,
    confidence: float,
    reason: str | None,
    rule_pattern: str | None,
    user_id: UUID,
    conn: Connection,
) -> list[AISuggestion]:
    status = (
        SuggestionStatus.PENDING
        if category is not None and confidence >= SUGGEST_MIN
        else SuggestionStatus.UNKNOWN
    )
    return [
        AISuggestion(
            user_id=user_id,
            transaction_id=tx.id,
            category_id=category.id if category else None,
            confidence=round(confidence, 3),
            reason=reason,
            rule_pattern=rule_pattern,
            status=status,
            provider=conn.provider,
            model=conn.model,
        )
        for tx in results_group.transactions
    ]


async def run(
    provider: DataProvider,
    user_id: UUID,
    client: AIClient,
    trigger: str = "manual",
    max_groups: int = MAX_GROUPS_PER_RUN,
) -> RunSummary:
    """Ask the AI about up to ``max_groups`` merchant groups and record suggestions."""
    saved = await provider.settings.get_settings(user_id)
    summary = RunSummary()
    remaining = await remaining_this_month(provider, user_id, saved)
    if remaining <= 0:
        summary.limit_reached = True
        return summary
    candidates = await find_candidates(provider, user_id)
    groups = candidates.groups[: min(max_groups, remaining)]
    if not groups:
        return summary

    conn = client.conn
    ai_run = AIRun(user_id=user_id, trigger=trigger, provider=conn.provider, model=conn.model)
    for start in range(0, len(groups), BATCH_SIZE):
        batch = groups[start : start + BATCH_SIZE]
        request = build_request(
            batch,
            candidates.categories,
            candidates.income_ids,
            candidates.account_types,
            candidates.examples,
        )
        try:
            reply = await client.chat_json(request.system, request.user, 120 * len(batch) + 200)
        except AIProviderError as exc:
            ai_run.status = "partial" if ai_run.requests else "error"
            ai_run.error = str(exc)[:255]
            summary.error = str(exc)
            break
        ai_run.requests += 1
        ai_run.items_sent += len(batch)
        ai_run.transactions_covered += sum(len(g.transactions) for g in batch)
        ai_run.prompt_tokens += reply.prompt_tokens
        ai_run.completion_tokens += reply.completion_tokens
        new: list[AISuggestion] = []
        for r in parse_reply(request, reply.data):
            new += _suggestions_for(
                r.group, r.category, r.confidence, r.reason, r.rule_pattern, user_id, conn
            )
        await provider.ai.save_suggestions(new)
        summary.groups_sent += len(batch)
        summary.suggestions += sum(1 for s in new if s.status == SuggestionStatus.PENDING)
        summary.unknown += sum(1 for s in new if s.status == SuggestionStatus.UNKNOWN)

    if ai_run.requests or ai_run.error:
        summary.run = await provider.ai.save_run(ai_run)
    summary.limit_reached = remaining < len(candidates.groups)
    return summary


async def decide(
    provider: DataProvider,
    user_id: UUID,
    suggestion_ids: list[UUID],
    category_id: UUID | None,
) -> int:
    """Apply ``category_id`` to these suggestions' transactions (None = skip them).

    Only pending suggestions of this user are touched, and only transactions that
    are still uncategorized get the category. Returns how many were categorized.
    """
    if category_id is not None:
        category = await provider.categories.get_category(category_id)
        if category is None or category.user_id != user_id or category.is_hidden:
            raise ValueError("Unknown category.")
    now = datetime.now(UTC)
    applied = 0
    resolved: list[AISuggestion] = []
    for s in await provider.ai.get_suggestions(suggestion_ids):
        if s.user_id != user_id or s.status != SuggestionStatus.PENDING:
            continue
        if category_id is None:
            s.status = SuggestionStatus.REJECTED
        else:
            tx = await provider.transactions.get_transaction(s.transaction_id)
            if tx is not None and tx.category_id is None:
                tx.category_id = category_id
                await provider.transactions.update_transaction(tx)
                applied += 1
            s.status = (
                SuggestionStatus.ACCEPTED
                if category_id == s.category_id
                else SuggestionStatus.CHANGED
            )
        s.resolved_at = now
        resolved.append(s)
    await provider.ai.save_suggestions(resolved)
    return applied
