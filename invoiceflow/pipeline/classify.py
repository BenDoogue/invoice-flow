"""Stage 2 - classify (LLM): invoice | credit_note | not_invoice."""
from __future__ import annotations

from ..llm.prompts import CLASSIFY_SYSTEM
from ..models import Classification
from .extract import call_structured


def classify(llm, doc_view: str, recorder=None) -> tuple[Classification | None, str | None]:
    return call_structured(llm, "classify", CLASSIFY_SYSTEM, doc_view, Classification, recorder)
