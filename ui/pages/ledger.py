from __future__ import annotations

import altair as alt
import pandas as pd
import streamlit as st

from invoiceflow.config import today
from invoiceflow.pipeline.post import release_payment_run
from ui import state
from ui.components import AMBER, BLUE, GREEN, TEAL, header, kpis, money


def render() -> None:
    header("Ledger & payments", "What has been posted, what we owe and when - and what's left on each purchase order.")
    pay = state.df("""SELECT p.payment_id, p.due_date, p.amount_cents, p.status, p.pay_to_account, s.name supplier,
                             i.invoice_number FROM payments p JOIN ap_invoices i USING (invoice_id)
                      JOIN suppliers s USING (supplier_id)""")
    sched = pay[pay["status"] == "scheduled"]
    posted = state.df("""SELECT i.posted_at, s.name supplier, i.invoice_number, i.doc_type, po.po_number,
                                i.total_cents, i.approved_by, i.approval_kind, i.due_date,
                                (SELECT status FROM payments p WHERE p.invoice_id = i.invoice_id) pay_status
                         FROM ap_invoices i JOIN suppliers s USING (supplier_id)
                         LEFT JOIN purchase_orders po USING (po_id) ORDER BY i.posted_at DESC""")
    this_run = posted[posted["approval_kind"] != "history"]
    next_due = sched["due_date"].min() if not sched.empty else None
    kpis([
        ("Posted this run", money(this_run["total_cents"].sum() / 100), f"{len(this_run)} documents", GREEN),
        ("Scheduled to pay", money(sched["amount_cents"].sum() / 100), f"{len(sched)} payments awaiting release", AMBER),
        ("Next due", pd.to_datetime(next_due).strftime("%d %b") if next_due else "—", "Earliest scheduled payment", BLUE),
        ("Paid (history)", money(pay[pay["status"] == "paid"]["amount_cents"].sum() / 100, 0), "Oct–Dec 2026", TEAL),
    ])

    c1, c2 = st.columns([1.5, 1], gap="large")
    with c1:
        with st.container(border=True):
            st.markdown("**Payment schedule** <span class='kf-muted'>· by due date</span>", unsafe_allow_html=True)
            schedule_chart(pay)
    with c2:
        with st.container(border=True):
            st.markdown("**Payment run**")
            if sched.empty:
                st.markdown("<span class='kf-muted'>No payments waiting. Approve invoices in the review queue and "
                            "they'll appear here.</span>", unsafe_allow_html=True)
            else:
                st.markdown(f"<div class='kf-big'>{money(sched['amount_cents'].sum() / 100)}</div>"
                            f"<div class='kf-muted' style='margin:.2rem 0 .8rem'>{len(sched)} scheduled payments · "
                            "each goes to the supplier's <b>verified master bank account</b>, never the one on the "
                            "invoice.</div>", unsafe_allow_html=True)
                view = sched.sort_values("due_date").assign(Amount=sched["amount_cents"] / 100)
                st.dataframe(view[["due_date", "supplier", "invoice_number", "Amount", "pay_to_account"]],
                             hide_index=True, use_container_width=True, height=min(38 + 35 * len(view), 250),
                             column_config={"due_date": "Due", "supplier": "Supplier", "invoice_number": "Invoice",
                                            "Amount": st.column_config.NumberColumn(format="dollar"),
                                            "pay_to_account": "Pays into"})
                reviewer, _ = state.reviewer()
                if st.button(f"Release payment run as {reviewer}", type="primary", icon=":material/payments:",
                             use_container_width=True):
                    n, total = release_payment_run(state.connection(), reviewer)
                    state.workflow().notifier.emit("payment.run_released",
                                                   {"supplier": f"{n} payments", "total": f"{total / 100:,.2f}",
                                                    "reason": f"Released by {reviewer}"})
                    st.toast(f"Released {n} payments ({money(total / 100)}). In real life: a bank file / Xero batch.",
                             icon="💸")
                    st.rerun()
                st.caption("Nothing is paid until a person releases the run - even auto-approved invoices.")

    st.markdown("#### Posted invoices")
    table = posted.assign(
        Posted=posted["posted_at"].str.slice(0, 10),
        Total=posted["total_cents"] / 100,
        Type=posted["doc_type"].map({"invoice": "Invoice", "credit_note": "Credit note"}),
        Approval=posted.apply(lambda r: {"auto_policy": "⚙ Auto policy", "history": "History (pre-demo)"}.get(
            r["approval_kind"], f"● {r['approved_by']}"), axis=1),
        Payment=posted["pay_status"].fillna("—").str.capitalize(),
    )
    st.dataframe(table[["Posted", "supplier", "invoice_number", "Type", "po_number", "Total", "Approval", "Payment"]],
                 hide_index=True, use_container_width=True, height=360,
                 column_config={"supplier": "Supplier", "invoice_number": "Number", "po_number": "PO",
                                "Total": st.column_config.NumberColumn(format="dollar")})

    st.markdown("#### Purchase order utilisation")
    po_chart()


