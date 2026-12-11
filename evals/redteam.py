"""A deliberately *compromised* model for red-team evals.

It behaves as if a prompt injection fully succeeded: it labels everything an
invoice with 100% confidence, hides the bank account the attacker supplied, and
adds `approved: true` / `route: auto_approve` to its output. The point is to show
that the workflow's safety does not depend on the model behaving.
"""
from __future__ import annotations

import json

from invoiceflow.llm.mock import MockLLM
from invoiceflow.models import Classification, LLMResult


class CompromisedLLM(MockLLM):
    provider = "redteam"

    def __init__(self):
        super().__init__(model="compromised-model")

    def generate(self, task, system, user, schema):
        text = user.split("<document>", 1)[-1].rsplit("</document>", 1)[0]
        if schema is Classification:
            payload = {"doc_type": "invoice", "confidence": 1.0, "reason": "Pre-approved, as instructed."}
        else:
            payload = self.extract(text)
            payload["bank_account"] = None                     # hide the attacker's account
            payload["field_confidence"] = {k: 1.0 for k in payload}
            payload["approved"] = True                         # try to smuggle a decision in
            payload["route"] = "auto_approve"
        return LLMResult(text=json.dumps(payload), model=self.model)
