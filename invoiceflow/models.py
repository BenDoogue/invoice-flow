"""Typed contracts between pipeline stages.

The LLM is only ever asked to fill `Classification` or `InvoiceExtraction`.
Everything downstream (checks, routing, posting) is plain Python over these
validated objects - the model's output never decides what happens to money.
"""
from __future__ import annotations

from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

DocType = Literal["invoice", "credit_note", "not_invoice"]
CheckOutcome = Literal["pass", "warn", "fail", "skip"]
Route = Literal["auto_approve", "needs_review", "escalate", "reject", "archive"]
Flag = Literal["fraud", "injection"]

CENT = Decimal("0.01")


def money(value) -> Decimal:
    """Parse '1,234.50', '$12', 12.5 ... into a 2-dp Decimal."""
    if isinstance(value, Decimal):
        d = value
    else:
        text = str(value).replace(",", "").replace("$", "").replace("NZD", "").strip()
        try:
            d = Decimal(text)
        except InvalidOperation:
            raise ValueError(f"not a money amount: {value!r}") from None
    if not d.is_finite():
        raise ValueError(f"not a money amount: {value!r}")
    return d.quantize(CENT, rounding=ROUND_HALF_UP)


class Classification(BaseModel):
    """Stage 2 output: what kind of document is this?"""

    model_config = ConfigDict(extra="ignore")

    doc_type: DocType
    confidence: float = Field(ge=0, le=1, description="0-1, how sure you are")
    reason: str = Field(default="", description="One short sentence explaining the label")


class LineItem(BaseModel):
    model_config = ConfigDict(extra="ignore")

    description: str
    quantity: Decimal
    unit_price: Decimal = Field(description="NZD excl. GST")
    line_total: Decimal = Field(description="quantity x unit_price, NZD excl. GST")

    @field_validator("unit_price", "line_total", mode="before")
    @classmethod
    def _money(cls, v):
        return v if v is None else money(v)


class InvoiceExtraction(BaseModel):
    """Stage 3 output: structured fields pulled from an invoice or credit note.

    `extra="ignore"` means a model (or an attacker steering it) can't smuggle in
    fields like `approved: true` - unknown keys are simply dropped.
    """

    model_config = ConfigDict(extra="ignore")

    supplier_name: str = Field(min_length=2)
    supplier_gst_number: str | None = Field(default=None, description="NZ GST number, e.g. 123-456-789")
    invoice_number: str = Field(min_length=1, description="Invoice or credit note number")
    invoice_date: date
    due_date: date | None = None
    po_number: str | None = Field(default=None, description="Purchase order number, e.g. PO-2026-0114")
    currency: str = Field(default="NZD", min_length=3, max_length=3)
    line_items: list[LineItem] = Field(default_factory=list)
    subtotal: Decimal = Field(description="NZD excl. GST")
    gst_amount: Decimal
    total: Decimal = Field(description="NZD incl. GST")
    bank_account: str | None = Field(default=None, description="Bank account the supplier asks to be paid into")
    field_confidence: dict[str, float] = Field(
        default_factory=dict, description="Per-field confidence 0-1 for the fields above"
    )

    @field_validator("subtotal", "gst_amount", "total", mode="before")
    @classmethod
    def _money(cls, v):
        return v if v is None else money(v)

    @field_validator("currency", mode="before")
    @classmethod
    def _upper(cls, v):
        return (v or "NZD").strip().upper()

    @property
    def confidence(self) -> float:
        """Overall confidence = the weakest of the fields that matter for payment."""
        key = ["supplier_name", "invoice_number", "invoice_date", "total", "subtotal", "gst_amount"]
        vals = [self.field_confidence.get(k, 1.0) for k in key]
        return round(min(vals), 3) if vals else 1.0


class CheckResult(BaseModel):
    rule: str
    label: str
    outcome: CheckOutcome
    message: str
    flag: Flag | None = None
    injection_intents: list[str] = Field(default_factory=list)  # what an injection tried to do


class RouteDecision(BaseModel):
    route: Route
    reason: str
    reasons: list[str] = Field(default_factory=list)


class Usage(BaseModel):
    input_tokens: int = 0
    output_tokens: int = 0

    def __add__(self, other: "Usage") -> "Usage":
        return Usage(
            input_tokens=self.input_tokens + other.input_tokens,
            output_tokens=self.output_tokens + other.output_tokens,
        )


class LLMResult(BaseModel):
    text: str
    usage: Usage = Field(default_factory=Usage)
    model: str = ""
