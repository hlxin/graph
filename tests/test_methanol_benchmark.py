"""The methanol synthesis pre-1966 benchmark's checks refuse wrong answers: each check is given a correct answer, which it
accepts, and answers corrupted the ways a faulty engine could get them wrong, which it must refuse. Also its inputs'
pinning, its copies and its sampling."""

import copy
import gzip
import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from graph_runtime import COMPLETED

pytest.importorskip("networkx")
HERE = Path(__file__).resolve().parents[1] / "benchmarks" / "methanol-synthesis-pre1966"
spec = importlib.util.spec_from_file_location("methanol_benchmark", HERE / "run.py")
bench = importlib.util.module_from_spec(spec)
sys.modules["methanol_benchmark"] = bench
spec.loader.exec_module(bench)


class Answer(dict):
    """A result as a mapping (what the verifier reads) with the ``answer`` attribute the checks read."""

    @property
    def answer(self):
        return self["answer"]


@pytest.fixture(scope="module")
def world():
    snap, expected, inputs = bench.load()
    assert inputs["pinned"]
    p = bench.build(snap)
    base = bench.Index(snap)
    ctx = SimpleNamespace(g=snap, ix=base, base=base, expected=expected, k=1, seed=1966)
    return SimpleNamespace(snap=snap, expected=expected, p=p, ctx=ctx, verify=bench.Verifier(snap))


def run(world, req):
    times, res = bench.run_request(world.p, req, 1)
    return Answer(copy.deepcopy(res.to_dict()))


def item(items, label):
    return next(x for x in items if x[1] == label)


def test_pattern_checks_refuse_wrong_rows_tables_and_links(world):
    items = list(bench.w_patterns(world.ctx))
    _, _, req, check = item(items, "table q2b-inhibited-by")
    good = run(world, req)
    assert good.answer["count"] == 88 and check(good, world.verify) == []
    emptied = copy.deepcopy(good)
    emptied["answer"]["table"] = {"nodes": {v: [] for v in good.answer["table"]["nodes"]}, "links": []}
    assert check(emptied, bench.unchecked)                    # the count alone does not pass a table
    swapped = copy.deepcopy(good)
    col = swapped["answer"]["table"]["links"][0]
    col[0], col[1] = col[1], col[0]
    assert check(swapped, bench.unchecked)

    _, _, req, check = item(items, "rows q4-co2-feedstock")
    good = run(world, req)
    assert check(good, world.verify) == []
    moved = copy.deepcopy(good)
    row = next(r for r in moved["answer"]["rows"] if r["links"][2] is None)
    row["links"] = [None] + row["links"][:-1]                 # the same links, one position later
    oracle = next(p for p in world.expected["plans"] if p["name"] == "q4-co2-feedstock")["oracle"]
    assert bench.pattern_problems(moved.answer["rows"], req, oracle, 1) == []   # SCALE's digest cannot see positions ...
    assert check(moved, world.verify)                         # ... the verifier does

    _, _, req, check = item(items, "count q1-copper-lower-temperature")
    good = run(world, req)
    assert check(good, bench.unchecked) == []
    off = copy.deepcopy(good)
    off["answer"]["total"] += 1
    assert check(off, bench.unchecked)


def test_pattern_rows_on_copies_are_checked_copy_by_copy(world):
    plan = next(p for p in world.expected["plans"] if p["name"] == "q1-copper-lower-temperature")
    rows = list(run(world, {**plan["request"], "answer": "rows"}).answer["rows"])

    def lifted(i):
        return [{"nodes": {v: None if x is None else bench.lift(x, i, 4) for v, x in r["nodes"].items()},
                 "links": [None if x is None else bench.lift(x, i, 4) for x in r["links"]], "edges": {}} for r in rows]
    good = [r for i in range(4) for r in lifted(i)]
    assert bench.pattern_problems(good, plan["request"], plan["oracle"], 4) == []
    junk = [{"nodes": {v: "NOT_A_NODE" for v in r["nodes"]}, "links": ["NOT_AN_EDGE" for _ in r["links"]],
             "edges": {}} for r in good]
    assert bench.pattern_problems(junk, plan["request"], plan["oracle"], 4)       # the right count is not enough
    mixed = copy.deepcopy(good)
    mixed[0]["links"][0] = bench.lift(rows[0]["links"][0], 1, 4)
    assert bench.pattern_problems(mixed, plan["request"], plan["oracle"], 4)
    shuffled = good[:]
    shuffled[0], shuffled[-1] = shuffled[-1], shuffled[0]
    assert bench.pattern_problems(shuffled, plan["request"], plan["oracle"], 4)
    twice = lifted(0) + lifted(0) + lifted(2) + lifted(3)
    assert bench.pattern_problems(twice, plan["request"], plan["oracle"], 4)


def test_lineage_checks_refuse_wrong_lengths_counts_and_witnesses(world):
    items = list(bench.w_lineage(world.ctx))
    found = None
    for kind, label, req, check in items:
        if label.startswith("sample sources"):
            res = run(world, req)
            if res.answer["reached"]:
                found = (req, check, res)
                break
    req, check, good = found
    assert check(good, world.verify) == []
    longer = copy.deepcopy(good)
    longer["answer"]["reached"][0]["length"] = 999
    assert check(longer, bench.unchecked)
    bare = copy.deepcopy(good)
    bare["answer"]["tree"] = []
    assert check(bare, bench.unchecked) == [] and check(bare, world.verify)    # the witness is the verifier's
    none = copy.deepcopy(good)
    none["answer"]["reached"], none["answer"]["count"] = [], 0
    assert check(none, bench.unchecked)


