"""Stage 1 - ingest: turn an email / PDF / text file into one plain-text document."""
from __future__ import annotations

import hashlib
import io
from dataclasses import dataclass
from email import policy
from email.parser import BytesParser
from email.utils import parsedate_to_datetime


@dataclass
class IngestedDoc:
    filename: str
    sha256: str
    source: str
    sender: str | None
    subject: str | None
    received_at: str | None
    raw_text: str


def pdf_to_text(data: bytes) -> str:
    """Text layer only. Scanned (image) PDFs would need OCR - see README 'next steps'."""
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    return "\n".join((page.extract_text() or "") for page in reader.pages).strip()


def parse_bytes(filename: str, data: bytes, source: str = "email") -> IngestedDoc:
    sha = hashlib.sha256(data).hexdigest()
    name = filename.lower()
    if name.endswith(".pdf"):
        return IngestedDoc(filename, sha, source, None, None, None, pdf_to_text(data))
    if name.endswith((".txt", ".md")):
        return IngestedDoc(filename, sha, source, None, None, None, data.decode("utf-8", errors="replace"))

    msg = BytesParser(policy=policy.default).parsebytes(data)
    parts: list[str] = []
    body = msg.get_body(preferencelist=("plain", "html"))
    if body is not None:
        parts.append(body.get_content().strip())
    for att in msg.iter_attachments():
        att_name = att.get_filename() or "attachment"
        payload = att.get_payload(decode=True) or b""
        if att.get_content_type() == "application/pdf" or att_name.lower().endswith(".pdf"):
            parts.append(f"--- Attachment: {att_name} ---\n{pdf_to_text(payload)}")
        elif att.get_content_maintype() == "text":
            parts.append(f"--- Attachment: {att_name} ---\n{payload.decode('utf-8', errors='replace')}")
    received = None
    if msg["Date"]:
        try:
            received = parsedate_to_datetime(msg["Date"]).replace(tzinfo=None).isoformat(sep=" ")
        except (TypeError, ValueError):
            received = None
    return IngestedDoc(
        filename=filename,
        sha256=sha,
        source=source,
        sender=str(msg["From"]) if msg["From"] else None,
        subject=str(msg["Subject"]) if msg["Subject"] else None,
        received_at=received,
        raw_text="\n\n".join(p for p in parts if p),
    )


def llm_view(doc_text: str, sender: str | None, subject: str | None) -> str:
    """What the model sees: headers + body, wrapped as untrusted data."""
    header = f"From: {sender or 'unknown'}\nSubject: {subject or ''}\n\n"
    return f"<document>\n{header}{doc_text}\n</document>"
