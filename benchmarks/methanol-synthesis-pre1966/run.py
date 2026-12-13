"""GRAPH's standard benchmark: SCALE's methanol synthesis pre-1966 graph (4,866 records, 16,584 links),
every answer checked against an oracle GRAPH shares no code with.

    python3 benchmarks/methanol-synthesis-pre1966/run.py                    # every workload, best of 3, copies 1 and 4
    python3 benchmarks/methanol-synthesis-pre1966/run.py --check            # every workload once, correctness only (for CI)
    python3 benchmarks/methanol-synthesis-pre1966/run.py --only patterns,impact --copies 1,4,16

The graph is the frozen snapshot ``data/methanol-synthesis-pre1966.json.gz`` (``export.py`` makes it from a SCALE
checkout), pinned by ``methanol-synthesis-pre1966.lock.json``. Workloads, each a question the graph's users ask:

- ``patterns``: the graph's own queries and use cases (value filters left to SCALE) and every one- and two-step
  chain over the link types it uses: rows, the same rows as a table, and their count. Oracle: SCALE's query engine
  (row count and the sha256 of the rows, in order), recorded by ``export.py``.
- ``lineage``: for every claim, the sources of the tests, characterizations and analyses that support or conclude
  it (a regular path ``^SUPPORTS/REPORTED_IN`` and its variants). Oracle: set joins in plain Python.
- ``impact``: for every source, every record that depends on it through any link (what a retraction touches), with
  a certificate the independent verifier checks. Oracle: NetworkX ancestors.
- ``support``: for every source, every record that loses all its support when the source is retracted (a record
  stands while one of its supports stands: the tests and analyses that support or conclude it, the sources it is
  reported in), certified. Oracle: the fixpoint's closed form, a search back from the grounds.
- ``paths``: fewest-hop explanations between pairs of catalysts through shared components, reactions and samples
  (curation links left out), certified. Oracle: NetworkX shortest path lengths.
- ``structure``: weak and strong components and biconnectivity of the whole graph, certified. Oracle: NetworkX.

``--copies k`` runs the workloads on k disjoint copies of the graph (IDs suffixed ``~i``), so the same questions
scale with the graph; there the verifier checks the first ``--verify`` results of each workload. Results go to ``benchmarks/runs/methanol-synthesis-pre1966-<time>.json`` (ignored). Numbers compare runs on one
machine; they are not claims about other machines.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import platform
import random
import statistics
import subprocess
import sys
import time
from collections import defaultdict, deque
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "src"))

import graph_runtime  # noqa: E402
from graph_runtime import COMPLETED, Projection, execute, verify_result  # noqa: E402
from graph_runtime.request import _LIMITS  # noqa: E402  (which limits each operation takes)
from graph_runtime.verify import Records  # noqa: E402

GRAPH = "methanol-synthesis-pre1966"
BIG = {"max_results": 10**8, "max_expansions": 10**10}
CURATION = ("REPORTED_IN", "AUTHORED_BY")          # bookkeeping links, left out of explanation paths


# --- the graph ---------------------------------------------------------------------------------------------------

def sha256(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


def load(repin: bool = False) -> tuple[dict, dict]:
    """The snapshot and SCALE's expected answers, checked against the lock."""
    snap = json.load(gzip.open(HERE / "data" / f"{GRAPH}.json.gz"))
    expected = json.load(open(HERE / "data" / "expected.json"))
    lock = json.load(open(HERE / "methanol-synthesis-pre1966.lock.json"))
    graph = {k: snap[k] for k in ("node_types", "relations", "type_parents", "relation_parents", "nodes", "edges")}
    got = {"graph_sha256": sha256(graph), "expected_sha256": sha256(expected)}
    bad = [k for k, v in got.items() if lock[k] != v]
    if bad and not repin:
        sys.exit(f"the snapshot does not match methanol-synthesis-pre1966.lock.json ({', '.join(bad)}): re-export it, or pass --repin")
    if expected["graph_sha256"] != got["graph_sha256"]:
        sys.exit("expected.json was made from another snapshot")
    return snap, expected


def copies(snap: dict, k: int) -> dict:
    """``k`` disjoint copies of the graph, every ID suffixed by its copy (``~i``); one copy keeps the IDs."""
    if k == 1:
        return snap
    out = dict(snap)
    out["nodes"] = [{**n, "id": f"{n['id']}~{i}"} for i in range(k) for n in snap["nodes"]]
    out["edges"] = [{**e, "id": f"{e['id']}~{i}", "source": f"{e['source']}~{i}", "target": f"{e['target']}~{i}"}
                    for i in range(k) for e in snap["edges"]]
    return out


