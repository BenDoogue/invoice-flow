"""Anthropic adapter: forces a single tool call whose input schema is our pydantic schema."""
from __future__ import annotations

import json

from pydantic import BaseModel

from ..models import LLMResult, Usage
from .base import LLMError, schema_for


class AnthropicLLM:
    provider = "anthropic"

    def __init__(self, model: str, api_key: str | None = None, client=None, timeout: float = 60.0):
        self.model = model
        if client is None:
            import anthropic

            client = anthropic.Anthropic(api_key=api_key, timeout=timeout, max_retries=2)
        self._client = client

    def generate(self, task: str, system: str, user: str, schema: type[BaseModel]) -> LLMResult:
        tool_name = f"record_{schema.__name__.lower()}"
        try:
            resp = self._client.messages.create(
                model=self.model,
                max_tokens=2048,
                temperature=0,
                system=system,
                tools=[{"name": tool_name, "description": f"Record the {schema.__name__}.",
                        "input_schema": schema_for(schema)}],
                tool_choice={"type": "tool", "name": tool_name},
                messages=[{"role": "user", "content": user}],
            )
        except Exception as exc:
            raise LLMError(f"anthropic call failed: {exc}") from exc
        text = ""
        for block in resp.content:
            if getattr(block, "type", None) == "tool_use":
                text = json.dumps(block.input)
                break
            if getattr(block, "type", None) == "text" and not text:
                text = block.text
        usage = getattr(resp, "usage", None)
        return LLMResult(
            text=text,
            usage=Usage(input_tokens=getattr(usage, "input_tokens", 0) or 0,
                        output_tokens=getattr(usage, "output_tokens", 0) or 0),
            model=getattr(resp, "model", None) or self.model,
        )
