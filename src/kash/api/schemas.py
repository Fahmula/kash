"""What the API takes and returns (docs/API.md). Money is a string ("3350.00"): Kash
counts in Decimal, and JSON numbers become floats that lose cents."""

import re
from datetime import date
from decimal import Decimal
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, WithJsonSchema, field_validator

MONEY = re.compile(r"^\d{1,12}(\.\d{1,2})?$")
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
EXTERNAL_ID = r"^[A-Za-z0-9._:~-]{1,200}$"
STATUSES = ("open", "needs_review", "paid", "void")
VOID_REASONS = ("cancelled", "paid_elsewhere", "written_off")


def _money(value: object) -> Decimal:
    if not isinstance(value, str):
        raise ValueError('must be a string, like "3350.00"')
    text = value.strip()
    if not MONEY.match(text):
        raise ValueError('must be an amount like "3350.00": up to 12 digits and 2 decimals')
    amount = Decimal(text)
    if amount <= 0:
        raise ValueError("must be more than zero")
    return amount


def _date(value: object) -> date:
    if isinstance(value, str) and DATE.match(value):
        try:
            return date.fromisoformat(value)
        except ValueError:
            pass
    raise ValueError("must be a date like 2026-12-05")


def _optional_date(value: object) -> date | None:
    return None if value is None else _date(value)


Money = Annotated[
    Decimal,
    BeforeValidator(_money),
    WithJsonSchema({"type": "string", "pattern": MONEY.pattern, "examples": ["3350.00"]}),
]
Day = Annotated[date, BeforeValidator(_date), WithJsonSchema({"type": "string", "format": "date"})]
OptionalDay = Annotated[
    date | None,
    BeforeValidator(_optional_date),
    WithJsonSchema({"anyOf": [{"type": "string", "format": "date"}, {"type": "null"}]}),
]

EXAMPLE: dict[str, Any] = {
    "customer": {"name": "Northwind Client Co", "id": "cust-17"},
    "amount": "3350.00",
    "issued_on": "2026-12-05",
    "due_on": "2027-01-04",
    "expected_on": "2026-12-28",
    "payer_hints": ["NORTHWIND CLIENT"],
    "reference": "INV-1013",
    "source_url": "https://invoices.example.com/invoices/1013",
}


# --- requests ---------------------------------------------------------------------------


class CustomerIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    name: str = Field(min_length=1, max_length=255, description="Who owes the money.")
    id: str | None = Field(
        default=None,
        max_length=200,
        description="Your own id for the customer. Kash learns the names a customer pays "
        "under by this id, so a renamed customer keeps them.",
    )


class ReceivableIn(BaseModel):
    """One receivable as your app has it. Sending it replaces what you sent before: an
    optional field you leave out is cleared."""

    model_config = ConfigDict(str_strip_whitespace=True, json_schema_extra={"examples": [EXAMPLE]})

    customer: CustomerIn
    amount: Money = Field(description="More than zero, up to two decimals.")
    issued_on: Day
    due_on: Day = Field(description="Not before issued_on.")
    expected_on: OptionalDay = Field(
        default=None, description="When you expect the money, if not the due date."
    )
    payer_hints: list[Annotated[str, Field(max_length=100)]] = Field(
        default_factory=list,
        max_length=10,
        description="Names the customer's payments may arrive under. Optional: Kash learns "
        "them from paid receivables.",
    )
    reference: str | None = Field(
        default=None, max_length=100, description="The invoice number people recognize."
    )
    source_url: str | None = Field(
        default=None, max_length=2048, description="A link back to it in your app (http or https)."
    )
    currency: str | None = Field(
        default=None, max_length=3, description="Optional. If sent, it must be Kash's currency."
    )

    @field_validator("source_url")
    @classmethod
    def _web_link(cls, value: str | None) -> str | None:
        if not value:
            return None
        parts = urlsplit(value)
        if parts.scheme not in ("http", "https") or not parts.netloc:
            raise ValueError("must be an http or https address")
        return value


class VoidIn(BaseModel):
    reason: Literal["cancelled", "paid_elsewhere", "written_off"] = Field(
        default="cancelled",
        description="paid_elsewhere: you marked it paid by hand in your app.",
    )


# --- responses --------------------------------------------------------------------------


class Me(BaseModel):
    app: str = Field(description="The app's name in Kash.")
    profile: str = Field(description="The business the token is for.")
    scopes: list[str]
    currency: str
    match_threshold: int | None = Field(
        description="The score at which Kash marks a receivable paid without asking, with "
        "the exact amount; null when every match waits for review in Kash."
    )


class Customer(BaseModel):
    name: str
    id: str | None


class Payment(BaseModel):
    paid_on: date
    amount: str = Field(description="What arrived.")
    matched_by: Literal["auto", "confirmed", "manual"] = Field(
        description="auto: without asking; confirmed: someone confirmed it in Kash; "
        "manual: marked paid by hand in Kash."
    )
    score: int | None = Field(description="Out of 100; null when marked paid by hand.")
    reasons: list[str]
    paid_together_with: list[str] = Field(
        description="Your other receivables (external ids) paid by the same deposit."
    )


class Review(BaseModel):
    score: int
    reasons: list[str]


class Void(BaseModel):
    reason: Literal["cancelled", "paid_elsewhere", "written_off"]
    voided_at: str


class ReceivableOut(BaseModel):
    external_id: str
    status: Literal["open", "needs_review", "paid", "void"] = Field(
        description="paid can go back to open: someone undid the payment in Kash."
    )
    customer: Customer
    amount: str
    issued_on: date
    due_on: date
    expected_on: date | None
    payer_hints: list[str]
    reference: str | None
    source_url: str | None
    payment: Payment | None = Field(description="When paid.")
    review: Review | None = Field(description="When needs_review: someone needs to look in Kash.")
    void: Void | None = Field(description="When void.")
    created_at: str
    updated_at: str = Field(
        description="Moves only when something you can see here changes. Keep the largest "
        "you've seen and pass it as updated_since."
    )


class ReceivableList(BaseModel):
    receivables: list[ReceivableOut]
    next_cursor: str | None = Field(
        description="Pass as cursor for the next page; null at the end."
    )


class ErrorDetail(BaseModel):
    code: str
    message: str
    field: str | None = None


class ErrorOut(BaseModel):
    error: ErrorDetail
