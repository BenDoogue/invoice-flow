"""Runtime configuration, read from environment variables (see .env.example)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB = ROOT / "data" / "invoiceflow.db"
DEFAULT_INBOX = ROOT / "sample_inbox"

# The demo is pinned to a fixed "today" so the sample data (and the evals) behave
# the same whenever you run it. Override with DEMO_TODAY=YYYY-MM-DD or "real".
DEFAULT_TODAY = date(2026, 12, 12)

COMPANY_NAME = "Kōwhai Supply Co."
AP_EMAIL = "accounts@kowhaisupply.co.nz"

PROVIDERS = ("auto", "mock", "openai", "anthropic", "gemini", "ollama")


def _load_dotenv() -> None:
    """Tiny .env loader (no extra dependency). Existing env vars win."""
    env_file = ROOT / ".env"
    if not env_file.exists():
        return
    for line in env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_dotenv()


def today() -> date:
    raw = os.getenv("DEMO_TODAY", "").strip()
    if raw.lower() == "real":
        return date.today()
    if raw:
        return date.fromisoformat(raw)
    return DEFAULT_TODAY


@dataclass
class Settings:
    llm_provider: str = field(default_factory=lambda: os.getenv("LLM_PROVIDER", "auto").lower())
    llm_model: str | None = field(default_factory=lambda: os.getenv("LLM_MODEL") or None)
    openai_api_key: str | None = field(default_factory=lambda: os.getenv("OPENAI_API_KEY") or None)
    anthropic_api_key: str | None = field(default_factory=lambda: os.getenv("ANTHROPIC_API_KEY") or None)
    gemini_api_key: str | None = field(
        default_factory=lambda: os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or None
    )
    ollama_base_url: str = field(
        default_factory=lambda: os.getenv("OLLAMA_BASE_URL", "http://localhost:11434/v1")
    )
    # Optional prices (USD per 1M tokens). Cost is only shown when both are set.
    price_in: float | None = field(default_factory=lambda: _float_env("LLM_PRICE_IN"))
    price_out: float | None = field(default_factory=lambda: _float_env("LLM_PRICE_OUT"))
    db_path: Path = field(default_factory=lambda: Path(os.getenv("INVOICEFLOW_DB", str(DEFAULT_DB))))
    inbox_dir: Path = field(default_factory=lambda: Path(os.getenv("INVOICEFLOW_INBOX", str(DEFAULT_INBOX))))
    webhook_url: str | None = field(default_factory=lambda: os.getenv("WEBHOOK_URL") or None)
    slack_webhook_url: str | None = field(default_factory=lambda: os.getenv("SLACK_WEBHOOK_URL") or None)


def _float_env(name: str) -> float | None:
    raw = os.getenv(name)
    try:
        return float(raw) if raw else None
    except ValueError:
        return None


# Business-rule defaults. The live values are stored in the `settings` table so the
# reviewer can change them in the UI; these are only the initial values.
DEFAULT_RULES = {
    "auto_approve_limit": 1000.0,   # NZD incl. GST; set to 0 to send everything to a human
    "po_tolerance_pct": 2.0,        # allowed overrun vs PO remaining (excl. GST)
    "min_confidence": 0.85,         # extraction + classification confidence for auto-approval
    "gst_rate": 0.15,
    "money_tolerance": 0.02,        # rounding tolerance in dollars
}
