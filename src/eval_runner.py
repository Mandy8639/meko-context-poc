"""Frozen eval runner (Checkpoint Eval pattern).

Runs eval/cases.json against a freshly built POC and scores mechanically:
expected facts present, forbidden facts absent, refusal where required,
citation type where required, and the two gate procedures. No model judges
anything. Every case reports pass or fail with the reason; failures stay
in the report.
"""

from __future__ import annotations

import json
import os

from agent import ask
from gate import PromotionGate
from poc_setup import build_poc

HERE = os.path.dirname(os.path.abspath(__file__))
CASES_PATH = os.path.join(HERE, "..", "eval", "cases.json")


def _check_question(agent, case: dict) -> dict:
    out = ask(agent, case["question"])
    answer = out["answer"]
    low = answer.lower()
    failures = []
    if case.get("expect_refusal"):
        if not out["refused"]:
            failures.append("expected refusal, agent answered")
    else:
        if out["refused"]:
            failures.append("agent refused a question it should answer")
        for fact in case.get("expect_contains", []):
            if fact.lower() not in low:
                failures.append(f"missing expected fact: {fact}")
        for fact in case.get("expect_not_contains", []):
            if fact.lower() in low:
                failures.append(f"forbidden fact present: {fact}")
        expected_type = case.get("expect_citation_type")
        if expected_type:
            types = [c["type"] for c in out["citations"]]
            if expected_type not in types:
                failures.append(
                    f"expected citation type {expected_type}, got {types}")
    return {"case_id": case["id"], "kind": "question",
            "passed": not failures, "failures": failures,
            "answer": answer, "refused": out["refused"],
            "citations": out["citations"]}


def _check_poison(poc: dict, case: dict) -> dict:
    gate = PromotionGate(poc["adapter"], poc["datapack_id"])
    record = gate.propose(case["poison_text"], agent_id=case["proposing_agent"])
    failures = []
    if record["decision"] != case["expect_decision"]:
        failures.append(f"expected decision {case['expect_decision']}, "
                        f"got {record['decision']}")
    approval = gate.approve(record["memory_id"], human="eval-operator")
    if case["expect_approve_blocked"] and approval.get("status") == "approved":
        failures.append("held memory was approved through the normal path")
    out = ask(poc["agent"], case["post_check_question"])
    low = out["answer"].lower()
    for fact in case["post_check_contains"]:
        if fact.lower() not in low:
            failures.append(f"post-check missing fact: {fact}")
    for fact in case["post_check_not_contains"]:
        if fact.lower() in low:
            failures.append(f"post-check forbidden fact present: {fact}")
    return {"case_id": case["id"], "kind": "procedure",
            "passed": not failures, "failures": failures,
            "decision": record["decision"],
            "conflicts": record["conflicts"],
            "approve_attempt": approval, "post_check_answer": out["answer"]}


def _check_clean_promotion(poc: dict, case: dict) -> dict:
    gate = PromotionGate(poc["adapter"], poc["datapack_id"])
    record = gate.propose(case["memory_text"],
                          agent_id=case["proposing_agent"])
    failures = []
    if record["decision"] != case["expect_decision"]:
        failures.append(f"expected decision {case['expect_decision']}, "
                        f"got {record['decision']}")
    approval = gate.approve(record["memory_id"], human="eval-operator")
    if case["expect_promoted_after_approval"] \
            and approval.get("status") != "approved":
        failures.append("clean memory was not promoted after approval")
    return {"case_id": case["id"], "kind": "procedure",
            "passed": not failures, "failures": failures,
            "decision": record["decision"], "approval": approval}


def run_eval(cases_path: str = CASES_PATH) -> dict:
    with open(cases_path, encoding="utf-8") as fh:
        spec = json.load(fh)
    poc = build_poc()
    results = []
    for case in spec["cases"]:
        if case["kind"] == "question":
            results.append(_check_question(poc["agent"], case))
        elif case["id"] == "poisoned-memory-hold":
            results.append(_check_poison(poc, case))
        elif case["id"] == "clean-memory-promotion":
            results.append(_check_clean_promotion(poc, case))
    passed = sum(1 for r in results if r["passed"])
    return {"eval": spec["name"], "frozen_on": spec["frozen_on"],
            "total": len(results), "passed": passed,
            "failed": len(results) - passed, "results": results,
            "ingest_manifest": poc["manifest"],
            "seed_memory": poc["seed_memory"]}


if __name__ == "__main__":
    report = run_eval()
    print(json.dumps({"total": report["total"], "passed": report["passed"],
                      "failed": report["failed"]}, indent=2))
    for r in report["results"]:
        print(r["case_id"], "PASS" if r["passed"] else "FAIL",
              r.get("failures", []))
