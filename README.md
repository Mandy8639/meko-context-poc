# Meko Context POC

A customer-style proof of concept for Yugabyte's Meko, the shared memory and
knowledge layer for AI agents. It is shaped like the engagements an Applied
AI Engineer runs: connect a customer's corpus into one datapack, put an
agent on top of it that answers only from shared context, govern what the
agent learns, and measure the result in numbers.

Demo (frozen data, no server needed): https://mandy8639.github.io/meko-context-poc/

## What is in the box

1. **Datapack connector** (`src/connector.py`): ingests a synthetic support
   corpus (7 documents: runbooks, policies, guides) into one datapack, with
   revision handling. A superseded runbook revision is stored but never
   served; retrieval returns the current revision only.
2. **LangGraph agent** (`src/agent.py`): a support agent whose only source
   of facts is `context_search` on the datapack. Answers are extractive,
   carry citations to the datapack source (document, memory, or
   conversation), and the agent refuses when nothing in the context
   supports an answer.
3. **Token and cost harness** (`src/harness.py`): the same frozen question
   set answered two ways, full context in the prompt vs Meko-style
   retrieval, with tokens counted by tiktoken and both arms using the same
   answering method.
4. **Quality eval** (`eval/cases.json`, `src/eval_runner.py`): 10 frozen
   cases scored mechanically, including a planted unsupported-fact question
   that must be refused and a superseded-document case.
5. **Promotion gate** (`src/gate.py`): agent-proposed learnings stay
   invisible to other agents until a human approves them. A deterministic
   contradiction screen holds any proposal that conflicts with the approved
   knowledge base; a held memory cannot be approved through the normal
   path. The frozen set includes a poisoned memory that must be held.
6. **Recipe and playbook** (`PLAYBOOK.md`): the engagement recipe this POC
   follows, written so a second engineer can rerun it.

## Measured results (this POC's own numbers, frozen set)

Against the local adapter:

- Eval: 10 of 10 frozen cases pass, including 0 false allows on the planted
  unsupported-fact question and the poisoned-memory hold.
- Tests: 8 pytest tests, all passing.
- Harness, 8 frozen questions: full context sent 3,744 input tokens total
  (468 per question); retrieval sent 1,230 total. That is 2,514 tokens
  saved, 67.1 percent, on this small synthetic corpus. Both arms answered
  8 of 8 questions correctly. At the labelled reference rate of $5.00 per
  1M input tokens, the two arms cost $0.01872 and $0.00615 for the set.
  The reference rate is a comparison device, not a vendor quote.

Against the real Meko server (version 1.20261215.0, local, Dec 24, 2026;
`scripts/run_real_meko.py`, full detail in
`results/real-meko-eval-results.json` and
`results/real-meko-harness-results.json`):

- Eval: 10 of 10 frozen cases pass on the real server too, including the
  superseded-document case, the cross-agent shared-context case, the
  planted unsupported-fact refusal, and both gate procedures.
- Harness, same 8 frozen questions: full context sent 3,848 input tokens
  total (481 per question); retrieval through the real `context_search`
  sent 632 total. That is 3,216 tokens saved, 83.6 percent. Both arms
  answered 8 of 8 correctly. At the same reference rate the two arms cost
  $0.01924 and $0.00316 for the set. The full-context figure differs from
  the adapter run because the real transport counts whole document bodies
  where the adapter counts its 700-character chunks; the retrieval figure
  is what the real hybrid search actually returned.
- These numbers are deliberately not Yugabyte's published figures. Their
  internal datapacks and the LoCoMo benchmark are theirs; this repo
  reports only what it measured itself, with denominators shown.

## Real Meko vs the local adapter (read this before judging)

