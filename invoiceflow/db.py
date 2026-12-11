"""SQLite storage. Money is stored as integer cents to avoid float rounding."""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Iterator

SCHEMA = """
CREATE TABLE IF NOT EXISTS suppliers (
    supplier_id        INTEGER PRIMARY KEY,
    name               TEXT NOT NULL,
    gst_number         TEXT UNIQUE,
    bank_account       TEXT NOT NULL,          -- master record: the ONLY account we pay into
    email              TEXT,
    phone              TEXT,
    category           TEXT,
    payment_terms_days INTEGER NOT NULL DEFAULT 20
);
CREATE TABLE IF NOT EXISTS purchase_orders (
    po_id           INTEGER PRIMARY KEY,
    po_number       TEXT UNIQUE NOT NULL,
    supplier_id     INTEGER NOT NULL REFERENCES suppliers(supplier_id),
    created_on      TEXT NOT NULL,
    status          TEXT NOT NULL CHECK (status IN ('open','closed')),
    description     TEXT,
    total_cents     INTEGER NOT NULL,          -- excl. GST
    remaining_cents INTEGER NOT NULL           -- excl. GST
);
CREATE TABLE IF NOT EXISTS po_lines (
    po_line_id       INTEGER PRIMARY KEY,
    po_id            INTEGER NOT NULL REFERENCES purchase_orders(po_id),
    description      TEXT NOT NULL,
    quantity         REAL NOT NULL,
    unit_price_cents INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS documents (
    doc_id           INTEGER PRIMARY KEY,
    filename         TEXT NOT NULL,
    sha256           TEXT UNIQUE NOT NULL,     -- identical files are ingested once
    received_at      TEXT NOT NULL,
    source           TEXT NOT NULL,            -- email | upload
    sender           TEXT,
    subject          TEXT,
    raw_text         TEXT NOT NULL,
    status           TEXT NOT NULL,
    doc_type         TEXT,
    class_confidence REAL,
    supplier_id      INTEGER,                 -- denormalised for queue/duplicate lookups
    supplier_name    TEXT,
    invoice_number   TEXT,
    total_cents      INTEGER,
    route            TEXT,
    route_reason     TEXT,
    processing_ms    INTEGER,
    error            TEXT
);
CREATE TABLE IF NOT EXISTS extractions (
    extraction_id INTEGER PRIMARY KEY,
    doc_id        INTEGER NOT NULL REFERENCES documents(doc_id),
    version       INTEGER NOT NULL,
    json          TEXT NOT NULL,
    model         TEXT,
    confidence    REAL,
    created_by    TEXT NOT NULL,               -- llm | human
    created_at    TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS checks (
    check_id INTEGER PRIMARY KEY,
    doc_id   INTEGER NOT NULL REFERENCES documents(doc_id),
    rule     TEXT NOT NULL,
    label    TEXT NOT NULL,
    outcome  TEXT NOT NULL,
    message  TEXT NOT NULL,
    flag     TEXT,
    injection_intents TEXT                       -- JSON list, only on the injection check
);
CREATE TABLE IF NOT EXISTS approvals (
    approval_id      INTEGER PRIMARY KEY,
    doc_id           INTEGER NOT NULL REFERENCES documents(doc_id),
    reviewer         TEXT NOT NULL,
    decision         TEXT NOT NULL,            -- approved | rejected | info_requested | auto_approved
    reason           TEXT,
    field_edits_json TEXT,
    decided_at       TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ap_invoices (
    invoice_id     INTEGER PRIMARY KEY,
    doc_id         INTEGER UNIQUE REFERENCES documents(doc_id),   -- NULL for pre-demo history
    supplier_id    INTEGER NOT NULL REFERENCES suppliers(supplier_id),
    invoice_number TEXT NOT NULL,
    doc_type       TEXT NOT NULL DEFAULT 'invoice',
    invoice_date   TEXT NOT NULL,
    due_date       TEXT,
    po_id          INTEGER REFERENCES purchase_orders(po_id),
    subtotal_cents INTEGER NOT NULL,
    gst_cents      INTEGER NOT NULL,
    total_cents    INTEGER NOT NULL,
    approved_by    TEXT NOT NULL,
    approval_kind  TEXT NOT NULL,              -- human | auto_policy | history
    posted_at      TEXT NOT NULL,
    UNIQUE (supplier_id, invoice_number, doc_type)
);
CREATE TABLE IF NOT EXISTS ap_invoice_lines (
    line_id          INTEGER PRIMARY KEY,
    invoice_id       INTEGER NOT NULL REFERENCES ap_invoices(invoice_id),
    description      TEXT NOT NULL,
    quantity         REAL NOT NULL,
    unit_price_cents INTEGER NOT NULL,
    line_total_cents INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS payments (
    payment_id     INTEGER PRIMARY KEY,
    invoice_id     INTEGER NOT NULL REFERENCES ap_invoices(invoice_id),
    due_date       TEXT NOT NULL,
    amount_cents   INTEGER NOT NULL,
    pay_to_account TEXT NOT NULL,             -- always copied from the supplier master record
    status         TEXT NOT NULL CHECK (status IN ('scheduled','released','paid')),
    released_by    TEXT,
    released_at    TEXT
);
CREATE TABLE IF NOT EXISTS audit_log (
    event_id     INTEGER PRIMARY KEY,
    ts           TEXT NOT NULL,
    doc_id       INTEGER,
    stage        TEXT NOT NULL,
    actor        TEXT NOT NULL CHECK (actor IN ('system','llm','human')),
    event        TEXT NOT NULL,
    details_json TEXT
);
CREATE TABLE IF NOT EXISTS outbox (
    message_id   INTEGER PRIMARY KEY,
    ts           TEXT NOT NULL,
    channel      TEXT NOT NULL,
    event        TEXT NOT NULL,
    doc_id       INTEGER,
    payload_json TEXT NOT NULL,
    mode         TEXT NOT NULL,               -- stub | live
    delivered    INTEGER NOT NULL DEFAULT 0,
    error        TEXT
);
CREATE TABLE IF NOT EXISTS llm_calls (
    call_id       INTEGER PRIMARY KEY,
    ts            TEXT NOT NULL,
    doc_id        INTEGER,
    task          TEXT NOT NULL,
    provider      TEXT NOT NULL,
    model         TEXT,
    attempt       INTEGER NOT NULL DEFAULT 1,
    ok            INTEGER NOT NULL,
    input_tokens  INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    duration_ms   INTEGER NOT NULL DEFAULT 0,
    error         TEXT
);
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


def connect(path: str | Path) -> sqlite3.Connection:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, check_same_thread=False, isolation_level=None)  # autocommit
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    con.execute("PRAGMA journal_mode = WAL")
    con.executescript(SCHEMA)
    cols = {r["name"] for r in con.execute("PRAGMA table_info(checks)")}
    if "injection_intents" not in cols:  # databases created before this column existed
        con.execute("ALTER TABLE checks ADD COLUMN injection_intents TEXT")
    return con


@contextmanager
def transaction(con: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """All-or-nothing block: used for posting so a failure leaves no half-written ledger."""
    con.execute("BEGIN IMMEDIATE")
    try:
        yield con
    except BaseException:
        con.execute("ROLLBACK")
        raise
    else:
        con.execute("COMMIT")


def now_iso() -> str:
    return datetime.now().replace(microsecond=0).isoformat(sep=" ")


def to_cents(value) -> int:
    return int((Decimal(str(value)) * 100).quantize(Decimal("1")))


def from_cents(cents: int | None) -> float:
    return 0.0 if cents is None else cents / 100


def dumps(obj) -> str:
    return json.dumps(obj, default=str, ensure_ascii=False)


def get_settings(con: sqlite3.Connection) -> dict:
    from .config import DEFAULT_RULES

    rules = dict(DEFAULT_RULES)
    for row in con.execute("SELECT key, value FROM settings"):
        try:
            rules[row["key"]] = json.loads(row["value"])
        except json.JSONDecodeError:
            rules[row["key"]] = row["value"]
    return rules


def set_setting(con: sqlite3.Connection, key: str, value) -> None:
    con.execute(
        "INSERT INTO settings(key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, json.dumps(value)),
    )
