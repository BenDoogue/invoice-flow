"""Provider-agnostic interface. Every adapter turns (system, user, schema) into JSON text."""
from __future__ import annotations

import json
from typing import Protocol, runtime_checkable

from pydantic import BaseModel

from ..models import LLMResult


class LLMError(RuntimeError):
    """Raised when a provider call fails (network, auth, refusal...)."""


@runtime_checkable
class LLMClient(Protocol):
    provider: str
    model: str

    def generate(self, task: str, system: str, user: str, schema: type[BaseModel]) -> LLMResult:
        """Return JSON text that *should* validate against `schema` (the caller validates)."""
        ...


def schema_for(schema: type[BaseModel]) -> dict:
    """JSON schema handed to the provider (structured output / tool input)."""
    return schema.model_json_schema()


def schema_hint(schema: type[BaseModel]) -> str:
    return json.dumps(schema_for(schema), indent=None)


def strip_code_fences(text: str) -> str:
    t = text.strip()
    if t.startswith("```"):
        t = t.split("\n", 1)[1] if "\n" in t else t[3:]
        if t.rstrip().endswith("```"):
            t = t.rstrip()[:-3]
    return t.strip()