def test_impact_oracle_lists_a_changed_node_a_cycle_reaches():
    nodes = [{"id": x, "types": ["T"]} for x in ("s", "a", "b")]
    edges = [{"id": "e1", "source": "s", "target": "s", "relation": "R"},        # s depends on itself
             {"id": "e2", "source": "a", "target": "s", "relation": "R"},
             {"id": "e3", "source": "b", "target": "a", "relation": "R"}]
    g = {"nodes": nodes, "edges": edges, "relations": ["R"], "node_types": ["T", "Source"],
         "type_parents": {"T": ["Source"]}, "relation_parents": {}}
    ix = bench.Index(g)
    ctx = SimpleNamespace(g=g, ix=ix, base=ix, k=1, seed=0)
    (kind, label, req, check), *_ = [x for x in bench.w_impact(ctx) if x[1] == "impact s"]
    p = bench.build(g)
    times, res = bench.run_request(p, req, 1)
    good = Answer(copy.deepcopy(res.to_dict()))
    assert {r["node"]: r["depth"] for r in good.answer["affected"]} == {"s": 1, "a": 1, "b": 2}
    assert check(good, bench.Verifier(g)) == []
    without = copy.deepcopy(good)
    without["answer"]["affected"] = [r for r in without["answer"]["affected"] if r["node"] != "s"]
    assert check(without, bench.unchecked)
    deeper = copy.deepcopy(good)
    deeper["answer"]["affected"][-1]["depth"] += 1
    assert check(deeper, bench.unchecked)


def test_support_and_paths_checks_refuse_wrong_answers(world):
    kind, label, req, check = next(iter(bench.w_support(world.ctx)))
    good = run(world, req)
    assert check(good, world.verify) == []
    if good.answer["lost"]:
        less = copy.deepcopy(good)
        less["answer"]["lost"] = less["answer"]["lost"][1:]
        assert check(less, bench.unchecked)
    items = list(bench.w_paths(world.ctx))
    for kind in ("regular", "shortest"):
        for k, label, req, check in items:
            if k != kind:
                continue
            res = run(world, req)
            if res.answer["found"]:
                assert check(res, world.verify) == []
                off = copy.deepcopy(res)
                if kind == "regular":
                    off["answer"]["witness"]["length"] += 1
                else:
                    off["answer"]["cost"] += 1
                assert check(off, bench.unchecked)
                break


def test_paths_ask_the_same_pairs_on_every_copy_count(world):
    def asked(k):
        g = bench.copies(world.snap, k)
        ctx = SimpleNamespace(g=g, ix=bench.Index(g), base=world.ctx.base, k=k, seed=1966)
        return [(kind, req["sources"][0], req["targets"][0]) for kind, _, req, _ in bench.w_paths(ctx)]
    one, four = asked(1), asked(4)
    same = [(kind, a, b) for kind, a, b in four if not kind.endswith("apart")]
    assert len(same) == len(one) == 2 * bench.PAIRS
    for (k1, a1, b1), (k4, a4, b4) in zip(one, same):
        assert k1 == k4 and a4.partition("~")[2] == a1 and b4.partition("~")[2] == b1
        assert a4.partition("~")[0] == b4.partition("~")[0]           # both ends in one copy
    apart = [(a, b) for kind, a, b in four if kind.endswith("apart")]
    assert len(apart) == 2 * bench.APART and all(a.partition("~")[0] != b.partition("~")[0] for a, b in apart)


def test_the_lock_covers_provenance(tmp_path, monkeypatch):
    real = bench.HERE
    (tmp_path / "data").mkdir()
    snap = json.load(gzip.open(real / "data" / f"{bench.GRAPH}.json.gz"))
    snap["licence"] = "fabricated"
    with gzip.open(tmp_path / "data" / f"{bench.GRAPH}.json.gz", "wt") as f:
        json.dump(snap, f)
    (tmp_path / "data" / "expected.json").write_text((real / "data" / "expected.json").read_text())
    (tmp_path / f"{bench.GRAPH}.lock.json").write_text((real / f"{bench.GRAPH}.lock.json").read_text())
    monkeypatch.setattr(bench, "HERE", tmp_path)
    with pytest.raises(SystemExit):
        bench.load()
    _, _, inputs = bench.load(repin=True)
    assert not inputs["pinned"] and inputs["lock"] is None
    assert set(inputs["mismatch"]) == {"snapshot_sha256", "licence"}


def test_the_verifier_sample_is_spread_over_each_kind():
    items = [("a", i) for i in range(100)] + [("b", i) for i in range(3)]
    chosen = bench.sampled(items, 5)
    assert chosen == bench.sampled(items, 5)
    assert sorted(i for i in chosen if i < 100) == [0, 25, 50, 74, 99]
    assert {100, 101, 102} <= chosen
    assert bench.sampled(items, 0) == set()


def test_a_projection_answers_the_same_each_repetition(world):
    times, res = bench.run_request(world.p, {"operation": "components", "scope": [
        {"relation": r, "direction": "forward"} for r in world.snap["relations"]], "connectivity": "weak"}, 2)
    assert len(times) == 2 and res.status == COMPLETED
