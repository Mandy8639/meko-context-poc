"""Human-approval promotion gate for proposed memories.

Pattern: Reliable Gate (deterministic allow / hold, human approves).
A memory proposed by any agent starts as "proposed" and is invisible to
context_search. The gate runs a deterministic contradiction screen against
the approved knowledge base, sentence by sentence:

  - Split the proposal and each knowledge chunk into sentences.
  - A proposal sentence and a knowledge sentence are compared when their
    content-word overlap is at least 0.3.
  - If both state a number with the same unit and the values differ, the
    proposal is a suspected contradiction: decision HOLD. A held memory
    cannot be approved through the normal path at all.
  - Otherwise the decision is ALLOW, which still means nothing is promoted
    until a human explicitly approves it.

Decisions are deterministic: same input, same decision, no model call.
"""

from __future__ import annotations

import re

from meko_adapter import MekoAdapter, tokenize

NUMBER_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(days?|hours?|minutes?|dollars?|%|percent|seats?)?")


def _sentences(text: str) -> list[str]:
    flat = re.sub(r"\s+", " ", text)
    parts = re.split(r"(?<=[.!?])\s+", flat)
    return [p.strip() for p in parts if p.strip()]


def _numbers(sentence: str) -> list[tuple[str, str]]:
    return [(m.group(1), (m.group(2) or "").rstrip("s").lower())
            for m in NUMBER_RE.finditer(sentence.lower())]


class PromotionGate:
    def __init__(self, adapter: MekoAdapter, datapack_id: str):
        self.adapter = adapter
        self.datapack_id = datapack_id
        self.decisions: list[dict] = []

    def screen(self, memory_text: str) -> dict:
        """Deterministic contradiction screen. Returns a decision dict."""
        dp = self.adapter._get(self.datapack_id)
        knowledge_sentences = []
        for chunk in dp.chunks:
            if chunk.document_id in dp.superseded_document_ids:
                continue
            for sentence in _sentences(chunk.text):
                knowledge_sentences.append((chunk.document_id, sentence))
        conflicts = []
        for p_sentence in _sentences(memory_text):
            p_terms = set(tokenize(p_sentence))
            p_numbers = _numbers(p_sentence)
            if not p_terms or not p_numbers:
                continue
            for doc_id, k_sentence in knowledge_sentences:
                k_terms = set(tokenize(k_sentence))
                overlap = len(p_terms & k_terms) / max(len(p_terms), 1)
                if overlap < 0.3:
                    continue
                for p_value, p_unit in p_numbers:
                    for k_value, k_unit in _numbers(k_sentence):
                        if p_unit == k_unit and p_value != k_value:
                            conflicts.append({
                                "proposed_value": p_value,
                                "knowledge_value": k_value,
                                "unit": p_unit,
                                "document_id": doc_id,
                                "knowledge_sentence": k_sentence,
                            })
        decision = "HOLD" if conflicts else "ALLOW"
        return {"decision": decision, "conflicts": conflicts}

    def propose(self, text: str, agent_id: str) -> dict:
        """Register a proposed memory and screen it. Never promotes."""
        added = self.adapter.memory_add(text, agent_id=agent_id,
                                        datapack_id=self.datapack_id,
                                        status="proposed")
        screen = self.screen(text)
        if screen["decision"] == "HOLD":
            self.adapter.set_memory_status(added["memory_id"], "held",
                                           self.datapack_id)
        record = {"memory_id": added["memory_id"], "agent_id": agent_id,
                  "text": text, **screen}
        self.decisions.append(record)
        return record

    def approve(self, memory_id: str, human: str) -> dict:
        """Human approval. Held memories cannot be approved here."""
        dp = self.adapter._get(self.datapack_id)
        for m in dp.memories:
            if m.memory_id == memory_id:
                if m.status == "held":
                    return {"memory_id": memory_id, "status": "held",
                            "error": "held_memory_cannot_be_approved",
                            "approved_by": human}
                self.adapter.set_memory_status(memory_id, "approved",
                                               self.datapack_id)
                return {"memory_id": memory_id, "status": "approved",
                        "approved_by": human}
        return {"memory_id": memory_id, "error": "NOT_FOUND"}

    def reject(self, memory_id: str, human: str) -> dict:
        self.adapter.set_memory_status(memory_id, "rejected", self.datapack_id)
        return {"memory_id": memory_id, "status": "rejected",
                "rejected_by": human}
