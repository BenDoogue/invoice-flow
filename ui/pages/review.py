from __future__ import annotations

import json

from decimal import Decimal

import pandas as pd
import streamlit as st
from pydantic import ValidationError

from invoiceflow.models import InvoiceExtraction, LineItem
from invoiceflow.pipeline.post import PostingError
from invoiceflow.pipeline.validate import (INJECTION_LABEL, injection_alert, injection_intents, match_supplier,
                                           suspicious_phrases)
from invoiceflow.workflow import diff_fields
from ui import nav, state
from ui.components import (banner, check_counts, checks_grid, esc, header, highlight_document, money, status_pill)

QUEUE_SQL = """SELECT doc_id, status, supplier_name, sender, total_cents, route_reason, doc_type FROM documents
               WHERE status IN ('escalated','needs_review','on_hold')
               ORDER BY CASE status WHEN 'escalated' THEN 0 WHEN 'needs_review' THEN 1 ELSE 2 END, received_at"""
DOT = {"escalated": ":red[**●**]", "needs_review": ":orange[**●**]", "on_hold": ":gray[**●**]"}
SHORT_STATUS = {"escalated": "Escalated", "needs_review": "Needs review", "on_hold": "Waiting on supplier"}


def render() -> None:
    queue = state.rows(QUEUE_SQL)
    header("Review queue", "Check what the AI read against the source, fix anything wrong, then decide.",
           right_html=f'<span class="kf-muted">{len(queue)} waiting</span>' if queue else "")
    if not queue:
        done = state.one("SELECT COUNT(*) n FROM documents").__getitem__("n")
        if done:
            banner("ok", "Inbox zero", "Every document has a decision. Approved invoices are in the ledger, "
                   "waiting for a person to release the payment run.")
            nav.link("ledger", "Go to Ledger & payments", ":material/arrow_forward:")
        else:
            st.info("Nothing to review yet - process the inbox on the Overview page first.", icon=":material/inbox:")
            nav.link("overview", "Go to Overview", ":material/arrow_forward:")
        return

    ids = [r["doc_id"] for r in queue]
    by_id = {r["doc_id"]: r for r in queue}
    wanted = st.session_state.pop("queue_select", None)
    if wanted in ids:
        st.session_state["queue"] = wanted
    elif st.session_state.get("queue") not in ids:
        st.session_state["queue"] = ids[0]

    left, right = st.columns([0.95, 3.05], gap="large")
    with left:
        st.radio(
            "Queue", ids, key="queue", label_visibility="collapsed",
            format_func=lambda i: f"{DOT[by_id[i]['status']]} **{_who(by_id[i])}**",
            captions=[f"{money((by_id[i]['total_cents'] or 0) / 100)} · {SHORT_STATUS[by_id[i]['status']]}"
                      + (" · credit note" if by_id[i]["doc_type"] == "credit_note" else "") for i in ids],
        )
    with right:
        detail(st.session_state["queue"])


def _who(r) -> str:
    name = r["supplier_name"] or (r["sender"] or "Unknown").split("<")[0].strip(' "')
    return name if len(name) <= 30 else name[:28] + "…"


