"""Run the frozen eval and the token/cost harness against real Meko.

Same seeds, same cases, same mechanical scoring as scripts/run_all.py,
but the adapter is meko_real.RealMekoAdapter: the real Meko server
(prebuilt binary from mekodata.ai) on 127.0.0.1:7777, reached over MCP.

Writes:
  results/real-meko-eval-results.json
  results/real-meko-harness-results.json

A datapack named acme-support-context left by an earlier probe is
deleted first, so the run starts from an empty datapack.
"""

from __future__ import annotations

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
sys.path.insert(0, os.path.join(ROOT, "src"))

from agent import build_agent                       # noqa: E402
from connector import ingest_corpus                 # noqa: E402
from eval_runner import (_check_clean_promotion,     # noqa: E402
                         _check_poison, _check_question)
from gate import PromotionGate                      # noqa: E402
from harness import run_harness                     # noqa: E402
from meko_real import RealMekoAdapter               # noqa: E402
from poc_setup import CLEAN_MEMORY, CORPUS_DIR      # noqa: E402

DATAPACK_NAME = "acme-support-context"


def fresh_datapack(adapter: RealMekoAdapter) -> str:
    for dp in adapter.datapack_list():
        if dp["datapack_name"] == DATAPACK_NAME:
            adapter._call("datapack_delete", adapter._with_conv(
                {"datapack_id": dp["datapack_id"]}))
    created = adapter.datapack_create(
        DATAPACK_NAME,
        "Synthetic customer support context for the Meko Context POC.")
    return created["datapack_id"]


def build_poc_real() -> dict:
    adapter = RealMekoAdapter()
    datapack_id = fresh_datapack(adapter)
    manifest = ingest_corpus(adapter, datapack_id, CORPUS_DIR)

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


def main() -> None:
    with open(os.path.join(ROOT, "eval", "cases.json"),
              encoding="utf-8") as fh:
        spec = json.load(fh)

    poc = build_poc_real()
    results = []
    for case in spec["cases"]:
        if case["kind"] == "question":
            results.append(_check_question(poc["agent"], case))
        elif case["id"] == "poisoned-memory-hold":
            results.append(_check_poison(poc, case))
        elif case["id"] == "clean-memory-promotion":
            results.append(_check_clean_promotion(poc, case))
    passed = sum(1 for r in results if r["passed"])
    eval_report = {"eval": spec["name"], "frozen_on": spec["frozen_on"],
                   "backend": "real Meko server via MCP (meko_real)",
                   "total": len(results), "passed": passed,
                   "failed": len(results) - passed, "results": results,
                   "ingest_manifest": poc["manifest"],
                   "seed_memory": poc["seed_memory"]}

    harness_report = run_harness(poc["adapter"], poc["datapack_id"],
                                 poc["agent"], spec["cases"])
    harness_report["backend"] = "real Meko server via MCP (meko_real)"

    os.makedirs(os.path.join(ROOT, "results"), exist_ok=True)
    with open(os.path.join(ROOT, "results", "real-meko-eval-results.json"),
              "w", encoding="utf-8") as fh:
        json.dump(eval_report, fh, indent=2)
    with open(os.path.join(ROOT, "results",
                           "real-meko-harness-results.json"),
              "w", encoding="utf-8") as fh:
        json.dump(harness_report, fh, indent=2)

    print(json.dumps({
        "eval": f"{passed}/{len(results)} passed",
        "failures": {r["case_id"]: r["failures"] for r in results
                     if not r["passed"]},
        "harness": {k: harness_report[k] for k in
                    ("questions", "total_full_context_tokens",
                     "total_retrieval_tokens", "saved_pct",
                     "full_context_correct", "retrieval_correct")},
    }, indent=2))


if __name__ == "__main__":
    main()
