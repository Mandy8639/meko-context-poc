"""Token and cost measurement harness.

Same frozen question set, two ways of building the prompt:

  full-context: the entire datapack content (every knowledge chunk,
                approved memories, conversation turns) goes into the prompt.
  retrieval:    only what context_search returns for that question goes in.

Tokens are counted with tiktoken (cl100k_base encoding). Cost uses a
labelled reference rate of 5.00 USD per 1M input tokens, stated here so
the arithmetic is auditable; it is a comparison rate, not a quote from
any vendor and not Yugabyte's published saving claim. Quality is scored
with the same expected-fact checks as the eval: an answer counts as
correct when every expected fact is present and no forbidden fact is.

The full-context arm answers with the same extractive answer node logic
run over the whole corpus, so the comparison isolates the context cost,
not a different answering method.
"""

from __future__ import annotations

import tiktoken

from agent import _sentence_score, _sentences
from meko_adapter import tokenize

ENC = tiktoken.get_encoding("cl100k_base")
REFERENCE_USD_PER_1M_INPUT_TOKENS = 5.00


def count_tokens(text: str) -> int:
    return len(ENC.encode(text))


def _all_context_text(adapter, datapack_id: str) -> str:
    dp = adapter._get(datapack_id)
    parts = [c.text for c in dp.chunks
             if c.document_id not in dp.superseded_document_ids]
    parts += [m.text for m in dp.memories if m.status == "approved"]
    parts += [c.text for c in dp.conversations]
    return "\n\n".join(parts)


def _retrieved_text(context: dict) -> str:
    results = context["results"]
    parts = [h["chunk_text"] for h in results["knowledge_base"]]
    parts += [h["text"] for h in results["memory"]]
    parts += [h["text"] for h in results["conversation"]["hits"]]
    return "\n\n".join(parts)


def _extractive_answer(question: str, text: str) -> str:
    from agent import compose_answer
    candidates = [(_sentence_score(question, s), s, {"type": "full-context"})
                  for s in _sentences(text)]
    answer, _, _ = compose_answer(question, candidates)
    return answer


def _quality(answer: str, case: dict) -> bool:
    if case.get("expect_refusal"):
        return answer == ""
    if not answer:
        return False
    low = answer.lower()
    return (all(x.lower() in low for x in case.get("expect_contains", []))
            and not any(x.lower() in low
                        for x in case.get("expect_not_contains", [])))


def run_harness(adapter, datapack_id: str, agent, cases: list[dict]) -> dict:
    question_cases = [c for c in cases if c["kind"] == "question"]
    full_text = _all_context_text(adapter, datapack_id)
    full_tokens_per_q = count_tokens(full_text)
    rows = []
    for case in question_cases:
        ctx = adapter.context_search(case["question"],
                                     datapack_id=datapack_id, limit=5)
        retrieved = _retrieved_text(ctx)
        retrieval_tokens = count_tokens(retrieved)
        full_answer = _extractive_answer(case["question"], full_text)
        from agent import ask
        retrieval_answer = ask(agent, case["question"])["answer"]
        rows.append({
            "case_id": case["id"],
            "full_context_tokens": full_tokens_per_q,
            "retrieval_tokens": retrieval_tokens,
            "tokens_saved": full_tokens_per_q - retrieval_tokens,
            "full_context_correct": _quality(full_answer, case),
            "retrieval_correct": _quality(retrieval_answer, case),
        })
    n = len(rows)
    full_total = sum(r["full_context_tokens"] for r in rows)
    retrieval_total = sum(r["retrieval_tokens"] for r in rows)
    return {
        "questions": n,
        "encoding": "cl100k_base",
        "reference_usd_per_1m_input_tokens":
            REFERENCE_USD_PER_1M_INPUT_TOKENS,
        "corpus_tokens_full_context_per_question": full_tokens_per_q,
        "total_full_context_tokens": full_total,
        "total_retrieval_tokens": retrieval_total,
        "total_tokens_saved": full_total - retrieval_total,
        "saved_pct": (round(100.0 * (full_total - retrieval_total)
                            / full_total, 1) if full_total else 0.0),
        "total_full_context_cost_usd":
            round(full_total / 1_000_000
                  * REFERENCE_USD_PER_1M_INPUT_TOKENS, 6),
        "total_retrieval_cost_usd":
            round(retrieval_total / 1_000_000
                  * REFERENCE_USD_PER_1M_INPUT_TOKENS, 6),
        "full_context_correct": sum(r["full_context_correct"] for r in rows),
        "retrieval_correct": sum(r["retrieval_correct"] for r in rows),
        "rows": rows,
    }
