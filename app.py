"""Kōwhai Invoice Flow - Streamlit UI.  Run:  streamlit run app.py"""
from __future__ import annotations

from pathlib import Path

import streamlit as st

st.set_page_config(page_title="Kōwhai Invoice Flow", page_icon="assets/icon.svg", layout="wide",
                   initial_sidebar_state="expanded")

from invoiceflow.llm import describe_mode  # noqa: E402
from invoiceflow.seed import seed  # noqa: E402
from ui import nav, state  # noqa: E402
from ui.components import inject_css  # noqa: E402
from ui.pages import audit, inbox, ledger, overview, review, settings_page  # noqa: E402

ROOT = Path(__file__).parent
inject_css()
st.logo(str(ROOT / "assets" / "logo.svg"), size="large", icon_image=str(ROOT / "assets" / "icon.svg"))

c = state.counts()
queue_badge = f" ({c['open']})" if c["open"] else ""
pages = [
    st.Page(overview.render, title="Overview", icon=":material/space_dashboard:", url_path="overview", default=True),
    st.Page(inbox.render, title="Inbox", icon=":material/inbox:", url_path="inbox"),
    st.Page(review.render, title=f"Review queue{queue_badge}", icon=":material/fact_check:", url_path="review"),
    st.Page(ledger.render, title="Ledger & payments", icon=":material/account_balance:", url_path="ledger"),
    st.Page(audit.render, title="Audit trail", icon=":material/history:", url_path="audit"),
    st.Page(settings_page.render, title="Settings & about", icon=":material/tune:", url_path="settings"),
]
nav.PAGES.update(dict(zip(["overview", "inbox", "review", "ledger", "audit", "settings"], pages)))
navigation = st.navigation(pages)

with st.sidebar:
    llm = state.llm()
    mode = describe_mode(llm)
    live = llm.provider != "mock"
    st.markdown(
        f"<div style='font-size:.72rem;letter-spacing:.06em;text-transform:uppercase;opacity:.7;margin-top:.4rem'>Model</div>"
        f"<div style='font-size:.86rem;margin:.15rem 0 .8rem'>{'🟢' if live else '🟡'} {mode}</div>",
        unsafe_allow_html=True)
    st.selectbox("Reviewing as", list(state.REVIEWERS), key="reviewer",
                 help="Escalated (possible fraud) items can only be approved by the finance manager.")
    with st.popover("Reset demo", icon=":material/restart_alt:", use_container_width=True):
        st.write("Wipe all processed documents and restore the original sample data?")
        if st.button("Yes, reset", type="primary"):
            seed(state.connection())
            st.session_state.clear()
            st.rerun()
    st.caption("All companies, people and documents are **synthetic**. Built by "
               "[Ben Doogue](https://github.com/BenDoogue/invoice-flow).")

navigation.run()
