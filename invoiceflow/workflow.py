"""Orchestrates the stages. A fixed pipeline (a *workflow*), not a free-roaming agent.

    received -> classified -> extracted -> validated -> routed
             -> auto_approve: posted (policy)        payment still needs a human release
             -> needs_review / escalated: human approves -> posted | rejected | on_hold
             -> rejected / archived
"""
from __future__ import annotations

import json
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path

from . import audit
from .config import Settings, today
from .db import dumps, get_settings, now_iso, to_cents
from .integrations import EmailIntegration, Notifier, SlackIntegration, WebhookIntegration
from .llm import get_llm
from .models import Classification, InvoiceExtraction, Usage
from .pipeline import classify as classify_stage
from .pipeline import extract as extract_stage
from .pipeline.ingest import IngestedDoc, llm_view, parse_bytes
from .pipeline.post import PostingError, post_invoice
from .pipeline.route import decide
from .pipeline.validate import build_context, injection_alert, run_checks

ROUTE_STATUS = {"auto_approve": "approved", "needs_review": "needs_review", "escalate": "escalated",
                "reject": "rejected", "archive": "archived"}
OPEN_STATUSES = ("needs_review", "escalated", "on_hold")
INBOX_EXTS = (".eml", ".pdf", ".txt")


@dataclass
class ProcessResult:
    doc_id: int
    filename: str
    route: str
    reason: str
    status: str


def diff_fields(before: dict, after: dict) -> dict:
    skip = {"field_confidence"}
    out = {}
    for k in sorted(set(before) | set(after)):
        if k in skip:
            continue
        if json.dumps(before.get(k), default=str) != json.dumps(after.get(k), default=str):
            out[k] = {"from": before.get(k), "to": after.get(k)}
    return out


