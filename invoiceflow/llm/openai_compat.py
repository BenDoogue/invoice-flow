"""One adapter for every OpenAI-compatible endpoint: OpenAI, Google Gemini and local Ollama."""
from __future__ import annotations

from pydantic import BaseModel

from ..models import LLMResult, Usage
from .base import LLMError, schema_for, schema_hint

GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"


class OpenAICompatLLM:
    def __init__(self, provider: str, model: str, api_key: str | None = None, base_url: str | None = None,
                 client=None, timeout: float = 60.0):
        self.provider = provider
        self.model = model
        if client is None:
            from openai import OpenAI

            client = OpenAI(api_key=api_key or "not-needed", base_url=base_url, timeout=timeout, max_retries=2)
        self._client = client

    def _response_format(self, schema: type[BaseModel]) -> dict:
        if self.provider == "openai":
            # Native structured output; non-strict so pydantic's schema is accepted as-is.
            return {"type": "json_schema",
                    "json_schema": {"name": schema.__name__, "schema": schema_for(schema), "strict": False}}
        return {"type": "json_object"}  # widest support (Gemini/Ollama compatibility layers)

    def generate(self, task: str, system: str, user: str, schema: type[BaseModel]) -> LLMResult:
        messages = [
            {"role": "system", "content": f"{system}\n\nJSON schema to follow:\n{schema_hint(schema)}"},
            {"role": "user", "content": user},
        ]
        try:
            resp = self._client.chat.completions.create(
                model=self.model, messages=messages, temperature=0,
                response_format=self._response_format(schema),
            )
        except Exception as exc:  # network/auth/etc. -> one error type for the pipeline
            raise LLMError(f"{self.provider} call failed: {exc}") from exc
        choice = resp.choices[0]
        text = choice.message.content or ""
        usage = getattr(resp, "usage", None)
        return LLMResult(
            text=text,
            usage=Usage(input_tokens=getattr(usage, "prompt_tokens", 0) or 0,
                        output_tokens=getattr(usage, "completion_tokens", 0) or 0),
            model=getattr(resp, "model", None) or self.model,
        )
