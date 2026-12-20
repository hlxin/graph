# GRAPH

GRAPH (Graph Runtime for Analysis, Provenance, Hypotheses) is a small Python library: exact graph operations with
witnesses, for scientific applications (SCALE first). Start with `README.md` and `docs/DESIGN.md`, then
`docs/API_CONTRACT.md`; `docs/VALIDATION.md` says how answers are checked.

## Commands

```bash
python3 -m pytest                                    # runtime tests (needs pytest; networkx, jsonschema, numpy too)
PYTHONPATH=src python3 examples/synthetic_revision/run.py --check
python3 benchmarks/bench.py --sizes small,medium     # raw results go to benchmarks/runs/ (ignored)
python3 benchmarks/revalidation.py --nodes 10000 --edges 50000   # revalidation against recomputation
python3 benchmarks/methanol-synthesis-pre1966/run.py --check           # the standard benchmark: methanol synthesis pre-1966, every answer checked
PYTHONPATH=src python3 -m graph_runtime call graph_status         # the tools: call, tools, mcp, conformance
PYTHONDONTWRITEBYTECODE=1 "$SCALE_REPO"/.venv/bin/python -m pytest integrations/scale -p no:cacheprovider   # SCALE parity
```

`$SCALE_REPO` is a local checkout of SCALE (`github.com/trace-ai-org/scale`). Checkouts of other applications, and
the commands that use them, are machine-specific: they go in `CLAUDE.local.md`, which is not committed.

## Layout

- `src/graph_runtime/`: the runtime. `projection` (immutable views, hierarchies, identity), `request`
  (normalization), `engine` (the operations, limits), `result` (the result contract), `verify` (independent
  witness, closure and certificate checks), `revalidate` (cached results on edited projections), `hypotheses`
  (candidates), `schemas/` (the JSON Schema), `conformance/` (hand-written backend cases), `tools` / `mcp` / `cli`
  (the JSON tool surface, its MCP server and command line), `retrieval` (optional text search, needs numpy).
- `tests/`: `oracle.py` holds the independent oracles and the random graph generator.
- `integrations/`: the application adapters (application-owned, staged here, one folder each) and their parity
  tests. `integrations/consumer` holds no adapter: it runs the tests of an application that keeps its own against
  this tree, named by `GRAPH_CONSUMER_REPO` and `GRAPH_CONSUMER_TESTS` (machine-specific: `CLAUDE.local.md`).

## Invariants

- The runtime is standard library only and never imports an application's vocabulary (SCALE or any
  other). Application knowledge lives in that application's adapter. The one exception to standard library
  only is `retrieval`, which imports numpy inside its functions; nothing else imports `retrieval`.
- Exact only. An interrupted result never certifies a negative: `found: false`, `complete: true` and
  `reachable(x) is False` happen only when the search finished.
- Answers name original IDs. Parallel edges stay distinct. Order is canonical (ascending IDs), so the same
  projection and request give the same `result_id`; only `timing` is left out of it.
- A projection is immutable, and its identity covers its records, vocabularies and bindings. Consumer records are
  only read, never changed.
- Hypothesis candidates never enter a projection. Their `epistemic_status` is always `unverified`, and their history
  is append-only.

## Changing the contract

Change the code, `docs/API_CONTRACT.md` and `src/graph_runtime/schemas/graph-runtime-v0.schema.json` together.
Add conformance cases to `src/graph_runtime/conformance/cases.json` with expectations worked out by hand, never
copied from the engine's output. Raise `CONTRACT` in `projection.py` when a consumer could notice the change.

## Repository

`hlxin/graph` on GitHub. Commit or push only when asked. Application checkouts (`$SCALE_REPO` and the others) are
read-only from here: run their code only with `PYTHONDONTWRITEBYTECODE=1` and `-p no:cacheprovider`, and never write
into them. A change to SCALE goes through SCALE's own process (`$SCALE_REPO/AGENTS.md`).
