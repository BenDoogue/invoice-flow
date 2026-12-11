"""Deterministic synthetic master data for Kōwhai Supply Co. (all names fictional).

Kōwhai Supply Co. is a Wellington wholesaler selling to cafés and hospitality
(the same company as the sibling project `sql-analyst-agent`). This seed covers
the *buying* side: 12 suppliers, 25 purchase orders and ~2 months of already
posted invoices, so duplicates, PO balances and the ledger are realistic.
"""
from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from pathlib import Path

from . import db
from .config import DEFAULT_RULES, today

# id, name, GST number, bank account (master), email, phone, category, terms (days)
SUPPLIERS = [
    (1, "Tūī Coffee Roasters Ltd", "112-334-561", "02-0500-0123456-00", "accounts@tuicoffee.co.nz", "04 801 2201", "Coffee", 20),
    (2, "Rimutaka Dairy Co-operative Ltd", "98-445-120", "03-0702-0456789-00", "billing@rimutakadairy.co.nz", "04 527 3310", "Dairy", 14),
    (3, "Kāpiti Packaging Mills Ltd", "104-882-337", "12-3140-0778812-00", "ar@kapitipackaging.co.nz", "04 298 4471", "Packaging", 30),
    (4, "Harbour Cleaning Supplies Ltd", "121-560-904", "01-0505-0334455-00", "invoices@harbourclean.co.nz", "04 384 9902", "Cleaning", 20),
    (5, "Te Aro Tea Importers Ltd", "117-203-448", "06-0563-0221199-00", "accounts@tearotea.co.nz", "04 385 1187", "Tea", 30),
    (6, "Southern Alps Syrups Ltd", "109-776-215", "38-9012-0445566-00", "billing@alpsyrups.co.nz", "03 348 2290", "Coffee", 20),
    (7, "Barista Gear NZ Ltd", "125-448-902", "02-0108-0667788-00", "sales@baristagear.co.nz", "09 377 6612", "Equipment", 30),
    (8, "Canterbury Cups & Lids Ltd", "113-905-662", "03-1592-0889900-00", "ar@cantcups.co.nz", "03 366 0458", "Packaging", 20),
    (9, "Mainland Sugar Co. Ltd", "102-337-819", "12-3077-0112233-00", "accounts@mainlandsugar.co.nz", "03 474 1209", "Bakery", 14),
    (10, "Nelson Bay Chocolate Ltd", "119-662-470", "06-0701-0998877-00", "hello@nelsonbaychoc.co.nz", "03 546 7720", "Bakery", 20),
    (11, "FreshFleet Logistics Ltd", "126-118-305", "01-0102-0556677-00", "billing@freshfleet.co.nz", "04 569 3381", "Freight", 7),
    (12, "Ōtaki Oat Milk Co. Ltd", "123-871-044", "38-9020-0332211-00", "accounts@otakioat.co.nz", "06 364 8815", "Dairy", 14),
]

# po_number, supplier_id, created_on, status, description, total excl. GST
PURCHASE_ORDERS = [
    ("PO-2026-0101", 1, "2026-10-01", "closed", "Espresso beans - October", 4560.00),
    ("PO-2026-0102", 2, "2026-10-12", "open", "Barista milk standing order", 2000.00),
    ("PO-2026-0103", 2, "2026-11-10", "open", "Milk and cream - November", 2500.00),
    ("PO-2026-0104", 3, "2026-10-20", "open", "Takeaway packaging Q4", 3500.00),
    ("PO-2026-0105", 4, "2026-10-06", "closed", "Cleaning consumables - October", 640.00),
    ("PO-2026-0106", 5, "2026-10-27", "open", "Tea range restock", 900.00),
    ("PO-2026-0107", 6, "2026-10-14", "closed", "Syrups - October", 520.00),
    ("PO-2026-0108", 10, "2026-11-04", "open", "Hot chocolate and baking chocolate", 1200.00),
    ("PO-2026-0109", 8, "2026-10-30", "open", "Cups and lids Q4", 2400.00),
    ("PO-2026-0110", 9, "2026-11-02", "open", "Sugar and baking mixes", 700.00),
    ("PO-2026-0111", 11, "2026-11-01", "open", "Courier and chilled freight - Nov/Dec", 2000.00),
    ("PO-2026-0112", 12, "2026-11-06", "open", "Plant milks - November", 1500.00),
    ("PO-2026-0113", 7, "2026-10-22", "open", "Café equipment resale stock", 2000.00),
    ("PO-2026-0114", 4, "2026-11-25", "open", "Cleaning consumables - December", 1200.00),
    ("PO-2026-0115", 5, "2026-11-26", "open", "Tea range - summer", 800.00),
    ("PO-2026-0116", 6, "2026-11-24", "open", "Syrups - December", 900.00),
    ("PO-2026-0117", 7, "2026-11-27", "open", "Barista accessories", 1500.00),
    ("PO-2026-0118", 1, "2026-11-28", "open", "Espresso beans - December", 7000.00),
    ("PO-2026-0119", 8, "2026-12-01", "open", "Cups and lids - December", 1000.00),
    ("PO-2026-0120", 12, "2026-12-01", "open", "Plant milks - December", 1000.00),
    ("PO-2026-0121", 9, "2026-12-02", "open", "Sugar sachets and muffin mix", 600.00),
    ("PO-2026-0122", 1, "2026-12-08", "open", "Single origin - summer menu", 5000.00),
    ("PO-2026-0123", 3, "2026-12-03", "open", "Compostable boxes - summer", 2000.00),
    ("PO-2026-0124", 11, "2026-12-05", "open", "Freight - January", 1500.00),
    ("PO-2026-0125", 2, "2026-09-15", "closed", "Milk - September", 1800.00),
]

