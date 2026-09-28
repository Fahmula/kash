"""Pure rule evaluation and execution engine for transaction categorization and normalization.

Implements Securo-compatible matching logic:
- Unicode accent stripping and case-insensitive normalization
- Comprehensive string operators: contains, not_contains, starts_with, ends_with,
  equals, not_equals, regex
- Numeric and date operators: gt, gte, lt, lte
- Nested condition groups allowing mixed AND / OR boolean logic
- Priority-ordered action processing with category collision protection
"""

import re
import unicodedata
from collections.abc import Collection, Sequence
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from uuid import UUID

from kash.domain.models import Rule, Transaction


def strip_accents(text: str) -> str:
    """Remove diacritics / accents, preserving original case."""
    nfkd = unicodedata.normalize("NFKD", text)
    return "".join(c for c in nfkd if not unicodedata.combining(c))


def normalize_text(text: str) -> str:
    """Normalize text: uppercase and remove diacritics for uniform matching."""
    return strip_accents(text.upper())


def compile_rule_regex(pattern: str) -> re.Pattern[str]:
    """Compile regular expression with case-insensitivity and ReDoS safety checks."""
    pattern_str = str(pattern or "").strip()
    if not pattern_str:
        raise ValueError("Regular expression cannot be empty")

    if len(pattern_str) > 500:
        raise ValueError("Regular expression pattern is too long (max 500 characters)")

    # Strip accents from pattern while preserving regex escape syntax and case flags
    effective_pattern = strip_accents(pattern_str)
    try:
        compiled = re.compile(effective_pattern, re.IGNORECASE)
    except re.error as exc:
        raise ValueError(f"Invalid regular expression syntax: {exc}") from exc

    # Reject patterns that match the empty string (would match every single transaction)
    if compiled.search("") is not None:
        raise ValueError("Regular expression must not match an empty string")

    return compiled


def _to_decimal(val: object) -> Decimal:
    """Safely convert any value to Decimal; returns Decimal(0) on failure."""
    try:
        return Decimal(str(val))
    except (InvalidOperation, TypeError, ValueError):
        return Decimal("0.0000")


def _to_date(val: object) -> date | None:
    """Safely convert date, datetime, or ISO string to date."""
    if isinstance(val, datetime):
        return val.date()
    if isinstance(val, date):
        return val
    if isinstance(val, str):
        try:
            return date.fromisoformat(val.strip())
        except ValueError:
            return None
    return None


def match_condition(condition: dict, tx: Transaction) -> bool:
    """Evaluate a single leaf condition against a transaction."""
    field = condition.get("field", "")
    op = condition.get("op", "")
    value = condition.get("value")

    # Reject null, empty string, or whitespace-only values to prevent accidental universal matches
    if value is None or (isinstance(value, str) and not value.strip()):
        return False

    # Extract field from transaction, supporting aliases
    if field in ("clean_description", "description"):
        tx_val = tx.clean_description or tx.original_description or ""
    elif field == "original_description":
        tx_val = tx.original_description or ""
    elif field in ("merchant", "merchant_name"):
        tx_val = tx.merchant_name or ""
    elif field == "notes":
        tx_val = tx.notes or ""
    elif field == "type":
        tx_val = tx.type.value if hasattr(tx.type, "value") else str(tx.type)
    elif field == "account_id":
        tx_val = str(tx.account_id)
    elif field == "date":
        tx_val = tx.date
    elif field == "amount":
        tx_val = tx.amount
    elif field in ("status", "is_pending"):
        tx_val = "pending" if tx.is_pending else "posted"
    else:
        tx_val = getattr(tx, field, None)

    # String operators
    if op in (
        "contains",
        "not_contains",
        "starts_with",
        "ends_with",
        "equals",
        "not_equals",
        "regex",
    ):
        tx_str = normalize_text(str(tx_val or ""))
        val_str = normalize_text(str(value or ""))

        if op == "contains":
            return val_str in tx_str
        if op == "not_contains":
            return val_str not in tx_str
        if op == "starts_with":
            return tx_str.startswith(val_str)
        if op == "ends_with":
            return tx_str.endswith(val_str)
        if op == "equals":
            return tx_str == val_str
        if op == "not_equals":
            return tx_str != val_str
        if op == "regex":
            try:
                compiled = compile_rule_regex(str(value or ""))
                return compiled.search(tx_str) is not None
            except ValueError:
                return False

    # Numeric and date operators
    if op in ("gt", "gte", "lt", "lte"):
        if field == "date":
            tx_date = _to_date(tx_val)
            val_date = _to_date(value)
            if tx_date is None or val_date is None:
                return False
            if op == "gt":
                return tx_date > val_date
            if op == "gte":
                return tx_date >= val_date
            if op == "lt":
                return tx_date < val_date
            if op == "lte":
                return tx_date <= val_date

        tx_num = _to_decimal(tx_val)
        val_num = _to_decimal(value)
        if op == "gt":
            return tx_num > val_num
        if op == "gte":
            return tx_num >= val_num
        if op == "lt":
            return tx_num < val_num
        if op == "lte":
            return tx_num <= val_num

    return False


def _is_group(node: dict) -> bool:
    """Check if node carries its own nested conditions list."""
    return isinstance(node, dict) and isinstance(node.get("conditions"), list)


def _match_group(group: dict, tx: Transaction) -> bool:
    """Evaluate one nested condition group joined by its own operator ('and' or 'or')."""
    conditions = group.get("conditions") or []
    if not conditions:
        return False
    results = [match_condition(c, tx) for c in conditions]
    if group.get("op", "and").lower() == "or":
        return any(results)
    return all(results)


