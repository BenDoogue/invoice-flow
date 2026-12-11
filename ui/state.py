"""Shared app state: one DB connection per server process, a Workflow per rerun."""
from __future__ import annotations

import sqlite3
from pathlib import Path

import pandas as pd
import streamlit as st

from invoiceflow.config import Settings
from invoiceflow.llm import get_llm
from invoiceflow.seed import ensure_database
from invoiceflow.workflow import Workflow

REVIEWERS = {
    "Aroha Ngata · AP officer": "ap_officer",
    "Tama Wilson · Finance manager": "finance_manager",
}


@st.cache_resource
def settings() -> Settings:
    return Settings()


@st.cache_resource
def connection() -> sqlite3.Connection:
    return ensure_database(settings().db_path)


@st.cache_resource
def llm():
    return get_llm(settings())


def workflow() -> Workflow:
    return Workflow(connection(), llm=llm(), settings=settings())


def reviewer() -> tuple[str, str]:
    name = st.session_state.get("reviewer", next(iter(REVIEWERS)))
    return name.split(" · ")[0], REVIEWERS.get(name, "ap_officer")


def df(sql: str, params: tuple = ()) -> pd.DataFrame:
    return pd.read_sql_query(sql, connection(), params=params)


def rows(sql: str, params: tuple = ()):
    return connection().execute(sql, params).fetchall()


def one(sql: str, params: tuple = ()):
    return connection().execute(sql, params).fetchone()


def pending_inbox_files() -> list[Path]:
    """Sample emails in the inbox folder that haven't been ingested yet."""
    import hashlib

    folder = settings().inbox_dir
    seen = {r[0] for r in rows("SELECT sha256 FROM documents")}
    out = []
    for p in sorted(folder.glob("*")):
        if p.suffix.lower() in (".eml", ".pdf", ".txt") and hashlib.sha256(p.read_bytes()).hexdigest() not in seen:
            out.append(p)
    return out


def counts() -> dict:
    r = one("""SELECT COUNT(*) total,
                      SUM(status IN ('needs_review','escalated','on_hold')) open,
                      SUM(status = 'escalated') escalated,
                      SUM(status = 'needs_review') review
               FROM documents""")
    return {k: (r[k] or 0) for k in r.keys()}