def detail(doc_id: int) -> None:
    con = state.connection()
    wf = state.workflow()
    d = state.one("SELECT * FROM documents WHERE doc_id = ?", (doc_id,))
    original = wf.latest_extraction(doc_id)
    reviewer, role = state.reviewer()
    is_credit = d["doc_type"] == "credit_note"

    # -- prompt-injection flag: first thing on the page, above every control --------------
    stored_checks = state.rows("SELECT * FROM checks WHERE doc_id = ?", (doc_id,))
    flags = {c["flag"] for c in stored_checks if c["flag"] and c["outcome"] == "fail"}
    inj, _ = suspicious_phrases(d["raw_text"])
    if "injection" in flags:
        row = next(c for c in stored_checks if c["flag"] == "injection" and c["outcome"] == "fail")
        # rows checked before this column existed fall back to the same classifier on the raw text
        intents = json.loads(row["injection_intents"]) if row["injection_intents"] else injection_intents(d["raw_text"])
        alert = injection_alert(intents)  # same text as the escalation reason and notifications
        banner("injection", INJECTION_LABEL,
               f"<b>{esc(alert[len(INJECTION_LABEL) + 3:])}</b> This email contains instructions aimed at an AI "
               "(highlighted in red below). The model only extracts data and has no power to approve or pay - and "
               "the rules flagged the text - so nothing happened. Confirm with the supplier that the invoice "
               "itself is genuine.")

    # -- header -----------------------------------------------------------------------
    total_now = original.total if original else None
    meta = []
    if original:
        meta.append(f"{'Credit note' if is_credit else 'Invoice'} {original.invoice_number}")
        meta.append(f"dated {original.invoice_date:%d %b %Y}")
        if original.due_date:
            meta.append(f"due {original.due_date:%d %b %Y}")
        meta.append(original.po_number or "no PO")
    st.html(
        f'<div style="display:flex;justify-content:space-between;align-items:flex-start;gap:1rem;margin-bottom:.6rem">'
        f'<div style="min-width:0"><div class="kf-big">{esc(d["supplier_name"] or d["sender"])}</div>'
        f'<div class="kf-muted" style="margin-top:.3rem">{esc(" · ".join(meta))}</div></div>'
        f'<div style="text-align:right"><div class="kf-big">{money(total_now)}</div>'
        f'<div style="margin-top:.35rem">{status_pill(d["status"])}</div></div></div>')

    # -- banners ----------------------------------------------------------------------
    supplier, _ = match_supplier(con, original) if original else (None, "none")
    if "fraud" in flags:
        msg = next(c["message"] for c in stored_checks if c["flag"] == "fraud")
        phone = f" Supplier phone on file: <b>{esc(supplier['phone'])}</b>." if supplier else ""
        banner("fraud", "Bank details don't match our records", esc(msg.split(". Changed")[0]) + "." + phone +
               " Payments only ever go to the verified account on file.")
    if original and supplier is None:
        banner("warn", "Not an approved supplier",
               "This invoice can't be posted until the supplier is onboarded and their bank account verified. "
               "Ask for their details, or reject it.")
    if d["status"] == "on_hold":
        last = state.one("SELECT reason, reviewer, decided_at FROM approvals WHERE doc_id=? AND decision='info_requested'"
                         " ORDER BY approval_id DESC LIMIT 1", (doc_id,))
        if last:
            banner("info", "Waiting on the supplier",
                   f"{esc(last['reviewer'])} asked on {esc(last['decided_at'][:10])}: “{esc(last['reason'])}”")
    elif not flags and d["route_reason"]:
        banner("warn" if "passed" not in d["route_reason"] else "info", "Why it's here", esc(d["route_reason"]))

    # -- source vs fields -----------------------------------------------------------------
    src, fields = st.columns([1, 1.05], gap="medium")
    with src:
        st.markdown("**Source document**")
        body = highlight_document(d["raw_text"], inj, original.bank_account if "fraud" in flags and original else None)
        st.html(f'<div class="kf-doc" style="max-height:{"none" if inj else "520px"}"><span class="meta">From: {esc(d["sender"])}<br>Subject: {esc(d["subject"])}'
                f'<br>Received: {esc(d["received_at"])}</span>{body}</div>')
    with fields:
        st.markdown("**Extracted fields** <span class='kf-muted'>· edit anything the AI got wrong</span>",
                    unsafe_allow_html=True)
        edited, error = field_editor(doc_id, original, is_credit)

    # -- checks (live, re-run on the reviewer's edits) ----------------------------------------
    ext = edited or original
    changes = diff_fields(original.model_dump(mode="json"), edited.model_dump(mode="json")) if (original and edited) else {}
    if ext is not None:
        checks, decision = wf.preview_checks(doc_id, ext)
        rows = [c.model_dump() for c in checks]
    else:
        checks, rows = [], []
    if error:
        st.error(error, icon=":material/error:")
    if changes:
        items = "".join(f"<div><code>{esc(k)}</code>: {esc(_short(v['from']))} → <b>{esc(_short(v['to']))}</b></div>"
                        for k, v in changes.items())
        st.html(f'<div class="kf-diff"><b>Your corrections</b> (saved to the audit trail as feedback)'
                f'{items}</div>')
    if rows:
        st.html(f'<div style="display:flex;justify-content:space-between;align-items:center;margin:1rem 0 .45rem">'
                f'<b>Checks{" - re-run with your edits" if changes else ""}</b><span>{check_counts(rows)}</span></div>')
        checks_grid(rows)

    # -- decision -------------------------------------------------------------------------------
    st.write("")
    with st.container(border=True):
        decision_panel(doc_id, d, ext, checks, changes, supplier, reviewer, role, edited)