def evaluate_conditions(conditions_op: str, conditions: list[dict], tx: Transaction) -> bool:
    """Evaluate all condition nodes (leaves or nested groups) against transaction."""
    if not conditions:
        return False

    results: list[bool] = []
    for node in conditions:
        node_dict = node if isinstance(node, dict) else node.model_dump()
        if _is_group(node_dict):
            results.append(_match_group(node_dict, tx))
        else:
            results.append(match_condition(node_dict, tx))

    if conditions_op.lower() == "or":
        return any(results)
    return all(results)


def merge_notes(existing: str | None, incoming: str | None) -> str:
    """Merge note strings token by token without duplicate tags or phrases."""
    ext = (existing or "").strip()
    inc = (incoming or "").strip()
    if not ext:
        return inc
    if not inc:
        return ext

    existing_tokens = ext.split()
    incoming_tokens = inc.split()
    new_tokens = [tok for tok in incoming_tokens if tok not in existing_tokens]
    if not new_tokens:
        return ext
    return f"{ext} {' '.join(new_tokens)}"


def apply_rule_actions(
    actions: Sequence[dict],
    tx: Transaction,
    category_already_set: bool,
    *,
    hidden_category_ids: Collection[UUID] | None = None,
    overwrite_existing_category: bool = False,
) -> bool:
    """Apply rule actions in-place to transaction.

    Returns updated category_already_set flag.
    - If category_already_set is True and overwrite_existing_category is False,
      set_category is skipped to preserve higher-priority categorization.
    - If a target category is in hidden_category_ids, it is skipped.
    """
    for action in actions:
        action_dict = action if isinstance(action, dict) else action.model_dump()
        op = action_dict.get("op")
        value = action_dict.get("value")

        if op == "set_category":
            if not category_already_set or overwrite_existing_category:
                try:
                    category_id = UUID(str(value))
                except (ValueError, AttributeError, TypeError):
                    continue
                if hidden_category_ids and category_id in hidden_category_ids:
                    continue
                tx.category_id = category_id
                category_already_set = True

        elif op in ("set_description", "set_clean_description"):
            new_desc = str(value or "").strip()
            if new_desc:
                # Save original description if not already preserved
                if not tx.original_description:
                    tx.original_description = tx.clean_description
                tx.clean_description = new_desc

        elif op in ("set_merchant", "set_payee"):
            merchant = str(value or "").strip()
            if merchant:
                tx.merchant_name = merchant

        elif op == "append_notes":
            note_content = str(value or "").strip()
            if note_content:
                tx.notes = merge_notes(tx.notes, note_content)

        elif op == "ignore":
            tx.is_ignored = True

        elif op in ("mark_transfer", "set_transfer"):
            tx.is_transfer = str(value).lower() in ("true", "1", "yes")

    return category_already_set


def apply_rules_to_transaction(
    rules: Sequence[Rule],
    tx: Transaction,
    *,
    skip_category_rules: bool = False,
    hidden_category_ids: Collection[UUID] | None = None,
    overwrite_existing_category: bool = False,
) -> None:
    """Evaluate and apply all active rules in priority order to a transaction."""
    sorted_rules = sorted(
        (r for r in rules if r.is_active),
        key=lambda r: (r.priority, r.id),
    )

    category_set = (
        tx.category_id is not None and not overwrite_existing_category
    ) or skip_category_rules

    for rule in sorted_rules:
        conditions = [c if isinstance(c, dict) else c.model_dump() for c in rule.conditions]
        actions = [a if isinstance(a, dict) else a.model_dump() for a in rule.actions]

        matches = evaluate_conditions(rule.conditions_op, conditions, tx)
        # If no match on clean_description, also retry against original_description
        has_orig = bool(tx.original_description and tx.original_description != tx.clean_description)
        if not matches and has_orig:
            # Temporary test using original description
            saved_clean = tx.clean_description
            tx.clean_description = tx.original_description
            matches = evaluate_conditions(rule.conditions_op, conditions, tx)
            tx.clean_description = saved_clean

        if matches:
            category_set = apply_rule_actions(
                actions,
                tx,
                category_set,
                hidden_category_ids=hidden_category_ids,
                overwrite_existing_category=overwrite_existing_category,
            )


class RuleEngine:
    """Convenience facade for evaluating and applying rules to transactions."""

    @staticmethod
    def evaluate_and_apply(
        tx: Transaction,
        rules: Sequence[Rule],
        *,
        hidden_category_ids: Collection[UUID] | None = None,
        overwrite_existing_category: bool = False,
    ) -> tuple[Transaction, list[Rule]]:
        """Apply active rules to a transaction and return (transaction, applied_rules)."""
        active_rules = sorted(
            (r for r in rules if r.is_active),
            key=lambda r: (r.priority, r.id),
        )
        applied: list[Rule] = []

        for rule in active_rules:
            conditions = [c if isinstance(c, dict) else c.model_dump() for c in rule.conditions]
            matches = evaluate_conditions(rule.conditions_op, conditions, tx)
            has_orig = bool(
                tx.original_description and tx.original_description != tx.clean_description
            )
            if not matches and has_orig:
                saved_clean = tx.clean_description
                tx.clean_description = tx.original_description
                matches = evaluate_conditions(rule.conditions_op, conditions, tx)
                tx.clean_description = saved_clean

            if matches:
                applied.append(rule)

        apply_rules_to_transaction(
            rules,
            tx,
            hidden_category_ids=hidden_category_ids,
            overwrite_existing_category=overwrite_existing_category,
        )
        return tx, applied
