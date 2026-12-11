"""Slack incoming-webhook message for the AP channel. Stub unless SLACK_WEBHOOK_URL is set."""
from __future__ import annotations

from .base import Integration

ICONS = {"invoice.needs_review": ":large_yellow_circle:", "invoice.fraud_flag": ":rotating_light:",
         "invoice.approved": ":white_check_mark:", "invoice.rejected": ":x:",
         "invoice.info_requested": ":speech_balloon:", "payment.run_released": ":money_with_wings:"}


class SlackIntegration(Integration):
    channel = "slack"

    def __init__(self, webhook_url: str | None = None, http_post=None):
        super().__init__(http_post)
        self.webhook_url = webhook_url

    @property
    def live(self) -> bool:
        return bool(self.webhook_url)

    def wants(self, event: str) -> bool:
        return event in ("invoice.needs_review", "invoice.fraud_flag", "payment.run_released")

    def render(self, event: str, payload: dict) -> dict:
        icon = ICONS.get(event, ":page_facing_up:")
        who = payload.get("supplier") or ""
        amount = f" · ${payload['total']}" if payload.get("total") else ""
        if payload.get("prompt_injection"):
            icon = ":no_entry:"
        line = f"{icon} *{event.split('.', 1)[1].replace('_', ' ').title()}* - {who} {payload.get('invoice_number', '')}{amount}"
        return {"text": f"{line}\n{payload.get('reason', '')}".strip()}

    def deliver(self, body: dict) -> None:
        status = self.http_post(self.webhook_url, body)
        if status >= 400:
            raise RuntimeError(f"HTTP {status}")
