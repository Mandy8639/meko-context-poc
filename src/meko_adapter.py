"""Local adapter for the documented Meko API surface.

This is NOT the real Meko server. The real Meko (github.com/yugabyte/meko)
ships as a prebuilt binary installed from mekodata.ai; it was not executed in
this environment. This adapter implements the documented MCP tool surface
(docs.mekodata.ai / src/meko/docs/api.md in the upstream repo) closely enough
to build and evaluate the POC against the same shapes:

  datapack_create / datapack_list / datapack_describe
  knowledgebase_upload_file (text/markdown, chunked)
  knowledgebase_search
  memory_add / memory_search   (memories carry a promotion status)
  context_search -> {results: {knowledge_base, memory, conversation},
                     token_savings}

Differences from real Meko, stated plainly:
  - Storage is in-process dictionaries, not YugabyteDB.
  - Search is lexical (token overlap with light weighting), not hybrid
    vector + full-text. Scores are overlap ratios, not embedding distances.
  - Memory promotion status is enforced here and by the gate in gate.py;
    real Meko governs promotion in its own UI/API.
  - token_savings mirrors the documented shape (tokens sent vs the whole
    knowledge base as baseline) using the same 1,000-token-per-chunk style
    accounting only where noted; measured POC numbers come from harness.py,
    not from this estimate.
"""

from __future__ import annotations

import hashlib
import math
import re
import time
import uuid
from dataclasses import dataclass, field

STOPWORDS = {
    "the", "a", "an", "is", "are", "was", "were", "what", "which", "how",
    "do", "does", "did", "for", "of", "to", "in", "on", "at", "and", "or",
    "it", "its", "this", "that", "with", "as", "by", "from", "be", "can",
    "should", "would", "if", "when", "where", "who", "whom", "our", "your",
}


def tokenize(text: str) -> list[str]:
    return [t for t in re.findall(r"[a-z0-9]+", text.lower()) if t not in STOPWORDS]


def overlap_score(query: str, text: str) -> float:
    q = set(tokenize(query))
    if not q:
        return 0.0
    t = set(tokenize(text))
    return len(q & t) / len(q)


@dataclass
class Chunk:
    chunk_id: str
    document_id: str
    text: str
    metadata: dict = field(default_factory=dict)


@dataclass
class Memory:
    memory_id: str
    text: str
    agent_id: str
    status: str = "proposed"  # proposed | approved | held | rejected
    metadata: dict = field(default_factory=dict)


@dataclass
class ConversationTurn:
    conversation_id: str
    agent_id: str
    role: str
    text: str


@dataclass
class Datapack:
    datapack_id: str
    name: str
    description: str = ""
    chunks: list[Chunk] = field(default_factory=list)
    memories: list[Memory] = field(default_factory=list)
    conversations: list[ConversationTurn] = field(default_factory=list)
    superseded_document_ids: set[str] = field(default_factory=set)


