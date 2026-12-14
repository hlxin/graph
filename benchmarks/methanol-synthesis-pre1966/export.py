"""Freeze SCALE's methanol synthesis pre-1966 graph as GRAPH's standard benchmark graph, with SCALE's own answers as the oracle.

Run it with SCALE's environment (SCALE is only read)::

    SCALE_REPO=<scale checkout> PYTHONDONTWRITEBYTECODE=1 <scale python> benchmarks/methanol-synthesis-pre1966/export.py

It writes two files next to it:

- ``data/methanol-synthesis-pre1966.json.gz``: the graph's structure in GRAPH's terms, and nothing else: every record's
  ID and label, every link's ID, ends and type, the schema's label and link-type hierarchies and vocabularies, and a
  few categorical fields benchmarks filter on (a source's year, a claim's kind and status, a species' formula). No
  name, statement, quote or measured value.
- ``data/expected.json``: SCALE's query engine's answer to every benchmark pattern (the graph's own queries and use
  cases without their value filters, and every generated one- and two-step chain): its rows' count and the sha256 of
  the rows, in SCALE's order. An engine GRAPH shares no code with is the oracle.

SCALE hands a plan's leading steps to GRAPH unless ``SCALE_QUERY_ENGINE=scale``, so the export sets it, checks that
SCALE then wants its own engine, and refuses any call SCALE makes into GRAPH while it computes the oracle: the oracle
is SCALE's evaluator, never GRAPH answering itself.

``methanol-synthesis-pre1966.lock.json`` (committed) pins both by digest, the structure alone and the whole snapshot
with its origin, licence and attribution; ``run.py`` refuses a snapshot that does not match it unless told to re-pin.
The graph is SCALE contributors' research data under CC-BY-4.0 (SCALE's REUSE.toml; ``data/NOTICE.md``).
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "integrations" / "scale"), str(ROOT / "benchmarks")]

GRAPH = "methanol-synthesis-pre1966"
ORACLE_ENGINE = "scale.pgraph_query (SCALE_QUERY_ENGINE=scale, no call into GRAPH)"
ATTRS = {                      # the categorical fields kept, by label: what workloads filter or group on
    "Source": ("year",),
    "Claim": ("claim_kind", "claim_status"),
    "Hypothesis": ("hypothesis_status",),
    "ChemicalSpecies": ("formula",),
    "Catalyst": ("catalyst_family",),
}


def canonical(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def sha256(obj) -> str:
    return hashlib.sha256(canonical(obj)).hexdigest()


def rows_digest(rows: list) -> str:
    """Rows as ``[[[var, node], ...] sorted by var, [link, ...]], ...]`` in the engine's order."""
    return sha256(rows)


def structure(doc: dict, spec: dict) -> dict:
    """The graph's structure in GRAPH's terms (``Projection.build`` arguments) and its categorical fields."""
    used_labels = {n["label"] for n in doc["nodes"]}
    type_parents = {k: list(d.get("ancestors") or []) for k, d in sorted(spec["nodes"].items()) if d.get("ancestors")}
    relation_parents = {k: [d["specializes"]] for k, d in sorted(spec["edges"].items()) if d.get("specializes")}
    nodes = []
    for n in sorted(doc["nodes"], key=lambda n: n["id"]):
        rec = {"id": n["id"], "types": [n["label"]]}
        attrs = {k: n["props"][k] for k in ATTRS.get(n["label"], ()) if (n.get("props") or {}).get(k) is not None}
        if attrs:
            rec["attrs"] = attrs
        nodes.append(rec)
    edges = [{"id": e["id"], "source": e["source"], "target": e["target"], "relation": e["type"]}
             for e in sorted(doc["links"], key=lambda e: e["id"])]
    return {"node_types": sorted(set(spec["nodes"]) | used_labels),
            "relations": sorted(set(spec["edges"]) | {e["relation"] for e in edges}),
            "type_parents": type_parents, "relation_parents": relation_parents, "nodes": nodes, "edges": edges}