def build(g: dict) -> Projection:
    return Projection.build(
        nodes=[{"id": n["id"], "types": n["types"]} for n in g["nodes"]], edges=g["edges"],
        relations=g["relations"], node_types=g["node_types"],
        type_parents=g["type_parents"], relation_parents=g["relation_parents"],
        bindings={"source": f"{GRAPH} sha256:{sha256({k: g[k] for k in ('nodes', 'edges')})[:16]}",
                  "schema": g.get("origin", {}).get("schema", "scale-catal"), "policy": "public"})


class Index:
    """Plain-Python views of the records that the oracles read: labels (with ancestors), links by relation."""

    def __init__(self, g: dict):
        up = {k: set(v) for k, v in g["type_parents"].items()}
        self.label = {n["id"]: n["types"][0] for n in g["nodes"]}
        self.types = {n["id"]: {n["types"][0]} | up.get(n["types"][0], set()) for n in g["nodes"]}
        self.attrs = {n["id"]: n.get("attrs") or {} for n in g["nodes"]}
        self.edges = g["edges"]
        self.out = defaultdict(lambda: defaultdict(list))   # relation -> source -> [target]
        self.into = defaultdict(lambda: defaultdict(list))  # relation -> target -> [source]
        for e in g["edges"]:
            self.out[e["relation"]][e["source"]].append(e["target"])
            self.into[e["relation"]][e["target"]].append(e["source"])

    def of(self, label: str) -> list[str]:
        return sorted(x for x, t in self.types.items() if label in t)


def timed(fn, repeat: int):
    best, out = float("inf"), None
    for _ in range(repeat):
        start = time.perf_counter()
        out = fn()
        best = min(best, time.perf_counter() - start)
    return best, out


def run_request(p: Projection, req: dict, repeat: int):
    limits = {k: v for k, v in {**BIG, **req.get("limits", {})}.items() if k in _LIMITS[req["operation"]]}
    full = {**req, "projection": p.identity, "limits": limits}
    t, res = timed(lambda: execute(p, full), repeat)
    if res.status != COMPLETED:
        raise AssertionError(f"{req['operation']} did not complete: {res.status} {res.error}")
    return t, res


VERIFY_TIMES: list[float] = []         # the verifier's time on each result it checked, for the workload running
VERIFY_LIMIT: list[int | None] = [None]
_RECORDS: dict = {}                      # id(graph) -> (graph, its Records)  # how many results a workload's verifier checks (None: every one)


def certified(res, g: dict) -> tuple[float, list[str]]:
    """The independent verifier on a result: its time (also kept in VERIFY_TIMES) and the problems it found. Past
    VERIFY_LIMIT results in a workload it checks nothing (it re-indexes the whole graph for each result)."""
    if VERIFY_LIMIT[0] is not None and len(VERIFY_TIMES) >= VERIFY_LIMIT[0]:
        return 0.0, []
    hit = _RECORDS.get(id(g))
    if hit is None or hit[0] is not g:       # the verifier's index of this graph, built once (Records)
        _RECORDS.clear()
        _RECORDS[id(g)] = hit = (g, Records([{"id": n["id"], "types": n["types"]} for n in g["nodes"]], g["edges"],
                                            g["type_parents"], g["relation_parents"]))
    start = time.perf_counter()
    problems = verify_result(res, records=hit[1])
    took = time.perf_counter() - start
    VERIFY_TIMES.append(took)
    return took, problems


# --- workloads ---------------------------------------------------------------------------------------------------
# Each yields (name, request, check), where check(result) returns a list of disagreements with its oracle.

