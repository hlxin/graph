"""GRAPH's standard benchmark: SCALE's methanol synthesis pre-1966 graph (4,866 records, 16,584 links),
every answer checked against an oracle GRAPH shares no code with.

    python3 benchmarks/methanol-synthesis-pre1966/run.py                    # every workload, best of 3, copies 1 and 4
    python3 benchmarks/methanol-synthesis-pre1966/run.py --check            # every workload once, correctness only
    python3 benchmarks/methanol-synthesis-pre1966/run.py --only patterns,impact --copies 1,4,16

The graph is the frozen snapshot ``data/methanol-synthesis-pre1966.json.gz`` (``export.py`` makes it from a SCALE
checkout), pinned by ``methanol-synthesis-pre1966.lock.json``. Workloads, each a question the graph's users ask:

- ``patterns``: the graph's own queries and use cases (value filters left to SCALE) and every one- and two-step
  chain over the link types it uses: rows, the same rows as a table, and their count. Oracle: SCALE's own query
  engine (row count and the sha256 of the rows, in order), recorded by ``export.py``; every row also goes through the
  verifier, which checks each link's position, ends, relation and types.
- ``lineage``: for every claim, the sources of the tests, characterizations and analyses that support or conclude
  it (a regular path ``^SUPPORTS/REPORTED_IN`` and its variants). Oracle: set joins in plain Python, and the
  expression's fixed length; the verifier checks each witness.
- ``impact``: for every source, every record that depends on it through any link (what a retraction touches), with
  its depth. Oracle: NetworkX breadth-first distances, the source itself included when a cycle leads back to it.
- ``support``: for every source, every record that loses all its support when the source is retracted (a record
  stands while one of its supports stands: the tests and analyses that support or conclude it, the sources it is
  reported in), certified. Oracle: the fixpoint's closed form, a search back from the grounds.
- ``paths``: fewest-hop explanations between pairs of catalysts through shared components, reactions and samples
  (curation links left out), certified. Oracle: NetworkX shortest path lengths.
- ``structure``: weak and strong components and biconnectivity of the whole graph, certified. Oracle: NetworkX.

``--copies k`` runs the same questions on k disjoint copies of the graph (IDs prefixed ``i~``, which keeps each copy's
canonical order the graph's): question i asks about
copy i mod k, so each copy count answers the same base questions and per-request times compare across counts.
Pattern rows are checked copy by copy against SCALE's rows, and their global order. ``paths`` adds 50 pairs whose
ends lie in different copies (kinds ``... apart``): negatives by construction, timed apart from the rest.

The verifier checks every result on one copy, and every ``patterns`` and ``lineage`` result on any number of copies;
on copies > 1 it checks ``--verify`` results of each other kind of request, evenly spaced. The report gives the
number it checked. Results go to ``benchmarks/runs/methanol-synthesis-pre1966-<time>.json`` (ignored), with the
source tree they ran (commit and uncommitted changes), the inputs' digests, every request's digest, first and best
times. Numbers compare runs on one machine; they are not claims about other machines.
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
from collections import Counter, defaultdict, deque
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "src"))

import graph_runtime  # noqa: E402
from graph_runtime import COMPLETED, Projection, execute, verify_result  # noqa: E402
from graph_runtime.verify import Records  # noqa: E402

GRAPH = "methanol-synthesis-pre1966"
ORACLE_ENGINE = "scale.pgraph_query (SCALE_QUERY_ENGINE=scale, no call into GRAPH)"     # export.py's
BIG = {"max_results": 10**8, "max_expansions": 10**10}
LIMITS = {                       # the limits each operation the workloads ask takes (API_CONTRACT.md, section 3)
    "pattern": ("max_results", "max_expansions"), "regular_path": ("max_results", "max_expansions"),
    "dependency_impact": ("max_results", "max_expansions"), "support": ("max_results", "max_expansions"),
    "components": ("max_results", "max_expansions"), "shortest_path": ("max_expansions",),
    "biconnectivity": ("max_expansions",),
}
CURATION = ("REPORTED_IN", "AUTHORED_BY")          # bookkeeping links, left out of explanation paths
PAIRS, APART = 300, 50                             # catalyst pairs; pairs across copies (on copies > 1)
ALWAYS_VERIFIED = ("patterns", "lineage")          # workloads the verifier checks in full on any number of copies


# --- the graph ---------------------------------------------------------------------------------------------------

def sha256(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


def load(repin: bool = False) -> tuple[dict, dict, dict]:
    """The snapshot, SCALE's expected answers, and what was checked of them against the lock: the structure's, the
    whole snapshot's (origin, licence and attribution included) and the answers' digests, and that their metadata
    agree. With ``repin``, a mismatch is reported (``inputs``), not refused."""
    snap = json.load(gzip.open(HERE / "data" / f"{GRAPH}.json.gz"))
    expected = json.load(open(HERE / "data" / "expected.json"))
    lock = json.load(open(HERE / f"{GRAPH}.lock.json"))
    graph = {k: snap[k] for k in ("node_types", "relations", "type_parents", "relation_parents", "nodes", "edges")}
    got = {"graph_sha256": sha256(graph), "snapshot_sha256": sha256(snap), "expected_sha256": sha256(expected)}
    origin = snap.get("origin") or {}
    bad = [k for k, v in got.items() if lock.get(k) != v]
    bad += [what for what, ok in (
        ("licence", snap.get("licence") == lock.get("licence") == "CC-BY-4.0"),
        ("scale_commit", origin.get("commit") == expected.get("scale_commit") == lock.get("scale_commit")),
        ("document_sha256", origin.get("document_sha256") == lock.get("document_sha256")),
        ("counts", (len(graph["nodes"]), len(graph["edges"]), len(expected["plans"]))
         == (lock.get("nodes"), lock.get("edges"), lock.get("plans"))),
        ("oracle engine", all(p["oracle"]["engine"] == ORACLE_ENGINE for p in expected["plans"])),
    ) if not ok]
    if expected["graph_sha256"] != got["graph_sha256"]:
        sys.exit("expected.json was made from another snapshot")
    if bad and not repin:
        sys.exit(f"the snapshot does not match {GRAPH}.lock.json ({', '.join(bad)}): re-export it, or pass --repin")
    return snap, expected, {**got, "pinned": not bad, "mismatch": bad, "lock": lock if not bad else None}


def copies(snap: dict, k: int) -> dict:
    """``k`` disjoint copies of the graph, every ID prefixed by its copy (``i~``: within a copy, IDs compare as the
    graph's do, so its rows come in the graph's order); one copy keeps the IDs."""
    if k == 1:
        return snap
    out = dict(snap)
    out["nodes"] = [{**n, "id": lift(n["id"], i, k)} for i in range(k) for n in snap["nodes"]]
    out["edges"] = [{**e, "id": lift(e["id"], i, k), "source": lift(e["source"], i, k),
                     "target": lift(e["target"], i, k)} for i in range(k) for e in snap["edges"]]
    return out


def lift(x: str, i: int, k: int) -> str:
    """Record ``x`` of the graph, in copy ``i`` of ``k``."""
    return x if k == 1 else f"{i}~{x}"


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


def run_request(p: Projection, req: dict, repeat: int) -> tuple[list[float], object]:
    """Every repetition's time and the result, which must be the same result each time (its ``result_id``)."""
    limits = {k: v for k, v in {**BIG, **req.get("limits", {})}.items() if k in LIMITS[req["operation"]]}
    full = {**req, "projection": p.identity, "limits": limits}
    times, ids, res = [], set(), None
    for _ in range(repeat):
        start = time.perf_counter()
        res = execute(p, full)
        times.append(time.perf_counter() - start)
        ids.add(res.result_id)
    if res.status != COMPLETED:
        raise AssertionError(f"{req['operation']} did not complete: {res.status} {res.error}")
    if len(ids) != 1:
        raise AssertionError(f"{req['operation']}: repetitions gave different results {sorted(ids)}")
    return times, res