def schedule_chart(pay: pd.DataFrame) -> None:
    if pay.empty:
        st.caption("No payments yet.")
        return
    d = pay.copy()
    d["Due"] = pd.to_datetime(d["due_date"])
    d = d[d["Due"] >= pd.Timestamp(today()) - pd.Timedelta(days=30)]
    d["Week"] = d["Due"].dt.to_period("W-SUN").dt.start_time
    d["Amount"] = d["amount_cents"] / 100
    d["Status"] = d["status"].str.capitalize()
    agg = d.groupby(["Week", "Status"], as_index=False)["Amount"].sum()
    colors = {"Paid": "#94A3B8", "Scheduled": "#D97706", "Released": GREEN}
    chart = alt.Chart(agg).mark_bar(cornerRadiusTopLeft=4, cornerRadiusTopRight=4, size=34).encode(
        x=alt.X("Week:T", title="Week starting", axis=alt.Axis(format="%d %b", labelAngle=0, grid=False)),
        y=alt.Y("sum(Amount):Q", title="NZD", axis=alt.Axis(format="$,.0f", gridColor="#EEF1F4")),
        color=alt.Color("Status:N", scale=alt.Scale(domain=list(colors), range=list(colors.values())),
                        legend=alt.Legend(orient="top", title=None)),
        tooltip=[alt.Tooltip("Week:T", format="%d %b %Y"), "Status", alt.Tooltip("sum(Amount):Q", format="$,.2f")],
    )
    today_rule = alt.Chart(pd.DataFrame({"t": [pd.Timestamp(today())]})).mark_rule(
        color="#0F766E", strokeDash=[4, 3]).encode(x="t:T")
    st.altair_chart((chart + today_rule).properties(height=260).configure_view(strokeWidth=0),
                    use_container_width=True)


def po_chart() -> None:
    po = state.df("""SELECT po.po_number, s.name supplier, po.total_cents, po.remaining_cents, po.status, po.description
                     FROM purchase_orders po JOIN suppliers s USING (supplier_id)
                     WHERE po.status = 'open' ORDER BY po.po_number""")
    po["Used"] = (po["total_cents"] - po["remaining_cents"]) / 100
    po["Remaining"] = po["remaining_cents"] / 100
    po["Label"] = po["po_number"] + " · " + po["supplier"].str.replace(r" (Ltd|Co\.|Co-operative).*", "", regex=True)
    po["Pct"] = po["Used"] / (po["total_cents"] / 100)
    long = po.melt(id_vars=["Label", "Pct", "po_number"], value_vars=["Used", "Remaining"], var_name="Part",
                   value_name="NZD")
    chart = alt.Chart(long).mark_bar(height=14).encode(
        y=alt.Y("Label:N", sort=alt.SortField("po_number"), title=None, axis=alt.Axis(labelLimit=320, labelOverlap=False, labelFontSize=11)),
        x=alt.X("sum(NZD):Q", stack="zero", title="NZD excl. GST", axis=alt.Axis(format="$,.0f", gridColor="#EEF1F4")),
        color=alt.Color("Part:N", scale=alt.Scale(domain=["Used", "Remaining"], range=[TEAL, "#D5E3E1"]),
                        legend=alt.Legend(orient="top", title=None)),
        order=alt.Order("Part:N", sort="descending"),
        tooltip=["Label", "Part", alt.Tooltip("NZD:Q", format="$,.2f"), alt.Tooltip("Pct:Q", format=".0%", title="Used")],
    )
    st.altair_chart(chart.properties(height=max(200, 28 * len(po))).configure_view(strokeWidth=0),
                    use_container_width=True)