def w_patterns(g, ix, expected, rng, k):
    """SCALE's rows for every plan; on k copies, k times the rows, copy by copy."""
    for plan in expected["plans"]:
        want = plan["oracle"]

        def check(res, want=want, req=plan["request"]):
            rows = [[sorted(r["nodes"].items()), [x for x in r["links"] if x is not None]] for r in res.answer["rows"]]
            if k == 1:
                return [] if (len(rows), sha256(rows)) == (want["rows"], want["sha256"]) else \
                    [f"rows {len(rows)} (sha {sha256(rows)[:8]}), SCALE {want['rows']} (sha {want['sha256'][:8]})"]
            return [] if len(rows) == k * want["rows"] else [f"rows {len(rows)}, SCALE {k} x {want['rows']}"]

        yield f"rows {plan['name']}", {**plan["request"], "answer": "rows"}, check

        def check_count(res, want=want):
            return [] if res.answer["total"] == k * want["rows"] else [f"total {res.answer['total']}, SCALE {k} x {want['rows']}"]

        yield f"count {plan['name']}", {**plan["request"], "answer": "count"}, check_count
        if plan["steps"] <= 2 and plan["kind"] != "generated" or plan["name"].endswith("0"):
            def check_table(res, want=want):
                return [] if res.answer["count"] == k * want["rows"] else [f"table {res.answer['count']}, SCALE {k} x {want['rows']}"]
            yield f"table {plan['name']}", {**plan["request"], "answer": "table"}, check_table


LINEAGE = {
    "supporting sources": "^SUPPORTS/REPORTED_IN[Source]",
    "concluding sources": "^CONCLUDES/REPORTED_IN[Source]",
    "evidence sources": "(^SUPPORTS|^CONCLUDES)/REPORTED_IN[Source]",
    "sample sources": "(^SUPPORTS[CatalyticTest]|^CONCLUDES[CatalyticTest])/USES_CATALYST/REPORTED_IN[Source]",
}


def lineage_oracle(ix, claim, path):
    """The sources at the end of each lineage expression, by set joins over the links."""
    def rev(rel_claim):
        return ix.into[rel_claim[0]][rel_claim[1]]
    if path == LINEAGE["supporting sources"]:
        mids = set(rev(("SUPPORTS", claim)))
    elif path == LINEAGE["concluding sources"]:
        mids = set(rev(("CONCLUDES", claim)))
    elif path == LINEAGE["evidence sources"]:
        mids = set(rev(("SUPPORTS", claim))) | set(rev(("CONCLUDES", claim)))
    else:
        tests = {m for m in set(rev(("SUPPORTS", claim))) | set(rev(("CONCLUDES", claim))) if "CatalyticTest" in ix.types[m]}
        mids = {s for t in tests for s in ix.out["USES_CATALYST"][t]}
    return {s for m in mids for s in ix.out["REPORTED_IN"][m] if "Source" in ix.types[s]}


def w_lineage(g, ix, expected, rng, k):
    claims = ix.of("Claim")
    for name, path in LINEAGE.items():
        for c in claims if k == 1 else rng.sample(claims, 200):
            def check(res, c=c, path=path):
                got = {r["node"] for r in res.answer["reached"]}
                want = lineage_oracle(ix, c, path)
                return [] if got == want else [f"{len(got)} sources, oracle {len(want)}"]
            yield f"{name} {c}", {"operation": "regular_path", "sources": [c], "path": path, "answer": "reached"}, check


def w_impact(g, ix, expected, rng, k):
    """What depends on each source: every record with a path of links to it. No certificate: the verifier checks a
    complete impact answer's closure against the records."""
    import networkx as nx
    dg = nx.MultiDiGraph()
    dg.add_nodes_from(ix.label)
    dg.add_edges_from((e["source"], e["target"]) for e in g["edges"])
    scope = [{"relation": r, "direction": "reverse"} for r in g["relations"]]
    sources = ix.of("Source")
    for s in sources if k == 1 else rng.sample(sources, 40):
        def check(res, s=s):
            got = {r["node"] for r in res.answer["affected"]} - {s}
            want = nx.ancestors(dg, s)
            return ([] if got == want else [f"{len(got)} affected, oracle {len(want)}"]) + certified(res, g)[1]
        yield f"impact {s}", {"operation": "dependency_impact", "changed": [s], "scope": scope}, check


SUPPORT_SCOPE = (("SUPPORTS", "reverse"), ("CONCLUDES", "reverse"), ("REPORTED_IN", "forward"))


def standing(ix, failed: set[str]) -> set[str]:
    """The least fixpoint of the support rules with no ``all_of`` node, by its closed form: a node stands when it has
    not failed and a chain of support hops through nodes that have not failed leads from it to a ground (a node with
    no support). A breadth-first search back from the grounds; nothing here is shared with the engine."""
    supports, dependents = defaultdict(set), defaultdict(set)
    for rel, direction in SUPPORT_SCOPE:
        for a, bs in (ix.out if direction == "forward" else ix.into)[rel].items():
            for b in bs:
                supports[a].add(b)
                dependents[b].add(a)
    stand = {u for u in ix.label if not supports[u] and u not in failed}
    queue = deque(stand)
    while queue:
        b = queue.popleft()
        for a in dependents[b]:
            if a not in stand and a not in failed:
                stand.add(a)
                queue.append(a)
    return stand


