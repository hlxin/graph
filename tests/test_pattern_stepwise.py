"""What a consumer that evaluates a tree pattern step by step reads: prefix counts (``prefixes: true``), each step's
rows, the pattern up to it with no later step pruning, and the rows it leaves unbound; and the rows as columns
(``answer: table``), the same rows as ``answer: rows`` without an object per row."""

import random

import pytest

from graph_runtime import COMPLETED, INTERRUPTED, Projection, execute, json_schema
from graph_runtime.errors import RequestError
from oracle import RELATIONS, TYPES, node_id, pattern_rows, random_graph
from test_pattern import EDGES, FORMULATION, NODES, TESTS, USES, random_pattern


def stepwise(nodes, edges, match, steps):
    """The rows after each step, and the rows each step leaves unbound, by the brute-force oracle on each prefix."""
    out = []
    for k in range(1, len(steps) + 1):
        rows = pattern_rows(nodes, edges, match, steps[:k])
        out.append({"total": len(rows), "unbound": sum(1 for b, _ in rows if b[steps[k - 1]["var"]] is None)})
    return out


def test_prefixes_match_the_oracle_on_every_prefix():
    rng = random.Random("prefixes")
    checked = 0
    for _ in range(400):
        nodes, edges = random_graph(rng, max_nodes=6, max_edges=12)
        p = Projection.build(nodes=nodes, edges=edges, relations=RELATIONS, node_types=TYPES)
        match, steps = random_pattern(rng, [node_id(n) for n in nodes])
        want = stepwise(nodes, edges, match, steps)
        for answer in ("rows", "count", "exists"):
            res = execute(p, p.request("pattern", match=match, steps=steps, answer=answer, prefixes=True,
                                       limits={"max_results": 10**6}))
            assert res.status == COMPLETED, res.error
            assert [dict(x) for x in res.answer["prefixes"]] == want
            if steps:
                assert res.answer["prefixes"][-1]["total"] == res.answer["total"]
        checked += sum(x["total"] for x in want)
    assert checked > 500


def test_a_prefix_counts_rows_a_later_step_prunes():
    p = Projection.build(nodes=NODES, edges=EDGES)
    component = {"from": "catalyst", "var": "species", "scope": [("HAS_COMPONENT", "forward")]}
    res = execute(p, p.request("pattern", match=TESTS, steps=[USES, FORMULATION, component], prefixes=True))
    # t1 uses s1 and s2, t2 uses s2: three rows after the first step; only s1 has a formulation, whose catalyst has
    # three component links (h1, and h2 and h3 to zn)
    assert [dict(x) for x in res.answer["prefixes"]] == [{"total": 3, "unbound": 0}, {"total": 1, "unbound": 0},
                                                         {"total": 3, "unbound": 0}]
    assert res.answer["total"] == 3


def test_prefixes_are_asked_for_and_only_of_tree_patterns():
    p = Projection.build(nodes=NODES, edges=EDGES)
    res = execute(p, p.request("pattern", match=TESTS, steps=[USES]))
    assert "prefixes" not in res.answer
    with pytest.raises(RequestError):
        p.request("pattern", match=TESTS, steps=[USES], prefixes=True, injective=True)
    with pytest.raises(RequestError):
        p.request("pattern", match=TESTS, steps=[USES, {"from": "sample", "to": "test", "scope": [("USES", "reverse")]}],
                  prefixes=True)


def test_prefixes_are_unknown_when_discovery_stops_and_kept_when_listing_stops():
    p = Projection.build(nodes=NODES, edges=EDGES)
    stopped = execute(p, p.request("pattern", match=TESTS, steps=[USES], prefixes=True, limits={"max_expansions": 0}))
    assert stopped.status == INTERRUPTED and stopped.answer["prefixes"] is None
    capped = execute(p, p.request("pattern", match=TESTS, steps=[USES], prefixes=True, limits={"max_results": 1}))
    assert capped.status == INTERRUPTED and [dict(x) for x in capped.answer["prefixes"]] == [{"total": 3, "unbound": 0}]


def test_prefix_results_validate_against_the_schema():
    jsonschema = pytest.importorskip("jsonschema")
    validator = jsonschema.Draft202012Validator(json_schema("result"))
    p = Projection.build(nodes=NODES, edges=EDGES)
    for answer in ("rows", "count", "exists"):
        res = execute(p, p.request("pattern", match=TESTS, steps=[USES, {**FORMULATION, "optional": True}],
                                   answer=answer, prefixes=True))
        assert list(validator.iter_errors(res.to_dict())) == []
    res = execute(p, p.request("pattern", match=TESTS, steps=[USES], prefixes=True, limits={"max_expansions": 0}))
    assert list(validator.iter_errors(res.to_dict())) == []


def test_a_table_holds_the_rows_as_columns():
    from graph_runtime import verify_result
    rng = random.Random("tables")
    for _ in range(300):
        nodes, edges = random_graph(rng, max_nodes=6, max_edges=12)
        p = Projection.build(nodes=nodes, edges=edges, relations=RELATIONS, node_types=TYPES)
        match, steps = random_pattern(rng, [node_id(n) for n in nodes])
        rows = execute(p, p.request("pattern", match=match, steps=steps, limits={"max_results": 10**6}))
        table = execute(p, p.request("pattern", match=match, steps=steps, answer="table", limits={"max_results": 10**6}))
        assert table.status == COMPLETED and table.answer["rows"] == () and table.answer["count"] == rows.answer["count"]
        t = table.answer["table"]
        names = [match["var"]] + [s["var"] for s in steps]
        assert [{v: t["nodes"][v][i] for v in names} for i in range(table.answer["count"])] \
            == [dict(r["nodes"]) for r in rows.answer["rows"]]
        assert [[c[i] for c in t["links"]] for i in range(table.answer["count"])] \
            == [list(r["links"]) for r in rows.answer["rows"]]
        assert verify_result(table, nodes=nodes, edges=edges) == []


def test_a_table_cut_by_max_results_keeps_the_first_rows():
    p = Projection.build(nodes=NODES, edges=EDGES)
    res = execute(p, p.request("pattern", match=TESTS, steps=[USES], answer="table", limits={"max_results": 2}))
    assert res.status == INTERRUPTED and res.answer["total"] == 3 and res.answer["count"] == 2
    assert list(res.answer["table"]["nodes"]["sample"]) == ["s1", "s2"]
    with pytest.raises(RequestError):
        p.request("pattern", match=TESTS, steps=[USES], answer="table", injective=True)