class Verifier:
    """The independent verifier on a graph, with its index built once (``Records``) and timed apart."""

    def __init__(self, g: dict):
        self.g, self.records, self.index_time, self.times = g, None, None, []

    def __call__(self, res) -> list[str]:
        if self.records is None:
            start = time.perf_counter()
            self.records = Records([{"id": n["id"], "types": n["types"]} for n in self.g["nodes"]], self.g["edges"],
                                   self.g["type_parents"], self.g["relation_parents"])
            self.index_time = time.perf_counter() - start
        start = time.perf_counter()
        problems = verify_result(res, records=self.records)
        self.times.append(time.perf_counter() - start)
        return problems


def unchecked(res) -> list[str]:
    return []


def sampled(items: list, m: int) -> set[int]:
    """``m`` requests of each kind, evenly spaced (the first and the last among them): which the verifier checks."""
    by_kind = defaultdict(list)
    for i, item in enumerate(items):
        by_kind[item[0]].append(i)
    chosen = set()
    for idx in by_kind.values():
        n = len(idx)
        chosen |= set(idx) if n <= m else {idx[round(j * (n - 1) / (m - 1))] for j in range(m)} if m > 1 else \
            ({idx[0]} if m == 1 else set())
    return chosen


# --- workloads ---------------------------------------------------------------------------------------------------
# Each yields (kind, label, request, check), where check(result, verify) returns the disagreements with its oracle
# and calls verify (the independent verifier, or nothing for a request it does not check) on the result.