def w_support(g, ix, expected, rng, k):
    """What a retraction takes down: with one source failed, every record that stood and no longer does (a record
    stands while one of its supports stands: the records that support or conclude it, the sources it is reported
    in), certified by both fixpoints' ranks."""
    scope = [{"relation": r, "direction": d} for r, d in SUPPORT_SCOPE]
    before = standing(ix, set())
    sources = ix.of("Source")
    for s in sources if k == 1 else rng.sample(sources, 40):
        def check(res, s=s):
            got = {r["node"] for r in res.answer["lost"]}
            want = before - standing(ix, {s}) - {s}     # a failed node is the failure, not a loss
            return ([] if got == want else [f"{len(got)} lost, oracle {len(want)}"]) + certified(res, g)[1]
        yield f"support {s}", {"operation": "support", "failed": [s], "scope": scope, "certificate": True}, check


def w_paths(g, ix, expected, rng, k):
    """How two catalysts are connected: a fewest-hop chain through shared components, reactions, samples and claims
    (curation links left out), asked two ways, each certified: a regular path over every relation in either direction,
    and a shortest path with every hop costing 1."""
    import networkx as nx
    ug = nx.Graph()
    ug.add_nodes_from(ix.label)
    ug.add_edges_from((e["source"], e["target"]) for e in g["edges"] if e["relation"] not in CURATION)
    rels = [r for r in g["relations"] if r not in CURATION]
    scope = [{"relation": r, "direction": d} for r in rels for d in ("forward", "reverse")]
    anything = "(" + "|".join(f"{r}|^{r}" for r in rels) + ")*"
    cats = ix.of("Catalyst")
    for a, b in [tuple(rng.sample(cats, 2)) for _ in range(300 if k == 1 else 100)]:
        want = nx.shortest_path_length(ug, a, b) if nx.has_path(ug, a, b) else None

        def check_regular(res, want=want):
            got = res.answer["witness"]["length"] if res.answer.get("found") else None
            return ([] if got == want else [f"length {got}, oracle {want}"]) + certified(res, g)[1]

        def check_shortest(res, want=want):
            got = res.answer["cost"] if res.answer.get("found") else None
            return ([] if got == want else [f"length {got}, oracle {want}"]) + certified(res, g)[1]

        yield f"regular {a} {b}", {"operation": "regular_path", "sources": [a], "targets": [b], "path": anything,
                                   "answer": "witness", "certificate": True}, check_regular
        yield f"shortest {a} {b}", {"operation": "shortest_path", "sources": [a], "targets": [b], "scope": scope,
                                    "costs": {"by_relation": {r: 1 for r in rels}}, "certificate": True}, check_shortest


def w_structure(g, ix, expected, rng, k):
    import networkx as nx
    dg = nx.DiGraph()
    dg.add_nodes_from(ix.label)
    dg.add_edges_from((e["source"], e["target"]) for e in g["edges"])
    scope = [{"relation": r, "direction": "forward"} for r in g["relations"]]

    def comps(res):
        return sorted(len(c["nodes"]) for c in res.answer["components"])

    def check_weak(res):
        want = sorted(len(c) for c in nx.weakly_connected_components(dg))
        return ([] if comps(res) == want else [f"{len(comps(res))} weak components, oracle {len(want)}"]) + certified(res, g)[1]

    def check_strong(res):
        want = sorted(len(c) for c in nx.strongly_connected_components(dg))
        return ([] if comps(res) == want else [f"{len(comps(res))} strong components, oracle {len(want)}"]) + certified(res, g)[1]

    def check_bicon(res):
        ug = dg.to_undirected()
        want = set(nx.articulation_points(ug))
        got = {a["node"] for a in res.answer["articulation_points"]}
        return ([] if got == want else [f"{len(got)} articulation points, oracle {len(want)}"]) + certified(res, g)[1]

    yield "weak components", {"operation": "components", "scope": scope, "connectivity": "weak", "certificate": True}, check_weak
    yield "strong components", {"operation": "components", "scope": scope, "connectivity": "strong", "certificate": True}, check_strong
    yield "biconnectivity", {"operation": "biconnectivity", "scope": scope, "certificate": True}, check_bicon


