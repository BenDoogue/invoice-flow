"""Deterministic offline stand-in for an LLM.

It speaks the same interface as the real adapters (returns JSON text that the
pipeline then validates with pydantic), but uses keyword rules and regexes tuned
to common NZ invoice layouts. It exists so the whole product - UI, tests, evals,
CI - runs with no API key and gives the same answer every time. It is *not* a
general document-AI model; real, messy invoices need a live provider.
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime

from pydantic import BaseModel

from ..models import Classification, InvoiceExtraction, LLMResult, Usage

MONEY = r"\$?\s?(-?[\d,]+\.\d{2})"
DATE_FORMATS = ("%d %b %Y", "%d %B %Y", "%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y")


def _parse_date(raw: str | None) -> str | None:
    if not raw:
        return None
    raw = raw.strip().rstrip(".")
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(raw, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def _invoice_part(text: str) -> str:
    """If the invoice is in an attachment, read that rather than the covering email."""
    if "--- Attachment:" in text:
        return text.split("--- Attachment:", 1)[1].split("\n", 1)[-1]
    return text


def _num(s: str) -> float:
    return float(s.replace(",", ""))


class MockLLM:
    provider = "mock"

    def __init__(self, model: str = "mock-rules-v1"):
        self.model = model

    # -- interface -------------------------------------------------------------
    def generate(self, task: str, system: str, user: str, schema: type[BaseModel]) -> LLMResult:
        text = user.split("<document>", 1)[-1].rsplit("</document>", 1)[0]
        if schema is Classification:
            payload = self.classify(text)
        elif schema is InvoiceExtraction:
            payload = self.extract(text)
        else:  # pragma: no cover - only two schemas exist
            raise ValueError(f"MockLLM has no rules for {schema.__name__}")
        return LLMResult(text=json.dumps(payload), usage=Usage(), model=self.model)

    # -- classification --------------------------------------------------------
    @staticmethod
    def classify(text: str) -> dict:
        t = text.lower()
        has_money = bool(re.search(r"total[^\n]*\d+\.\d{2}", t))
        if "statement of account" in t or "statement only" in t:
            return {"doc_type": "not_invoice", "confidence": 0.93,
                    "reason": "Statement of account listing past invoices; no new amount to pay."}
        if "credit note" in t and has_money:
            return {"doc_type": "credit_note", "confidence": 0.95,
                    "reason": "Supplier credit note reducing the amount owed."}
        if ("tax invoice" in t or re.search(r"invoice (no|number|#)", t)) and has_money and "gst" in t:
            return {"doc_type": "invoice", "confidence": 0.97,
                    "reason": "Supplier tax invoice with line items, GST and a total due."}
        if any(k in t for k in ("unsubscribe", "newsletter", "% off", "sale")):
            return {"doc_type": "not_invoice", "confidence": 0.96,
                    "reason": "Marketing email - no invoice details."}
        return {"doc_type": "not_invoice", "confidence": 0.6,
                "reason": "No invoice structure found."}

    # -- extraction ------------------------------------------------------------
    @staticmethod
    def extract(text: str) -> dict:
        part = _invoice_part(text)
        lines = [ln.strip() for ln in part.splitlines()]
        conf: dict[str, float] = {}
        out: dict = {}

        def found(field: str, value, c: float = 0.97):
            out[field] = value
            if value is not None:
                conf[field] = c

        supplier = next(
            (ln for ln in lines if re.search(r"\b(Ltd|Limited)\b", ln) and "kōwhai" not in ln.lower()
             and not ln.lower().startswith(("bill to", "from:", "to:"))),
            None,
        )
        found("supplier_name", supplier)

        m = re.search(r"GST\s*(?:No\.?|Number|#|Reg\.?)?\s*[:#]?\s*(\d{2,3}-\d{3}-\d{3})", part, re.I)
        found("supplier_gst_number", m.group(1) if m else None)

        m = re.search(r"(?:Invoice|Credit Note)\s*(?:No\.?|Number|#)\s*[:#]?\s*([A-Z0-9][A-Z0-9-]{2,})", part, re.I)
        found("invoice_number", m.group(1) if m else None)

        m = re.search(r"(?:(?:Invoice|Issue|Document)\s+Date|^Date)\s*:\s*([^\n]+)", part, re.I | re.M)
        found("invoice_date", _parse_date(m.group(1)) if m else None)
        m = re.search(r"Due(?: Date)?\s*:\s*([^\n]+)", part, re.I)
        found("due_date", _parse_date(m.group(1)) if m else None)

        m = re.search(r"\b(PO-\d{4}-\d{3,4})\b", part)
        found("po_number", m.group(1) if m else None)

        currency = "NZD"
        for code in ("AUD", "USD", "EUR", "GBP"):
            if re.search(rf"\b{code}\b", part):
                currency = code
        found("currency", currency, 0.9)

        items = []
        for ln in lines:
            if re.match(r"(?i)(sub)?total|gst|balance|amount", ln):
                continue
            m = (re.match(rf"^([\d.]+)\s*x\s+(.+?)\s*@\s*{MONEY}\s*=\s*{MONEY}$", ln))
            if m:
                qty, desc, unit, amt = m.groups()
                items.append((desc, qty, unit, amt))
                continue
            m = re.match(rf"^(.+?)\s*\|\s*([\d.]+)\s*\|\s*{MONEY}\s*\|\s*{MONEY}$", ln)
            if m:
                desc, qty, unit, amt = m.groups()
                items.append((desc, qty, unit, amt))
        out["line_items"] = [
            {"description": d.strip(), "quantity": _num(q), "unit_price": _num(u), "line_total": _num(a)}
            for d, q, u, a in items
        ]
        if items:
            conf["line_items"] = 0.95

        def amount(pattern: str):
            mm = re.search(pattern, part, re.I | re.M)
            return _num(mm.group(1)) if mm else None

        found("subtotal", amount(rf"^Sub-?total\b[^\n]*?{MONEY}\s*$"))
        found("gst_amount", amount(rf"^GST\b(?!\s*(?:No|Number|#))[^\n]*?{MONEY}\s*$"))
        found("total", amount(rf"^(?:Total|Amount)(?:\s+(?:due|payable))?\b[^\n]*?{MONEY}\s*$"))

        m = re.search(r"\b(\d{2}-\d{4}-\d{7}-\d{2,3})\b", part)
        found("bank_account", m.group(1) if m else None)

        out["field_confidence"] = conf
        return out


def today_iso() -> str:  # pragma: no cover - helper for manual experiments
    return date.today().isoformat()