# Already-posted invoices from before the demo (supplier_id, number, date, po_number, subtotal, line description)
HISTORY = [
    (1, "TCR-5530", "2026-10-10", "PO-2026-0101", 4560.00, "Espresso Beans 1kg x 120"),
    (2, "RD-8790", "2026-10-20", "PO-2026-0102", 912.00, "Barista Milk 2L x 120, Cream 1L x 46"),
    (2, "RD-8812", "2026-11-18", "PO-2026-0103", 846.00, "Barista Milk 2L x 150, Cream 1L x 20"),
    (3, "KPM-30211", "2026-10-28", "PO-2026-0104", 1490.00, "Compostable cups and takeaway boxes"),
    (4, "HCS-20388", "2026-10-15", "PO-2026-0105", 640.00, "Cleaning consumables"),
    (5, "TAT-7711", "2026-11-03", "PO-2026-0106", 414.00, "English Breakfast and Green Tea"),
    (6, "SAS-1180", "2026-10-22", "PO-2026-0107", 520.00, "Vanilla, caramel and hazelnut syrups"),
    (10, "NBC-2291", "2026-11-12", "PO-2026-0108", 686.00, "Hot Chocolate Powder 2kg x 15, couverture"),
    (8, "CCL-4402", "2026-11-06", "PO-2026-0109", 1164.00, "Compostable cups 8oz/12oz and lids"),
    (9, "MSC-0981", "2026-11-09", "PO-2026-0110", 333.00, "White sugar sachets, muffin mix"),
    (11, "FF-1101", "2026-11-05", "PO-2026-0111", 410.00, "Chilled freight - early November"),
    (11, "FF-1117", "2026-11-19", "PO-2026-0111", 710.00, "Chilled freight - late November"),
    (12, "OOM-1408", "2026-11-14", "PO-2026-0112", 780.00, "Oat Milk 1L x 200"),
    (7, "BGN-9930", "2026-10-30", "PO-2026-0113", 1245.00, "Milk jugs, tampers, knock boxes"),
]


def seed(con: sqlite3.Connection) -> None:
    """(Re)create every table and load the synthetic master data."""
    tables = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")]
    con.execute("PRAGMA foreign_keys = OFF")
    for t in tables:
        if not t.startswith("sqlite_"):
            con.execute(f'DROP TABLE IF EXISTS "{t}"')
    con.execute("PRAGMA foreign_keys = ON")
    con.executescript(db.SCHEMA)

    with db.transaction(con):
        con.executemany("INSERT INTO suppliers VALUES (?,?,?,?,?,?,?,?)", SUPPLIERS)
        po_ids: dict[str, int] = {}
        for i, (num, sid, created, status, desc, total) in enumerate(PURCHASE_ORDERS, start=1):
            cents = db.to_cents(total)
            con.execute(
                "INSERT INTO purchase_orders VALUES (?,?,?,?,?,?,?,?)",
                (i, num, sid, created, status, desc, cents, 0 if status == "closed" else cents),
            )
            con.execute(
                "INSERT INTO po_lines(po_id, description, quantity, unit_price_cents) VALUES (?,?,?,?)",
                (i, desc, 1, cents),
            )
            po_ids[num] = i

        terms = {s[0]: s[7] for s in SUPPLIERS}
        bank = {s[0]: s[3] for s in SUPPLIERS}
        for sid, number, inv_date, po_number, subtotal, desc in HISTORY:
            sub = db.to_cents(subtotal)
            gst = round(sub * 0.15)
            d = date.fromisoformat(inv_date)
            due = d + timedelta(days=terms[sid])
            cur = con.execute(
                "INSERT INTO ap_invoices(doc_id, supplier_id, invoice_number, doc_type, invoice_date, due_date, po_id,"
                " subtotal_cents, gst_cents, total_cents, approved_by, approval_kind, posted_at)"
                " VALUES (NULL,?,?,'invoice',?,?,?,?,?,?,'Aroha Ngata (AP)','history',?)",
                (sid, number, inv_date, due.isoformat(), po_ids[po_number], sub, gst, sub + gst,
                 (d + timedelta(days=2)).isoformat() + " 10:00:00"),
            )
            inv_id = cur.lastrowid
            con.execute(
                "INSERT INTO ap_invoice_lines(invoice_id, description, quantity, unit_price_cents, line_total_cents)"
                " VALUES (?,?,1,?,?)",
                (inv_id, desc, sub, sub),
            )
            status = "paid" if due < today() else "scheduled"
            con.execute(
                "INSERT INTO payments(invoice_id, due_date, amount_cents, pay_to_account, status, released_by, released_at)"
                " VALUES (?,?,?,?,?,?,?)",
                (inv_id, due.isoformat(), sub + gst, bank[sid], status,
                 "Aroha Ngata (AP)" if status == "paid" else None,
                 due.isoformat() + " 09:00:00" if status == "paid" else None),
            )
            # Consume the PO balance (POs are excl. GST)
            con.execute(
                "UPDATE purchase_orders SET remaining_cents = MAX(remaining_cents - ?, 0) WHERE po_id = ?",
                (sub, po_ids[po_number]),
            )

        for key, value in DEFAULT_RULES.items():
            db.set_setting(con, key, value)
        db.set_setting(con, "integrations", {"webhook": True, "slack": True, "email": True})


def build_database(path: str | Path) -> sqlite3.Connection:
    con = db.connect(path)
    seed(con)
    return con


def ensure_database(path: str | Path) -> sqlite3.Connection:
    """Open the DB, seeding it on first run."""
    con = db.connect(path)
    if con.execute("SELECT COUNT(*) FROM suppliers").fetchone()[0] == 0:
        seed(con)
    return con
