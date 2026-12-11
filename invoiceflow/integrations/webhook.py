"""Generic JSON webhook (e.g. Zapier, Make, n8n, Power Automate, or your ERP)."""
from __future__ import annotations

from .base import Integration


class WebhookIntegration(Integration):
    channel = "webhook"

    def __init__(self, url: str | None = None, http_post=None):
        super().__init__(http_post)
        self.url = url

    @property
    def live(self) -> bool:
        return bool(self.url)

    def render(self, event: str, payload: dict) -> dict:
        return {"event": event, "source": "invoice-flow", "data": payload}

    def deliver(self, body: dict) -> None:
        status = self.http_post(self.url, body)
        if status >= 400:
            raise RuntimeError(f"HTTP {status}")