class Workflow:
    def __init__(self, con: sqlite3.Connection, llm=None, notifier: Notifier | None = None,
                 settings: Settings | None = None):
        self.con = con
        self.settings = settings or Settings()
        self.llm = llm or get_llm(self.settings)
        if notifier is None:
            enabled = get_settings(con).get("integrations", {})
            notifier = Notifier(con, [WebhookIntegration(self.settings.webhook_url),
                                      SlackIntegration(self.settings.slack_webhook_url),
                                      EmailIntegration()], enabled)
        self.notifier = notifier

    # -- stage 1: ingest -------------------------------------------------------------
    def ingest(self, doc: IngestedDoc) -> int | None:
        """Store a document once. Returns None if this exact file was already received."""
        existing = self.con.execute("SELECT doc_id FROM documents WHERE sha256 = ?", (doc.sha256,)).fetchone()
        if existing:
            audit.log(self.con, existing["doc_id"], "ingest", "system", "duplicate_file_ignored",
                      filename=doc.filename)
            return None
        cur = self.con.execute(
            "INSERT INTO documents(filename, sha256, received_at, source, sender, subject, raw_text, status)"
            " VALUES (?,?,?,?,?,?,?, 'received')",
            (doc.filename, doc.sha256, doc.received_at or now_iso(), doc.source, doc.sender, doc.subject,
             doc.raw_text),
        )
        doc_id = cur.lastrowid
        audit.log(self.con, doc_id, "ingest", "system", "received", filename=doc.filename, source=doc.source,
                  sha256=doc.sha256[:12], chars=len(doc.raw_text))
        return doc_id

    def ingest_bytes(self, filename: str, data: bytes, source: str = "upload") -> int | None:
        return self.ingest(parse_bytes(filename, data, source))

    def ingest_folder(self, folder: Path | None = None) -> list[int]:
        folder = Path(folder or self.settings.inbox_dir)
        ids = []
        for path in sorted(folder.iterdir()):
            if path.suffix.lower() in INBOX_EXTS:
                doc_id = self.ingest_bytes(path.name, path.read_bytes(), source="email")
                if doc_id:
                    ids.append(doc_id)
        return ids

    # -- stages 2-6 ---------------------------------------------------------------------
    def _recorder(self, doc_id: int):
        def record(task, attempt, ok, usage: Usage, ms, model, error):
            self.con.execute(
                "INSERT INTO llm_calls(ts, doc_id, task, provider, model, attempt, ok, input_tokens, output_tokens,"
                " duration_ms, error) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (now_iso(), doc_id, task, self.llm.provider, model, attempt, int(ok), usage.input_tokens,
                 usage.output_tokens, ms, error),
            )
            if not ok:
                audit.log(self.con, doc_id, task, "llm", "schema_validation_failed" if attempt == 1 else "retry_failed",
                          attempt=attempt, error=(error or "")[:300])
        return record

    def process(self, doc_id: int) -> ProcessResult:
        row = self.con.execute("SELECT * FROM documents WHERE doc_id = ?", (doc_id,)).fetchone()
        if row["status"] != "received":  # idempotent: re-running never re-processes
            return ProcessResult(doc_id, row["filename"], row["route"] or "", row["route_reason"] or "",
                                 row["status"])
        started = time.perf_counter()
        rules = get_settings(self.con)
        view = llm_view(row["raw_text"], row["sender"], row["subject"])
        rec = self._recorder(doc_id)

        cls, err = classify_stage.classify(self.llm, view, rec)
        if cls:
            self.con.execute("UPDATE documents SET status='classified', doc_type=?, class_confidence=? WHERE doc_id=?",
                             (cls.doc_type, cls.confidence, doc_id))
            audit.log(self.con, doc_id, "classify", "llm", "classified", doc_type=cls.doc_type,
                      confidence=cls.confidence, reason=cls.reason)

        ext, checks, ext_err = None, [], None
        if cls and cls.doc_type != "not_invoice":
            ext, ext_err = extract_stage.extract(self.llm, view, rec)
            if ext:
                self._save_extraction(doc_id, ext, created_by="llm", model=self.llm.model)
                audit.log(self.con, doc_id, "extract", "llm", "extracted", supplier=ext.supplier_name,
                          invoice_number=ext.invoice_number, total=str(ext.total), confidence=ext.confidence)
                checks = self._validate(doc_id, row, cls.doc_type, ext, rules)

        decision = decide(cls, ext, checks, rules, ext_err or err)
        status = ROUTE_STATUS[decision.route]
        ms = int((time.perf_counter() - started) * 1000)
        self.con.execute("UPDATE documents SET status=?, route=?, route_reason=?, processing_ms=? WHERE doc_id=?",
                         (status, decision.route, decision.reason, ms, doc_id))
        audit.log(self.con, doc_id, "route", "system", f"routed:{decision.route}", reason=decision.reason)

        payload = self._payload(doc_id, decision.reason)
        injected = next((c for c in checks if c.flag == "injection" and c.outcome == "fail"), None)
        if injected:
            payload.update(prompt_injection=True, injection_alert=injection_alert(injected.injection_intents),
                           injection_intents=injected.injection_intents)
        if decision.route == "auto_approve":
            self.con.execute(
                "INSERT INTO approvals(doc_id, reviewer, decision, reason, decided_at) VALUES (?,?,?,?,?)",
                (doc_id, "policy", "auto_approved", decision.reason, now_iso()))
            post_invoice(self.con, doc_id, ext, cls.doc_type, approved_by="Auto-approval policy",
                         approval_kind="auto_policy")
            self.notifier.emit("invoice.approved", payload, doc_id)
        elif decision.route == "needs_review":
            self.notifier.emit("invoice.needs_review", payload, doc_id)
        elif decision.route == "escalate":
            self.notifier.emit("invoice.fraud_flag", payload, doc_id)
        elif decision.route == "reject":
            self.notifier.emit("invoice.rejected", payload, doc_id)
        final = self.con.execute("SELECT status FROM documents WHERE doc_id=?", (doc_id,)).fetchone()["status"]
        return ProcessResult(doc_id, row["filename"], decision.route, decision.reason, final)

    def process_pending(self) -> list[ProcessResult]:
        ids = [r["doc_id"] for r in self.con.execute(
            "SELECT doc_id FROM documents WHERE status='received' ORDER BY doc_id")]
        return [self.process(i) for i in ids]

    def process_inbox(self, folder: Path | None = None) -> list[ProcessResult]:
        self.ingest_folder(folder)
        return self.process_pending()

    # -- helpers ---------------------------------------------------------------------------
    def _save_extraction(self, doc_id: int, ext: InvoiceExtraction, created_by: str, model: str | None):
        version = (self.con.execute("SELECT COALESCE(MAX(version),0) FROM extractions WHERE doc_id=?",
                                    (doc_id,)).fetchone()[0]) + 1
        self.con.execute(
            "INSERT INTO extractions(doc_id, version, json, model, confidence, created_by, created_at)"
            " VALUES (?,?,?,?,?,?,?)",
            (doc_id, version, ext.model_dump_json(), model, ext.confidence, created_by, now_iso()))
        self.con.execute(
            "UPDATE documents SET status=CASE WHEN status IN ('received','classified') THEN 'extracted' ELSE status END,"
            " supplier_name=?, invoice_number=?, total_cents=? WHERE doc_id=?",
            (ext.supplier_name, ext.invoice_number.strip().upper(), to_cents(ext.total), doc_id))

    def _validate(self, doc_id: int, row, doc_type: str, ext: InvoiceExtraction, rules: dict):
        ctx = build_context(self.con, ext, doc_type, row["raw_text"], row["sender"], rules, today(), doc_id)
        checks = run_checks(ctx)
        self.con.execute("DELETE FROM checks WHERE doc_id=?", (doc_id,))
        self.con.executemany(
            "INSERT INTO checks(doc_id, rule, label, outcome, message, flag, injection_intents) VALUES (?,?,?,?,?,?,?)",
            [(doc_id, c.rule, c.label, c.outcome, c.message, c.flag,
              dumps(c.injection_intents) if c.injection_intents else None) for c in checks])
        self.con.execute(
            "UPDATE documents SET supplier_id=?, status=CASE WHEN status='extracted' THEN 'validated' ELSE status END"
            " WHERE doc_id=?", (ctx.supplier["supplier_id"] if ctx.supplier else None, doc_id))
        counts = {o: sum(c.outcome == o for c in checks) for o in ("pass", "warn", "fail")}
        injected = next((c for c in checks if c.flag == "injection" and c.outcome == "fail"), None)
        audit.log(self.con, doc_id, "validate", "system", "checks_run", **counts,
                  flags=[c.flag for c in checks if c.flag],
                  injection_alert=injection_alert(injected.injection_intents) if injected else None)
        return checks

    def _payload(self, doc_id: int, reason: str) -> dict:
        d = self.con.execute(
            "SELECT d.*, s.email AS supplier_email FROM documents d LEFT JOIN suppliers s USING (supplier_id)"
            " WHERE doc_id=?", (doc_id,)).fetchone()
        return {"doc_id": doc_id, "supplier": d["supplier_name"] or d["sender"], "invoice_number": d["invoice_number"],
                "total": f"{d['total_cents'] / 100:,.2f}" if d["total_cents"] is not None else None,
                "status": d["status"], "reason": reason, "supplier_email": d["supplier_email"]}

    def latest_extraction(self, doc_id: int) -> InvoiceExtraction | None:
        r = self.con.execute("SELECT json FROM extractions WHERE doc_id=? ORDER BY version DESC LIMIT 1",
                             (doc_id,)).fetchone()
        return InvoiceExtraction.model_validate_json(r["json"]) if r else None

    def preview_checks(self, doc_id: int, ext: InvoiceExtraction):
        """Re-run rules + routing on reviewer edits without saving anything."""
        row = self.con.execute("SELECT * FROM documents WHERE doc_id=?", (doc_id,)).fetchone()
        rules = get_settings(self.con)
        ctx = build_context(self.con, ext, row["doc_type"] or "invoice", row["raw_text"], row["sender"], rules,
                            today(), doc_id)
        checks = run_checks(ctx)
        cls = Classification(doc_type=row["doc_type"] or "invoice", confidence=1.0)
        return checks, decide(cls, ext, checks, rules)

    # -- stage 6: human decisions ----------------------------------------------------------
    def _require_open(self, doc_id: int):
        row = self.con.execute("SELECT * FROM documents WHERE doc_id=?", (doc_id,)).fetchone()
        if row is None or row["status"] not in OPEN_STATUSES:
            raise ValueError("This document is not waiting for a decision.")
        return row

    def approve(self, doc_id: int, reviewer: str, edited: InvoiceExtraction | None = None, note: str = "",
                fraud_verified: bool = False, role: str = "ap_officer") -> int:
        row = self._require_open(doc_id)
        if row["status"] == "escalated" and role != "finance_manager":
            raise PermissionError("Escalated items can only be approved by the finance manager (segregation of duties).")
        original = self.latest_extraction(doc_id)
        ext = edited or original
        if ext is None:
            raise ValueError("No extracted data - enter the invoice fields first.")
        if row["status"] == "escalated" and not fraud_verified:
            raise ValueError("Escalated items need the 'verified with the supplier' confirmation.")
        checks, _ = self.preview_checks(doc_id, ext)
        failing = [c for c in checks if c.outcome == "fail" and not c.flag]
        if failing and not note.strip():
            raise ValueError("Some checks still fail - add a note explaining why you are overriding them.")
        edits = diff_fields(original.model_dump(mode="json") if original else {}, ext.model_dump(mode="json"))
        if edits:
            self._save_extraction(doc_id, ext, created_by="human", model=None)
            audit.log(self.con, doc_id, "review", "human", "fields_edited", reviewer=reviewer, edits=edits)
        self.con.execute(
            "INSERT INTO approvals(doc_id, reviewer, decision, reason, field_edits_json, decided_at)"
            " VALUES (?,?,?,?,?,?)", (doc_id, reviewer, "approved", note or None, dumps(edits) if edits else None,
                                      now_iso()))
        self.con.execute("UPDATE documents SET status='approved' WHERE doc_id=?", (doc_id,))
        audit.log(self.con, doc_id, "review", "human", "approved", reviewer=reviewer, note=note,
                  fraud_verified=fraud_verified or None, overridden=[c.rule for c in failing] or None)
        try:
            invoice_id = post_invoice(self.con, doc_id, ext, row["doc_type"] or "invoice", approved_by=reviewer,
                                      approval_kind="human")
        except PostingError:
            self.con.execute("UPDATE documents SET status=? WHERE doc_id=?", (row["status"], doc_id))
            self.con.execute("DELETE FROM approvals WHERE approval_id = (SELECT MAX(approval_id) FROM approvals"
                             " WHERE doc_id=?)", (doc_id,))
            audit.log(self.con, doc_id, "post", "system", "posting_blocked")
            raise
        self.notifier.emit("invoice.approved", self._payload(doc_id, note or "Approved by reviewer"), doc_id)
        return invoice_id

    def reject(self, doc_id: int, reviewer: str, reason: str) -> None:
        self._require_open(doc_id)
        if not reason.strip():
            raise ValueError("Please give a reason for rejecting.")
        self.con.execute("INSERT INTO approvals(doc_id, reviewer, decision, reason, decided_at) VALUES (?,?,?,?,?)",
                         (doc_id, reviewer, "rejected", reason, now_iso()))
        self.con.execute("UPDATE documents SET status='rejected' WHERE doc_id=?", (doc_id,))
        audit.log(self.con, doc_id, "review", "human", "rejected", reviewer=reviewer, reason=reason)
        self.notifier.emit("invoice.rejected", self._payload(doc_id, reason), doc_id)

    def request_info(self, doc_id: int, reviewer: str, message: str) -> None:
        self._require_open(doc_id)
        if not message.strip():
            raise ValueError("Please write the question for the supplier.")
        self.con.execute("INSERT INTO approvals(doc_id, reviewer, decision, reason, decided_at) VALUES (?,?,?,?,?)",
                         (doc_id, reviewer, "info_requested", message, now_iso()))
        self.con.execute("UPDATE documents SET status='on_hold' WHERE doc_id=?", (doc_id,))
        audit.log(self.con, doc_id, "review", "human", "info_requested", reviewer=reviewer, message=message)
        self.notifier.emit("invoice.info_requested", self._payload(doc_id, message), doc_id)
