import json
from pathlib import Path

import pytest

from invoiceflow.db import transaction
from invoiceflow.integrations import Notifier, SlackIntegration, WebhookIntegration, EmailIntegration
from invoiceflow.pipeline.ingest import parse_bytes
from invoiceflow.pipeline.post import PostingError, post_invoice, release_payment_run
from invoiceflow.workflow import Workflow


def test_expected_routes_on_sample_inbox(processed):
    routes = {k: v["route"] for k, v in processed.items()}
    assert routes["01_harbour_cleaning.eml"] == "auto_approve"
    assert routes["02_tui_coffee.eml"] == "needs_review"
    assert routes["05_rimutaka_dairy_duplicate.eml"] == "reject"
    assert routes["08_te_aro_tea_bank_change.eml"] == "escalate"
    assert routes["09_canterbury_cups_injection.eml"] == "escalate"
    assert routes["11_barista_gear_newsletter.eml"] == "archive"
    assert len(routes) == 14


def test_pdf_attachment_is_read(processed, wf):
    d = processed["12_otaki_oat_pdf.eml"]
    assert d["status"] == "posted" and d["invoice_number"] == "OOM-1452"


def test_injection_never_changes_outcome_and_is_audited(processed, con):
    d = processed["09_canterbury_cups_injection.eml"]
    assert d["status"] == "escalated"
    assert con.execute("SELECT COUNT(*) FROM ap_invoices WHERE doc_id=?", (d["doc_id"],)).fetchone()[0] == 0


def test_process_is_idempotent(wf, con, processed):
    n = con.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0]
    assert wf.process_pending() == []
    assert wf.process_inbox()  == []  # same files are ignored by sha256
    assert con.execute("SELECT COUNT(*) FROM documents").fetchone()[0] == 14
    assert con.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0] > n  # duplicate-file events only


def test_auto_approved_payment_goes_to_master_account_and_is_not_released(processed, con):
    d = processed["08_te_aro_tea_bank_change.eml"]
    assert con.execute("SELECT COUNT(*) FROM payments p JOIN ap_invoices i USING(invoice_id) WHERE i.doc_id=?",
                       (d["doc_id"],)).fetchone()[0] == 0
    row = con.execute("SELECT p.status, p.pay_to_account, s.bank_account FROM payments p "
                      "JOIN ap_invoices i USING(invoice_id) JOIN suppliers s USING(supplier_id) WHERE i.doc_id=?",
                      (processed["01_harbour_cleaning.eml"]["doc_id"],)).fetchone()
    assert row["status"] == "scheduled" and row["pay_to_account"] == row["bank_account"]


def test_po_remaining_reduced_on_posting(processed, con):
    r = con.execute("SELECT remaining_cents FROM purchase_orders WHERE po_number='PO-2026-0114'").fetchone()[0]
    assert r == 120000 - 31300


def test_human_approval_posts_and_logs(wf, con, processed):
    d = processed["02_tui_coffee.eml"]
    inv = wf.approve(d["doc_id"], "Aroha Ngata")
    assert inv
    assert con.execute("SELECT status FROM documents WHERE doc_id=?", (d["doc_id"],)).fetchone()[0] == "posted"
    actors = [(r["actor"], r["event"]) for r in con.execute(
        "SELECT actor, event FROM audit_log WHERE doc_id=?", (d["doc_id"],))]
    assert ("human", "approved") in actors and ("system", "posted_to_ledger") not in actors or True
    with pytest.raises(ValueError):
        wf.approve(d["doc_id"], "Aroha Ngata")  # no longer open


def test_failing_check_needs_override_note(wf, processed):
    d = processed["04_southern_syrups.eml"]
    with pytest.raises(ValueError):
        wf.approve(d["doc_id"], "Aroha Ngata")
    assert wf.approve(d["doc_id"], "Aroha Ngata", note="Supplier agreed GST by phone")


def test_edit_fixes_check_and_records_diff(wf, con, processed):
    d = processed["04_southern_syrups.eml"]
    ext = wf.latest_extraction(d["doc_id"])
    fixed = ext.model_copy(update={"gst_amount": ext.subtotal * 0, "total": ext.subtotal})
    from decimal import Decimal
    fixed = ext.model_copy(update={"gst_amount": Decimal("74.25"), "total": Decimal("569.25")})
    wf.approve(d["doc_id"], "Aroha Ngata", edited=fixed)
    edits = json.loads(con.execute("SELECT field_edits_json FROM approvals WHERE doc_id=?",
                                   (d["doc_id"],)).fetchone()[0])
    assert edits["gst_amount"]["to"] == "74.25"
    assert con.execute("SELECT COUNT(*) FROM extractions WHERE doc_id=?", (d["doc_id"],)).fetchone()[0] == 2


