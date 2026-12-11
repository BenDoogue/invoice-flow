"""Pluggable notifications. Every message is recorded in the `outbox` table, sent or not."""
from __future__ import annotations

import json
import sqlite3
import urllib.request
from abc import ABC, abstractmethod
from typing import Callable

from ..db import dumps, now_iso

# (url, json_body) -> HTTP status. Injectable so tests never touch the network.
HttpPost = Callable[[str, dict], int]

EVENTS = ("invoice.needs_review", "invoice.fraud_flag", "invoice.approved", "invoice.rejected",
          "invoice.info_requested", "payment.run_released")


def default_http_post(url: str, body: dict, timeout: float = 5.0) -> int:
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "User-Agent": "invoice-flow"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - URL comes from config
        return resp.status


class Integration(ABC):
    channel: str = "base"

    def __init__(self, http_post: HttpPost | None = None):
        self.http_post = http_post or default_http_post

    @property
    @abstractmethod
    def live(self) -> bool:
        """True when configured to really send; False = stub (recorded only)."""

    @abstractmethod
    def render(self, event: str, payload: dict) -> dict:
        """Channel-specific message body."""

    def deliver(self, body: dict) -> None:  # overridden by live channels
        return None

    def wants(self, event: str) -> bool:
        return True


class Notifier:
    def __init__(self, con: sqlite3.Connection, integrations: list[Integration], enabled: dict | None = None):
        self.con = con
        self.integrations = integrations
        self.enabled = enabled or {}

    def emit(self, event: str, payload: dict, doc_id: int | None = None) -> None:
        for integ in self.integrations:
            if not self.enabled.get(integ.channel, True) or not integ.wants(event):
                continue
            body = integ.render(event, payload)
            delivered, error = 0, None
            if integ.live:
                try:
                    integ.deliver(body)
                    delivered = 1
                except Exception as exc:  # a failing webhook must never break the workflow
                    error = f"{type(exc).__name__}: {exc}"
            self.con.execute(
                "INSERT INTO outbox(ts, channel, event, doc_id, payload_json, mode, delivered, error)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (now_iso(), integ.channel, event, doc_id, dumps(body), "live" if integ.live else "stub",
                 delivered, error),
            )