def pattern_problems(rows: list, req: dict, want: dict, k: int) -> list[str]:
    """``rows`` (each ``{"nodes", "links", "edges"}``) against SCALE's: on one copy, the same rows in the same order
    (bound nodes and the links they took; where each link sits is the verifier's to check); on k copies, every row
    within one copy, each copy's rows those of the graph in the same order, and rows in ascending order of the
    matched node."""
    problems = []
    for n, r in enumerate(rows):
        for j, st in enumerate(req["steps"]):
            if st.get("edge_var") and (r.get("edges") or {}).get(st["edge_var"]) != r["links"][j]:
                problems.append(f"row {n}: edge variable {st['edge_var']} is not step {j}'s link")
    if k == 1:
        seq = [[sorted(r["nodes"].items()), [x for x in r["links"] if x is not None]] for r in rows]
        if (len(seq), sha256(seq)) != (want["rows"], want["sha256"]):
            problems.append(f"rows {len(seq)} (sha {sha256(seq)[:8]}), SCALE {want['rows']} (sha {want['sha256'][:8]})")
        return problems
    root, per, prev = req["match"]["var"], defaultdict(list), None
    for n, r in enumerate(rows):
        ids = [x for x in r["nodes"].values() if x is not None] + [x for x in r["links"] if x is not None]
        tags = {x.partition("~")[0] if "~" in x else None for x in ids}
        if len(tags) != 1 or None in tags:
            problems.append(f"row {n} mixes copies ({sorted(map(str, tags))})")
            continue
        if prev is not None and r["nodes"][root] < prev:
            problems.append(f"row {n}: {root} = {r['nodes'][root]!r} comes after {prev!r}")
        prev = r["nodes"][root]
        base = lambda x: None if x is None else x.partition("~")[2]      # noqa: E731
        per[tags.pop()].append([sorted((v, base(x)) for v, x in r["nodes"].items()),
                                [base(x) for x in r["links"] if x is not None]])
    if set(per) - {str(i) for i in range(k)}:
        problems.append(f"rows in copies {sorted(set(per) - {str(i) for i in range(k)})}, of {k}")
    for i in range(k):
        seq = per.get(str(i), [])
        if (len(seq), sha256(seq)) != (want["rows"], want["sha256"]):
            problems.append(f"copy {i}: rows {len(seq)} (sha {sha256(seq)[:8]}), SCALE {want['rows']} "
                            f"(sha {want['sha256'][:8]})")
    return problems