WORKLOADS = {"patterns": w_patterns, "lineage": w_lineage, "impact": w_impact, "support": w_support,
             "paths": w_paths, "structure": w_structure}


# --- the run -----------------------------------------------------------------------------------------------------

def summary(times: list[float]) -> dict:
    s = sorted(times)
    return {"n": len(s), "total": sum(s), "median": statistics.median(s) if s else None,
            "p95": s[min(len(s) - 1, int(0.95 * len(s)))] if s else None, "max": s[-1] if s else None}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--only", default=",".join(WORKLOADS))
    ap.add_argument("--copies", default="1,4")
    ap.add_argument("--repeat", type=int, default=3)
    ap.add_argument("--check", action="store_true", help="once per request, copies 1: correctness only")
    ap.add_argument("--seed", type=int, default=1966)
    ap.add_argument("--repin", action="store_true", help="accept a snapshot that does not match the lock")
    ap.add_argument("--verify", type=int, default=25,
                    help="results the verifier checks per workload on copies > 1 (every one on one copy)")
    args = ap.parse_args(argv)
    if args.check:
        args.repeat, args.copies = 1, "1"
    snap, expected = load(args.repin)
    only = [w for w in args.only.split(",") if w]
    unknown = set(only) - set(WORKLOADS)
    if unknown:
        sys.exit(f"unknown workloads: {', '.join(sorted(unknown))}")
    report, failures = [], []
    for k in [int(x) for x in args.copies.split(",")]:
        g = copies(snap, k)
        t_build, p = timed(lambda: build(g), 1)
        ix = Index(g)
        VERIFY_LIMIT[0] = None if k == 1 else args.verify
        print(f"x{k}: {len(g['nodes'])} nodes, {len(g['edges'])} edges, projection {t_build:.2f} s", flush=True)
        for name in only:
            rng = random.Random(f"{args.seed}/{name}/{k}")
            times, bad = defaultdict(list), []
            VERIFY_TIMES.clear()
            started = time.perf_counter()
            for label, req, check in WORKLOADS[name](g, ix, expected, rng, k):
                t, res = run_request(p, req, args.repeat)
                kind = label.split(" ")[0] if name == "patterns" else req["operation"]
                times[kind].append(t)
                problems = check(res)
                if problems:
                    bad.append({"request": label, "problems": problems[:3]})
            wall = time.perf_counter() - started
            n = sum(len(v) for v in times.values())
            entry = {"workload": name, "copies": k, "requests": n, "disagreements": len(bad), "wall": wall,
                     "by_kind": {kk: summary(v) for kk, v in sorted(times.items())},
                     "verify": summary(VERIFY_TIMES) if VERIFY_TIMES else None, "failures": bad[:20]}
            report.append(entry)
            failures += [{**f, "workload": name, "copies": k} for f in bad]
            parts = ", ".join(f"{kk} {s['total']:.2f} s (median {s['median'] * 1e3:.2f} ms, p95 {s['p95'] * 1e3:.2f} ms)"
                              for kk, s in entry["by_kind"].items())
            if entry["verify"]:
                v = entry["verify"]
                parts += f"; verifier {v['total']:.2f} s on {v['n']} results (median {v['median'] * 1e3:.2f} ms)"
            print(f"  {name}: {n} requests, {len(bad)} disagree; {parts}", flush=True)
    out = {"kind": "graph_runtime.benchmark.methanol_synthesis_pre1966", "graph": GRAPH,
           "lock": json.load(open(HERE / "methanol-synthesis-pre1966.lock.json")), "runtime": graph_runtime.__version__,
           "graph_commit": subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--short", "HEAD"],
                                          capture_output=True, text=True).stdout.strip(),
           "python": platform.python_version(), "machine": platform.machine(), "load": os.getloadavg(),
           "repeat": args.repeat, "seed": args.seed, "results": report}
    runs = ROOT / "benchmarks" / "runs"
    runs.mkdir(exist_ok=True)
    target = runs / f"methanol-synthesis-pre1966-{time.strftime('%Y%m%d-%H%M%S')}.json"
    target.write_text(json.dumps(out, indent=1))
    print(f"wrote {target}; {len(failures)} disagreements")
    for f in failures[:10]:
        print(f"  {f['workload']} x{f['copies']} {f['request']}: {'; '.join(f['problems'])}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