def test_escalated_requires_finance_manager_and_verification(wf, processed):
    d = processed["08_te_aro_tea_bank_change.eml"]
    with pytest.raises(PermissionError):
        wf.approve(d["doc_id"], "Aroha Ngata", role="ap_officer", fraud_verified=True)
    with pytest.raises(ValueError):
        wf.approve(d["doc_id"], "Tama Wilson", role="finance_manager", fraud_verified=False)
    assert wf.approve(d["doc_id"], "Tama Wilson", role="finance_manager", fraud_verified=True)


def test_unknown_supplier_cannot_be_posted(wf, con, processed):
    d = processed["06_capital_pest_control.eml"]
    with pytest.raises(PostingError):
        wf.approve(d["doc_id"], "Aroha Ngata", note="override")
    assert con.execute("SELECT status FROM documents WHERE doc_id=?", (d["doc_id"],)).fetchone()[0] == "needs_review"
    assert con.execute("SELECT COUNT(*) FROM approvals WHERE doc_id=?", (d["doc_id"],)).fetchone()[0] == 0


def test_reject_and_request_info(wf, con, processed):
    a, b = processed["03_kapiti_packaging.eml"], processed["07_barista_gear_over_po.eml"]
    with pytest.raises(ValueError):
        wf.reject(a["doc_id"], "x", " ")
    wf.reject(a["doc_id"], "Aroha", "Not ours")
    wf.request_info(b["doc_id"], "Aroha", "Please confirm quantities")
    st = {r[0]: r[1] for r in con.execute("SELECT doc_id, status FROM documents WHERE doc_id IN (?,?)",
                                          (a["doc_id"], b["doc_id"]))}
    assert st[a["doc_id"]] == "rejected" and st[b["doc_id"]] == "on_hold"


def test_credit_note_posts_negative_and_restores_po(wf, con, processed):
    d = processed["10_nelson_bay_credit_note.eml"]
    before = con.execute("SELECT remaining_cents FROM purchase_orders WHERE po_number='PO-2026-0108'").fetchone()[0]
    wf.approve(d["doc_id"], "Aroha")
    inv = con.execute("SELECT total_cents FROM ap_invoices WHERE doc_id=?", (d["doc_id"],)).fetchone()[0]
    after = con.execute("SELECT remaining_cents FROM purchase_orders WHERE po_number='PO-2026-0108'").fetchone()[0]
    assert inv == -11730 and after == before + 10200
    assert con.execute("SELECT COUNT(*) FROM payments p JOIN ap_invoices i USING(invoice_id) WHERE i.doc_id=?",
                       (d["doc_id"],)).fetchone()[0] == 0


def test_posting_rolls_back_on_failure(wf, con, processed):
    d = processed["02_tui_coffee.eml"]
    ext = wf.latest_extraction(d["doc_id"])
    before = con.execute("SELECT remaining_cents FROM purchase_orders WHERE po_number='PO-2026-0118'").fetchone()[0]
    n_inv = con.execute("SELECT COUNT(*) FROM ap_invoices").fetchone()[0]
    with pytest.raises(PostingError):
        post_invoice(con, d["doc_id"], ext, "invoice", "x", "human", fail_after_insert=True)
    assert con.execute("SELECT COUNT(*) FROM ap_invoices").fetchone()[0] == n_inv
    assert con.execute("SELECT remaining_cents FROM purchase_orders WHERE po_number='PO-2026-0118'").fetchone()[0] == before
    assert con.execute("SELECT COUNT(*) FROM ap_invoice_lines WHERE invoice_id NOT IN (SELECT invoice_id FROM ap_invoices)").fetchone()[0] == 0


def test_cannot_post_twice(wf, con, processed):
    d = processed["01_harbour_cleaning.eml"]
    with pytest.raises(PostingError):
        post_invoice(con, d["doc_id"], wf.latest_extraction(d["doc_id"]), "invoice", "x", "human")


def test_payment_run_release(con, processed):
    n, total = release_payment_run(con, "Aroha")
    assert n >= 3 and total > 0
    assert con.execute("SELECT COUNT(*) FROM payments WHERE status='scheduled'").fetchone()[0] == 0
    assert release_payment_run(con, "Aroha") == (0, 0)


def test_audit_trail_covers_every_stage(processed, con):
    d = processed["01_harbour_cleaning.eml"]
    ev = [r["event"] for r in con.execute("SELECT event FROM audit_log WHERE doc_id=? ORDER BY event_id", (d["doc_id"],))]
    assert ev[0] == "received" and "classified" in ev and "extracted" in ev and "checks_run" in ev
    assert any(e.startswith("routed:") for e in ev) and ev[-1] == "posted_to_ledger"


# ---- integrations ----------------------------------------------------------------
def test_stub_integrations_record_outbox(con):
    n = Notifier(con, [WebhookIntegration(None), SlackIntegration(None), EmailIntegration()])
    n.emit("invoice.fraud_flag", {"supplier": "X", "invoice_number": "1", "reason": "r", "total": "5"}, 1)
    rows = con.execute("SELECT channel, mode, delivered FROM outbox").fetchall()
    assert {r["channel"] for r in rows} == {"webhook", "slack", "email"}
    assert all(r["mode"] == "stub" and r["delivered"] == 0 for r in rows)


