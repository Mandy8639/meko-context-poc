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

- Eval: 10 of 10 frozen cases pass, including 0 false allows on the planted
  unsupported-fact question and the poisoned-memory hold.
- Tests: 8 pytest tests, all passing.
- Harness, 8 frozen questions: full context sent 3,744 input tokens total
  (468 per question); retrieval sent 1,230 total. That is 2,514 tokens
  saved, 67.1 percent, on this small synthetic corpus. Both arms answered
  8 of 8 questions correctly. At the labelled reference rate of $5.00 per
  1M input tokens, the two arms cost $0.01872 and $0.00615 for the set.
  The reference rate is a comparison device, not a vendor quote.
- These numbers are deliberately not Yugabyte's published figures. Their
  internal datapacks and the LoCoMo benchmark are theirs; this repo
  reports only what it measured itself, with denominators shown.

## Real Meko vs the local adapter (read this before judging)

The POC was built against Meko's documented API surface. The real Meko
server was **not** run in this environment: it ships as a prebuilt binary
installed from mekodata.ai, and executing that third-party install was not
cleared here. Instead, `src/meko_adapter.py` implements the documented MCP
tool surface in-process (`datapack_create`, `knowledgebase_upload`,
`knowledgebase_search`, `memory_add`, `memory_search`, `context_search`
with the documented return shape, including `token_savings`). Differences
from real Meko, stated plainly:

- Storage is in-process, not YugabyteDB.
- Search is lexical overlap, not Meko's hybrid vector and full-text search
  over YugabyteDB. Scores and rankings will differ from the real product.
- Memory promotion is enforced by the adapter plus the gate in this repo;
  real Meko governs promotion in its own product surface.

Swapping the adapter for the real MCP endpoint is a transport change: the
connector, agent, gate, eval, and harness all call the documented surface
and nothing else. That swap is the first step in the playbook's production
section, and it is labelled PARTIAL in the build report until it is done
against the real server.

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
renders at `docs/data/snapshot.json`.

## Layout

- `src/meko_adapter.py` - local stand-in for the documented Meko surface
- `src/connector.py` - corpus ingest with revision handling
- `src/agent.py` - LangGraph agent, context_search only, cited answers
- `src/gate.py` - human-approval promotion gate with contradiction screen
- `src/harness.py` - full-context vs retrieval token and cost measurement
- `src/eval_runner.py` - frozen eval runner
- `eval/cases.json` - the frozen case set (frozen Dec 24, 2026)
- `data/corpus/` - the synthetic customer corpus, revisions included
- `docs/` - the static demo (GitHub Pages)
- `PLAYBOOK.md` - the engagement recipe
