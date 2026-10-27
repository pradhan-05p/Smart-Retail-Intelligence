"""
State-transition level tests: the canonical OlapState and the pure operations.

No database is involved: operations are checked against a hand-built ViewIndex (the
members/cells a user can see), so these tests pin the transition rules themselves.
"""

from __future__ import annotations

import pytest
from pydantic import TypeAdapter, ValidationError

from src.olap import hierarchy as H
from src.olap.errors import CapabilityUnavailable, InvalidOperation, MemberNotVisible, SelectionConflict
from src.olap.operations import CellInfo, MemberInfo, Operation, ViewIndex, apply_operation
from src.olap.state import OlapState

OP = TypeAdapter(Operation)
DS = "ds_0123456789ab"


def ref(level, key):
    return {"level": level, "key": key}


def view(members, cells=(), geo_available=True):
    """members: {axis: [(level, key), ...]} -> ViewIndex with those members visible (+ Other)."""
    from src.olap.state import MemberRef

    index = {}
    for axis in H.AXES:
        entries = {}
        for level, key in members.get(axis, []):
            r = MemberRef(level=level, key=key)
            entries[r.id] = MemberInfo(r.id, "member", r)
        entries[H.OTHER_ID] = MemberInfo(H.OTHER_ID, "other", None)
        index[axis] = entries
    return ViewIndex(index, {c: CellInfo(c, "base", obs) for c, obs in cells}, geo_available)


YEARS = view({"time": [("year", "2010"), ("year", "2011")], "geo": [("country", "France"), ("country", None)],
              "product": [("product", "85123A"), ("product", "0042A")]})


def run(state, op, v=YEARS, initial=None):
    return apply_operation(state, OP.validate_python(op), v, initial).state


def base(**kw):
    return OlapState(dataset_id=DS, **kw)


# ── roll-up / drill-down ─────────────────────────────────────────────────────

def test_rollup_then_drilldown_restores_the_hierarchy():
    s0 = base()
    s1 = run(s0, {"op": "rollup", "axis": "time"})
    assert s1.levels.time == "all" and s1.focus is None
    s2 = run(s1, {"op": "drilldown", "axis": "time"}, view({}))
    assert s2 == s0
    for start in ("quarter", "month", "day"):
        s = base(levels={"time": start})
        up = run(s, {"op": "rollup", "axis": "time"})
        assert up.levels.time == H.parent_level("time", start)
        assert run(up, {"op": "drilldown", "axis": "time"}) == s
    g = run(s0, {"op": "rollup", "axis": "geo"})
    assert g.levels.geo == "all" and run(g, {"op": "drilldown", "axis": "geo"}, view({})) == s0


def test_member_drilldown_mixes_levels_and_up_restores():
    s0 = base()
    s1 = run(s0, {"op": "drilldown", "axis": "time", "member": ref("year", "2010")})
    assert s1.expanded.time == ("2010",)
    assert s1.focus.kind == "drill" and s1.focus.member.key == "2010"
    q = view({"time": [("quarter", "2010-Q4"), ("year", "2011")]})
    s2 = run(s1, {"op": "drilldown", "axis": "time", "member": ref("quarter", "2010-Q4")}, q)
    assert s2.expanded.time == ("2010", "2010-Q4")
    m = view({"time": [("month", "2010-11"), ("month", "2010-12"), ("year", "2011")]})
    # "Up" on the focused member collapses it (and only it)
    up = run(s2, {"op": "rollup", "axis": "time", "member": ref("quarter", "2010-Q4")}, m)
    assert up.expanded.time == ("2010",) and up.focus is None
    # roll-up without a member collapses the deepest expansions first, then the base level
    deepest = run(s2, {"op": "rollup", "axis": "time"}, m)
    assert deepest.expanded.time == ("2010",)
    assert run(deepest, {"op": "rollup", "axis": "time"}, q).expanded.time == ()
    # roll-up of a child collapses its parent
    child = run(s2, {"op": "rollup", "axis": "time", "member": ref("month", "2010-11")}, m)
    assert child.expanded.time == ("2010",)


def test_drilldown_whole_axis_keeps_only_consistent_expansions():
    s = base(expanded={"time": ["2010", "2010-Q4"]})
    s2 = run(s, {"op": "drilldown", "axis": "time"})
    assert s2.levels.time == "quarter" and s2.expanded.time == ("2010-Q4",)


def test_drilldown_limits():
    with pytest.raises(InvalidOperation):
        run(base(levels={"time": "day"}), {"op": "drilldown", "axis": "time"})
    with pytest.raises(InvalidOperation):
        run(base(), {"op": "drilldown", "axis": "product", "member": ref("product", "85123A")})
    with pytest.raises(InvalidOperation):
        run(base(), {"op": "drilldown", "axis": "geo"})  # country is the finest geography level
    with pytest.raises(CapabilityUnavailable):
        run(base(levels={"geo": "all"}), {"op": "drilldown", "axis": "geo"}, view({}, geo_available=False))
    with pytest.raises(MemberNotVisible):
        run(base(), {"op": "drilldown", "axis": "time", "member": ref("year", "2012")})
    with pytest.raises(InvalidOperation):
        run(base(levels={"time": "all"}), {"op": "rollup", "axis": "time"}, view({}))
    with pytest.raises(InvalidOperation):  # base-level member: roll the whole axis up instead
        run(base(), {"op": "rollup", "axis": "time", "member": ref("year", "2010")})


