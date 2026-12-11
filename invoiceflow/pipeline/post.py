"""Stage 7 - post: write the approved invoice to the AP ledger in ONE transaction."""
from __future__ import annotations

import sqlite3

from .. import audit
from ..db import now_iso, to_cents, transaction
from ..models import InvoiceExtraction


class PostingError(RuntimeError):
    pass


def post_invoice(con: sqlite3.Connection, doc_id: int, ext: InvoiceExtraction, doc_type: str,
                 approved_by: str, approval_kind: str, fail_after_insert: bool = False) -> int:
    """Create ap_invoices + lines + payment schedule and draw down the PO.

    Idempotent: a document can only ever be posted once (UNIQUE doc_id + status guard).
    Payments always go to the supplier MASTER bank account, never the one on the invoice.
    `fail_after_insert` exists only so tests can prove the rollback works.
    """
    from .validate import match_supplier

    supplier, _ = match_supplier(con, ext)
    if supplier is None:
        raise PostingError("Supplier is not in the supplier master - onboard and verify them first.")
    po = None
    if ext.po_number:
        po = con.execute("SELECT * FROM purchase_orders WHERE po_number = ?", (ext.po_number.upper(),)).fetchone()

    sign = -1 if doc_type == "credit_note" else 1
    with transaction(con):
        status = con.execute("SELECT status FROM documents WHERE doc_id = ?", (doc_id,)).fetchone()
        if status is None:
            raise PostingError(f"Document {doc_id} not found.")
        if status["status"] == "posted" or con.execute(
                "SELECT 1 FROM ap_invoices WHERE doc_id = ?", (doc_id,)).fetchone():
            raise PostingError("Already posted.")
        cur = con.execute(
            "INSERT INTO ap_invoices(doc_id, supplier_id, invoice_number, doc_type, invoice_date, due_date, po_id,"
            " subtotal_cents, gst_cents, total_cents, approved_by, approval_kind, posted_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (doc_id, supplier["supplier_id"], ext.invoice_number.strip(), doc_type, ext.invoice_date.isoformat(),
             ext.due_date.isoformat() if ext.due_date else None, po["po_id"] if po else None,
             sign * to_cents(ext.subtotal), sign * to_cents(ext.gst_amount), sign * to_cents(ext.total),
             approved_by, approval_kind, now_iso()),
        )
        invoice_id = cur.lastrowid
        for it in ext.line_items:
            con.execute(
                "INSERT INTO ap_invoice_lines(invoice_id, description, quantity, unit_price_cents, line_total_cents)"
                " VALUES (?,?,?,?,?)",
                (invoice_id, it.description, float(it.quantity), to_cents(it.unit_price), sign * to_cents(it.line_total)),
            )
        if fail_after_insert:
            raise PostingError("Simulated failure mid-transaction")
        if doc_type == "invoice":
            con.execute(
                "INSERT INTO payments(invoice_id, due_date, amount_cents, pay_to_account, status)"
                " VALUES (?,?,?,?, 'scheduled')",
                (invoice_id, (ext.due_date or ext.invoice_date).isoformat(), to_cents(ext.total),
                 supplier["bank_account"]),
            )
        if po is not None:
            con.execute(
                "UPDATE purchase_orders SET remaining_cents = MIN(MAX(remaining_cents - ?, 0), total_cents)"
                " WHERE po_id = ?",
                (sign * to_cents(ext.subtotal), po["po_id"]),
            )
        con.execute("UPDATE documents SET status = 'posted' WHERE doc_id = ?", (doc_id,))
        audit.log(con, doc_id, "post", "human" if approval_kind == "human" else "system", "posted_to_ledger",
                  invoice_id=invoice_id, total=str(ext.total), po=ext.po_number,
                  pay_to=supplier["bank_account"] if doc_type == "invoice" else None)
    return invoice_id


def release_payment_run(con: sqlite3.Connection, reviewer: str, up_to: str | None = None) -> tuple[int, int]:
    """A human releases scheduled payments (optionally only those due on/before `up_to`)."""
    q = "SELECT payment_id, amount_cents FROM payments WHERE status = 'scheduled'"
    args: tuple = ()
    if up_to:
        q += " AND due_date <= ?"
        args = (up_to,)
    rows = con.execute(q, args).fetchall()
    if not rows:
        return 0, 0
    with transaction(con):
        con.executemany(
            "UPDATE payments SET status='released', released_by=?, released_at=? WHERE payment_id=?",
            [(reviewer, now_iso(), r["payment_id"]) for r in rows],
        )
        total = sum(r["amount_cents"] for r in rows)
        audit.log(con, None, "payment", "human", "payment_run_released", reviewer=reviewer,
                  payments=len(rows), total_cents=total)
    return len(rows), total
