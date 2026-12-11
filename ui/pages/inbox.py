from __future__ import annotations

import pandas as pd
import streamlit as st

from ui import nav, state
from ui.components import (ROUTE, checks_grid, check_counts, esc, header, money, pill, status_pill, status_text,
                           timeline)
from invoiceflow import audit

FILTERS = {
    "All": None,
    "Needs action": ("needs_review", "escalated", "on_hold"),
    "Posted": ("posted", "approved"),
    "Rejected & archived": ("rejected", "archived"),
}


def render() -> None:
    header("Inbox", "Every document received, where it is in the workflow, and why.")
    docs = state.df("""SELECT d.doc_id, d.received_at, COALESCE(d.supplier_name, d.sender) AS who, d.subject,
                              d.doc_type, d.total_cents, d.status, d.route, d.route_reason, d.filename,
                              (SELECT reviewer FROM approvals a WHERE a.doc_id = d.doc_id ORDER BY approval_id DESC LIMIT 1) AS decided_by
                       FROM documents d ORDER BY d.received_at DESC""")
    if docs.empty:
        st.info("Nothing here yet - process the inbox on the Overview page.", icon=":material/inbox:")
        nav.link("overview", "Go to Overview", ":material/arrow_forward:")
        return

    choice = st.segmented_control("Filter", list(FILTERS), default="All", label_visibility="collapsed")
    wanted = FILTERS.get(choice or "All")
    view = docs if wanted is None else docs[docs["status"].isin(wanted)]

    table = view.assign(
        Status=view["status"].map(status_text),
        Received=view["received_at"].str.slice(5, 16).str.replace("-", "/", n=1),
        From=view["who"].str.replace(r"\s*<.*>", "", regex=True).str.strip('"'),
        Type=view["doc_type"].map({"invoice": "Invoice", "credit_note": "Credit note", "not_invoice": "Other"}),
        Total=view["total_cents"].map(lambda c: "—" if pd.isna(c) else f"${c / 100:,.2f}"),
        Decision=view["decided_by"].map(lambda v: {"policy": "Auto policy"}.get(v, v) if pd.notna(v) else "—"),
    )[["Status", "Received", "From", "subject", "Type", "Total", "Decision", "route_reason"]]
    event = st.dataframe(
        table, hide_index=True, use_container_width=True, on_select="rerun", selection_mode="single-row",
        key="inbox_table", height=min(38 + 35 * len(table), 520),
        column_config={
            "Status": st.column_config.TextColumn(width="medium"),
            "Received": st.column_config.TextColumn(width="small"),
            "From": st.column_config.TextColumn(width="medium"),
            "subject": st.column_config.TextColumn("Subject", width="medium"),
            "Type": st.column_config.TextColumn(width="small"),
            "Total": st.column_config.TextColumn(width="small"),
            "Decision": st.column_config.TextColumn("Decided by", width="small"),
            "route_reason": st.column_config.TextColumn("Why", width="large"),
        },
    )
    sel = event.selection.rows if event and event.selection else []
    if not sel:
        st.caption("Select a row to see its full journey through the workflow.")
        return
    doc_id = int(view.iloc[sel[0]]["doc_id"])
    detail(doc_id)


def detail(doc_id: int) -> None:
    d = state.one("SELECT * FROM documents WHERE doc_id = ?", (doc_id,))
    wf = state.workflow()
    ext = wf.latest_extraction(doc_id)
    checks = state.rows("SELECT * FROM checks WHERE doc_id = ?", (doc_id,))
    st.divider()
    title = d["supplier_name"] or (d["sender"] or "").split("<")[0].strip(' "')
    sub = f"{ext.invoice_number} · {money(ext.total)}" if ext else esc(d["subject"])
    st.html(f'<div style="display:flex;justify-content:space-between;align-items:flex-start;gap:1rem">'
            f'<div><div class="kf-muted">{esc(d["filename"])}</div><div class="kf-big">{esc(title)}</div>'
            f'<div class="kf-muted" style="margin-top:.2rem">{esc(sub)}</div></div>'
            f'<div style="text-align:right">{status_pill(d["status"])}<div class="kf-muted" style="margin-top:.4rem;max-width:30rem">'
            f'{esc(d["route_reason"] or "")}</div></div></div>')
    c1, c2 = st.columns([1, 1.4], gap="large")
    with c1:
        st.markdown("**Journey**")
        timeline(audit.events(state.connection(), doc_id))
    with c2:
        if checks:
            st.html(f'<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:.4rem">'
                    f'<b>Checks</b><span>{check_counts(checks)}</span></div>')
            checks_grid(checks)
        if ext:
            with st.expander("Extracted data (JSON)"):
                st.json(ext.model_dump(mode="json"), expanded=False)
        with st.expander("Original document"):
            st.code(d["raw_text"], language=None, wrap_lines=True)
    if d["status"] in ("needs_review", "escalated", "on_hold"):
        st.session_state["queue_select"] = doc_id
        nav.link("review", "Review this document", ":material/fact_check:")
