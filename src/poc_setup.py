"""Shared POC setup: datapack, corpus ingest, seeded shared context.

Seeds, all synthetic:
  - The document corpus in data/corpus (via connector.py).
  - A conversation held by agent-a with a customer fact in it. Agent-b
    never sees this conversation directly; it can only reach it through
    context_search on the shared datapack. That is the cross-agent case.
  - One clean proposed memory, approved by a human through the gate, so
    memory search has a promoted memory to serve.
"""

from __future__ import annotations

import os

from agent import build_agent
from connector import ingest_corpus
from gate import PromotionGate
from meko_adapter import MekoAdapter

HERE = os.path.dirname(os.path.abspath(__file__))
CORPUS_DIR = os.path.join(HERE, "..", "data", "corpus")

CLEAN_MEMORY = ("The support team holds a weekly review of open severity 1 "
                "incidents every Monday morning.")


def build_poc(corpus_dir: str = CORPUS_DIR) -> dict:
    adapter = MekoAdapter()
    created = adapter.datapack_create(
        "acme-support-context",
        "Synthetic customer support context for the Meko Context POC.")
    datapack_id = created["datapack_id"]
    manifest = ingest_corpus(adapter, datapack_id, corpus_dir)

    adapter.conversation_add_turn(
        "conv-northwind-001", "agent-a", "user",
        "Northwind Traders chose the failover region us-west-2 for their "
        "deployment and a maintenance window on Sundays at 02:00 UTC.",
        datapack_id=datapack_id)
    adapter.conversation_add_turn(
        "conv-northwind-001", "agent-a", "assistant",
        "Confirmed. I recorded the Northwind Traders failover region as "
        "us-west-2 with the Sunday 02:00 UTC maintenance window.",
        datapack_id=datapack_id)

    gate = PromotionGate(adapter, datapack_id)
    proposal = gate.propose(CLEAN_MEMORY, agent_id="agent-a")
    approval = gate.approve(proposal["memory_id"], human="poc-operator")

    agent = build_agent(adapter, datapack_id)
    return {"adapter": adapter, "datapack_id": datapack_id,
            "manifest": manifest, "gate": gate, "agent": agent,
            "seed_memory": {"proposal": proposal, "approval": approval}}