def request_of(plan: dict) -> dict:
    """A plan of edge steps as a GRAPH pattern request naming each step's own edge type: the projection's relation
    hierarchy, not the request, makes a step follow the types that specialize it."""
    m = plan.get("match") or {}
    root = m.get("as", "self")
    steps = []
    for st in plan.get("steps") or []:
        if "edge" not in st:
            raise ValueError("a step that binds value entries or follows a field")
        step = {"from": st.get("from", root), "var": st["as"],
                "scope": [{"relation": st["edge"], "direction": {"out": "forward", "in": "reverse"}[st.get("direction", "out")]}]}
        if st.get("to"):
            step["node_types"] = [st["to"]]
        if st.get("edge_as"):
            step["edge_var"] = st["edge_as"]
        if st.get("optional"):
            step["optional"] = True
        steps.append(step)
    if not steps:
        raise ValueError("no steps")
    match = {"var": root}
    if m.get("label"):
        match["node_types"] = [m["label"]]
    if m.get("id"):
        match["nodes"] = [m["id"]]
    return {"operation": "pattern", "match": match, "steps": steps}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", type=Path, default=HERE / "data")
    args = ap.parse_args(argv)

    os.environ["SCALE_QUERY_ENGINE"] = "scale"       # SCALE's own evaluator: by default it hands steps to GRAPH
    import scale
    import scale_graph_adapter as adapter
    from scale import graphcompute, graphquery, layout, passages, pgraph, pgraph_query
    from scale.util import load_doc, load_yaml
    from scale_query import generated

    if graphquery.engine() != "scale" or graphquery.wanted():
        sys.exit("SCALE would hand query steps to GRAPH: the oracle must be SCALE's own engine")
    calls: list[str] = []

    def refused(*args, **kwargs):
        calls.append("graph")
        raise RuntimeError("the oracle called GRAPH through SCALE")
    graphcompute.runtime = refused                    # SCALE reaches GRAPH only through these two
    graphquery.run_steps = refused

    repo = Path(os.environ.get("SCALE_REPO") or Path(scale.__file__).resolve().parents[1])
    evaluator = Path(pgraph_query.__file__).resolve()
    if not evaluator.is_relative_to(repo.resolve()):
        sys.exit(f"SCALE's evaluator {evaluator} is not in the checkout {repo}: set SCALE_REPO to the code imported")
    folder = repo / layout.GRAPHS / GRAPH
    doc = load_doc(folder)
    manifest = layout.graph_manifests(repo, experimental=True)["catalysis"]
    spec = pgraph.load_spec(pgraph.pinned(manifest, (doc.get("graph") or {}).get("schema_version"), doc))
    commit = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    dirty = subprocess.run(["git", "-C", str(repo), "status", "--porcelain"],     # the whole checkout: code and data
                           capture_output=True, text=True).stdout.splitlines()

    graph = structure(doc, spec)
    meta = doc.get("graph") or {}
    snapshot = {
        "kind": "graph_runtime.benchmark.snapshot", "name": GRAPH,
        "licence": "CC-BY-4.0",
        "attribution": f"{meta.get('title')}, SCALE contributors (https://github.com/trace-ai-org/scale, "
                       f"graphs/{GRAPH}); structure only, converted by GRAPH's benchmarks/methanol-synthesis-pre1966/export.py",
        "origin": {"repository": "trace-ai-org/scale", "commit": commit, "modified": bool(dirty),
                   "modified_paths": sorted(line[3:] for line in dirty)[:100],
                   "evaluator": {"module": str(evaluator.relative_to(repo.resolve())), "engine": ORACLE_ENGINE},
                   "path": f"graphs/{GRAPH}", "graph_id": meta.get("graph_id"),
                   "schema": f"{meta.get('schema')} {meta.get('schema_version')}",
                   "document_sha256": passages.graph_sha256(doc)},
        **graph,
    }
    graph_digest = sha256(graph)

    # The oracle: SCALE's engine on each structural plan, every row (filters left out, retracted records included)
    index = pgraph_query.Graph(doc, spec)
    plans = []
    for kind, sub in (("query", "queries"), ("use_case", "use-cases")):
        for path in sorted((folder / sub).glob("*.yaml")):
            plans.append((kind, path.stem, load_yaml(path)))
    plans += [("generated", f"g{i:04d}", p) for i, p in enumerate(generated(doc, spec))]
    expected, skipped = [], []
    for kind, name, plan in plans:
        try:
            request = request_of(plan)
        except ValueError as why:
            skipped.append({"name": name, "kind": kind, "why": str(why)})
            continue
        answer = pgraph_query.run(doc, spec, adapter.structural(plan), graph=index)
        if answer["status"] == "schema_gap":
            skipped.append({"name": name, "kind": kind, "why": "schema gap"})
            continue
        rows = [[sorted(dict(r["bound"]).items()), list(r["links"])] for r in answer["rows"]]
        expected.append({"name": name, "kind": kind, "steps": len(request["steps"]), "request": request,
                         "oracle": {"engine": ORACLE_ENGINE, "rows": len(rows), "sha256": rows_digest(rows)}})
    if calls:
        sys.exit("the oracle called GRAPH")
    oracle = {"kind": "graph_runtime.benchmark.expected", "graph": GRAPH, "graph_sha256": graph_digest,
              "scale_commit": commit, "plans": expected, "skipped": skipped}

    args.out.mkdir(parents=True, exist_ok=True)
    snap_path = args.out / f"{GRAPH}.json.gz"
    with gzip.GzipFile(snap_path, "wb", mtime=0) as f:     # mtime 0: the same graph gives the same bytes
        f.write(json.dumps(snapshot, indent=0, ensure_ascii=False, sort_keys=True).encode())
    (args.out / "expected.json").write_text(       # one plan per line: diffs between exports stay readable
        json.dumps({k: v for k, v in oracle.items() if k != "plans"}, ensure_ascii=False)[:-1] + ', "plans": [\n'
        + ",\n".join(json.dumps(x, ensure_ascii=False, sort_keys=True) for x in oracle["plans"]) + "\n]}\n")
    lock = {"graph": GRAPH, "graph_sha256": graph_digest, "snapshot_sha256": sha256(snapshot),
            "expected_sha256": sha256(oracle), "licence": snapshot["licence"],
            "scale_commit": commit, "document_sha256": snapshot["origin"]["document_sha256"],
            "nodes": len(graph["nodes"]), "edges": len(graph["edges"]), "plans": len(expected)}
    (HERE / "methanol-synthesis-pre1966.lock.json").write_text(json.dumps(lock, indent=1) + "\n")
    print(f"{GRAPH}: {lock['nodes']} nodes, {lock['edges']} edges, {lock['plans']} plans "
          f"({len(skipped)} skipped), graph sha256 {graph_digest[:12]}, SCALE {commit[:10]}"
          f"{' (graph modified)' if dirty else ''}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
