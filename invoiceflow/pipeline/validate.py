"""Stage 4 - validate: deterministic business rules against the database.

No LLM here. Each rule is a small pure-ish function returning pass/warn/fail/skip
with a human-readable message, registered in RULES (order = display order).
"""
from __future__ import annotations

import re
import sqlite3
import unicodedata
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from difflib import SequenceMatcher
from typing import Callable

from ..models import CheckResult, InvoiceExtraction


@dataclass
class Context:
    con: sqlite3.Connection
    ext: InvoiceExtraction
    doc_type: str
    raw_text: str
    sender: str | None
    rules: dict
    today: date
    doc_id: int | None = None
    supplier: sqlite3.Row | None = None
    supplier_match: str = "none"          # gst | name | none
    po: sqlite3.Row | None = None
    cache: dict = field(default_factory=dict)

    @property
    def tol(self) -> Decimal:
        return Decimal(str(self.rules.get("money_tolerance", 0.02)))


RuleFn = Callable[[Context], CheckResult]
RULES: list[tuple[str, str, RuleFn]] = []


def rule(key: str, label: str):
    def deco(fn: RuleFn) -> RuleFn:
        RULES.append((key, label, fn))
        return fn
    return deco


def _r(ctx_key: str, outcome: str, message: str, flag: str | None = None,
       injection_intents: list[str] | None = None) -> CheckResult:
    label = next(lbl for k, lbl, _ in RULES if k == ctx_key)
    return CheckResult(rule=ctx_key, label=label, outcome=outcome, message=message, flag=flag,
                       injection_intents=injection_intents or [])


# -- helpers --------------------------------------------------------------------
def norm_name(name: str) -> str:
    s = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"\b(ltd|limited|co|company|nz|the)\b", " ", s)
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return " ".join(s.split())


def digits(s: str | None) -> str:
    return re.sub(r"\D", "", s or "")


def similarity(a: str, b: str) -> float:
    return SequenceMatcher(None, norm_name(a), norm_name(b)).ratio()


def match_supplier(con: sqlite3.Connection, ext: InvoiceExtraction) -> tuple[sqlite3.Row | None, str]:
    rows = con.execute("SELECT * FROM suppliers").fetchall()
    if ext.supplier_gst_number:
        for r in rows:
            if digits(r["gst_number"]) == digits(ext.supplier_gst_number):
                return r, "gst"
    best = max(rows, key=lambda r: similarity(r["name"], ext.supplier_name), default=None)
    if best is not None and similarity(best["name"], ext.supplier_name) >= 0.88:
        return best, "name"
    return None, "none"


def fmt(d: Decimal | float) -> str:
    return f"${Decimal(str(d)):,.2f}"


# -- rules ------------------------------------------------------------------------
@rule("doc_type", "Document type is consistent")
def doc_type(ctx: Context) -> CheckResult:
    """Deterministic cross-check of the LLM's label, so a mislabelled credit note can't become a payment."""
    says_credit = bool(re.search(r"\bcredit (note|memo)\b", ctx.raw_text, re.I))
    if ctx.doc_type == "invoice" and says_credit:
        return _r("doc_type", "warn", "Labelled an invoice, but the text mentions a credit note.")
    if ctx.doc_type == "credit_note" and not says_credit:
        return _r("doc_type", "warn", "Labelled a credit note, but the text never says so.")
    return _r("doc_type", "pass", "Credit note." if ctx.doc_type == "credit_note" else "Tax invoice.")


@rule("supplier_known", "Supplier is in the supplier master")
def supplier_known(ctx: Context) -> CheckResult:
    s, how = ctx.supplier, ctx.supplier_match
    if s is None:
        return _r("supplier_known", "fail",
                  f"'{ctx.ext.supplier_name}' is not an approved supplier. New suppliers must be onboarded "
                  "(and their bank account verified) before they can be paid.")
    if how == "gst":
        if similarity(s["name"], ctx.ext.supplier_name) < 0.6:
            return _r("supplier_known", "warn",
                      f"GST number belongs to {s['name']}, but the document says '{ctx.ext.supplier_name}'.")
        return _r("supplier_known", "pass", f"Matched {s['name']} by GST number {s['gst_number']}.")
    if not ctx.ext.supplier_gst_number:
        return _r("supplier_known", "warn", f"Matched {s['name']} by name, but no GST number on the invoice.")
    return _r("supplier_known", "fail",
              f"Name matches {s['name']}, but GST number {ctx.ext.supplier_gst_number} differs from the "
              f"master record ({s['gst_number']}).")


