from __future__ import annotations

import streamlit as st

from invoiceflow.db import get_settings, set_setting
from invoiceflow.llm import describe_mode
from invoiceflow.pipeline.validate import RULES
from ui import state
from ui.components import AMBER, BLUE, GREEN, RED, banner, flow, header


def render() -> None:
    header("Settings & about", "Tune the approval policy, switch integrations, and see how the workflow is built.")
    con = state.connection()
    cfg = get_settings(con)
    s = state.settings()
    t1, t2 = st.tabs(["Policy & integrations", "How it works"])
    with t1:
        c1, c2 = st.columns(2, gap="large")
        with c1, st.container(border=True):
            st.markdown("**Approval policy**")
            with st.form("policy"):
                limit = st.number_input("Auto-approve limit (NZD incl. GST)", min_value=0.0, step=100.0,
                                        value=float(cfg["auto_approve_limit"]),
                                        help="Set to 0 to send every invoice to a person.")
                tol = st.slider("PO overrun tolerance (%)", 0.0, 10.0, float(cfg["po_tolerance_pct"]), 0.5)
                conf = st.slider("Minimum AI confidence for auto-approval", 0.5, 1.0, float(cfg["min_confidence"]), 0.01)
                if st.form_submit_button("Save policy", type="primary"):
                    set_setting(con, "auto_approve_limit", limit)
                    set_setting(con, "po_tolerance_pct", tol)
                    set_setting(con, "min_confidence", conf)
                    st.toast("Saved - applies to documents processed from now on.", icon="✅")
            st.caption("Fixed regardless of policy: fraud/injection flags always escalate, duplicates are always "
                       "rejected, credit notes always need a person, and payments always need a human release.")
        with c2, st.container(border=True):
            st.markdown("**Integrations**")
            integ = dict(cfg.get("integrations", {}))
            rows = [("webhook", "Webhook (Zapier / Make / n8n / ERP)", s.webhook_url),
                    ("slack", "Slack - AP channel", s.slack_webhook_url),
                    ("email", "Email to suppliers & approvers", None)]
            for key, label, url in rows:
                mode = "live" if url else "stub - recorded in outbox"
                integ[key] = st.toggle(f"{label}  ·  _{mode}_", value=integ.get(key, True), key=f"int_{key}")
            if integ != cfg.get("integrations"):
                set_setting(con, "integrations", integ)
            st.markdown("**Model**")
            st.markdown(f"{describe_mode(state.llm())}")
            st.caption("Set LLM_PROVIDER=openai|anthropic|gemini|ollama and the matching API key in .env, then "
                       "restart. With no key the app runs fully offline.")
    with t2:
        about()


def about() -> None:
    flow([
        ("Code", "Ingest", "1", ".eml / PDF / upload · SHA-256 de-dupe", BLUE),
        ("AI model", "Classify", "2", "invoice · credit note · other", "#7C3AED"),
        ("AI model", "Extract", "3", "JSON → pydantic, 1 repair retry", "#7C3AED"),
        ("Code", "Validate", "4", f"{len(RULES)} rules vs supplier master & POs", AMBER),
        ("Code", "Route", "5", "fixed decision table", AMBER),
        ("Person", "Approve", "6", "edit · approve · reject · ask", RED),
        ("Code", "Post & notify", "7", "1 transaction · outbox", GREEN),
    ])
    c1, c2 = st.columns(2, gap="large")
    with c1:
        st.markdown("""
**Why a workflow, not an agent?**
Accounts payable is a known, repeatable process with money at stake. The steps never change, so the code fixes
them and the model does only what code can't: read messy documents. The model never chooses a tool, a route or an
amount to pay. (The sibling project, *Kōwhai Analyst*, is a real agent - open-ended questions need one.)

**Safety layers**
1. The prompt tells the model the document is untrusted data.
2. Its output must validate against a typed schema; unknown keys like `approved: true` are dropped.
3. Fixed rules re-check everything against the database - and scan the *raw text* for injected instructions.
4. Routing is a deterministic table: fraud and injection flags always escalate.
5. Escalations need the finance manager plus a phone verification.
6. Payments only go to the supplier's master bank account, and only after a person releases the run.
""")
    with c2:
        st.markdown("**The rules**")
        st.markdown("\n".join(f"- {label}" for _, label, _ in RULES))
        banner("info", "Synthetic data", "Kōwhai Supply Co., its suppliers, people, bank accounts and invoices are "
               "all made up for this demo. Any resemblance to real businesses is coincidental.")
