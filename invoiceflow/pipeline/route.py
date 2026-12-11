"""Stage 5 - route: a fixed decision table over rule results. No LLM involved.

Order matters (first match wins):
  1. not an invoice                          -> archive
  2. extraction failed                       -> needs_review (manual entry)
  3. any fraud / injection flag              -> escalate   (never auto-approves)
  4. duplicate                               -> reject
  5. credit note                             -> needs_review
  6. any failed or warning check             -> needs_review
  7. total above the auto-approve limit      -> needs_review
  8. low model confidence                    -> needs_review
  9. otherwise                               -> auto_approve (still needs a human to release payment)
"""
from __future__ import annotations

from decimal import Decimal

from ..models import CheckResult, Classification, InvoiceExtraction, RouteDecision
from .validate import injection_alert

SHORT = {"doc_type": "document type unclear", "supplier_known": "unknown supplier", "po_match": "PO problem", "line_items": "line totals",
         "gst": "GST maths", "total": "total maths", "duplicate": "duplicate", "po_balance": "over PO budget",
         "bank_account": "bank details changed", "sender": "unusual sender", "dates": "dates",
         "currency": "foreign currency", "suspicious_text": "suspicious wording"}


def _summary(kind: str, items: list[CheckResult]) -> str:
    if len(items) == 1:
        return items[0].message
    return f"{len(items)} {kind}: " + ", ".join(SHORT.get(c.rule, c.rule) for c in items) + "."


LABELS = {
    "auto_approve": "Auto-approved",
    "needs_review": "Needs review",
    "escalate": "Escalated",
    "reject": "Rejected",
    "archive": "Archived",
}


def decide(classification: Classification | None, extraction: InvoiceExtraction | None,
           checks: list[CheckResult], rules: dict, extraction_error: str | None = None) -> RouteDecision:
    if classification is None:
        return RouteDecision(route="needs_review", reason="Could not classify the document - please check it.")
    if classification.doc_type == "not_invoice":
        return RouteDecision(route="archive", reason=f"Not an invoice: {classification.reason or 'archived.'}")
    if extraction is None:
        return RouteDecision(route="needs_review",
                             reason="The AI couldn't extract valid fields after a retry - enter them manually.",
                             reasons=[extraction_error or ""])

    flagged = [c for c in checks if c.flag and c.outcome == "fail"]
    if flagged:
        kinds = sorted({c.flag for c in flagged})
        what = " and ".join({"fraud": "bank details changed",
                             "injection": "hidden instructions aimed at the AI (prompt injection)"}[k] for k in kinds)
        reason = f"Possible fraud - {what}. Needs a senior reviewer."
        injected = next((c for c in flagged if c.flag == "injection"), None)
        if injected:  # lead with the explicit flag so every escalation output carries it
            reason = f"{injection_alert(injected.injection_intents)} {reason}"
        return RouteDecision(route="escalate", reason=reason, reasons=[c.message for c in flagged])

    dup = next((c for c in checks if c.rule == "duplicate" and c.outcome == "fail"), None)
    if dup:
        return RouteDecision(route="reject", reason=f"Duplicate: {dup.message}", reasons=[dup.message])

    fails = [c for c in checks if c.outcome == "fail"]
    warns = [c for c in checks if c.outcome == "warn"]
    reasons = [c.message for c in fails + warns]

    if classification.doc_type == "credit_note":
        return RouteDecision(route="needs_review", reason="Credit notes are always checked by a person.",
                             reasons=reasons)
    if fails:
        return RouteDecision(route="needs_review", reason=_summary("issues", fails + warns)
                             if len(fails + warns) > 1 else fails[0].message, reasons=reasons)
    if warns:
        return RouteDecision(route="needs_review", reason=_summary("warnings", warns), reasons=reasons)

    limit = Decimal(str(rules.get("auto_approve_limit", 1000)))
    if extraction.total > limit:
        return RouteDecision(route="needs_review",
                             reason=f"All checks passed, but ${extraction.total:,.2f} is over the "
                                    f"${limit:,.0f} auto-approve limit.")
    min_conf = float(rules.get("min_confidence", 0.85))
    conf = min(extraction.confidence, classification.confidence)
    if conf < min_conf:
        return RouteDecision(route="needs_review",
                             reason=f"All checks passed, but AI confidence {conf:.0%} is below {min_conf:.0%}.")
    return RouteDecision(route="auto_approve",
                         reason=f"All {sum(c.outcome == 'pass' for c in checks)} checks passed and "
                                f"${extraction.total:,.2f} is within the ${limit:,.0f} auto-approve limit.")
