# Playbook: a Meko last-mile engagement, as run by this POC

The recipe an Applied AI Engineer follows to take Meko from a rough
solution sketch to a working, measured proof of concept in a customer's
systems. Each step names what this POC did and what changes with a real
customer and the real Meko server.

## 1. Discovery (half a day)

- Find where the customer's knowledge actually lives: runbooks, policies,
  support macros, past tickets, chat threads. Note which documents have
  revisions and which revision is current; stale documents are the most
  common cause of confident wrong answers.
- Pick one datapack scope. One topic or project per datapack keeps
  retrieval honest and promotion governable.
- Agree the acceptance questions up front, in writing, with the customer.
  In this POC they are the frozen set in `eval/cases.json`.

POC record: synthetic support corpus, 7 documents, one runbook with a
superseded revision planted on purpose.

## 2. Connect (connector step)

- Ingest with metadata: document id, revision, source, and a supersedes
  pointer for every revised document. The connector in `src/connector.py`
  is the abstraction layer; a real engagement swaps its file reader for
  the customer's wiki, drive, or ticketing API behind the same interface.
- Mark superseded revisions at ingest time. Never delete them; audits and
  evals need them, but search must not serve them.

## 3. Put an agent on the datapack

- The agent retrieves through `context_search` only. No parametric
  answers, no side channels. If the context does not support an answer,
  the agent refuses; a refusal is a finding about the datapack, not a
  failure of tone.
- Answers cite their datapack source (document, memory, or conversation)
  so a human can check them in seconds.
- Seed the shared-context case early: a fact one agent learns in a
  conversation must be reachable by another agent through the datapack.
  If it is not, the integration is wrong, whatever the demo looks like.

## 4. Govern what agents learn

- Agent-proposed learnings are proposals, not facts. They stay invisible
  to other agents until a human approves them.
- Screen every proposal against the approved knowledge base before it
  reaches the human. This POC uses a deterministic contradiction screen
  (`src/gate.py`): a proposal that states a different number than the
  knowledge base for the same measure is held, and a held item cannot be
  approved through the normal path.
- Log every decision. The gate's decision list is the audit trail.

## 5. Measure before you claim

- Freeze the question set before tuning anything. Run it two ways: full
  context in the prompt, and retrieval through the datapack. Count tokens
  with a real tokenizer, show denominators, and keep any case where
  retrieval loses in the report.
- Report quality next to cost: a cheaper prompt that answers worse is not
  a saving. This POC: 8 frozen questions, retrieval sent 1,230 tokens
  against 3,744 for full context (67.1 percent fewer), both arms 8 of 8
  correct, on a small synthetic corpus. Expect the gap to widen with
  corpus size; do not quote this POC's percentage as a product claim.

## 6. Leave something reusable

- The deliverables are the connector, the frozen eval, the gate, and this
  playbook, not the demo. The demo is how the customer sees it; the repo
  is what the next engineer runs.

## Production step (partly done, named honestly)

- Done Dec 24, 2026: the adapter swap. `src/meko_real.py` runs the same
  POC against the real Meko MCP endpoint (the local prebuilt server;
  `meko agent connect` for local agents, or the remote endpoint for
  Meko Cloud), and the frozen eval was rerun unchanged via
  `scripts/run_real_meko.py`: 10 of 10 cases pass on the real server,
  and the harness measured 83.6 percent saved there. One case did move
  during the swap (cross-agent shared context) and was investigated:
  the real conversation hits carry their text in a `content` field the
  first transport mapping did not read. Fixed in the transport, rerun
  green. The differences the swap exposed are listed in the README.
- Point the connector at one real source system, read-only first.
- Move the gate's human approval into the customer's own review channel
  and keep the decision log.
