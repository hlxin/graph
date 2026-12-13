"""The verifier's shared index (verify.Records) finds the same problems, in the same order, as indexing the records for
each check; it copies what it reads; and a regular path certificate, read hop by hop, reports what reading it step by
step reports (the first problem names a broken certificate in revalidation, so the order is part of the answer)."""

import random

import pytest

from graph_runtime import COMPLETED, Projection, execute, verify_result
from graph_runtime.verify import Records, _path_automaton
from oracle import RELATIONS, TYPES, node_id
from test_regular_path import cases


def closure(parents):
    up = {}
    for name in parents or {}:
        seen, todo = set(), list(parents[name])
        while todo:
            x = todo.pop()
            if x not in seen:
                seen.add(x)
                todo.extend((parents or {}).get(x, ()))
        up[name] = seen
    return up


def per_step(result, nodes, edges, hier):
    """The certificate's unlisted moves as the verifier read them before its move tables: for each listed state below
    the bound (by state, then node), each step that may follow it in ascending order, and for each step every hop at
    the node in that step's scope (edges out of it forward, then edges into it in reverse, in input order)."""
    req, cert = result["request"], result["answer"]["certificate"]
    steps, follow, _, _ = _path_automaton(req["path"])
    rel_up, type_up = closure(hier.get("relation_parents")), closure(hier.get("type_parents"))
    types = {}
    for n in nodes:
        declared = set() if isinstance(n, str) else set(n.get("types") or ())
        types[node_id(n)] = declared.union(*(type_up.get(t, ()) for t in declared))
    listed = {(s["node"], s["state"]): s["length"] for s in cert["states"]}
    out = []
    for (u, q), n in sorted(listed.items(), key=lambda x: (x[0][1], str(x[0][0]))):
        if cert["bound"] is not None and n + 1 >= cert["bound"]:
            continue
        for i in sorted(follow.get(q, ())):
            scope = {(e["relation"], e["direction"]) for e in steps[i]["scope"]}
            want = steps[i]["node_types"]

            def ok(rel, d):
                return (rel, d) in scope or any((x, d) in scope for x in rel_up.get(rel, ()))
            hops = [(e["id"], e["target"]) for e in edges if e["source"] == u and ok(e["relation"], "forward")]
            hops += [(e["id"], e["source"]) for e in edges if e["target"] == u and ok(e["relation"], "reverse")]
            for eid, v in hops:
                if (want is None or types.get(v, set()) & set(want)) and listed.get((v, i), n + 2) > n + 1:
                    out.append(f"certificate: the hop {eid} moves from ({u!r}, {q}) to ({v!r}, {i}), which it does "
                               f"not list within {n + 1} hops")
    return out


def test_shared_records_find_the_same_problems_in_the_same_order():
    rng = random.Random("verify-records")
    broken = 0
    for nodes, edges, hier, p, raw in cases(rng, 1200, max_nodes=7, max_edges=16):
        if not edges:
            continue
        shared = Records(nodes, edges, hier.get("type_parents"), hier.get("relation_parents"))
        full = execute(p, {**raw, "projection": p.identity})
        less = [e for e in edges if e["id"] != rng.choice(edges)["id"]]
        q = Projection.build(nodes=nodes, edges=less, relations=RELATIONS, node_types=TYPES, **hier)
        part = execute(q, {**raw, "projection": q.identity})
        assert full.status == part.status == COMPLETED
        for res in (full, part, full):                      # one index, read by several checks
            fresh = verify_result(res, nodes=nodes, edges=edges, **hier)
            assert verify_result(res, records=shared) == fresh, raw
        problems = verify_result(part, records=shared)
        if part.answer["certificate"] is not None:
            moves = [m for m in problems if m.startswith("certificate: the hop")]
            assert moves == per_step(part.to_dict(), nodes, edges, hier), raw
            broken += bool(moves)
    assert broken >= 40


def test_records_copy_what_they_read():
    nodes = ["a", "b", "c"]
    edges = [{"id": "e1", "source": "a", "target": "b", "relation": "R"},
             {"id": "e2", "source": "b", "target": "c", "relation": "R"}]
    p = Projection.build(nodes=nodes, edges=edges)
    res = execute(p, p.request("reachability", sources=["a"], scope=[("R", "forward")]))
    shared = Records(nodes, edges)
    edges[1]["target"] = "a"                                 # the caller's records change after indexing
    edges.append({"id": "e3", "source": "a", "target": "c", "relation": "R"})
    assert verify_result(res, records=shared) == []
    assert verify_result(res, nodes=nodes, edges=edges)      # against the changed records, it no longer holds


def test_records_or_nodes_and_edges_not_both():
    nodes, edges = ["a"], []
    p = Projection.build(nodes=nodes, edges=edges)
    res = execute(p, p.request("reachability", sources=["a"], scope=[("R", "forward")]))
    with pytest.raises(TypeError):
        verify_result(res)
    with pytest.raises(TypeError):
        verify_result(res, nodes=nodes, edges=edges, records=Records(nodes, edges))
    assert verify_result(res, records=Records(nodes, edges)) == []