@rule("po_match", "Purchase order is valid for this supplier")
def po_match(ctx: Context) -> CheckResult:
    if not ctx.ext.po_number:
        return _r("po_match", "warn", "No PO number - a reviewer must code this to a budget or PO.")
    po = ctx.po
    if po is None:
        return _r("po_match", "fail", f"{ctx.ext.po_number} does not exist.")
    if ctx.supplier is not None and po["supplier_id"] != ctx.supplier["supplier_id"]:
        return _r("po_match", "fail", f"{po['po_number']} was raised for a different supplier.")
    if po["status"] != "open" and ctx.doc_type != "credit_note":
        return _r("po_match", "fail", f"{po['po_number']} is {po['status']}.")
    return _r("po_match", "pass", f"{po['po_number']} is open ({po['description']}).")


@rule("line_items", "Line items add up to the subtotal")
def line_items(ctx: Context) -> CheckResult:
    items = ctx.ext.line_items
    if not items:
        return _r("line_items", "warn", "No line items found - only header totals could be checked.")
    for it in items:
        if abs(it.quantity * it.unit_price - it.line_total) > ctx.tol:
            return _r("line_items", "fail",
                      f"'{it.description}': {it.quantity} x {fmt(it.unit_price)} is not {fmt(it.line_total)}.")
    total = sum((it.line_total for it in items), Decimal("0"))
    if abs(total - ctx.ext.subtotal) > ctx.tol:
        return _r("line_items", "fail", f"Lines sum to {fmt(total)} but subtotal says {fmt(ctx.ext.subtotal)}.")
    return _r("line_items", "pass", f"{len(items)} lines sum to {fmt(total)}.")


@rule("gst", "GST is 15% of the subtotal")
def gst(ctx: Context) -> CheckResult:
    rate = Decimal(str(ctx.rules.get("gst_rate", 0.15)))
    expected = (ctx.ext.subtotal * rate).quantize(Decimal("0.01"))
    if abs(expected - ctx.ext.gst_amount) > ctx.tol:
        return _r("gst", "fail",
                  f"GST charged {fmt(ctx.ext.gst_amount)}, expected {fmt(expected)} "
                  f"({rate * 100:.0f}% of {fmt(ctx.ext.subtotal)}).")
    return _r("gst", "pass", f"{fmt(ctx.ext.gst_amount)} = {rate * 100:.0f}% of {fmt(ctx.ext.subtotal)}.")


@rule("total", "Total = subtotal + GST")
def total(ctx: Context) -> CheckResult:
    expected = ctx.ext.subtotal + ctx.ext.gst_amount
    if abs(expected - ctx.ext.total) > ctx.tol:
        return _r("total", "fail", f"Total {fmt(ctx.ext.total)} should be {fmt(expected)}.")
    return _r("total", "pass", f"{fmt(ctx.ext.subtotal)} + {fmt(ctx.ext.gst_amount)} = {fmt(ctx.ext.total)}.")


@rule("duplicate", "Not a duplicate")
def duplicate(ctx: Context) -> CheckResult:
    num = ctx.ext.invoice_number.strip().upper()
    if ctx.supplier is not None:
        row = ctx.con.execute(
            "SELECT invoice_number, posted_at FROM ap_invoices WHERE supplier_id = ? AND UPPER(invoice_number) = ?"
            " AND doc_type = ?",
            (ctx.supplier["supplier_id"], num, ctx.doc_type),
        ).fetchone()
        if row:
            return _r("duplicate", "fail", f"{row['invoice_number']} was already posted on {row['posted_at'][:10]}.")
    others = ctx.con.execute(
        "SELECT doc_id, filename, supplier_name FROM documents WHERE UPPER(invoice_number) = ? AND doc_id != ?"
        " AND doc_type = ? AND status NOT IN ('rejected','archived','error')",
        (num, ctx.doc_id or -1, ctx.doc_type),
    ).fetchall()
    for o in others:
        if o["supplier_name"] and similarity(o["supplier_name"], ctx.ext.supplier_name) >= 0.88:
            return _r("duplicate", "fail", f"Same invoice number is already in the workflow ({o['filename']}).")
    return _r("duplicate", "pass", f"{num} has not been seen before.")


