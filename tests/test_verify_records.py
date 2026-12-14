"""The verifier's shared index (verify.Records) finds the same problems, in the same order, as indexing the records for
each check; it copies what it reads; and a regular path certificate, read hop by hop, reports what reading it step by
step reports (the first problem names a broken certificate in revalidation, so the order is part of the answer).
Also the engine's regular path move tables, against their definition."""

import random

import pytest

from graph_runtime import COMPLETED, Projection, execute, paths, verify_result
from graph_runtime.engine import _path_states, _scope, _sides, _types
from graph_runtime.periodic import PeriodicProjection
from graph_runtime.request import normalize_request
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
        gone = rng.choice(edges)["id"]                      # one edge removed: some certificates now miss a move
        less = [e for e in edges if e["id"] != gone]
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
    nodes, edges = ["a", "b"], [{"id": "e", "source": "a", "target": "b", "relation": "R"}]
    p = Projection.build(nodes=nodes, edges=edges, relations=["R"])
    res = execute(p, p.request("reachability", sources=["a"], scope=[("R", "forward")]))
    assert res.status == COMPLETED and res.answer["count"] == 2
    with pytest.raises(TypeError):
        verify_result(res)
    with pytest.raises(TypeError):
        verify_result(res, nodes=nodes)
    with pytest.raises(TypeError):
        verify_result(res, nodes=nodes, edges=edges, records=Records(nodes, edges))
    with pytest.raises(TypeError):
        verify_result(res, records=Records(nodes, edges), dimensions=1)
    with pytest.raises(TypeError):
        verify_result(res, records={"nodes": nodes, "edges": edges})
    assert verify_result(res, records=Records(nodes, edges)) == []
    assert verify_result(res, records=Records(nodes, edges[:0]))          # the hop's edge is not in these records


def test_malformed_records_are_reported_not_raised():
    """In the nodes/edges form, records that cannot be indexed are a problem, as before the shared index, and only
    once the result's own invariants hold; Records itself raises."""
    nodes, edges = ["a", "b"], [{"id": "e", "source": "a", "target": "b", "relation": "R"}]
    p = Projection.build(nodes=nodes, edges=edges)
    res = execute(p, p.request("reachability", sources=["a"], scope=[("R", "forward")]))
    assert verify_result(res, nodes=["a"], edges=[{}]) == ["malformed result (KeyError: 'id')"]
    assert verify_result(res, nodes=["a"], edges=[{"id": "x"}]) == ["malformed result (KeyError: 'source')"]
    assert verify_result(res, nodes=[{"id": "a", "types": 5}], edges=[]) == \
        ["malformed result (TypeError: 'int' object is not iterable)"]
    with pytest.raises(KeyError):
        Records(["a"], [{}])
    broken = {**res.to_dict(), "status": "nonsense"}       # the result's invariants are reported before any indexing
    assert verify_result(broken, nodes=["a"], edges=[{}]) == verify_result(broken, nodes=nodes, edges=edges) != []


def test_periodic_records_copy_what_they_read():
    """A periodic cell's shifts and a node's types are copied too: changing the caller's lists after indexing changes
    neither what a check accepts nor what it refutes."""
    nodes = [{"id": "a", "types": ["T"]}]
    edges = [{"id": "e", "source": "a", "target": "a", "relation": "R", "shift": [1]}]
    p = PeriodicProjection.build(nodes=nodes, edges=edges, dimensions=1)
    req = {"operation": "reachability", "sources": ["a@0"], "scope": [{"relation": "R", "direction": "forward"}],
           "max_depth": 1}
    res = execute(p, {**req, "projection": p.identity})
    assert res.status == COMPLETED and [r["node"] for r in res.answer["reached"]] == ["a@0", "a@1"]
    shared = Records(nodes, edges, dimensions=1)
    assert verify_result(res, records=shared) == []
    edges[0]["shift"][0] = 2                                 # the caller's cell changes after indexing
    nodes[0]["types"].append("U")
    assert verify_result(res, records=shared) == []
    assert verify_result(res, records=shared) == []          # and again: each check reads the same copy
    assert verify_result(res, nodes=nodes, edges=edges, dimensions=1)   # the changed cell refutes it
    moved = PeriodicProjection.build(nodes=nodes, edges=edges, dimensions=1)
    other = execute(moved, {**req, "projection": moved.identity})
    assert verify_result(other, records=shared)              # an answer for the changed cell does not pass


def move_tables(p, auto):
    """``by_relation`` by its definition: for each state with moves, each relation and direction, every move whose step
    matches it, in ascending state order, with that step's type mask: every (move, relation) pair tested."""
    out = []
    for q, moves in enumerate(auto.follow):
        if not moves:
            out.append(None)
            continue
        tables = ([], [])
        for flag in (0, 1):
            for r in range(len(p._relations)):
                row = []
                for i in sorted(moves):
                    step = auto.steps[i]
                    marks = _scope(p, step["scope"], "scope")[flag]
                    mask = None if step["node_types"] is None else _types(p, step["node_types"], "node_types")
                    if marks[r]:
                        row.append((i, mask))
                tables[flag].append(tuple(row))
        out.append((tuple(tables[0]), tuple(tables[1])))
    return out


def test_move_tables_match_their_definition():
    """The engine files each move under the relations its step matches, and shares one table (and one set of hop
    sides) among states with the same moves: the same tables as testing every move against every relation."""
    rng = random.Random("move-tables")
    shared = 0
    for nodes, edges, hier, p, raw in cases(rng, 600, max_nodes=6, max_edges=12):
        req = normalize_request({**raw, "projection": p.identity})
        auto = paths.automaton(req["path"])
        states, _ = _path_states(p, auto)
        want = move_tables(p, auto)
        assert [None if s is None else s[1] for s in states] == want, raw["path"]
        for q, s in enumerate(states):
            if s is None:
                continue
            fwd = [bool(x) for x in want[q][0]]
            rev = [bool(x) for x in want[q][1]]
            assert [side[2] for side in s[0]] == [fwd, rev]
            assert [side[1:] for side in s[0]] == [side[1:] for side in _sides(p, fwd, rev)]
        keys = {}
        for q, moves in enumerate(auto.follow):
            if moves:
                keys.setdefault(tuple(moves), []).append(states[q])
        for group in keys.values():
            assert all(x is group[0] for x in group)
            shared += len(group) > 1
    assert shared >= 50
