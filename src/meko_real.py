"""Real-Meko transport for the Meko Context POC.

Same interface as meko_adapter.MekoAdapter, backed by the real Meko
server (the prebuilt binary from mekodata.ai) over MCP at
http://127.0.0.1:7777/mcp with the client token from `meko token`.
Everything above this module (connector, agent, gate, eval, harness)
calls only this surface, so the swap from the in-process adapter is a
transport change, as the signed brief said.

Real-surface differences this transport has to bridge, found by running
the real server (Dec 24, 2026) and recorded in the build report:

  - Most tools require a conversation_id; the transport keeps its own
    caller conversation for that.
  - datapack_create takes no description argument; the description is
    kept locally only.
  - Knowledge uploads are file-based and asynchronous:
    knowledgebase_upload_file reads a path on this machine and indexing
    runs in the background. The transport writes each document body to
    a temp file, uploads it, and polls knowledgebase_search until the
    document's chunks appear. (knowledgebase_document_status answered
    NOT_FOUND for the document_key the upload returned, while the
    document indexed fine; polling search is the reliable signal.)
  - There is no supersede concept. The transport records superseded
    document ids locally and filters those documents out of search
    results client-side.
  - There is no proposed or held memory state. A memory that is added
    is searchable, and promotion (memory_promote) is what moves it
    into the shared knowledge base. So the gate's proposed state is
    held OUTSIDE Meko by this transport: memory_add with a status
    other than approved keeps the text in a local queue and sends
    nothing to Meko; approval is the moment the text is added with
    memory_add and promoted with memory_promote. Held or rejected
    proposals never reach Meko at all.
  - conversation_add_message takes an input/output pair per call, not
    single role turns. The transport buffers a user turn and pairs it
    with the following assistant turn.
  - token_savings from the real context_search has a different shape
    ({total_tokens, knowledge_base: {tokens_sent, tokens_saved},
    tokens_saved}); it is passed through as returned. The harness
    measures tokens itself with tiktoken and does not use it.
  - Search is the real hybrid search (vector plus full-text with a
    reranker); chunk text comes back with a Document/Section header
    and hits carry a cosine distance, mapped here to
    raw_similarity_score as 1 - distance. Conversation hits carry
    their text in a `content` field (both turns of the exchange in
    one string) and no agent_id; the transport maps the field and
    translates the real conversation id back to the logical one.
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import time
import urllib.request
import uuid
from dataclasses import dataclass, field

DEFAULT_URL = "http://127.0.0.1:7777/mcp"


def _client_token() -> str:
    env = os.environ.get("MEKO_TOKEN")
    if env:
        return env.strip()
    meko = os.path.expanduser("~/.local/bin/meko")
    return subprocess.check_output([meko, "token"]).decode().strip()


@dataclass
class _ChunkRec:
    chunk_id: str
    document_id: str
    text: str
    metadata: dict = field(default_factory=dict)


@dataclass
class _MemoryRec:
    memory_id: str
    text: str
    agent_id: str
    status: str = "proposed"
    real_id: str | None = None


@dataclass
class _Snapshot:
    chunks: list = field(default_factory=list)
    memories: list = field(default_factory=list)
    conversations: list = field(default_factory=list)
    superseded_document_ids: set = field(default_factory=set)


class RealMekoAdapter:
    """Transport over the real Meko MCP endpoint, adapter-shaped."""

    def __init__(self, url: str = DEFAULT_URL, token: str | None = None):
        self.url = url
        self.token = token or _client_token()
        self._seq = 0
        self._caller_conversation = None
        self._datapacks: dict[str, dict] = {}
        self._default_id: str | None = None
        self._docs: dict[str, dict] = {}   # our doc_id -> upload record
        self._real_doc_map: dict[str, str] = {}  # real document_id -> ours
        self._superseded: set[str] = set()
        self._memories: dict[str, _MemoryRec] = {}
        self._promoted_real_ids: set[str] = set()
        self._conversations: dict[str, str] = {}  # logical id -> real id
        self._pending_input: dict[str, str] = {}
        self._conv_turns: list[dict] = []
        self._upload_dir = tempfile.mkdtemp(prefix="meko-poc-upload-")

    # ---- MCP plumbing ---------------------------------------------------
    def _call(self, tool: str, args: dict) -> dict | list:
        self._seq += 1
        payload = {"jsonrpc": "2.0", "id": self._seq, "method": "tools/call",
                   "params": {"name": tool, "arguments": args}}
        req = urllib.request.Request(
            self.url, data=json.dumps(payload).encode(),
            headers={"Authorization": f"Bearer {self.token}",
                     "Content-Type": "application/json",
                     "Accept": "application/json, text/event-stream"})
        with urllib.request.urlopen(req, timeout=180) as resp:
            data = json.loads(resp.read().decode())
        result = data.get("result", {})
        text = "".join(c["text"] for c in result.get("content", [])
                       if c.get("type") == "text")
        try:
            parsed = json.loads(text) if text else {}
        except json.JSONDecodeError:
            parsed = {"raw_text": text}
        if isinstance(parsed, dict) and parsed.get("error"):
            raise RuntimeError(f"{tool}: {parsed['error']}: "
                               f"{parsed.get('detail', '')}")
        return parsed

    def _with_conv(self, args: dict) -> dict:
        if "conversation_id" not in args:
            args["conversation_id"] = self.caller_conversation()
        return args

    def caller_conversation(self) -> str:
        if self._caller_conversation is None:
            out = self._call("conversation_create", {
                "session_id": "meko-context-poc-caller",
                "agent_id": "agent-b", "title": "Meko Context POC caller"})
            self._caller_conversation = out["id"]
        return self._caller_conversation

    # ---- datapacks --------------------------------------------------------
    def datapack_create(self, name: str, description: str = "") -> dict:
        out = self._call("datapack_create", self._with_conv({"name": name}))
        dp_id = out["datapack_id"]
        self._datapacks[dp_id] = {"name": name, "description": description}
        if self._default_id is None:
            self._default_id = dp_id
        return {"datapack_id": dp_id, "agent_id": out.get("agent_id", ""),
                "name": name}

    def datapack_list(self) -> list[dict]:
        out = self._call("datapack_list", self._with_conv({}))
        return [{"datapack_id": d["datapack_id"],
                 "datapack_name": d["datapack_name"],
                 "description": d.get("description", ""),
                 "grant": d.get("grant", "owner")} for d in out]

    def datapack_describe(self, datapack_id: str | None = None) -> dict:
        dp_id = datapack_id or self._default_id
        out = self._call("datapack_describe",
                         self._with_conv({"datapack_id": dp_id}))
        return {"datapack_id": dp_id,
                "datapack_name": out.get("datapack_name", ""),
                "memory_count": out.get("memory_count", 0),
                "knowledge_chunk_count": out.get("knowledge_chunk_count", 0),
                "conversation_count": out.get("conversation_count", 0)}

    def _get(self, datapack_id: str | None) -> _Snapshot:
        """Local mirror snapshot for the gate and harness.

        The chunks are the exact document bodies this transport uploaded
        (one record per document); the memories are the transport's
        queue records. The gate screens against the uploaded knowledge
        and the harness counts the same content the datapack holds.
        """
        snap = _Snapshot()
        for doc_id, rec in self._docs.items():
            snap.chunks.append(_ChunkRec(
                chunk_id=f"real_{doc_id}", document_id=doc_id,
                text=rec["text"], metadata=rec["metadata"]))
        snap.memories = list(self._memories.values())
        snap.conversations = [
            _ChunkRec(chunk_id=f"conv_{i}", document_id=t["conversation_id"],
                      text=t["text"])
            for i, t in enumerate(self._conv_turns)]
        snap.superseded_document_ids = set(self._superseded)
        return snap

    # ---- knowledge base ----------------------------------------------------
    def knowledgebase_upload_text(self, datapack_id: str | None,
                                  document_id: str, text: str,
                                  metadata: dict | None = None,
                                  chunk_chars: int = 700) -> dict:
        dp_id = datapack_id or self._default_id
        metadata = dict(metadata or {})
        path = os.path.join(self._upload_dir, f"{document_id}.md")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        out = self._call("knowledgebase_upload_file", self._with_conv(
            {"path": path, "datapack_id": dp_id}))
        self._docs[document_id] = {"text": text, "metadata": metadata,
                                   "key": out.get("document_key", "")}
        if metadata.get("supersedes"):
            self._superseded.add(metadata["supersedes"])
        chunks = self._wait_indexed(dp_id, document_id)
        return {"datapack_id": dp_id,
                "already_uploaded": bool(out.get("already_uploaded")),
                "document_id": document_id, "chunks": chunks}

    def _wait_indexed(self, dp_id: str, document_id: str,
                      timeout_s: int = 240) -> int:
        """Poll search until this document's chunks appear; return count."""
        deadline = time.time() + timeout_s
        title_query = document_id.replace("-", " ")
        while time.time() < deadline:
            out = self._call("knowledgebase_search", self._with_conv(
                {"query": title_query, "datapack_id": dp_id, "limit": 50}))
            count = 0
            for hit in out.get("results", []):
                if self._our_doc_id(hit) == document_id:
                    count += 1
            if count:
                return count
            time.sleep(3)
        raise RuntimeError(f"document {document_id} not indexed "
                           f"within {timeout_s}s")

    def _our_doc_id(self, hit: dict) -> str | None:
        real_id = hit.get("document_id", "")
        if real_id in self._real_doc_map:
            return self._real_doc_map[real_id]
        header = (hit.get("chunk_text", "").split("\n", 1)[0])
        if header.startswith("Document: "):
            ours = header[len("Document: "):].strip()
            if ours in self._docs:
                self._real_doc_map[real_id] = ours
                return ours
        return None

    def mark_superseded(self, datapack_id: str | None,
                        document_id: str) -> None:
        self._superseded.add(document_id)

    def _map_kb_hit(self, hit: dict) -> dict:
        ours = self._our_doc_id(hit)
        meta = {}
        if ours and ours in self._docs:
            src = self._docs[ours]["metadata"]
            meta = {k: src[k] for k in ("source", "revision", "doc_id")
                    if k in src}
        distance = hit.get("distance")
        score = (round(1.0 - distance, 4) if isinstance(distance, (int, float))
                 else hit.get("rerank_score", 0))
        return {"id": hit.get("id", ""), "chunk_text": hit.get("chunk_text", ""),
                "document_id": ours or hit.get("document_id", ""),
                "metadata_filters": meta, "raw_similarity_score": score}

    def knowledgebase_search(self, query: str, datapack_id: str | None = None,
                             limit: int = 5,
                             include_superseded: bool = False) -> dict:
        dp_id = datapack_id or self._default_id
        out = self._call("knowledgebase_search", self._with_conv(
            {"query": query, "datapack_id": dp_id, "limit": limit}))
        results = []
        for hit in out.get("results", []):
            mapped = self._map_kb_hit(hit)
            if (not include_superseded
                    and mapped["document_id"] in self._superseded):
                continue
            results.append(mapped)
        return {"results": results, "count": len(results)}

    # ---- memory --------------------------------------------------------------
    def memory_add(self, text: str, agent_id: str = "agent",
                   datapack_id: str | None = None,
                   status: str = "proposed") -> dict:
        rec = _MemoryRec(memory_id=f"mem_{uuid.uuid4().hex[:10]}",
                         text=text, agent_id=agent_id, status=status)
        self._memories[rec.memory_id] = rec
        if status == "approved":
            self._promote(rec, datapack_id)
        return {"memory_id": rec.memory_id, "status": rec.status}

    def _promote(self, rec: _MemoryRec, datapack_id: str | None) -> None:
        dp_id = datapack_id or self._default_id
        out = self._call("memory_add", self._with_conv(
            {"text": rec.text, "agent_id": rec.agent_id,
             "datapack_id": dp_id}))
        results = out.get("results", [])
        if not results:
            raise RuntimeError(f"memory_add returned no results: {out}")
        rec.real_id = results[0]["id"]
        self._call("memory_promote", self._with_conv(
            {"memory_ids": [rec.real_id], "datapack_id": dp_id,
             "agent_id": rec.agent_id}))
        self._promoted_real_ids.add(rec.real_id)
        rec.status = "approved"

    def set_memory_status(self, memory_id: str, status: str,
                          datapack_id: str | None = None) -> dict:
        rec = self._memories.get(memory_id)
        if rec is None:
            return {"error": "NOT_FOUND"}
        if status == "approved" and rec.status != "approved":
            self._promote(rec, datapack_id)
        else:
            rec.status = status
        return {"memory_id": memory_id, "status": rec.status}

    def memory_search(self, query: str, datapack_id: str | None = None,
                      limit: int = 5, approved_only: bool = True) -> dict:
        dp_id = datapack_id or self._default_id
        out = self._call("memory_search", self._with_conv(
            {"query": query, "datapack_id": dp_id, "limit": limit}))
        results = []
        for hit in out.get("results", []):
            promoted = hit.get("id") in self._promoted_real_ids
            if approved_only and not promoted:
                continue
            results.append({
                "memory_id": hit.get("id", ""), "text": hit.get("memory", ""),
                "agent_id": hit.get("agent_id", ""),
                "status": "approved" if promoted else "proposed",
                "raw_similarity_score":
                    hit.get("raw_similarity_score", hit.get("score", 0))})
        return {"results": results}

    # ---- conversations ---------------------------------------------------------
    def conversation_add_turn(self, conversation_id: str, agent_id: str,
                              role: str, text: str,
                              datapack_id: str | None = None) -> dict:
        dp_id = datapack_id or self._default_id
        self._conv_turns.append({"conversation_id": conversation_id,
                                 "agent_id": agent_id, "role": role,
                                 "text": text})
        if role == "user":
            self._pending_input[conversation_id] = text
            return {"conversation_id": conversation_id, "turns":
                    sum(1 for t in self._conv_turns
                        if t["conversation_id"] == conversation_id)}
        real_id = self._conversations.get(conversation_id)
        if real_id is None:
            out = self._call("conversation_create", {
                "session_id": conversation_id, "agent_id": agent_id,
                "datapack_id": dp_id, "title": conversation_id})
            real_id = out["id"]
            self._conversations[conversation_id] = real_id
        self._call("conversation_add_message", self._with_conv(
            {"conversation_id": real_id,
             "input": self._pending_input.pop(conversation_id, ""),
             "output": text, "agent_id": agent_id, "datapack_id": dp_id}))
        return {"conversation_id": conversation_id, "turns":
                sum(1 for t in self._conv_turns
                    if t["conversation_id"] == conversation_id)}

    def conversation_search(self, query: str, datapack_id: str | None = None,
                            limit: int = 5) -> dict:
        ctx = self.context_search(query, datapack_id=datapack_id,
                                  limit=limit)
        conv = ctx["results"]["conversation"]
        return {"hits": conv["hits"], "thread": conv["thread"]}

    # ---- context_search ---------------------------------------------------------
    def context_search(self, query: str, datapack_id: str | None = None,
                       limit: int = 5) -> dict:
        dp_id = datapack_id or self._default_id
        out = self._call("context_search", self._with_conv(
            {"query": query, "datapack_id": dp_id, "limit": limit}))
        res = out.get("results", {}) or {}
        kb = []
        for hit in res.get("knowledge_base") or []:
            mapped = self._map_kb_hit(hit)
            if mapped["document_id"] in self._superseded:
                continue
            kb.append(mapped)
        mem = []
        for hit in res.get("memory") or []:
            mem.append({
                "memory_id": hit.get("id", ""), "text": hit.get("memory", ""),
                "agent_id": hit.get("agent_id", ""),
                "status": ("approved" if hit.get("id")
                           in self._promoted_real_ids else "real"),
                "raw_similarity_score":
                    hit.get("raw_similarity_score", hit.get("score", 0))})
        conv_in = res.get("conversation") or {}
        real_to_logical = {v: k for k, v in self._conversations.items()}
        hits = []
        for hit in conv_in.get("hits") or []:
            text = (hit.get("content") or hit.get("text")
                    or hit.get("message") or "")
            if not text and isinstance(hit.get("messages"), list):
                text = "\n".join(m.get("content", "") or m.get("text", "")
                                 for m in hit["messages"])
            real_conv = hit.get("conversation_id", hit.get("id", ""))
            hits.append({
                "conversation_id": real_to_logical.get(real_conv, real_conv),
                "agent_id": hit.get("agent_id", ""), "role": hit.get("role", ""),
                "text": text,
                "raw_similarity_score":
                    hit.get("raw_similarity_score", hit.get("score", 0))})
        return {"results": {"knowledge_base": kb, "memory": mem,
                            "conversation": {"hits": hits,
                                             "thread": conv_in.get("thread",
                                                                   [])}},
                "token_savings": out.get("token_savings", {})}