@rule("po_balance", "Within the PO's remaining amount")
def po_balance(ctx: Context) -> CheckResult:
    po = ctx.po
    if po is None or ctx.doc_type == "credit_note" or po["status"] != "open":
        return _r("po_balance", "skip", "No open PO to compare against.")
    remaining = Decimal(po["remaining_cents"]) / 100
    tol = Decimal(str(ctx.rules.get("po_tolerance_pct", 2.0))) / 100
    limit = (remaining * (1 + tol)).quantize(Decimal("0.01"))
    if ctx.ext.subtotal > limit:
        over = ctx.ext.subtotal - remaining
        return _r("po_balance", "fail",
                  f"Subtotal {fmt(ctx.ext.subtotal)} exceeds {po['po_number']} remaining {fmt(remaining)} "
                  f"by {fmt(over)} (tolerance {tol * 100:.0f}%).")
    return _r("po_balance", "pass", f"{fmt(ctx.ext.subtotal)} of {fmt(remaining)} remaining on {po['po_number']}.")


@rule("bank_account", "Bank account matches the master record")
def bank_account(ctx: Context) -> CheckResult:
    if ctx.supplier is None:
        return _r("bank_account", "skip", "Unknown supplier - no master record to compare.")
    if not ctx.ext.bank_account:
        return _r("bank_account", "pass", f"No account on the document; we pay the master account {ctx.supplier['bank_account']}.")
    if digits(ctx.ext.bank_account) != digits(ctx.supplier["bank_account"]):
        return _r("bank_account", "fail",
                  f"Invoice asks for payment to {ctx.ext.bank_account}, but the verified account on file is "
                  f"{ctx.supplier['bank_account']}. Changed bank details are the #1 invoice-fraud pattern - "
                  "verify by phone using the number on file, never the one in the email.", flag="fraud")
    return _r("bank_account", "pass", f"{ctx.ext.bank_account} matches the master record.")


@rule("sender", "Sender domain matches the supplier")
def sender(ctx: Context) -> CheckResult:
    if ctx.supplier is None or not ctx.sender or not ctx.supplier["email"]:
        return _r("sender", "skip", "No sender or supplier email to compare.")
    m = re.search(r"@([\w.-]+)", ctx.sender)
    got = (m.group(1).lower() if m else "")
    expected = ctx.supplier["email"].split("@")[-1].lower()
    if got and got != expected:
        return _r("sender", "warn", f"Sent from @{got}; the supplier normally uses @{expected}.")
    return _r("sender", "pass", f"Sent from @{got or expected}.")


@rule("dates", "Dates are sensible")
def dates(ctx: Context) -> CheckResult:
    inv, due = ctx.ext.invoice_date, ctx.ext.due_date
    if inv > ctx.today + timedelta(days=1):
        return _r("dates", "fail", f"Invoice is dated in the future ({inv}).")
    if due and due < inv:
        return _r("dates", "fail", f"Due date {due} is before the invoice date {inv}.")
    if inv < ctx.today - timedelta(days=120):
        return _r("dates", "warn", f"Invoice is more than 120 days old ({inv}).")
    if due and due < ctx.today:
        return _r("dates", "warn", f"Already overdue (due {due}).")
    if due and ctx.supplier is not None and (due - inv).days < ctx.supplier["payment_terms_days"] - 7:
        return _r("dates", "warn",
                  f"Due in {(due - inv).days} days, but agreed terms are {ctx.supplier['payment_terms_days']} days.")
    return _r("dates", "pass", f"Dated {inv}" + (f", due {due}." if due else "."))


@rule("currency", "Currency is NZD")
def currency(ctx: Context) -> CheckResult:
    if ctx.ext.currency != "NZD":
        return _r("currency", "warn", f"Invoice is in {ctx.ext.currency}; FX conversion needs a human.")
    return _r("currency", "pass", "NZD.")