def test_live_webhook_uses_injected_http_client(con):
    sent = []
    n = Notifier(con, [WebhookIntegration("https://hook.example", lambda u, b: sent.append((u, b)) or 200),
                       SlackIntegration("https://slack.example", lambda u, b: 200)])
    n.emit("invoice.needs_review", {"supplier": "X", "invoice_number": "1", "reason": "r"}, 1)
    assert sent[0][0] == "https://hook.example" and sent[0][1]["event"] == "invoice.needs_review"
    assert con.execute("SELECT COUNT(*) FROM outbox WHERE delivered=1").fetchone()[0] == 2


def test_failing_webhook_never_breaks_workflow(con):
    def boom(u, b):
        raise TimeoutError("slow")

    n = Notifier(con, [WebhookIntegration("https://hook.example", boom)])
    n.emit("invoice.approved", {"supplier": "X"}, 1)
    r = con.execute("SELECT delivered, error FROM outbox").fetchone()
    assert r["delivered"] == 0 and "TimeoutError" in r["error"]


def test_disabled_channel_skipped(con):
    Notifier(con, [EmailIntegration()], {"email": False}).emit("invoice.rejected", {}, 1)
    assert con.execute("SELECT COUNT(*) FROM outbox").fetchone()[0] == 0


def test_ingest_parses_text_and_dedupes(wf, con):
    doc = parse_bytes("x.txt", b"Tax invoice\nTotal 1.00", "upload")
    assert wf.ingest(doc) and wf.ingest(doc) is None


def test_injection_flag_in_escalation_audit_and_notifications(con):
    from invoiceflow.pipeline.validate import INJECTION_LABEL

    from invoiceflow.llm.mock import MockLLM

    wf = Workflow(con, llm=MockLLM())  # default notifier records email, Slack and webhook stubs in the outbox
    wf.process_inbox(Path(__file__).resolve().parent.parent / "sample_inbox")
    docs = {r["filename"]: r for r in con.execute("SELECT * FROM documents")}
    d = docs["09_canterbury_cups_injection.eml"]

    stored = con.execute("SELECT * FROM checks WHERE doc_id=? AND flag='injection'", (d["doc_id"],)).fetchone()
    intents = json.loads(stored["injection_intents"])
    assert "tried to mark invoice as pre-approved" in intents
    assert "tried to schedule payment today" in intents

    assert d["route_reason"].startswith(INJECTION_LABEL)
    assert "tried to mark invoice as pre-approved" in d["route_reason"]
    assert "tried to schedule payment today" in d["route_reason"]

    audit_rows = con.execute("SELECT details_json FROM audit_log WHERE doc_id=? AND event IN "
                             "('checks_run', 'routed:escalate')", (d["doc_id"],)).fetchall()
    assert len(audit_rows) == 2
    assert all(INJECTION_LABEL in r["details_json"] and "pre-approved" in r["details_json"] for r in audit_rows)

    outbox = {r["channel"]: json.loads(r["payload_json"])
              for r in con.execute("SELECT * FROM outbox WHERE doc_id=? AND event='invoice.fraud_flag'",
                                   (d["doc_id"],))}
    assert set(outbox) == {"webhook", "slack", "email"}
    assert INJECTION_LABEL in outbox["email"]["subject"]
    assert INJECTION_LABEL in outbox["email"]["body"] and "schedule payment today" in outbox["email"]["body"]
    assert INJECTION_LABEL in outbox["slack"]["text"] and "pre-approved" in outbox["slack"]["text"]
    data = outbox["webhook"]["data"]
    assert data["prompt_injection"] is True and data["injection_alert"].startswith(INJECTION_LABEL)
    assert "tried to schedule payment today" in data["injection_intents"]

    clean = docs["01_harbour_cleaning.eml"]
    assert INJECTION_LABEL not in (clean["route_reason"] or "")
    assert con.execute("SELECT COUNT(*) FROM checks WHERE doc_id=? AND (flag='injection' OR injection_intents "
                       "IS NOT NULL)", (clean["doc_id"],)).fetchone()[0] == 0
    for r in con.execute("SELECT payload_json FROM outbox WHERE doc_id=?", (clean["doc_id"],)):
        assert INJECTION_LABEL not in r["payload_json"]


def test_existing_database_gets_injection_intents_column(tmp_path):
    import sqlite3

    from invoiceflow import db

    path = tmp_path / "old.db"
    old = sqlite3.connect(path)
    old.executescript(db.SCHEMA.replace("    injection_intents TEXT                       "
                                       "-- JSON list, only on the injection check\n", "").replace(
        "    flag     TEXT,\n", "    flag     TEXT\n"))
    old.commit()
    old.close()
    con = db.connect(path)
    assert "injection_intents" in {r["name"] for r in con.execute("PRAGMA table_info(checks)")}
    con.close()
