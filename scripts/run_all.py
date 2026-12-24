"""Run the full POC: ingest, frozen eval, token/cost harness, demo snapshot.

Writes:
  results/eval-results.json
  results/harness-results.json
  docs/data/snapshot.json   (frozen data the static demo renders)
"""

from __future__ import annotations

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
sys.path.insert(0, os.path.join(ROOT, "src"))

from agent import ask                       # noqa: E402
from eval_runner import run_eval            # noqa: E402
from harness import run_harness             # noqa: E402
from poc_setup import build_poc             # noqa: E402


def main() -> None:
    with open(os.path.join(ROOT, "eval", "cases.json"),
              encoding="utf-8") as fh:
        cases = json.load(fh)["cases"]

    eval_report = run_eval()
    poc = build_poc()
    harness_report = run_harness(poc["adapter"], poc["datapack_id"],
                                 poc["agent"], cases)

    demo_qa = []
    for case in [c for c in cases if c["kind"] == "question"]:
        out = ask(poc["agent"], case["question"])
        demo_qa.append({
            "case_id": case["id"], "question": case["question"],
            "answer": out["answer"], "refused": out["refused"],
            "citations": out["citations"],
            "token_savings": out["token_savings"],
        })

    snapshot = {
        "generated_from": "frozen eval run, scripts/run_all.py",
        "ingest_manifest": poc["manifest"],
        "eval": {"total": eval_report["total"],
                 "passed": eval_report["passed"],
                 "failed": eval_report["failed"],
                 "results": eval_report["results"]},
        "harness": harness_report,
        "demo_qa": demo_qa,
        "gate_seed": poc["seed_memory"],
    }

    os.makedirs(os.path.join(ROOT, "results"), exist_ok=True)
    with open(os.path.join(ROOT, "results", "eval-results.json"), "w",
              encoding="utf-8") as fh:
        json.dump(eval_report, fh, indent=2)
    with open(os.path.join(ROOT, "results", "harness-results.json"), "w",
              encoding="utf-8") as fh:
        json.dump(harness_report, fh, indent=2)
    with open(os.path.join(ROOT, "docs", "data", "snapshot.json"), "w",
              encoding="utf-8") as fh:
        json.dump(snapshot, fh, indent=2)
    print(json.dumps({
        "eval": f"{eval_report['passed']}/{eval_report['total']} passed",
        "harness": {k: harness_report[k] for k in
                    ("questions", "total_full_context_tokens",
                     "total_retrieval_tokens", "saved_pct",
                     "full_context_correct", "retrieval_correct")},
    }, indent=2))


if __name__ == "__main__":
    main()