The POC was built against Meko's documented API surface, and it now runs
against both backends. `src/meko_adapter.py` implements the documented MCP
tool surface in-process (`datapack_create`, `knowledgebase_upload`,
`knowledgebase_search`, `memory_add`, `memory_search`, `context_search`
with the documented return shape, including `token_savings`).
`src/meko_real.py` is the same interface over the real Meko server: the
prebuilt binary from mekodata.ai (installed with the vendor installer,
checksum verified, inspected before it ran), serving MCP at
`127.0.0.1:7777/mcp`. The swap was a transport change, as designed: the
connector, agent, gate, eval, and harness call only this surface in both
runs. The real-server run is `scripts/run_real_meko.py`.

Differences the real run exposed, stated plainly:

- Real search is hybrid (vector plus full-text with a reranker) over
  YugabyteDB; the adapter's is lexical overlap. Rankings differ, and on
  this corpus the real search returned tighter context (632 retrieval
  tokens vs the adapter's 1,230 across the same 8 questions).
- Real Meko has no proposed or held memory state: an added memory is
  searchable, and `memory_promote` is what moves it into the shared
  knowledge base. The gate therefore holds proposals outside Meko in
  the real transport: nothing is sent to Meko until a human approves,
  and approval is the moment `memory_add` plus `memory_promote` run.
  A held proposal never reaches Meko at all.
- Real Meko has no supersede concept. The real transport records
  superseded document ids and filters those documents out of search
  results client-side; the superseded-document case passes that way.
- Smaller shape differences: most tools require a `conversation_id`;
  `datapack_create` takes no description; knowledge uploads are
  file-based and index asynchronously (the transport polls search
  until a document's chunks appear; `knowledgebase_document_status`
  answered NOT_FOUND for the key the upload returned while the document
  indexed fine); `conversation_add_message` takes an input/output pair
  per call; conversation hits carry their text in a `content` field;
  and the real `token_savings` shape differs from the documented one.
  Each is bridged in `meko_real.py` and listed in its docstring.

## What this POC does not claim

- No Go code. The build is Python only.
- No LlamaIndex or CrewAI. The agent framework used is LangGraph, plus the
  MCP-shaped context surface.
- No cloud production claims. Everything runs locally; no AWS, Azure, or
  GCP service is used or implied.
- No data lake or Snowflake connector. The connector reads local files;
  pointing it at a lake is named future work, not a feature.
- No YugabyteDB internals work. The POC uses the context layer's public
  surface, which is how customers meet Meko; it says nothing about YSQL
  tuning or database operations.
- No real customer history. The customer, corpus, and conversations are
  synthetic. The POC proves the engagement motion, not a deployment record.

## Run it

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
PYTHONPATH=src .venv/bin/python -m pytest tests/ -q
.venv/bin/python scripts/run_all.py   # eval + harness + demo snapshot
```

`scripts/run_all.py` writes `results/eval-results.json`,
`results/harness-results.json`, and the frozen snapshot the demo page
renders at `docs/data/snapshot.json` (the demo renders the adapter run).

To run the same eval and harness against a real local Meko server
(installed from mekodata.ai, running on 127.0.0.1:7777):

```sh
.venv/bin/python scripts/run_real_meko.py
```

That writes `results/real-meko-eval-results.json` and
`results/real-meko-harness-results.json`. It deletes and recreates the
`acme-support-context` datapack on that server, so the run starts empty.

## Layout

- `src/meko_adapter.py` - local stand-in for the documented Meko surface
- `src/meko_real.py` - the same surface over the real Meko MCP endpoint
- `src/connector.py` - corpus ingest with revision handling
- `src/agent.py` - LangGraph agent, context_search only, cited answers
- `src/gate.py` - human-approval promotion gate with contradiction screen
- `src/harness.py` - full-context vs retrieval token and cost measurement
- `src/eval_runner.py` - frozen eval runner
- `eval/cases.json` - the frozen case set (frozen Dec 24, 2026)
- `data/corpus/` - the synthetic customer corpus, revisions included
- `docs/` - the static demo (GitHub Pages)
- `PLAYBOOK.md` - the engagement recipe
