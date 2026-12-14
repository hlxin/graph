# The methanol synthesis pre-1966 benchmark

GRAPH's standard benchmark graph is SCALE's knowledge graph of the methanol-synthesis literature published before
1966 (`graphs/methanol-synthesis-pre1966` in [SCALE](https://github.com/trace-ai-org/scale)): 105 sources, 4,866
records, 16,584 links, 27 record labels and 45 link types in use. It is real curated research data, so its skew,
hubs and correlations are the ones GRAPH meets in use, which uniform random graphs do not show.

```bash
python3 benchmarks/methanol-synthesis-pre1966/run.py --check        # every workload once, every answer checked (about a minute)
python3 benchmarks/methanol-synthesis-pre1966/run.py                # timed: best of 3, on the graph and on 4 disjoint copies of it
python3 benchmarks/methanol-synthesis-pre1966/run.py --only patterns,paths --copies 1,4,16
```

It needs only GRAPH and NetworkX (for the oracles). Results go to `benchmarks/runs/methanol-synthesis-pre1966-<time>.json` (ignored); a
run exits 1 if any answer disagrees with its oracle.

## The snapshot

`data/methanol-synthesis-pre1966.json.gz` holds the graph's structure in GRAPH's terms: record IDs and labels, link
IDs, ends and types, the schema's label and link-type hierarchies (passed to `Projection.build` as `type_parents` and
`relation_parents`) and its vocabularies, and a few categorical fields (a source's year, a claim's kind and status, a
species' formula, a catalyst's family). It holds no name, statement, quote or measured value. The graph is SCALE
contributors' research data under CC-BY-4.0, not the repository's MIT licence ([data/NOTICE.md](data/NOTICE.md)).

`export.py` makes it from a SCALE checkout, with SCALE's environment (SCALE is only read):

```bash
SCALE_REPO=$SCALE_REPO PYTHONDONTWRITEBYTECODE=1 $SCALE_REPO/.venv/bin/python benchmarks/methanol-synthesis-pre1966/export.py
```

SCALE hands a plan's leading steps to GRAPH unless `SCALE_QUERY_ENGINE=scale`; the export sets it and refuses any
call SCALE makes into GRAPH while it computes the expected answers, so the oracle is SCALE's own evaluator. It also
refuses SCALE code imported from outside `SCALE_REPO`, and records the SCALE commit, every uncommitted path in that
checkout, and the evaluator's module.

`methanol-synthesis-pre1966.lock.json` pins the structure's digest, the whole snapshot's (its origin, licence and
attribution included), the expected answers', the SCALE commit and document digest they came from, and the counts.
`run.py` refuses inputs that do not match the lock or each other; with `--repin` it runs, and its report gives the
digests it computed and what did not match. Re-export, and commit the new lock, when SCALE's graph changes.

## Workloads and their oracles

Every answer is checked against an oracle that shares no code with GRAPH's engine. On one copy every answer also
goes through GRAPH's independent verifier (`verify_result`), which checks each row's links, each witness and each
certificate against the records; on more copies, every `patterns` and `lineage` answer, and an evenly spaced sample
of `--verify` answers (25) of each other kind. The report gives how many it checked. `tests/test_methanol_benchmark.py`
gives every check corrupted answers it must refuse.

| workload | the question | requests | oracle |
|---|---|---|---|
| `patterns` | the graph's own queries and use cases (value filters left to SCALE), and every one- and two-step chain over the link types it uses: rows, the rows as a table (rebuilt and compared row by row), the count | 1,722 plans | SCALE's query engine: row count and the sha256 of the rows in order, recorded by `export.py`; the verifier for each link's position, ends and relation |
| `lineage` | for every claim, the sources of the tests and analyses that support or conclude it (regular paths) | 4 × 1,409 | set joins in plain Python, the expression's fixed length, and the verifier for the witnesses |
| `impact` | for every source, every record that depends on it through any link, at its least depth (the source too, when a cycle leads back to it) | 105 | NetworkX breadth-first distances, and the verifier's closure check |
| `support` | for every source, what loses all its support when it is retracted (least fixpoint), certified | 105 | the fixpoint's closed form (a search back from the grounds), and the verifier |
| `paths` | a fewest-hop connection between two catalysts through components, reactions, samples and claims, asked as a regular path and as a unit-cost shortest path, certified | 2 × 300 pairs | NetworkX shortest path lengths, and the verifier |
| `structure` | weak and strong components (compared node for node) and biconnectivity of the whole graph, certified | 3 | NetworkX, and the verifier |

Four of the graph's 12 plans (q2, q3, q5 and uc3b) bind value entries or search text and are not pattern requests;
`expected.json` lists them as skipped.

`--copies k` runs every workload on k disjoint copies (IDs prefixed `i~`, so each copy's rows come in the graph's
order): the same base questions on a graph k times larger, question i about copy i mod k, so per-request times compare
across copy counts. Pattern answers are k times larger and checked copy by copy against SCALE's rows. `paths` adds 50
pairs with ends in different copies (kinds `regular apart`, `shortest apart`): negatives by construction, timed and
counted apart. Copies scale indexing, allocation and output, not path depth or structural difficulty.

Each request runs `--repeat` times (3) on one projection; the report gives the first and the best time of each,
checks that every repetition gave the same `result_id`, and records the verifier's index build apart from its
checks, the source tree that ran (commit and uncommitted changes), and a digest of every workload's requests.

## What it has found

- A regular path that is a starred alternation of many relations, such as `(A|^A|B|^B|…)*` over the 100 link types
  outside curation (200 steps), took about 460 ms before any search: binding the automaton tested every (state, move, relation) triple. Filing each
  move under the relations its step matches, and sharing the tables of states with the same moves, brought it to
  about 7 ms with the same answer and certificate.
- Verifying cost 10 to 100 times computing. `verify_result` indexed all the records again for every result (a median
  of 44 to 66 ms for answers computed in 0.5 to 9 ms), and on a complete negative over a long path expression it
  tested every listed product state against every move: up to 17 s for one result on four copies. Certifying the 600
  path answers took 245 s; computing them took 6 s. Now `verify.Records` indexes a graph once for every check, and a
  path certificate reads each node's hops once, matched to the steps that may follow: the slowest check is under 1 s,
  about half of it reading the result's shape, which grows with the certificate.
- The first export's oracle was not independent: SCALE hands a plan's leading steps to GRAPH unless
  `SCALE_QUERY_ENGINE=scale`, so the expected rows were GRAPH's own. Exported again with SCALE's evaluator forced and
  every call into GRAPH refused, all 1,722 answers are the same.
- Some checks accepted wrong answers: a table was checked by its count, the row digest could not see which step a
  link belongs to, rows on copies were only counted, and lineage compared only the sources reached. Each check now
  compares contents, and `tests/test_methanol_benchmark.py` feeds every one corrupted answers.

## What it does not yet test

Most of it is breadth, not depth: 1,714 of the 1,722 plans are generated one- and two-step chains and one has an
optional step; a lineage answer holds at most one source (most claims have none); impact and support start from one
source each. Branching and cyclic patterns, recursive rules, support that needs all of its premises, and edits
followed by revalidation are the next workloads.
