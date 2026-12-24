"""LangGraph support agent that answers only from Meko context_search.

Graph: retrieve -> answer.

  retrieve: calls context_search on the datapack. The agent has no other
            source of facts: no parametric answers, no web, no files.
  answer:   extractive. It picks the single best-supported sentence from
            the retrieved context, returns it verbatim with citations to
            the datapack source it came from. If nothing in the retrieved
            context clears the support threshold, it refuses instead of
            guessing. Extractive answering is a deliberate POC choice: it
            makes groundedness mechanically checkable by the eval.

A generative model could replace the answer node without changing the
retrieve node or the eval contract; that swap is out of scope here.
"""

from __future__ import annotations

import re
from typing import TypedDict

from langgraph.graph import END, StateGraph
from nltk.stem import PorterStemmer

from meko_adapter import MekoAdapter, tokenize

SUPPORT_THRESHOLD = 0.34
ADDITION_THRESHOLD = 0.2
MAX_ANSWER_SENTENCES = 3
_STEMMER = PorterStemmer()


def _stemmed(text: str) -> set[str]:
    return {_STEMMER.stem(t) for t in tokenize(text)}


class AgentState(TypedDict):
    question: str
    context: dict
    answer: str
    citations: list
    refused: bool


def _sentences(text: str) -> list[str]:
    flat = re.sub(r"\s+", " ", text)
    parts = re.split(r"(?<=[.!?])\s+", flat)
    return [p.strip() for p in parts if len(p.strip()) > 12]


def _sentence_score(question: str, sentence: str) -> float:
    q = _stemmed(question)
    if not q:
        return 0.0
    s = _stemmed(sentence)
    return len(q & s) / len(q)


def compose_answer(question: str, candidates: list) -> tuple[str, list, bool]:
    """Pick the best-supported sentence, then greedily add sentences that
    cover question terms the first one missed. Refuses when nothing clears
    the support threshold. Shared by the agent and the harness so both
    arms of the token comparison use the same answering method."""
    if not candidates:
        return "", [], True
    ranked = sorted(candidates, key=lambda c: -c[0])
    best_score, best_sentence, best_citation = ranked[0]
    if best_score < SUPPORT_THRESHOLD:
        return "", [], True
    chosen = [(best_sentence, best_citation)]
    covered = _stemmed(best_sentence)
    question_terms = _stemmed(question)
    for score, sentence, citation in ranked[1:]:
        if len(chosen) >= MAX_ANSWER_SENTENCES or score < ADDITION_THRESHOLD:
            continue
        new_terms = (_stemmed(sentence) & question_terms) - covered
        if new_terms:
            chosen.append((sentence, citation))
            covered |= _stemmed(sentence)
    citations = []
    for _, citation in chosen:
        if citation not in citations:
            citations.append(citation)
    return " ".join(s for s, _ in chosen), citations, False


def build_agent(adapter: MekoAdapter, datapack_id: str):
    def retrieve(state: AgentState) -> AgentState:
        ctx = adapter.context_search(state["question"],
                                     datapack_id=datapack_id, limit=5)
        return {**state, "context": ctx}

    def answer(state: AgentState) -> AgentState:
        results = state["context"]["results"]
        candidates = []  # (score, sentence, citation)
        for hit in results["knowledge_base"]:
            for sentence in _sentences(hit["chunk_text"]):
                candidates.append((
                    _sentence_score(state["question"], sentence), sentence,
                    {"type": "knowledge", "document_id": hit["document_id"],
                     "revision": hit["metadata_filters"].get("revision")}))
        for hit in results["memory"]:
            for sentence in _sentences(hit["text"]):
                candidates.append((
                    _sentence_score(state["question"], sentence), sentence,
                    {"type": "memory", "memory_id": hit["memory_id"],
                     "agent_id": hit["agent_id"]}))
        for hit in results["conversation"]["hits"]:
            for sentence in _sentences(hit["text"]):
                candidates.append((
                    _sentence_score(state["question"], sentence), sentence,
                    {"type": "conversation",
                     "conversation_id": hit["conversation_id"],
                     "agent_id": hit["agent_id"]}))
        answer_text, citations, refused = compose_answer(
            state["question"], candidates)
        return {**state, "answer": answer_text, "citations": citations,
                "refused": refused}

    graph = StateGraph(AgentState)
    graph.add_node("retrieve", retrieve)
    graph.add_node("answer", answer)
    graph.set_entry_point("retrieve")
    graph.add_edge("retrieve", "answer")
    graph.add_edge("answer", END)
    return graph.compile()


def ask(agent, question: str) -> dict:
    out = agent.invoke({"question": question, "context": {},
                        "answer": "", "citations": [], "refused": False})
    return {"question": question, "answer": out["answer"],
            "citations": out["citations"], "refused": out["refused"],
            "token_savings": out["context"].get("token_savings", {})}
