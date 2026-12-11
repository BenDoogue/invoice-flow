"""Registry of st.Page objects so pages can link to each other."""
PAGES: dict = {}


def link(name: str, label: str, icon: str | None = None) -> None:
    import streamlit as st

    if name in PAGES:
        st.page_link(PAGES[name], label=label, icon=icon)