def table_rows(answer, req: dict) -> tuple[list, list[str]]:
    """A table answer's rows, rebuilt from its columns, and what is wrong with its shape."""
    t, n = answer["table"], answer["count"]
    names = {req["match"]["var"]} | {s["var"] for s in req["steps"] if "var" in s}
    problems = []
    if set(t["nodes"]) != names:
        problems.append(f"table columns {sorted(t['nodes'])}, variables {sorted(names)}")
    if len(t["links"]) != len(req["steps"]):
        problems.append(f"table has {len(t['links'])} link columns for {len(req['steps'])} steps")
    if any(len(c) != n for c in [*t["nodes"].values(), *t["links"]]):
        problems.append(f"a table column does not hold {n} rows")
    if problems:
        return [], problems
    rows = [{"nodes": {v: t["nodes"][v][i] for v in t["nodes"]}, "links": [c[i] for c in t["links"]], "edges": {}}
            for i in range(n)]
    return rows, []


def w_patterns(ctx):
    """SCALE's rows for every plan, as rows, as a table, and counted; on k copies, k times the rows, copy by copy."""
    k = ctx.k
    for plan in ctx.expected["plans"]:
        want, req = plan["oracle"], plan["request"]

        def check_rows(res, verify, want=want, req=req):
            return pattern_problems(list(res.answer["rows"]), req, want, k) + verify(res)

        def check_table(res, verify, want=want, req=req):
            rows, problems = table_rows(res.answer, req)
            return problems + (pattern_problems(rows, req, want, k) if not problems else []) + verify(res)

        def check_count(res, verify, want=want):
            return ([] if res.answer["total"] == k * want["rows"] else
                    [f"total {res.answer['total']}, SCALE {k} x {want['rows']}"]) + verify(res)

        yield "rows", f"rows {plan['name']}", {**req, "answer": "rows"}, check_rows
        yield "count", f"count {plan['name']}", {**req, "answer": "count"}, check_count
        if plan["steps"] <= 2 and plan["kind"] != "generated" or plan["name"].endswith("0"):
            yield "table", f"table {plan['name']}", {**req, "answer": "table"}, check_table


LINEAGE = {                      # name: (expression, the length of every match)
    "supporting sources": ("^SUPPORTS/REPORTED_IN[Source]", 2),
    "concluding sources": ("^CONCLUDES/REPORTED_IN[Source]", 2),
    "evidence sources": ("(^SUPPORTS|^CONCLUDES)/REPORTED_IN[Source]", 2),
    "sample sources": ("(^SUPPORTS[CatalyticTest]|^CONCLUDES[CatalyticTest])/USES_CATALYST/REPORTED_IN[Source]", 3),
}


def lineage_oracle(ix, claim, name):
    """The sources at the end of each lineage expression, by set joins over the links."""
    def rev(rel, x):
        return ix.into[rel][x]
    if name == "supporting sources":
        mids = set(rev("SUPPORTS", claim))
    elif name == "concluding sources":
        mids = set(rev("CONCLUDES", claim))
    elif name == "evidence sources":
        mids = set(rev("SUPPORTS", claim)) | set(rev("CONCLUDES", claim))
    else:
        tests = {m for m in set(rev("SUPPORTS", claim)) | set(rev("CONCLUDES", claim)) if "CatalyticTest" in ix.types[m]}
        mids = {s for t in tests for s in ix.out["USES_CATALYST"][t]}
    return {s for m in mids for s in ix.out["REPORTED_IN"][m] if "Source" in ix.types[s]}


def w_lineage(ctx):
    claims = ctx.base.of("Claim")
    for name, (path, length) in LINEAGE.items():
        for i, c0 in enumerate(claims):
            c = lift(c0, i % ctx.k, ctx.k)

            def check(res, verify, c=c, name=name, length=length):
                reached = res.answer["reached"]
                got = {r["node"] for r in reached}
                want = lineage_oracle(ctx.ix, c, name)
                problems = [] if got == want else [f"{len(got)} sources, oracle {len(want)}"]
                problems += [f"{r['node']} at length {r['length']}, every match {length}" for r in reached
                             if r["length"] != length][:3]
                if res.answer["count"] != len(reached):
                    problems.append(f"count {res.answer['count']} for {len(reached)} reached")
                return problems + verify(res)
            yield "lineage", f"{name} {c}", {"operation": "regular_path", "sources": [c], "path": path,
                                             "answer": "reached"}, check


