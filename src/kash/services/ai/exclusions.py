"""Ambiguous payments that are never sent to the AI (docs/AI_PLAN.md).

"Zelle" can be income, a reimbursement, rent or a transfer, so the description
alone says nothing. Such transactions are kept out of AI categorization and
listed for the user to review instead.

The list is data: ordinary rules with ``rule_type="ai_exclusion"`` and no
actions, matched with the same engine as categorization rules. Defaults are
added once per install; later they can be edited like other rules (phase D).
Transfers between the user's own accounts are still found by transfer linking,
which runs before any of this.
"""

from typing import Any, Final
from uuid import UUID

from kash.domain.models import Rule, Transaction
from kash.domain.protocols import DataProvider
from kash.services.rules.engine import conditions_match

EXCLUSION: Final = "ai_exclusion"

# (name, regex matched against the description and the merchant/payee)
DEFAULT_EXCLUSIONS: tuple[tuple[str, str], ...] = (
    (
        "Person-to-person payments",
        r"ZELLE|VENMO|CASH ?/? ?APP|SQUARE CASH|XOOM|APPLE CASH|REMITLY|WESTERN UNION"
        r"|MONEYGRAM|PAYPAL.{0,20}(TRANSFER|XFER)",
    ),
    (
        "Transfers, deposits and cash",
        r"TRANSFER (FROM|TO|RECEIVED)|FUNDS TRANSFER|INTERNAL TRANSFER|ONLINE TRANSFER"
        r"|MOBILE DEPOSIT|CHECK DEPOSIT|CHECK #|ATM (DEPOSIT|WITHDRAWAL)"
        r"|CASH (DEPOSIT|WITHDRAWAL)|^DEPOSIT$",
    ),
)


def _conditions(pattern: str) -> list[dict[str, Any]]:
    return [
        {"field": "description", "op": "regex", "value": pattern},
        {"field": "merchant", "op": "regex", "value": pattern},
    ]


def default_exclusion_rules(user_id: UUID) -> list[Rule]:
    return [
        Rule(
            user_id=user_id,
            name=name,
            rule_type=EXCLUSION,
            priority=i,
            conditions_op="or",
            conditions=_conditions(pattern),  # type: ignore[arg-type]
            actions=[],
            config={"origin": "default", "ai_action": "never_send"},
        )
        for i, (name, pattern) in enumerate(DEFAULT_EXCLUSIONS)
    ]


async def ensure_default_exclusions(provider: DataProvider, user_id: UUID) -> int:
    """Add the default list once per install (not again if the user deletes it)."""
    settings = await provider.settings.get_settings(user_id)
    if settings.ai_exclusions_seeded:
        return 0
    rules = default_exclusion_rules(user_id)
    for rule in rules:
        await provider.rules.create_rule(rule)
    await provider.settings.save_settings(
        settings.model_copy(update={"ai_exclusions_seeded": True})
    )
    return len(rules)


async def load_exclusions(provider: DataProvider, user_id: UUID) -> list[Rule]:
    return [r for r in await provider.rules.list_rules(user_id, rule_type=EXCLUSION) if r.is_active]


def matching_exclusion(tx: Transaction, rules: list[Rule]) -> Rule | None:
    """The first exclusion rule that matches ``tx`` (None = the AI may see it)."""
    for rule in sorted(rules, key=lambda r: (r.priority, str(r.id))):
        if conditions_match(rule.conditions_op, [dict(c) for c in rule.conditions_data], tx):
            return rule
    return None
