from __future__ import annotations

import altair as alt
import pandas as pd
import streamlit as st

from invoiceflow.pipeline.validate import RULES
from ui import nav, state
from ui.components import (AMBER, BLUE, GREEN, RED, ROUTE, ROUTE_COLORS, TEAL, esc, flow, header, kpis, money,
                           pill, status_pill)


def process_inbox() -> None:
    wf = state.workflow()
    files = state.pending_inbox_files()
    with st.status(f"Processing {len(files)} emails…", expanded=True) as box:
        for path in files:
            doc_id = wf.ingest_bytes(path.name, path.read_bytes(), source="email")
            if doc_id is None:
                continue
            r = wf.process(doc_id)
            label, _ = ROUTE.get(r.route, (r.route, ""))
            st.write(f"**{path.name}** → {label}")
        box.update(label=f"Processed {len(files)} emails", state="complete", expanded=False)
    st.session_state["just_processed"] = len(files)


def upload_box() -> None:
    up = st.file_uploader("Drop a supplier invoice", type=["eml", "pdf", "txt"], accept_multiple_files=True,
                          help="Email (.eml), PDF with a text layer, or plain text.", label_visibility="collapsed")
    if up and st.button("Process upload", icon=":material/upload:"):
        wf = state.workflow()
        for f in up:
            doc_id = wf.ingest_bytes(f.name, f.getvalue(), source="upload")
            if doc_id is None:
                st.info(f"{f.name} was already received - ignored (idempotent ingest).")
            else:
                r = wf.process(doc_id)
                st.toast(f"{f.name} → {ROUTE.get(r.route, (r.route,))[0]}")
        st.rerun()


def render() -> None:
    header("Accounts payable", "Supplier invoices arrive by email. AI reads them, rules check them, people approve them.")
    pending = state.pending_inbox_files()
    docs = state.df("SELECT * FROM documents")

    if docs.empty:
        st.html(
            '<div class="kf-hero"><span class="kf-badge">SYNTHETIC DEMO</span>'
            '<h2 style="margin-top:.6rem">Kōwhai Supply Co. has 14 unread supplier emails</h2>'
            '<p>Invoices, a credit note, a statement, a newsletter - and two that are trying to trick you. '
            'Process the inbox to watch the workflow extract, check and route each one. '
            'The AI only reads documents; every decision about money is made by fixed rules and a person.</p></div>')
    flow_steps(docs)

    with st.container(border=True):
        a, b = st.columns([3, 1.1], vertical_alignment="center")
        just = st.session_state.pop("just_processed", None)
        c = state.counts()
        if pending:
            a.markdown(f"**📬 {len(pending)} new email{'s' if len(pending) != 1 else ''}** waiting in the "
                       "accounts-payable mailbox (accounts@ Kōwhai Supply Co.)")
            if b.button("Process inbox", type="primary", icon=":material/play_arrow:", use_container_width=True):
                process_inbox()
                st.rerun()
        else:
            lead = f"✅ **Processed {just} emails.** " if just else "✅ **Inbox processed.** "
            todo = (f"{c['open']} item{'s' if c['open'] != 1 else ''} need{'s' if c['open'] == 1 else ''} a person."
                    if c["open"] else "Nothing is waiting for a decision.")
            a.markdown(lead + todo)
            with b:
                if c["open"]:
                    nav.link("review", "Open review queue", ":material/arrow_forward:")
        with st.expander("Upload your own invoice (.eml, .pdf, .txt)"):
            upload_box()

    if docs.empty:
        return

    run_kpis(docs)
    c1, c2 = st.columns([1, 1.15], gap="large")
    with c1:
        route_chart(docs)
    with c2:
        attention_list()


def flow_steps(docs: pd.DataFrame) -> None:
    n = len(docs)
    invoices = int(docs["doc_type"].isin(["invoice", "credit_note"]).sum()) if n else 0
    human = int(docs["route"].isin(["needs_review", "escalate"]).sum()) if n else 0
    posted = int((docs["status"] == "posted").sum()) if n else 0
    dash = "—" if not n else None
    flow([
        ("Email", "Received", dash or str(n), "Emails, PDFs and uploads", BLUE),
        ("AI model", "Classified & extracted", dash or str(invoices), "Typed fields, validated by schema", "#7C3AED"),
        ("Rules", "Checked", dash or str(invoices), f"{len(RULES)} deterministic checks vs POs", AMBER),
        ("Person", "Human decision", dash or str(human), "Review queue & fraud escalations", RED),
        ("Ledger", "Posted", dash or str(posted), "Payment still needs a human release", GREEN),
    ])


