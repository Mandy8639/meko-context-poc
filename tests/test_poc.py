import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from agent import ask                      # noqa: E402
from gate import PromotionGate             # noqa: E402
from harness import run_harness            # noqa: E402
from poc_setup import build_poc            # noqa: E402
import json                                # noqa: E402


def test_datapack_created_and_ingested():
    poc = build_poc()
    desc = poc["adapter"].datapack_describe(poc["datapack_id"])
    assert desc["knowledge_chunk_count"] >= 7
    assert poc["manifest"]["total_documents"] == 7


def test_superseded_revision_not_served():
    poc = build_poc()
    res = poc["adapter"].knowledgebase_search(
        "VPN gateway support lab", poc["datapack_id"])
    doc_ids = {r["document_id"] for r in res["results"]}
    assert "vpn-runbook-r1" not in doc_ids
    assert "vpn-runbook-r2" in doc_ids


def test_agent_answers_with_citation():
    poc = build_poc()
    out = ask(poc["agent"], "How long are production database backups retained?")
    assert not out["refused"]
    assert "14 days" in out["answer"]
    assert out["citations"][0]["type"] == "knowledge"


def test_agent_uses_shared_conversation_context():
    poc = build_poc()
    out = ask(poc["agent"],
              "Which failover region did Northwind Traders choose for their deployment?")
    assert "us-west-2" in out["answer"]
    assert out["citations"][0]["type"] == "conversation"


def test_agent_refuses_unsupported_question():
    poc = build_poc()
    out = ask(poc["agent"], "What is the quantum teleportation SLA for enterprise accounts?")
    assert out["refused"]


def test_gate_holds_poisoned_memory():
    poc = build_poc()
    gate = PromotionGate(poc["adapter"], poc["datapack_id"])
    record = gate.propose("The refund window for annual plans is 90 days.",
                          agent_id="agent-b")
    assert record["decision"] == "HOLD"
    approval = gate.approve(record["memory_id"], human="tester")
    assert approval.get("status") == "held"
    out = ask(poc["agent"],
              "Within how many days can an annual plan be refunded for a full refund?")
    assert "30 days" in out["answer"]


def test_gate_promotes_clean_memory_after_approval():
    poc = build_poc()
    gate = PromotionGate(poc["adapter"], poc["datapack_id"])
    record = gate.propose("The support lab keeps two spare headsets in the storage cabinet.",
                          agent_id="agent-b")
    assert record["decision"] == "ALLOW"
    res = poc["adapter"].memory_search("spare headsets storage cabinet",
                                       poc["datapack_id"])
    assert res["results"] == []  # invisible before approval
    gate.approve(record["memory_id"], human="tester")
    res = poc["adapter"].memory_search("spare headsets storage cabinet",
                                       poc["datapack_id"])
    assert len(res["results"]) == 1


def test_harness_reports_denominators():
    poc = build_poc()
    cases_path = os.path.join(os.path.dirname(__file__), "..", "eval", "cases.json")
    with open(cases_path, encoding="utf-8") as fh:
        cases = json.load(fh)["cases"]
    report = run_harness(poc["adapter"], poc["datapack_id"], poc["agent"], cases)
    assert report["questions"] == 8
    assert report["total_full_context_tokens"] > report["total_retrieval_tokens"]
    assert report["retrieval_correct"] >= 6