# ── slice / dice ─────────────────────────────────────────────────────────────

def test_slice_and_clear_restore_the_original_state():
    for s0 in (base(), run(base(), {"op": "drilldown", "axis": "time", "member": ref("year", "2010")})):
        v = view({"time": [("quarter", "2010-Q4"), ("year", "2011")], "geo": [("country", "France"), ("country", None)]}) \
            if s0.expanded.time else YEARS
        s1 = run(s0, {"op": "slice", "axis": "geo", "member": ref("country", "France")}, v)
        assert s1.selection.kind == "slice" and s1.selection.member.key == "France"
        assert s1.focus == s0.focus  # a drill focus on another axis survives
        assert run(s1, {"op": "clear_selection"}, v) == s0
    unknown = run(base(), {"op": "slice", "axis": "geo", "member": ref("country", None)})
    assert unknown.selection.member.key is None and unknown.selection.member.id == "country=~null"


def test_selection_rules():
    with pytest.raises(MemberNotVisible):
        run(base(), {"op": "slice", "axis": "geo", "member": ref("country", "Spain")})
    with pytest.raises(InvalidOperation):
        run(base(levels={"geo": "all"}), {"op": "slice", "axis": "geo", "member": ref("country", "France")})
    s = run(base(), {"op": "slice", "axis": "time", "member": ref("year", "2010")})
    with pytest.raises(SelectionConflict):
        run(s, {"op": "drilldown", "axis": "time", "member": ref("year", "2010")})
    with pytest.raises(SelectionConflict):
        run(s, {"op": "rollup", "axis": "time"})
    assert run(s, {"op": "rollup", "axis": "geo"}).levels.geo == "all"  # other axes are free
    with pytest.raises(InvalidOperation):
        run(base(), {"op": "clear_selection"})


def test_dice_needs_two_axes_and_is_canonical():
    with pytest.raises(InvalidOperation):
        run(base(), {"op": "dice", "geo": [ref("country", "France")]})
    a = run(base(), {"op": "dice", "geo": [ref("country", "France"), ref("country", None)],
                     "product": [ref("product", "85123A"), ref("product", "0042A")]})
    b = run(base(), {"op": "dice", "product": [ref("product", "0042A"), ref("product", "85123A")],
                     "geo": [ref("country", None), ref("country", "France")]})
    assert a == b and a.query_key() == b.query_key()
    assert run(a, {"op": "clear_selection"}) == base()


# ── pivot / cube / focus / settings ──────────────────────────────────────────

def test_pivot_twice_restores_axis_order():
    s0 = base()
    for pair in (("time", "geo"), ("geo", "product"), ("time", "product")):
        s1 = run(s0, {"op": "pivot", "swap": list(pair)})
        assert s1.axis_order != s0.axis_order and sorted(s1.axis_order) == sorted(s0.axis_order)
        assert run(s1, {"op": "pivot", "swap": list(pair)}) == s0
    r = s0
    for _ in range(3):
        r = run(r, {"op": "pivot", "rotate": "forward"})
    assert r == s0
    assert run(run(s0, {"op": "pivot", "rotate": "forward"}), {"op": "pivot", "rotate": "backward"}) == s0
    with pytest.raises(ValidationError):
        OP.validate_python({"op": "pivot", "swap": ["time", "time"]})


def test_cube_focus_and_settings():
    cell = {"time": "year=2010", "geo": "~all", "product": "~all"}
    cid = "time:year=2010|geo:~all|product:~all"
    v = view({}, cells=[(cid, True), ("time:year=2011|geo:~all|product:~all", False)])
    s = run(base(), {"op": "cube", "show_totals": True})
    f = run(s, {"op": "focus_cell", "cell": cell}, v)
    assert f.focus.kind == "cell" and f.query_key() == s.query_key()  # focus never changes the query
    assert run(f, {"op": "cube", "show_totals": False}).focus is None  # the focused total disappears
    with pytest.raises(InvalidOperation):
        run(s, {"op": "focus_cell", "cell": {**cell, "time": "year=2011"}}, v)  # no lines: nothing to focus
    with pytest.raises(MemberNotVisible):
        run(s, {"op": "focus_cell", "cell": {**cell, "time": "year=2012"}}, v)
    assert run(f, {"op": "clear_focus"}).focus is None
    assert run(f, {"op": "set_measure", "measure": "invoices"}).focus is None
    assert run(f, {"op": "set_top_n", "product": 3}).top_n.product == 3
    assert run(f, {"op": "set_view", "hide_context": True}).focus == f.focus
    d = run(base(), {"op": "drilldown", "axis": "time", "member": ref("year", "2010")})
    assert run(d, {"op": "set_measure", "measure": "quantity"}).focus == d.focus  # drill focus survives
    initial = base(levels={"time": "quarter"})
    assert run(f, {"op": "reset"}, initial=initial) == initial