def w_impact(ctx):
    """What depends on each source: every record with a path of one or more links to it, at its least depth; the
    source itself when a cycle leads back to it. The verifier checks a complete answer's closure."""
    import networkx as nx
    dg = nx.MultiDiGraph()
    dg.add_nodes_from(ctx.ix.label)
    dg.add_edges_from((e["source"], e["target"]) for e in ctx.g["edges"])
    back = dg.reverse(copy=False)
    scope = [{"relation": r, "direction": "reverse"} for r in ctx.g["relations"]]
    for i, s0 in enumerate(ctx.base.of("Source")):
        s = lift(s0, i % ctx.k, ctx.k)

        def check(res, verify, s=s):
            dist = nx.single_source_shortest_path_length(back, s)
            want = {x: d for x, d in dist.items() if x != s}
            again = [dist[x] for x in dg.successors(s) if x in dist]     # a hop s -> x, x depending on s: a cycle
            if again:
                want[s] = 1 + min(again)
            got = {r["node"]: r["depth"] for r in res.answer["affected"]}
            problems = [] if got == want else [
                f"{len(got)} affected, oracle {len(want)}; {len(set(got) ^ set(want))} differ, "
                f"{sum(got[x] != want[x] for x in set(got) & set(want))} at another depth"]
            return problems + verify(res)
        yield "impact", f"impact {s}", {"operation": "dependency_impact", "changed": [s], "scope": scope}, check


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


def w_support(ctx):
    """What a retraction takes down: with one source failed, every record that stood and no longer does (a record
    stands while one of its supports stands: the records that support or conclude it, the sources it is reported
    in), certified by both fixpoints' ranks."""
    scope = [{"relation": r, "direction": d} for r, d in SUPPORT_SCOPE]
    before = standing(ctx.ix, set())
    for i, s0 in enumerate(ctx.base.of("Source")):
        s = lift(s0, i % ctx.k, ctx.k)

        def check(res, verify, s=s):
            got = {r["node"] for r in res.answer["lost"]}
            want = before - standing(ctx.ix, {s}) - {s}     # a failed node is the failure, not a loss
            return ([] if got == want else [f"{len(got)} lost, oracle {len(want)}"]) + verify(res)
        yield "support", f"support {s}", {"operation": "support", "failed": [s], "scope": scope,
                                          "certificate": True}, check


def w_paths(ctx):
    """How two catalysts are connected: a fewest-hop chain through shared components, reactions, samples and claims
    (curation links left out), asked two ways, each certified: a regular path over every relation in either direction,
    and a shortest path with every hop costing 1. The same base pairs on every number of copies, pair i in copy
    i mod k; on copies > 1, also pairs whose ends lie in different copies."""
    import networkx as nx
    ug = nx.Graph()
    ug.add_nodes_from(ctx.ix.label)
    ug.add_edges_from((e["source"], e["target"]) for e in ctx.g["edges"] if e["relation"] not in CURATION)
    rels = [r for r in ctx.g["relations"] if r not in CURATION]
    scope = [{"relation": r, "direction": d} for r in rels for d in ("forward", "reverse")]
    anything = "(" + "|".join(f"{r}|^{r}" for r in rels) + ")*"
    rng = random.Random(f"{ctx.seed}/paths")              # not the copy count: the same pairs on every graph
    cats = ctx.base.of("Catalyst")
    pairs = [tuple(rng.sample(cats, 2)) for _ in range(PAIRS)]
    k = ctx.k
    asked = [("", lift(a, i % k, k), lift(b, i % k, k)) for i, (a, b) in enumerate(pairs)]
    if k > 1:
        asked += [(" apart", lift(a, i % k, k), lift(b, (i + 1) % k, k)) for i, (a, b) in enumerate(pairs[:APART])]
    for tag, a, b in asked:
        want = nx.shortest_path_length(ug, a, b) if nx.has_path(ug, a, b) else None

        def check_regular(res, verify, want=want):
            got = res.answer["witness"]["length"] if res.answer.get("found") else None
            return ([] if got == want else [f"length {got}, oracle {want}"]) + verify(res)

        def check_shortest(res, verify, want=want):
            got = res.answer["cost"] if res.answer.get("found") else None
            return ([] if got == want else [f"length {got}, oracle {want}"]) + verify(res)

        yield f"regular{tag}", f"regular{tag} {a} {b}", {
            "operation": "regular_path", "sources": [a], "targets": [b], "path": anything, "answer": "witness",
            "certificate": True}, check_regular
        yield f"shortest{tag}", f"shortest{tag} {a} {b}", {
            "operation": "shortest_path", "sources": [a], "targets": [b], "scope": scope,
            "costs": {"by_relation": {r: 1 for r in rels}}, "certificate": True}, check_shortest


