"""Datapack connector: ingest a document corpus into a Meko datapack.

Reads markdown files with a small front-matter block (doc_id, logical_id,
revision, supersedes, source), chunks them through the adapter's
knowledgebase upload, and marks superseded revisions so context_search
serves only the current revision by default. This is the abstraction layer
a customer engagement would point at files, a wiki export, or an API.
"""

from __future__ import annotations

import os
import re

from meko_adapter import MekoAdapter


def parse_front_matter(text: str) -> tuple[dict, str]:
    if not text.startswith("---"):
        return {}, text
    end = text.find("\n---", 3)
    if end == -1:
        return {}, text
    block = text[3:end]
    body = text[end + 4:].lstrip("\n")
    meta = {}
    for line in block.splitlines():
        m = re.match(r"^([a-z_]+):\s*(.+)$", line.strip())
        if m:
            meta[m.group(1)] = m.group(2).strip()
    if "revision" in meta:
        meta["revision"] = int(meta["revision"])
    return meta, body


def ingest_corpus(adapter: MekoAdapter, datapack_id: str, corpus_dir: str) -> dict:
    """Ingest every .md file in corpus_dir. Returns an ingest manifest."""
    manifest = {"documents": [], "superseded": []}
    pending_supersede = []
    for name in sorted(os.listdir(corpus_dir)):
        if not name.endswith(".md"):
            continue
        with open(os.path.join(corpus_dir, name), encoding="utf-8") as fh:
            raw = fh.read()
        meta, body = parse_front_matter(raw)
        doc_id = meta.get("doc_id", name[:-3])
        result = adapter.knowledgebase_upload_text(
            datapack_id, doc_id, body,
            metadata={"source": meta.get("source", "file"),
                      "revision": meta.get("revision", 1),
                      "doc_id": doc_id,
                      "logical_id": meta.get("logical_id", doc_id)})
        manifest["documents"].append({
            "file": name, "doc_id": doc_id,
            "revision": meta.get("revision", 1),
            "chunks": result.get("chunks", 0),
            "already_uploaded": result.get("already_uploaded", False),
        })
        if meta.get("supersedes"):
            pending_supersede.append(meta["supersedes"])
    for old_id in pending_supersede:
        adapter.mark_superseded(datapack_id, old_id)
        manifest["superseded"].append(old_id)
    manifest["total_documents"] = len(manifest["documents"])
    manifest["total_chunks"] = sum(d["chunks"] for d in manifest["documents"])
    return manifest