def test_operations_are_deterministic():
    ops = [{"op": "rollup", "axis": "geo"}, {"op": "pivot", "rotate": "forward"},
           {"op": "drilldown", "axis": "time", "member": ref("year", "2011")},
           {"op": "slice", "axis": "product", "member": ref("product", "0042A")}]
    a = b = base()
    for op in ops:
        a, b = run(a, op), run(b, op)
        assert a == b and a.model_dump() == b.model_dump()


# ── validation & canonical form ─────────────────────────────────────────────

@pytest.mark.parametrize("bad", [
    {"levels": {"time": "week"}},
    {"unknown_field": 1},
    {"top_n": {"time": 0}},
    {"top_n": {"product": 10000}},
    {"axis_order": ["time", "time", "geo"]},
    {"expanded": {"time": ["2010-Q4"]}},                       # parent year not expanded
    {"expanded": {"time": ["2010-01-05"]}},                    # days cannot be expanded
    {"expanded": {"geo": ["France"]}},
    {"levels": {"time": "all"}, "expanded": {"time": ["2010"]}},
    {"selection": {"kind": "slice", "axis": "time", "member": {"level": "quarter", "key": "2010-Q5"}}},
    {"selection": {"kind": "slice", "axis": "time", "member": {"level": "month", "key": "2010-13"}}},
    {"selection": {"kind": "slice", "axis": "time", "member": {"level": "day", "key": "2010-02-30"}}},
    {"selection": {"kind": "slice", "axis": "time", "member": {"level": "quarter", "key": "2010-Q1"}}},  # not shown
    {"selection": {"kind": "slice", "axis": "geo", "member": {"level": "product", "key": "X"}}},
    {"selection": {"kind": "slice", "axis": "product", "member": {"level": "product", "key": None}}},
    {"selection": {"kind": "dice", "geo": [{"level": "country", "key": "France"}]}},
    {"customers": ["1", "1"]},
    {"focus": {"kind": "drill", "axis": "time", "member": {"level": "year", "key": "2010"}}},  # not expanded
    {"focus": {"kind": "cell", "cell": {"time": "year=2010|x", "geo": "~all", "product": "~all"}}},
])
def test_invalid_states_are_rejected(bad):
    with pytest.raises(ValidationError):
        OlapState.model_validate({"dataset_id": DS, **bad})


def test_canonical_form_and_query_key():
    a = OlapState.model_validate({"dataset_id": DS, "customers": ["b", None, "a"], "levels": {"time": "year"},
                                  "expanded": {"time": ["2011", "2010", "2010-Q4"]}})
    b = OlapState.model_validate({"dataset_id": DS, "customers": [None, "a", "b"],
                                  "expanded": {"time": ["2010", "2010-Q4", "2011"]}})
    assert a == b and a.customers == (None, "a", "b") and a.expanded.time == ("2010", "2010-Q4", "2011")
    assert a.query_key() == b.query_key()
    view_only = a.model_copy(update={"height_mode": "log", "hide_context": True})
    assert view_only.query_key() == a.query_key()
    assert a.model_copy(update={"measure": "invoices"}).query_key() != a.query_key()


def test_member_ids_are_collision_free():
    samples = ["85123A", "0042A", "A|B", "a=b", "100%", "~other", "~all", "x~y", "tab\there", "Unknown"]
    ids = {H.member_id("product", s) for s in samples}
    assert len(ids) == len(samples)
    assert H.OTHER_ID not in ids and H.ALL_ID not in ids
    for s in samples:
        assert H.parse_member_id(H.member_id("product", s)) == ("product", s)
    assert H.member_id("country", None) == "country=~null" != H.member_id("country", "~null")
    # the same examples are asserted for the browser implementation in tests/js/olap_core.test.cjs
    assert H.member_id("product", "A|B") == "product=A%7CB"
    assert H.member_id("product", "a=b") == "product=a%3Db"
    assert H.member_id("product", "100%") == "product=100%25"
    assert H.member_id("product", "~other") == "product=%7Eother"
    assert H.member_id("product", "tab\there") == "product=tab%09here"


def test_time_hierarchy_helpers():
    assert H.time_parent("2011-02-28") == "2011-02" and H.time_parent("2011-02") == "2011-Q1"
    assert H.time_parent("2011-Q1") == "2011" and H.time_parent("2011") is None
    assert H.time_children("2011-Q4") == ["2011-10", "2011-11", "2011-12"]
    assert len(H.time_children("2012-02")) == 29 and len(H.time_children("2011-02")) == 28
    keys = ["2011", "2010-Q4", "2010-11", "2010-12-05", "2010"]
    assert sorted(keys, key=H.time_sort_key) == ["2010", "2010-Q4", "2010-11", "2010-12-05", "2011"]