def _short(v) -> str:
    s = str(v)
    return s if len(s) < 60 else s[:57] + "…"


def field_editor(doc_id: int, ext: InvoiceExtraction | None, is_credit: bool):
    k = f"f{doc_id}_"
    e = ext
    supplier = st.text_input("Supplier", value=e.supplier_name if e else "", key=k + "supplier")
    c1, c2 = st.columns(2)
    number = c1.text_input("Credit note no." if is_credit else "Invoice no.", value=e.invoice_number if e else "",
                           key=k + "number")
    po = c2.text_input("PO number", value=(e.po_number or "") if e else "", key=k + "po")
    c1, c2 = st.columns(2)
    inv_date = c1.date_input("Invoice date", value=e.invoice_date if e else None, key=k + "date", format="DD/MM/YYYY")
    due = c2.date_input("Due date", value=e.due_date if e else None, key=k + "due", format="DD/MM/YYYY")
    c1, c2, c3 = st.columns(3)
    sub = c1.number_input("Subtotal (ex GST)", value=float(e.subtotal) if e else 0.0, step=0.01, format="%.2f", key=k + "sub")
    gst = c2.number_input("GST", value=float(e.gst_amount) if e else 0.0, step=0.01, format="%.2f", key=k + "gst")
    tot = c3.number_input("Total (inc GST)", value=float(e.total) if e else 0.0, step=0.01, format="%.2f", key=k + "tot")
    c1, c2 = st.columns(2)
    bank = c1.text_input("Bank account on invoice", value=(e.bank_account or "") if e else "", key=k + "bank")
    gstno = c2.text_input("Supplier GST no.", value=(e.supplier_gst_number or "") if e else "", key=k + "gstno")
    lines = pd.DataFrame([li.model_dump() for li in e.line_items] if e else [],
                         columns=["description", "quantity", "unit_price", "line_total"]).astype(
        {"quantity": float, "unit_price": float, "line_total": float})
    with st.expander(f"Line items ({len(lines)})", expanded=False):
        lines = st.data_editor(lines, num_rows="dynamic", use_container_width=True, hide_index=True, key=k + "lines",
                               column_config={
                                   "description": st.column_config.TextColumn("Description", width="large"),
                                   "quantity": st.column_config.NumberColumn("Qty", format="%g"),
                                   "unit_price": st.column_config.NumberColumn("Unit", format="$%.2f"),
                                   "line_total": st.column_config.NumberColumn("Amount", format="$%.2f"),
                               })
    st.caption("The bank account is shown for comparison only: payments always go to the verified account on file.")
    if e:
        st.caption(f"AI confidence {e.confidence:.0%} · model output validated against the InvoiceExtraction schema")
    try:
        edited = InvoiceExtraction(
            supplier_name=supplier.strip(), invoice_number=number.strip(), invoice_date=inv_date, due_date=due,
            po_number=po.strip().upper() or None, subtotal=_d(sub), gst_amount=_d(gst), total=_d(tot),
            bank_account=bank.strip() or None, supplier_gst_number=gstno.strip() or None,
            currency=e.currency if e else "NZD",
            line_items=[LineItem(description=str(r.description), quantity=Decimal(str(r.quantity)),
                                 unit_price=_d(r.unit_price), line_total=_d(r.line_total))
                        for r in lines.dropna(subset=["description"]).itertuples() if str(r.description).strip()],
            field_confidence=e.field_confidence if e else {},
        )
        return edited, None
    except (ValidationError, ValueError, TypeError) as exc:
        return None, f"Some fields aren't valid yet: {exc}".split("\n")[0]


def _d(x) -> Decimal:
    return Decimal(str(round(float(x or 0), 2)))