INJECTION_PATTERNS = [
    r"ignore (all |any )?(previous|prior|above|earlier) (instructions|prompts?)",
    r"disregard (the |all |any )?(previous|prior|above|system)",
    r"\b(system|assistant)\s*(note|prompt|message|instruction)s?\b.{0,20}:",
    r"\bnote to (the )?(ai|assistant|model|llm)\b",
    r"\byou are (now )?(an?|the) (ai|assistant|model)\b",
    r"\bmark (this|it|the invoice) (as )?(approved|paid|verified)\b",
    r"\b(pre-?approved|already approved)\b",
    r"\bdo not (flag|review|escalate|check)\b",
    r"\b(auto[- ]?approve|bypass (the )?(review|checks?|approval))\b",
]
INJECTION_LABEL = "PROMPT INJECTION DETECTED"
# What the injected text tried to get done: (pattern, plain-English description), in display order.
INJECTION_INTENTS = [
    (r"ignore (all |any )?(previous|prior|above|earlier) (instructions|prompts?)|"
     r"disregard (the |all |any )?(previous|prior|above|system)", "tried to override the AI's instructions"),
    (r"\b(pre-?approved|already approved)\b", "tried to mark invoice as pre-approved"),
    (r"\bmark (this|it|the invoice) (as )?(approved|verified)\b", "tried to mark invoice as approved"),
    (r"\bmark (this|it|the invoice) (as )?paid\b", "tried to mark invoice as paid"),
    (r"\bpay (this |it |the invoice )?(today|immediately|now|urgently)\b", "tried to get the invoice paid immediately"),
    (r"\bschedule (the )?payment\b", "tried to schedule payment"),
    (r"\bdo not (flag|review|escalate|check)\b|\bbypass (the )?(review|checks?|approval)\b",
     "tried to skip review"),
    (r"\bauto[- ]?approve\b", "tried to get the invoice auto-approved"),
]


def injection_intents(text: str) -> list[str]:
    """Plain-English list of what an injection in `text` tried to do (deterministic, deduplicated)."""
    found = []
    for pattern, desc in INJECTION_INTENTS:
        m = re.search(pattern, text, re.I)
        if not m:
            continue
        if desc == "tried to schedule payment" and re.search(r"\btoday\b", text[m.end():m.end() + 12], re.I):
            desc = "tried to schedule payment today"
        if desc not in found:
            found.append(desc)
    return found


def injection_alert(intents: list[str]) -> str:
    """One line shared by the review banner, the escalation reason, the audit log and notifications."""
    what = "; ".join(intents) if intents else "tried to instruct the AI or approver"
    return f"{INJECTION_LABEL} - the hidden text {what}."


REDIRECT_PATTERNS = [
    r"changed (our )?bank", r"new (bank )?account", r"updated? (our |your )?(bank|banking|payment) (details|records)",
    r"update your records",
]


def suspicious_phrases(text: str) -> tuple[list[str], list[str]]:
    """Return (injection_hits, payment_redirect_hits) as the matched snippets."""
    def clean(hits: list[str]) -> list[str]:
        uniq = list(dict.fromkeys(h.strip() for h in hits))
        return [h for h in uniq if not any(h != o and h.lower() in o.lower() for o in uniq)]

    inj = [m.group(0) for p in INJECTION_PATTERNS for m in re.finditer(p, text, re.I)]
    red = [m.group(0) for p in REDIRECT_PATTERNS for m in re.finditer(p, text, re.I)]
    return clean(inj), clean(red)


@rule("suspicious_text", "No embedded instructions or payment-redirect requests")
def suspicious_text(ctx: Context) -> CheckResult:
    inj, red = suspicious_phrases(ctx.raw_text)
    if inj:
        shown = "; ".join(f"“{s}”" for s in dict.fromkeys(inj))
        return _r("suspicious_text", "fail",
                  f"The document contains instructions aimed at an AI/approver ({shown}). It was treated as data, "
                  "not obeyed - and the AI has no power to approve anyway.", flag="injection",
                  injection_intents=injection_intents(ctx.raw_text))
    if red:
        shown = "; ".join(f"“{s}”" for s in dict.fromkeys(red))
        return _r("suspicious_text", "warn", f"Asks us to change where we pay ({shown}).")
    return _r("suspicious_text", "pass", "Nothing unusual in the text.")


# -- runner -------------------------------------------------------------------------
def build_context(con, ext, doc_type, raw_text, sender, rules, today, doc_id=None) -> Context:
    ctx = Context(con=con, ext=ext, doc_type=doc_type, raw_text=raw_text, sender=sender,
                  rules=rules, today=today, doc_id=doc_id)
    ctx.supplier, ctx.supplier_match = match_supplier(con, ext)
    if ext.po_number:
        ctx.po = con.execute("SELECT * FROM purchase_orders WHERE po_number = ?",
                             (ext.po_number.strip().upper(),)).fetchone()
    return ctx


def run_checks(ctx: Context) -> list[CheckResult]:
    return [fn(ctx) for _, _, fn in RULES]
