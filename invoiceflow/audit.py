"""Append-only audit trail. Every stage, LLM call and human action writes one event."""
from __future__ import annotations

import sqlite3

from .db import dumps, now_iso


def log(con: sqlite3.Connection, doc_id: int | None, stage: str, actor: str, event: str, **details) -> None:
    con.execute(
        "INSERT INTO audit_log(ts, doc_id, stage, actor, event, details_json) VALUES (?,?,?,?,?,?)",
        (now_iso(), doc_id, stage, actor, event, dumps(details) if details else None),
    )


def events(con: sqlite3.Connection, doc_id: int | None = None) -> list[sqlite3.Row]:
    if doc_id is None:
        return con.execute("SELECT * FROM audit_log ORDER BY event_id DESC").fetchall()
    return con.execute("SELECT * FROM audit_log WHERE doc_id = ? ORDER BY event_id", (doc_id,)).fetchall()