class MekoAdapter:
    """In-process stand-in for the documented Meko MCP/REST surface."""

    def __init__(self) -> None:
        self._datapacks: dict[str, Datapack] = {}
        self._default_id: str | None = None

    # ---- datapacks -----------------------------------------------------
    def datapack_create(self, name: str, description: str = "") -> dict:
        if not (3 <= len(name) <= 60):
            return {"error": "VALIDATION_ERROR", "detail": "name must be 3 to 60 characters"}
        if any(d.name == name for d in self._datapacks.values()):
            return {"error": "CONFLICT", "detail": "datapack name taken"}
        dp = Datapack(datapack_id=f"dp_{uuid.uuid4().hex[:12]}", name=name,
                      description=description)
        self._datapacks[dp.datapack_id] = dp
        if self._default_id is None:
            self._default_id = dp.datapack_id
        return {"datapack_id": dp.datapack_id, "agent_id": "meko-context-poc",
                "name": dp.name}

    def datapack_list(self) -> list[dict]:
        return [{"datapack_id": d.datapack_id, "datapack_name": d.name,
                 "description": d.description, "grant": "owner"}
                for d in self._datapacks.values()]

    def datapack_describe(self, datapack_id: str | None = None) -> dict:
        dp = self._get(datapack_id)
        return {
            "datapack_id": dp.datapack_id, "datapack_name": dp.name,
            "memory_count": len(dp.memories),
            "knowledge_chunk_count": len(dp.chunks),
            "conversation_count": len({c.conversation_id for c in dp.conversations}),
        }

    def _get(self, datapack_id: str | None) -> Datapack:
        dp_id = datapack_id or self._default_id
        if dp_id is None or dp_id not in self._datapacks:
            raise KeyError("datapack_access_denied")
        return self._datapacks[dp_id]

    # ---- knowledge base -------------------------------------------------
    def knowledgebase_upload_text(self, datapack_id: str | None, document_id: str,
                                  text: str, metadata: dict | None = None,
                                  chunk_chars: int = 700) -> dict:
        """Adapter equivalent of knowledgebase_upload_file for text content."""
        dp = self._get(datapack_id)
        metadata = dict(metadata or {})
        content_hash = hashlib.sha256(text.encode()).hexdigest()
        if any(c.metadata.get("content_hash") == content_hash and
               c.document_id == document_id for c in dp.chunks):
            return {"datapack_id": dp.datapack_id, "already_uploaded": True,
                    "document_id": document_id}
        chunks = []
        for i in range(0, max(len(text), 1), chunk_chars):
            piece = text[i:i + chunk_chars].strip()
            if not piece:
                continue
            chunk = Chunk(
                chunk_id=f"kb_{uuid.uuid4().hex[:10]}",
                document_id=document_id,
                text=piece,
                metadata={**metadata, "content_hash": content_hash,
                          "chunk_index": len(chunks)},
            )
            dp.chunks.append(chunk)
            chunks.append(chunk)
        if metadata.get("supersedes"):
            dp.superseded_document_ids.add(metadata["supersedes"])
        return {"datapack_id": dp.datapack_id, "already_uploaded": False,
                "document_id": document_id, "chunks": len(chunks)}

    def mark_superseded(self, datapack_id: str | None, document_id: str) -> None:
        self._get(datapack_id).superseded_document_ids.add(document_id)

    def knowledgebase_search(self, query: str, datapack_id: str | None = None,
                             limit: int = 5,
                             include_superseded: bool = False) -> dict:
        dp = self._get(datapack_id)
        scored = []
        for c in dp.chunks:
            if (not include_superseded
                    and c.document_id in dp.superseded_document_ids):
                continue
            s = overlap_score(query, c.text)
            if s > 0:
                scored.append((s, c))
        scored.sort(key=lambda x: -x[0])
        results = [{
            "id": c.chunk_id, "chunk_text": c.text, "document_id": c.document_id,
            "metadata_filters": {k: v for k, v in c.metadata.items()
                                 if k in ("source", "revision", "doc_id")},
            "raw_similarity_score": round(s, 4),
        } for s, c in scored[:limit]]
        return {"results": results, "count": len(results)}

    # ---- memory ----------------------------------------------------------
    def memory_add(self, text: str, agent_id: str = "agent",
                   datapack_id: str | None = None,
                   status: str = "proposed") -> dict:
        dp = self._get(datapack_id)
        mem = Memory(memory_id=f"mem_{uuid.uuid4().hex[:10]}", text=text,
                     agent_id=agent_id, status=status)
        dp.memories.append(mem)
        return {"memory_id": mem.memory_id, "status": mem.status}

    def set_memory_status(self, memory_id: str, status: str,
                          datapack_id: str | None = None) -> dict:
        dp = self._get(datapack_id)
        for m in dp.memories:
            if m.memory_id == memory_id:
                m.status = status
                return {"memory_id": memory_id, "status": status}
        return {"error": "NOT_FOUND"}

    def memory_search(self, query: str, datapack_id: str | None = None,
                      limit: int = 5, approved_only: bool = True) -> dict:
        dp = self._get(datapack_id)
        scored = []
        for m in dp.memories:
            if approved_only and m.status != "approved":
                continue
            s = overlap_score(query, m.text)
            if s > 0:
                scored.append((s, m))
        scored.sort(key=lambda x: -x[0])
        return {"results": [{
            "memory_id": m.memory_id, "text": m.text, "agent_id": m.agent_id,
            "status": m.status, "raw_similarity_score": round(s, 4),
        } for s, m in scored[:limit]]}

    # ---- conversations ----------------------------------------------------
    def conversation_add_turn(self, conversation_id: str, agent_id: str,
                              role: str, text: str,
                              datapack_id: str | None = None) -> dict:
        dp = self._get(datapack_id)
        dp.conversations.append(ConversationTurn(conversation_id, agent_id,
                                                 role, text))
        return {"conversation_id": conversation_id, "turns":
                sum(1 for c in dp.conversations
                    if c.conversation_id == conversation_id)}

    def conversation_search(self, query: str, datapack_id: str | None = None,
                            limit: int = 5) -> dict:
        dp = self._get(datapack_id)
        scored = []
        for turn in dp.conversations:
            s = overlap_score(query, turn.text)
            if s > 0:
                scored.append((s, turn))
        scored.sort(key=lambda x: -x[0])
        hits = [{"conversation_id": t.conversation_id, "agent_id": t.agent_id,
                 "role": t.role, "text": t.text,
                 "raw_similarity_score": round(s, 4)}
                for s, t in scored[:limit]]
        return {"hits": hits, "thread": [h["conversation_id"] for h in hits]}

    # ---- context_search ----------------------------------------------------
    def context_search(self, query: str, datapack_id: str | None = None,
                       limit: int = 5) -> dict:
        """Mirror of the documented context_search return shape."""
        dp = self._get(datapack_id)
        kb = self.knowledgebase_search(query, dp.datapack_id, limit)
        mem = self.memory_search(query, dp.datapack_id, limit)
        conv = self.conversation_search(query, dp.datapack_id, limit)
        sent_chars = sum(len(r["chunk_text"]) for r in kb["results"]) + \
            sum(len(r["text"]) for r in mem["results"]) + \
            sum(len(h["text"]) for h in conv["hits"])
        total_chars = sum(len(c.text) for c in dp.chunks) + \
            sum(len(m.text) for m in dp.memories if m.status == "approved") + \
            sum(len(c.text) for c in dp.conversations)
        tokens_sent = math.ceil(sent_chars / 4)
        tokens_if_raw = math.ceil(total_chars / 4)
        return {
            "results": {
                "knowledge_base": kb["results"],
                "memory": mem["results"],
                "conversation": {"hits": conv["hits"], "thread": conv["thread"]},
            },
            "token_savings": {
                "tokens_sent": tokens_sent,
                "tokens_if_raw": tokens_if_raw,
                "tokens_saved": max(tokens_if_raw - tokens_sent, 0),
                "saved_pct": (round(100.0 * (tokens_if_raw - tokens_sent)
                                    / tokens_if_raw, 1)
                              if tokens_if_raw else 0.0),
            },
        }
