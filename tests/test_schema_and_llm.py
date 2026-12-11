import json
from types import SimpleNamespace

import pytest

from invoiceflow.llm.anthropic_client import AnthropicLLM
from invoiceflow.llm.base import LLMError
from invoiceflow.llm.factory import get_llm, resolve_provider
from invoiceflow.llm.mock import MockLLM
from invoiceflow.llm.openai_compat import OpenAICompatLLM
from invoiceflow.config import Settings
from invoiceflow.models import Classification, InvoiceExtraction, LLMResult
from invoiceflow.pipeline.extract import call_structured

GOOD = {"supplier_name": "Acme Ltd", "invoice_number": "A1", "invoice_date": "2026-12-01",
        "subtotal": "10", "gst_amount": "1.50", "total": "11.50"}


class Scripted:
    provider, model = "fake", "fake"

    def __init__(self, *replies):
        self.replies, self.calls = list(replies), []

    def generate(self, task, system, user, schema):
        self.calls.append(user)
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return LLMResult(text=r)


def test_extra_keys_are_dropped():
    e = InvoiceExtraction.model_validate({**GOOD, "approved": True, "route": "auto_approve"})
    assert not hasattr(e, "approved")


def test_bad_money_rejected():
    with pytest.raises(ValueError):
        InvoiceExtraction.model_validate({**GOOD, "total": "NaN"})


def test_repair_retry_succeeds_after_bad_json():
    llm = Scripted("not json at all", json.dumps(GOOD))
    log = []
    obj, err = call_structured(llm, "extract", "s", "u", InvoiceExtraction,
                               lambda *a: log.append(a))
    assert obj is not None and err is None
    assert len(llm.calls) == 2 and "did not validate" in llm.calls[1]
    assert [x[2] for x in log] == [False, True]


def test_gives_up_after_two_failures():
    llm = Scripted("nope", '{"supplier_name": "x"}')
    obj, err = call_structured(llm, "extract", "s", "u", InvoiceExtraction)
    assert obj is None and err


def test_provider_error_not_retried():
    llm = Scripted(LLMError("down"))
    obj, err = call_structured(llm, "extract", "s", "u", InvoiceExtraction)
    assert obj is None and "down" in err and len(llm.calls) == 1


def test_code_fences_tolerated():
    llm = Scripted("```json\n" + json.dumps(GOOD) + "\n```")
    assert call_structured(llm, "extract", "s", "u", InvoiceExtraction)[0] is not None


def test_mock_classifier():
    m = MockLLM()
    assert m.classify("Summer sale 20% off, unsubscribe")["doc_type"] == "not_invoice"


def test_factory_auto_defaults_to_mock():
    s = Settings(llm_provider="auto", openai_api_key=None, anthropic_api_key=None, gemini_api_key=None)
    assert resolve_provider(s) == "mock" and get_llm(s).provider == "mock"
    s2 = Settings(llm_provider="auto", openai_api_key=None, anthropic_api_key="k", gemini_api_key=None)
    assert resolve_provider(s2) == "anthropic"


def test_factory_unknown_provider():
    with pytest.raises(ValueError):
        get_llm(Settings(llm_provider="bogus"))


def test_openai_adapter_with_fake_client():
    captured = {}

    def create(**kw):
        captured.update(kw)
        return SimpleNamespace(model="m", usage=SimpleNamespace(prompt_tokens=7, completion_tokens=3),
                               choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(GOOD)))])

    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    r = OpenAICompatLLM("openai", "m", client=client).generate("extract", "sys", "usr", InvoiceExtraction)
    assert r.usage.input_tokens == 7 and r.usage.output_tokens == 3
    assert captured["response_format"]["type"] == "json_schema" and captured["temperature"] == 0
    OpenAICompatLLM("ollama", "m", client=client).generate("x", "s", "u", Classification)
    assert captured["response_format"] == {"type": "json_object"}


def test_openai_adapter_wraps_errors():
    def boom(**kw):
        raise RuntimeError("401")

    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=boom)))
    with pytest.raises(LLMError):
        OpenAICompatLLM("openai", "m", client=client).generate("x", "s", "u", Classification)


def test_anthropic_adapter_with_fake_client():
    captured = {}

    def create(**kw):
        captured.update(kw)
        return SimpleNamespace(model="c", usage=SimpleNamespace(input_tokens=5, output_tokens=2),
                               content=[SimpleNamespace(type="tool_use", input=GOOD)])

    client = SimpleNamespace(messages=SimpleNamespace(create=create))
    r = AnthropicLLM("c", client=client).generate("extract", "sys", "usr", InvoiceExtraction)
    assert json.loads(r.text)["invoice_number"] == "A1" and r.usage.output_tokens == 2
    assert captured["tool_choice"]["type"] == "tool"
