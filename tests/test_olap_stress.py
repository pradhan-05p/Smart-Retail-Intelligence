"""
Randomised stress sequence over the OLAP API: 60+ valid operations chosen from what the
current view offers, each checked against the oracle, with periodic cache-cold
re-evaluation (determinism / no drift) and a final replay of the first state.
"""

from __future__ import annotations

import random

import pytest
from fastapi.testclient import TestClient

from src.app.main import app
from src.olap import engine
from src.olap import hierarchy as H
from tests.olap_fixtures import as_numbers, totals
from tests.test_olap_engine import check_base_cells, initial, member_of, members, query, ref

client = TestClient(app)


def choose_operation(rng, state, result, customers, geo_available=True):
    sel = state["selection"]
    sel_axes = set()
    if sel:
        sel_axes = {sel["axis"]} if sel["kind"] == "slice" else {a for a in H.AXES if sel.get(a)}
    open_axes = [a for a in H.AXES if not result["axes"][a]["collapsed"]]
    ops = []
    for axis in H.AXES:
        if axis in sel_axes or (axis == "geo" and not geo_available):
            continue
        ax = result["axes"][axis]
        if not ax["collapsed"] or (axis == "time" and state["expanded"]["time"]):
            ops.append({"op": "rollup", "axis": axis})
        level = state["levels"][axis]
        if ax["collapsed"] or H.child_level(axis, level):
            ops.append({"op": "drilldown", "axis": axis})
        for m in members(result, axis):
            if m["can_drill"]:
                ops.append({"op": "drilldown", "axis": axis, "member": ref(m)})
                break
        if axis == "time" and state["expanded"]["time"]:
            key = state["expanded"]["time"][-1]
            ops.append({"op": "rollup", "axis": "time", "member": {"level": H.time_level_of(key), "key": key}})
    for axis in open_axes:
        ms = members(result, axis)
        if ms:
            ops.append({"op": "slice", "axis": axis, "member": ref(rng.choice(ms))})
    if len(open_axes) >= 2:
        picked = rng.sample(open_axes, 2)
        op = {"op": "dice"}
        for axis in picked:
            ms = members(result, axis)
            op[axis] = [ref(m) for m in rng.sample(ms, min(len(ms), rng.randint(1, 3)))]
        ops.append(op)
    if sel:
        ops += [{"op": "clear_selection"}] * 3
    ops.append({"op": "pivot", "swap": rng.sample(list(H.AXES), 2)})
    ops.append({"op": "pivot", "rotate": rng.choice(["forward", "backward"])})
    ops.append({"op": "cube", "show_totals": not state["show_totals"]})
    observed = [c for c in result["cells"] if c["observed"]]
    if observed:
        ops.append({"op": "focus_cell", "cell": rng.choice(observed)["coords"]})
    if state["focus"]:
        ops.append({"op": "clear_focus"})
    ops.append({"op": "set_measure", "measure": rng.choice(["revenue", "quantity", "invoices"])})
    ops.append({"op": "set_top_n", rng.choice(list(H.AXES)): rng.randint(2, 12)})
    ops.append({"op": "set_view", "height_mode": rng.choice(["uniform", "linear", "sqrt", "log"]),
                "hide_context": rng.random() < 0.5})
    if customers:
        ops.append({"op": "filter_customers", "customers": rng.sample(customers, rng.randint(0, min(3, len(customers))))})
    if rng.random() < 0.05:
        ops.append({"op": "reset"})
    return rng.choice(ops)


def selected_rows(rows, state):
    sel = state["selection"]
    if not sel:
        return rows
    keep = {}
    if sel["kind"] == "slice":
        keep[sel["axis"]] = {H.member_id(sel["member"]["level"], sel["member"]["key"])}
    else:
        for axis in H.AXES:
            if sel.get(axis):
                keep[axis] = {H.member_id(m["level"], m["key"]) for m in sel[axis]}
    return [r for r in rows if all(member_of(r, a, state) in ids for a, ids in keep.items())]


@pytest.mark.parametrize("fixture,steps,seed", [("olap_alpha", 60, 20261027), ("olap_wide", 25, 7),
                                               ("olap_nogeo", 20, 11)])
def test_random_operation_sequence(fixture, steps, seed, request):
    ds, rows = request.getfixturevalue(fixture)
    rng = random.Random(seed)
    customers = sorted({r.customer for r in rows if r.customer})[:12]
    geo_available = client.get("/api/olap/meta", params={"dataset_id": ds}).json()["capabilities"]["geo"]["available"]
    state = initial(ds)
    result = query(state)
    first = (state, [(c["id"], c["revenue"], c["invoices"]) for c in result["cells"]])
    seen_ops = set()
    for step in range(steps):
        op = choose_operation(rng, state, result, customers, geo_available)
        res = client.post("/api/olap/operate", json={"state": state, "operation": op, "known_result_key": result["query_key"]})
        assert res.status_code == 200, (step, op, res.text)
        body = res.json()
        seen_ops.add(op["op"])
        state = body["state"]
        result = body["result"] or result
        assert result["query_key"] == body["result_key"]
        scoped = [r for r in rows if not state["customers"] or r.customer in state["customers"]]
        assert result["integrity"]["passed"], (step, op, [c for c in result["integrity"]["checks"] if not c["passed"]])
        assert as_numbers(result["totals"]) == totals(scoped), (step, op)
        if state["selection"]:
            assert as_numbers(result["selection"]["totals"]) == totals(selected_rows(scoped, state)), (step, op)
        rec = body["operation"]["reconciliation"]
        if rec:
            assert rec["passed"], (step, op, rec)
        if step % 10 == 9:
            check_base_cells(scoped, state, result)
            engine.clear_caches()
            fresh = query(state)  # cache-cold re-evaluation: identical cells, no drift
            assert [(c["id"], c["revenue"], c["invoices"]) for c in fresh["cells"]] == \
                [(c["id"], c["revenue"], c["invoices"]) for c in result["cells"]]
    replay = query(first[0])
    assert [(c["id"], c["revenue"], c["invoices"]) for c in replay["cells"]] == first[1]
    if fixture == "olap_alpha":
        assert {"rollup", "drilldown", "slice", "dice", "pivot", "cube"} <= seen_ops, seen_ops