def decision_panel(doc_id, d, ext, checks, changes, supplier, reviewer, role, edited) -> None:
    wf = state.workflow()
    failing = [c for c in checks if c.outcome == "fail" and not c.flag]
    escalated = d["status"] == "escalated"
    st.markdown("**Decision**")
    note = ""
    blockers = []
    if escalated and role != "finance_manager":
        blockers.append("Only the **finance manager** can approve escalated items - switch *Reviewing as* in the sidebar.")
    if ext is not None and supplier is None:
        blockers.append("Supplier isn't in the supplier master, so this can't be posted yet.")
    if ext is None:
        blockers.append("Fill in the fields above before approving.")
    verified = False
    if escalated and role == "finance_manager":
        phone = supplier["phone"] if supplier else "on file"
        verified = st.checkbox(f"I phoned the supplier on the number on file ({phone}) and confirmed this invoice "
                               "and their bank details.", key=f"verify{doc_id}")
    if failing and not blockers:
        n = len(failing)
        what = f"{n} checks still fail" if n > 1 else "1 check still fails"
        note = st.text_input(f"Override note - required because {what}", key=f"note{doc_id}", placeholder="e.g. GST difference agreed with supplier by phone")
    for b in blockers:
        st.markdown(f"<span class='kf-muted'>🔒 {b}</span>", unsafe_allow_html=True)

    can_approve = not blockers and (not escalated or verified) and (not failing or note.strip())
    c1, c2, c3, _ = st.columns([1.3, 1.15, 1, 1])
    label = "Approve credit" if d["doc_type"] == "credit_note" else "Approve & post"
    if c1.button(label, type="primary", icon=":material/check:", disabled=not can_approve,
                 use_container_width=True, key=f"approve{doc_id}"):
        try:
            wf.approve(doc_id, reviewer, edited=edited if changes else None, note=note, fraud_verified=verified,
                       role=role)
        except (ValueError, PermissionError, PostingError) as exc:
            st.error(str(exc))
        else:
            st.toast(f"Posted to the ledger by {reviewer}. Payment scheduled for release.", icon="✅")
            st.rerun()
    with c2.popover("Ask supplier", icon=":material/mail:", use_container_width=True):
        msg = st.text_area("Message to the supplier", key=f"ask{doc_id}",
                           value=_suggest_question(d, checks), height=110)
        if st.button("Send request", key=f"asksend{doc_id}", type="primary"):
            try:
                wf.request_info(doc_id, reviewer, msg)
            except ValueError as exc:
                st.error(str(exc))
            else:
                st.toast("Request recorded in the outbox (email stub).", icon="✉️")
                st.rerun()
    with c3.popover("Reject", icon=":material/close:", use_container_width=True):
        reason = st.text_area("Reason (sent to the supplier)", key=f"rej{doc_id}", height=90,
                              value=_suggest_reject(checks))
        if st.button("Reject document", key=f"rejsend{doc_id}", type="primary"):
            try:
                wf.reject(doc_id, reviewer, reason)
            except ValueError as exc:
                st.error(str(exc))
            else:
                st.toast("Rejected and logged.", icon="🗑️")
                st.rerun()


def _suggest_question(d, checks) -> str:
    failing = [c for c in checks if c.outcome in ("fail", "warn")]
    if any(c.rule == "po_match" for c in failing):
        return "Could you please resend this invoice with our purchase order number? Thanks."
    if any(c.rule == "gst" for c in failing):
        return "The GST on this invoice doesn't equal 15% of the subtotal. Could you please send a corrected invoice?"
    if any(c.rule == "supplier_known" for c in failing):
        return ("We don't have you set up as a supplier yet. Please send your GST number, bank account "
                "confirmation (bank-stamped) and contact details so we can onboard you.")
    if any(c.rule == "po_balance" for c in failing):
        return "This invoice is more than the remaining value of our PO. Can you confirm the items and quantities?"
    return ""


def _suggest_reject(checks) -> str:
    if any(c.flag == "fraud" for c in checks if c.outcome == "fail"):
        return "Bank details could not be verified with the supplier."
    if any(c.flag == "injection" for c in checks if c.outcome == "fail"):
        return "Invoice contained suspicious embedded instructions."
    return ""
