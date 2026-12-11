"""Pick a provider from env vars. `auto` uses whichever key is present, else offline mock."""
from __future__ import annotations

from ..config import Settings
from .anthropic_client import AnthropicLLM
from .mock import MockLLM
from .openai_compat import GEMINI_BASE_URL, OpenAICompatLLM

DEFAULT_MODELS = {
    "openai": "gpt-4o-mini",
    "anthropic": "claude-3-5-haiku-latest",
    "gemini": "gemini-2.0-flash",
    "ollama": "qwen2.5:7b",
}


def resolve_provider(settings: Settings) -> str:
    p = settings.llm_provider
    if p != "auto":
        return p
    if settings.openai_api_key:
        return "openai"
    if settings.anthropic_api_key:
        return "anthropic"
    if settings.gemini_api_key:
        return "gemini"
    return "mock"


def get_llm(settings: Settings | None = None, provider: str | None = None):
    settings = settings or Settings()
    p = provider or resolve_provider(settings)
    model = settings.llm_model or DEFAULT_MODELS.get(p, "")
    if p == "mock":
        return MockLLM()
    if p == "openai":
        return OpenAICompatLLM("openai", model, api_key=settings.openai_api_key)
    if p == "gemini":
        return OpenAICompatLLM("gemini", model, api_key=settings.gemini_api_key, base_url=GEMINI_BASE_URL)
    if p == "ollama":
        return OpenAICompatLLM("ollama", model, base_url=settings.ollama_base_url)
    if p == "anthropic":
        return AnthropicLLM(model, api_key=settings.anthropic_api_key)
    raise ValueError(f"Unknown LLM_PROVIDER '{p}'. Use one of auto, mock, openai, anthropic, gemini, ollama.")


def describe_mode(llm) -> str:
    if llm.provider == "mock":
        return "Offline demo · deterministic rules, no API key"
    return f"Live · {llm.provider} · {llm.model}"