def run_kpis(docs: pd.DataFrame) -> None:
    inv = docs[docs["doc_type"].isin(["invoice", "credit_note"])]
    auto = int((docs["route"] == "auto_approve").sum())
    posted = state.one("SELECT COALESCE(SUM(total_cents),0) t, COUNT(*) n FROM ap_invoices WHERE doc_id IS NOT NULL")
    avg_ms = docs["processing_ms"].dropna().mean() if docs["processing_ms"].notna().any() else 0
    c = state.counts()
    kpis([
        ("Processed", str(len(docs)), f"{len(inv)} invoices / credit notes", TEAL),
        ("Auto-approved", f"{auto / len(inv):.0%}" if len(inv) else "—", f"{auto} clean & under the limit", GREEN),
        ("Awaiting review", str(c["review"] + int((docs['status'] == 'on_hold').sum())), "Needs a person", AMBER),
        ("Escalated", str(c["escalated"]), "Possible fraud", RED),
        ("Posted", money(posted["t"] / 100, 0), f"{posted['n']} documents this run", BLUE),
        ("Avg processing", f"{avg_ms:,.0f} ms" if avg_ms < 1000 else f"{avg_ms / 1000:.1f} s",
         "Per document (offline mock)" if state.llm().provider == "mock" else "Per document, AI + rules", "#7C3AED"),
    ])


def route_chart(docs: pd.DataFrame) -> None:
    with st.container(border=True):
        st.markdown("**Where documents went**")
        d = docs.dropna(subset=["route"]).copy()
        d["Outcome"] = d["route"].map(lambda r: ROUTE.get(r, (r,))[0])
        agg = d.groupby("Outcome").size().reset_index(name="Documents")
        order = [ROUTE[k][0] for k in ROUTE]
        chart = (
            alt.Chart(agg)
            .mark_bar(cornerRadiusEnd=6, height=26)
            .encode(
                y=alt.Y("Outcome:N", sort=order, title=None, axis=alt.Axis(labelFontSize=13, labelPadding=8)),
                x=alt.X("Documents:Q", title=None, axis=alt.Axis(tickMinStep=1, grid=False, labels=False, ticks=False, domain=False)),
                color=alt.Color("Outcome:N", scale=alt.Scale(domain=list(ROUTE_COLORS), range=list(ROUTE_COLORS.values())),
                                legend=None),
                tooltip=["Outcome", "Documents"],
            )
        )
        labels = chart.mark_text(align="left", dx=6, fontSize=13, fontWeight="bold", color="#14213D").encode(
            text="Documents:Q", color=alt.value("#14213D"))
        st.altair_chart((chart + labels).properties(height=230).configure_view(strokeWidth=0), use_container_width=True)


def attention_list() -> None:
    with st.container(border=True):
        st.markdown("**Needs your attention**")
        items = state.rows("""SELECT doc_id, status, supplier_name, sender, total_cents, route_reason FROM documents
                               WHERE status IN ('escalated','needs_review','on_hold')
                               ORDER BY CASE status WHEN 'escalated' THEN 0 WHEN 'needs_review' THEN 1 ELSE 2 END,
                                        total_cents DESC""")
        if not items:
            st.markdown("<span class='kf-muted'>Nothing waiting - inbox zero. ✨</span>", unsafe_allow_html=True)
            return
        html_rows = []
        for r in items[:6]:
            who = r["supplier_name"] or r["sender"] or "Unknown"
            reason = r["route_reason"] or ""
            if len(reason) > 92:
                reason = reason[:90].rsplit(" ", 1)[0] + "…"
            html_rows.append(
                f'<div class="kf-attn"><div style="min-width:0"><div class="s">{esc(who)}</div>'
                f'<div class="r">{esc(reason)}</div></div><div style="text-align:right">'
                f'<div class="a">{money((r["total_cents"] or 0) / 100)}</div>{status_pill(r["status"])}</div></div>')
        st.html("".join(html_rows))
        more = f" ({len(items)} items)" if len(items) > 6 else ""
        nav.link("review", f"Open review queue{more}", ":material/arrow_forward:")