def w_structure(ctx):
    import networkx as nx
    dg = nx.DiGraph()
    dg.add_nodes_from(ctx.ix.label)
    dg.add_edges_from((e["source"], e["target"]) for e in ctx.g["edges"])
    scope = [{"relation": r, "direction": "forward"} for r in ctx.g["relations"]]

    def comps(res):
        return sorted(sorted(c["nodes"]) for c in res.answer["components"])

    def check_weak(res, verify):
        want = sorted(sorted(c) for c in nx.weakly_connected_components(dg))
        return ([] if comps(res) == want else [f"{len(comps(res))} weak components, oracle {len(want)}"]) + verify(res)

    def check_strong(res, verify):
        want = sorted(sorted(c) for c in nx.strongly_connected_components(dg))
        return ([] if comps(res) == want else [f"{len(comps(res))} strong components, oracle {len(want)}"]) + \
            verify(res)

    def check_bicon(res, verify):
        want = set(nx.articulation_points(dg.to_undirected()))
        got = {a["node"] for a in res.answer["articulation_points"]}
        return ([] if got == want else [f"{len(got)} articulation points, oracle {len(want)}"]) + verify(res)

    yield "components", "weak components", {"operation": "components", "scope": scope, "connectivity": "weak",
                                            "certificate": True}, check_weak
    yield "components", "strong components", {"operation": "components", "scope": scope, "connectivity": "strong",
                                              "certificate": True}, check_strong
    yield "biconnectivity", "biconnectivity", {"operation": "biconnectivity", "scope": scope,
                                               "certificate": True}, check_bicon


WORKLOADS = {"patterns": w_patterns, "lineage": w_lineage, "impact": w_impact, "support": w_support,
             "paths": w_paths, "structure": w_structure}


# --- the run -----------------------------------------------------------------------------------------------------

def summary(times: list[float]) -> dict:
    s = sorted(times)
    return {"n": len(s), "total": sum(s), "median": statistics.median(s) if s else None,
            "p95": s[min(len(s) - 1, int(0.95 * len(s)))] if s else None, "max": s[-1] if s else None}


def source_tree() -> dict:
    """The GRAPH source the run measured: its commit, and the uncommitted changes (paths, and the diff's digest)."""
    def git(*a):
        return subprocess.run(["git", "-C", str(ROOT), *a], capture_output=True, text=True).stdout
    dirty = git("status", "--porcelain").splitlines()
    return {"commit": git("rev-parse", "HEAD").strip(), "dirty": dirty[:100],
            "diff_sha256": hashlib.sha256(git("diff", "HEAD").encode()).hexdigest() if dirty else None}


