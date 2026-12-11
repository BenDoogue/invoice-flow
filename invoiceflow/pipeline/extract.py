"""Stage 3 - extract (LLM -> pydantic), with one schema-repair retry."""
from __future__ import annotations

import json
import time
from typing import Callable, TypeVar

from pydantic import BaseModel, ValidationError

from ..llm.base import LLMError, strip_code_fences
from ..llm.prompts import EXTRACT_SYSTEM, repair_message
from ..models import InvoiceExtraction, Usage

T = TypeVar("T", bound=BaseModel)
# recorder(task, attempt, ok, usage, duration_ms, model, error)
Recorder = Callable[[str, int, bool, Usage, int, str, str | None], None]


def _validate(text: str, schema: type[T]) -> T:
    data = json.loads(strip_code_fences(text))
    return schema.model_validate(data)


def call_structured(llm, task: str, system: str, user: str, schema: type[T],
                    recorder: Recorder | None = None, max_attempts: int = 2) -> tuple[T | None, str | None]:
    """Ask the model for `schema`; validate; on failure retry once with the error message.

    Returns (object, None) on success or (None, error) after the final failed attempt.
    """
    prompt = user
    error: str | None = None
    for attempt in range(1, max_attempts + 1):
        started = time.perf_counter()
        try:
            result = llm.generate(task, system, prompt, schema)
        except LLMError as exc:
            ms = int((time.perf_counter() - started) * 1000)
            error = str(exc)
            if recorder:
                recorder(task, attempt, False, Usage(), ms, getattr(llm, "model", ""), error)
            return None, error  # provider down: don't burn a retry, send to a human
        ms = int((time.perf_counter() - started) * 1000)
        try:
            obj = _validate(result.text, schema)
        except (json.JSONDecodeError, ValidationError) as exc:
            error = f"{type(exc).__name__}: {exc}"
            if recorder:
                recorder(task, attempt, False, result.usage, ms, result.model, error)
            prompt = f"{user}\n\nPrevious reply:\n{result.text[:3000]}\n\n{repair_message(error)}"
            continue
        if recorder:
            recorder(task, attempt, True, result.usage, ms, result.model, None)
        return obj, None
    return None, error


def extract(llm, doc_view: str, recorder: Recorder | None = None) -> tuple[InvoiceExtraction | None, str | None]:
    return call_structured(llm, "extract", EXTRACT_SYSTEM, doc_view, InvoiceExtraction, recorder)
