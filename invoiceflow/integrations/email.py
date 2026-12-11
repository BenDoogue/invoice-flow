"""Email to the supplier / approver. Always a stub here: the message is only recorded in the outbox.

Swap `deliver` for SMTP, Microsoft Graph or Gmail API to make it real.
"""
from __future__ import annotations

from .base import Integration


class EmailIntegration(Integration):
    channel = "email"

    @property
    def live(self) -> bool:
        return False

    def wants(self, event: str) -> bool:
        return event in ("invoice.info_requested", "invoice.rejected", "invoice.fraud_flag")

    def render(self, event: str, payload: dict) -> dict:
        if event == "invoice.fraud_flag":
            tag = "[PROMPT INJECTION DETECTED]" if payload.get("prompt_injection") else "[Fraud check]"
            return {"to": "finance-manager@kowhaisupply.co.nz",
                    "subject": f"{tag} {payload.get('supplier')} {payload.get('invoice_number')}",
                    "body": (f"Invoice {payload.get('invoice_number')} from {payload.get('supplier')} was escalated: "
                             f"{payload.get('reason')}\nDo not pay until the supplier is verified by phone.")}
        to = payload.get("supplier_email") or "unknown supplier"
        if event == "invoice.rejected":
            subject = f"Invoice {payload.get('invoice_number')} not accepted"
            body = f"Kia ora,\n\nWe can't process invoice {payload.get('invoice_number')}: {payload.get('reason')}\n\nNgā mihi,\nKōwhai Supply Co. Accounts"
        else:
            subject = f"Query about invoice {payload.get('invoice_number')}"
            body = f"Kia ora,\n\n{payload.get('reason')}\n\nNgā mihi,\nKōwhai Supply Co. Accounts"
        return {"to": to, "subject": subject, "body": body}