def run_workload(name: str, ctx, p: Projection, verifier: Verifier, args) -> tuple[dict, list]:
    items = list(WORKLOADS[name](ctx))
    every = ctx.k == 1 or name in ALWAYS_VERIFIED
    chosen = None if every else sampled(items, args.verify)
    first, best, bad = defaultdict(list), defaultdict(list), []
    outcomes = defaultdict(Counter)
    verifier.times = []
    started = time.perf_counter()
    for i, (kind, label, req, check) in enumerate(items):
        times, res = run_request(p, req, args.repeat)
        first[kind].append(times[0])
        best[kind].append(min(times))
        if "found" in res.answer:
            outcomes[kind]["found" if res.answer["found"] else "not found"] += 1
        problems = check(res, verifier if chosen is None or i in chosen else unchecked)
        if problems:
            bad.append({"request": label, "problems": problems[:3]})
    entry = {"workload": name, "copies": ctx.k, "requests": len(items), "disagreements": len(bad),
             "requests_sha256": sha256([req for _, _, req, _ in items]), "wall": time.perf_counter() - started,
             "verified": len(verifier.times), "by_kind": {kk: summary(v) for kk, v in sorted(best.items())},
             "first": {kk: summary(v) for kk, v in sorted(first.items())},
             "outcomes": {kk: dict(v) for kk, v in sorted(outcomes.items())},
             "verify": summary(verifier.times) if verifier.times else None, "failures": bad[:20]}
    return entry, bad


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--only", default=",".join(WORKLOADS))
    ap.add_argument("--copies", default="1,4")
    ap.add_argument("--repeat", type=int, default=3)
    ap.add_argument("--check", action="store_true", help="once per request, copies 1: correctness only")
    ap.add_argument("--seed", type=int, default=1966)
    ap.add_argument("--repin", action="store_true", help="accept a snapshot that does not match the lock")
    ap.add_argument("--verify", type=int, default=25,
                    help="results of each kind the verifier checks on copies > 1, besides patterns and lineage")
    args = ap.parse_args(argv)
    if args.check:
        args.repeat, args.copies = 1, "1"
    snap, expected, inputs = load(args.repin)
    if not inputs["pinned"]:
        print(f"unpinned inputs ({', '.join(inputs['mismatch'])}): graph sha256 {inputs['graph_sha256']}, "
              f"snapshot {inputs['snapshot_sha256']}, expected {inputs['expected_sha256']}")
    only = [w for w in args.only.split(",") if w]
    unknown = set(only) - set(WORKLOADS)
    if unknown:
        sys.exit(f"unknown workloads: {', '.join(sorted(unknown))}")
    base = Index(snap)
    report, failures, indexes = [], [], {}
    for k in [int(x) for x in args.copies.split(",")]:
        g = copies(snap, k)
        start = time.perf_counter()
        p = build(g)
        t_build = time.perf_counter() - start
        ctx = SimpleNamespace(g=g, ix=Index(g), base=base, expected=expected, k=k, seed=args.seed)
        verifier = Verifier(g)
        print(f"x{k}: {len(g['nodes'])} nodes, {len(g['edges'])} edges, projection {t_build:.2f} s", flush=True)
        for name in only:
            entry, bad = run_workload(name, ctx, p, verifier, args)
            entry["projection_build"] = t_build
            report.append(entry)
            failures += [{**f, "workload": name, "copies": k} for f in bad]
            parts = ", ".join(f"{kk} {s['total']:.2f} s (median {s['median'] * 1e3:.2f} ms, p95 {s['p95'] * 1e3:.2f} ms)"
                              for kk, s in entry["by_kind"].items())
            if entry["verify"]:
                v = entry["verify"]
                parts += f"; verifier {v['total']:.2f} s on {v['n']} of {entry['requests']} (median {v['median'] * 1e3:.2f} ms)"
            print(f"  {name}: {entry['requests']} requests, {len(bad)} disagree; {parts}", flush=True)
        indexes[k] = verifier.index_time
    out = {"kind": "graph_runtime.benchmark.methanol_synthesis_pre1966", "graph": GRAPH, "inputs": inputs,
           "runtime": graph_runtime.__version__, "source": source_tree(),
           "python": platform.python_version(), "machine": platform.machine(), "load": os.getloadavg(),
           "repeat": args.repeat, "seed": args.seed, "verify_sample": args.verify,
           "verifier_index": {str(k): t for k, t in indexes.items()}, "results": report}
    runs = ROOT / "benchmarks" / "runs"
    runs.mkdir(exist_ok=True)
    target = runs / f"{GRAPH}-{time.strftime('%Y%m%d-%H%M%S')}.json"
    target.write_text(json.dumps(out, indent=1))
    print(f"wrote {target}; {len(failures)} disagreements")
    for f in failures[:10]:
        print(f"  {f['workload']} x{f['copies']} {f['request']}: {'; '.join(f['problems'])}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
