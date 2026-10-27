"""
SQL- and API-level tests of the OLAP engine against independent oracles.

Every expected number is computed from the fixture rows with plain Decimal
arithmetic in tests/olap_fixtures.py; nothing is taken from the engine itself.
Responses are also validated against the documented contract models.
"""

from __future__ import annotations

import copy
from decimal import ROUND_HALF_UP, Decimal

import pytest
from fastapi.testclient import TestClient

from src.app.main import app
from src.app.schemas.olap_schemas import MetaResponse, OperateResponse, QueryResponse
from src.olap import engine
from src.olap import hierarchy as H
from src.olap import sql as Q
from src.olap.state import OlapState
from tests.olap_fixtures import as_numbers, group, totals

client = TestClient(app)


# ── helpers ──────────────────────────────────────────────────────────────────

def meta(ds):
    res = client.get("/api/olap/meta", params={"dataset_id": ds})
    assert res.status_code == 200, res.text
    MetaResponse.model_validate(res.json())
    return res.json()


def initial(ds, **updates):
    state = copy.deepcopy(meta(ds)["initial_state"])
    for key, value in updates.items():
        if isinstance(value, dict) and isinstance(state.get(key), dict):
            state[key].update(value)
        else:
            state[key] = value
    return state


def query(state):
    res = client.post("/api/olap/query", json={"state": state})
    assert res.status_code == 200, res.text
    body = res.json()
    QueryResponse.model_validate(body)
    return body["result"]


def operate(state, op, expect=200, known=None):
    res = client.post("/api/olap/operate", json={"state": state, "operation": op, "known_result_key": known})
    assert res.status_code == expect, res.text
    body = res.json()
    if expect == 200:
        OperateResponse.model_validate(body)
    return body


def members(result, axis, kind="member"):
    return [m for m in result["axes"][axis]["members"] if m["kind"] == kind]


def find(result, axis, key):
    return next(m for m in members(result, axis) if m["key"] == key)


def ref(m):
    return {"level": m["level"], "key": m["key"]}


def member_of(row, axis, state):
    level = state["levels"][axis]
    if level == "all":
        return H.ALL_ID
    if axis == "time":
        key = row.time_key(level)
        while key in state["expanded"]["time"]:
            key = row.time_key(H.child_level("time", H.time_level_of(key)))
        return H.member_id(H.time_level_of(key), key)
    return H.member_id("country", row.country) if axis == "geo" else H.member_id("product", row.stock_code)


def bucket(row, axis, state, result):
    mid = member_of(row, axis, state)
    if mid == H.ALL_ID:
        return mid
    visible = {m["id"] for m in members(result, axis)}
    return mid if mid in visible else H.OTHER_ID


def oracle_cells(rows, state, result, aggregated=()):
    def key(r):
        return tuple(H.ALL_ID if a in aggregated else bucket(r, a, state, result) for a in H.AXES)
    return group(rows, key)


def check_base_cells(rows, state, result):
    expected = oracle_cells(rows, state, result)
    seen = 0
    for cell in result["cells"]:
        if cell["kind"] != "base":
            continue
        coord = tuple(cell["coords"][a] for a in H.AXES)
        if cell["observed"]:
            assert as_numbers(cell) == expected[coord], coord
            seen += 1
        else:
            assert coord not in expected, coord
            assert cell["revenue"] is None and cell["quantity"] is None and cell["invoices"] is None
            assert cell["lines"] == 0
    assert seen == len(expected)  # every combination with lines is displayed exactly once


def money(value) -> str:
    return str(Decimal(value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


# ── capabilities & initial state ─────────────────────────────────────────────

def test_meta_is_data_driven(olap_alpha, olap_nogeo):
    ds, rows = olap_alpha
    m = meta(ds)
    caps = m["capabilities"]
    assert caps["time"]["levels"] == {"year": 2, "quarter": 2, "month": 5, "day": len({r.day for r in rows})}
    assert caps["time"]["date_from"] == min(r.day for r in rows) and caps["time"]["date_to"] == max(r.day for r in rows)
    assert m["initial_state"]["levels"] == {"time": "year", "geo": "country", "product": "product"}
    assert caps["geo"]["available"] and caps["geo"]["unknown_lines"] == sum(1 for r in rows if r.country is None)
    assert caps["product"]["members"] == len({r.stock_code for r in rows})
    assert caps["cancellations"]["lines"] == sum(1 for r in rows if r.invoice.startswith("C"))
    nd, _ = olap_nogeo
    nm = meta(nd)
    assert not nm["capabilities"]["geo"]["available"] and "No country column" in nm["capabilities"]["geo"]["reason"]
    assert not nm["capabilities"]["customer"]["available"]
    assert nm["initial_state"]["levels"]["geo"] == "all"
    assert nm["initial_state"]["levels"]["time"] == "quarter"  # one year of data: the coarsest level with 2+ members


# ── invariant 1, 2, 9, 11: totals, cells, grouping flags, missing vs zero ────

def test_grand_totals_match_fact_table_and_oracle(olap_alpha):
    ds, rows = olap_alpha
    state = initial(ds)
    result = query(state)
    expect = totals(rows)
    assert as_numbers(result["totals"]) == expect
    kpi = client.get("/api/olap/kpis", params={"dataset_id": ds}).json()
    assert Decimal(kpi["revenue"]) == expect["revenue"] and kpi["invoices"] == expect["invoices"]
    assert kpi["lines"] == expect["lines"] and Decimal(kpi["quantity"]) == expect["quantity"]
    assert result["integrity"]["passed"] and all(c["passed"] for c in result["integrity"]["checks"])
    values = {c["id"]: c["values"] for c in result["integrity"]["checks"]}
    rev = values["grand_total.revenue"]
    assert {Decimal(v) for v in rev.values()} == {expect["revenue"]}
    assert values["grand_total.invoices"]["base_table"] == expect["invoices"]
    check_base_cells(rows, state, result)


@pytest.mark.parametrize("level", ["year", "quarter", "month", "day"])
def test_base_cells_match_oracle_at_every_time_level(olap_alpha, level):
    ds, rows = olap_alpha
    state = initial(ds, levels={"time": level}, top_n={"time": 25, "product": 6})
    result = query(state)
    check_base_cells(rows, state, result)
    assert as_numbers(result["totals"]) == totals(rows)
    assert result["integrity"]["passed"]
    observed = {r.time_key(level) for r in rows}
    time_axis = result["axes"]["time"]
    assert time_axis["member_count"] == len(observed)  # members come from the data, not from a calendar
    assert [m["key"] for m in members(result, "time")] == sorted(m["key"] for m in members(result, "time"))


def test_cube_totals_use_grouping_flags_and_reconcile(olap_alpha):
    ds, rows = olap_alpha
    state = initial(ds, show_totals=True, top_n={"product": 5})
    result = query(state)
    cells = {c["id"]: c for c in result["cells"]}
    kinds = {c["kind"] for c in result["cells"]}
    assert kinds == {"base", "subtotal", "grand_total"}
    for aggregated in [("time",), ("geo",), ("product",), ("time", "geo"), ("time", "product"), ("geo", "product"),
                       ("time", "geo", "product")]:
        expected = oracle_cells(rows, state, result, aggregated)
        for coord, values in expected.items():
            cell = cells[H.cell_id(dict(zip(H.AXES, coord)))]
            assert cell["kind"] == ("grand_total" if len(aggregated) == 3 else "subtotal")
            assert as_numbers(cell) == values, (aggregated, coord)
    # The Unknown country (a genuine NULL) is a real member, distinct from the geo subtotal and from a
    # country literally named "Unknown".
    unknown = find(result, "geo", None)
    named = find(result, "geo", "Unknown")
    assert unknown["id"] == "country=~null" and named["id"] == "country=Unknown" and unknown["label"] != named["key"]
    any_t, any_p = members(result, "time")[0]["id"], members(result, "product")[0]["id"]
    null_cell = cells[H.cell_id({"time": any_t, "geo": unknown["id"], "product": H.ALL_ID})]
    total_cell = cells[H.cell_id({"time": any_t, "geo": H.ALL_ID, "product": H.ALL_ID})]
    assert null_cell["kind"] == "subtotal" and total_cell["kind"] == "subtotal" and null_cell["id"] != total_cell["id"]
    assert as_numbers(null_cell) == totals(r for r in rows if r.country is None and member_of(r, "time", state) == any_t)
    assert as_numbers(cells[H.cell_id({"time": H.ALL_ID, "geo": named["id"], "product": H.ALL_ID})]) == \
        totals(r for r in rows if r.country == "Unknown")
    sub = next(c for c in result["integrity"]["checks"] if c["id"] == "cube.subtotals")
    assert sub["passed"] and sub["values"]["mismatches"] == 0 and sub["values"]["subtotals_checked"] > 0
    assert cells[H.cell_id({"time": any_t, "geo": H.ALL_ID, "product": any_p})]["kind"] == "subtotal"


def test_missing_and_zero_valued_combinations_are_distinct(olap_alpha):
    ds, rows = olap_alpha
    result = query(initial(ds, top_n={"product": 25}))
    cells = {c["id"]: c for c in result["cells"]}
    zero = cells[H.cell_id({"time": "year=2011", "geo": "country=France", "product": "product=ZERO1"})]
    assert zero["observed"] and zero["lines"] == 2 and zero["invoices"] == 2
    assert Decimal(zero["revenue"]) == 0 and Decimal(zero["quantity"]) == 0
    missing = cells[H.cell_id({"time": "year=2010", "geo": "country=France", "product": "product=ZERO1"})]
    assert not missing["observed"] and missing["lines"] == 0 and missing["revenue"] is None
    germany_2010 = cells[H.cell_id({"time": "year=2010", "geo": "country=Germany", "product": "product=22423"})]
    assert not germany_2010["observed"]  # sparse member: Germany only trades in February 2011
    assert result["grid"]["missing"] == sum(1 for c in result["cells"] if not c["observed"])


def test_revenue_precision_is_exact_at_every_level(olap_alpha):
    ds, rows = olap_alpha
    pads = [r for r in rows if r.stock_code == "PADS"]
    assert pads and any(r.revenue != r.revenue.quantize(Decimal("0.01")) for r in rows)
    for level in ("year", "quarter", "month", "day"):
        state = initial(ds, levels={"time": level}, top_n={"time": 25, "product": 25})
        result = query(state)
        assert Decimal(result["totals"]["revenue"]) == totals(rows)["revenue"]
        pads_cells = [c for c in result["cells"] if c["coords"]["product"] == "product=PADS" and c["observed"]]
        assert sum(Decimal(c["revenue"]) for c in pads_cells) == totals(pads)["revenue"]
        assert all(len(c["revenue"].split(".")[1]) == 6 for c in pads_cells)  # full warehouse scale, no rounding


def test_invoices_are_distinct_at_each_grain(olap_alpha):
    ds, rows = olap_alpha
    state = initial(ds, levels={"time": "all"}, top_n={"product": 25, "geo": 25})
    result = query(state)
    base = [c for c in result["cells"] if c["observed"]]
    total = len({r.invoice for r in rows})
    assert result["totals"]["invoices"] == total
    assert sum(c["invoices"] for c in base) > total  # multi-product invoices are counted once per cell
    by_year = group(rows, lambda r: r.year)
    assert sum(v["invoices"] for v in by_year.values()) == total + 1  # invoice 590001 spans 2010 and 2011
    check = next(c for c in result["integrity"]["checks"] if c["id"] == "grand_total.invoices")
    assert check["passed"] and check["values"]["sum_of_cells"] == sum(c["invoices"] for c in base)


# ── invariants 2, 3, 6: roll-up, drill-down, reconciliation ──────────────────

def test_rollup_and_drilldown_reconcile_in_sql(olap_alpha):
    ds, rows = olap_alpha
    s0 = initial(ds)
    up = operate(s0, {"op": "rollup", "axis": "time"})
    assert up["state"]["levels"]["time"] == "all" and up["state"]["focus"] is None
    rec = up["operation"]["reconciliation"]
    assert rec["passed"] and rec["parent_level"] == "all" and rec["child_level"] == "year"
    row = rec["rows"][0]
    assert Decimal(row["revenue"]["parent"]) == Decimal(row["revenue"]["children_sum"]) == totals(rows)["revenue"]
    assert row["invoices"]["parent"] == totals(rows)["invoices"]
    assert row["invoices"]["children_sum"] == sum(v["invoices"] for v in group(rows, lambda r: r.year).values())
    assert up["operation"]["before"] == up["operation"]["after"]
    check_base_cells(rows, up["state"], up["result"])

    down = operate(up["state"], {"op": "drilldown", "axis": "time"})
    assert down["state"] == s0  # roll-up followed by drill-down restores the hierarchy
    assert down["result"]["query_key"] == query(s0)["query_key"]


def test_member_drilldown_replaces_the_member_by_its_children(olap_alpha):
    ds, rows = olap_alpha
    s0 = operate(initial(ds), {"op": "drilldown", "axis": "time"})["state"]
    assert s0["levels"]["time"] == "quarter"
    q1 = find(query(s0), "time", "2011-Q1")
    d = operate(s0, {"op": "drilldown", "axis": "time", "member": ref(q1)})
    keys = [m["key"] for m in members(d["result"], "time")]
    assert keys == ["2010-Q4", "2011-01", "2011-02", "2011-03"]  # other members keep their level
    assert all(m["ancestors"] == ["year=2011", "quarter=2011-Q1"] for m in members(d["result"], "time")[1:])
    assert d["state"]["focus"] == {"kind": "drill", "axis": "time", "member": ref(q1)}
    rec = d["operation"]["reconciliation"]
    assert rec["passed"] and rec["rows"][0]["children"] == 3
    q1_rows = [r for r in rows if r.quarter == "2011-Q1"]
    assert Decimal(rec["rows"][0]["revenue"]["parent"]) == totals(q1_rows)["revenue"]
    check_base_cells(rows, d["state"], d["result"])
    back = operate(d["state"], {"op": "rollup", "axis": "time", "member": ref(q1)})
    assert back["state"] == s0 and back["operation"]["reconciliation"]["passed"]


# ── invariants 4, 7: slice and dice ──────────────────────────────────────────

def cross_tab(rows, state, result, row_axis, col_axis):
    return group(rows, lambda r: (bucket(r, row_axis, state, result), bucket(r, col_axis, state, result)))


def test_slice_matches_filtered_sql_and_clearing_restores(olap_alpha):
    ds, rows = olap_alpha
    s0 = initial(ds)
    r0 = query(s0)
    for key in ("France", None):
        m = find(r0, "geo", key)
        sl = operate(s0, {"op": "slice", "axis": "geo", "member": ref(m)})
        res = sl["result"]
        chosen = [r for r in rows if r.country == key]
        assert as_numbers(res["selection"]["totals"]) == totals(chosen)
        assert as_numbers(res["selection"]["cube_totals"]) == totals(chosen)
        assert res["integrity"]["passed"]
        table = res["table"]
        assert table["kind"] == "slice" and (table["row_axis"], table["col_axis"]) == ("time", "product")
        expected = cross_tab(chosen, sl["state"], res, "time", "product")
        for i, rh in enumerate(table["rows"]):
            for j, ch in enumerate(table["cols"]):
                cell = table["values"][i][j]
                want = expected.get((rh["id"], ch["id"]))
                assert (cell is None and want is None) or as_numbers(cell) == want
        assert as_numbers(table["grand_total"]) == totals(chosen)
        assert as_numbers(res["totals"]) == totals(rows)  # the cube keeps its full context
        cleared = operate(sl["state"], {"op": "clear_selection"})
        assert cleared["state"] == s0
        assert [(c["id"], c["revenue"]) for c in cleared["result"]["cells"]] == [(c["id"], c["revenue"]) for c in r0["cells"]]


def test_dice_matches_filtered_sql(olap_alpha):
    ds, rows = olap_alpha
    s0 = initial(ds)
    r0 = query(s0)
    geo = [find(r0, "geo", "United Kingdom"), find(r0, "geo", None)]
    prod = members(r0, "product")[:3]
    d = operate(s0, {"op": "dice", "geo": [ref(m) for m in geo], "product": [ref(m) for m in prod]})
    res = d["result"]
    keep_geo = {m["key"] for m in geo}
    keep_prod = {m["key"] for m in prod}
    chosen = [r for r in rows if r.country in keep_geo and r.stock_code in keep_prod]
    assert as_numbers(res["selection"]["totals"]) == totals(chosen)
    assert as_numbers(res["selection"]["cube_totals"]) == totals(chosen)
    assert res["integrity"]["passed"]
    table = res["table"]
    assert table["kind"] == "dice" and {h["id"] for h in table["cols"]} == {m["id"] for m in geo}
    expected = cross_tab(chosen, d["state"], res, table["row_axis"], table["col_axis"])
    for i, rh in enumerate(table["rows"]):
        for j, ch in enumerate(table["cols"]):
            want = expected.get((rh["id"], ch["id"]))
            cell = table["values"][i][j]
            assert (cell is None and want is None) or as_numbers(cell) == want
    for i, rh in enumerate(table["rows"]):  # margins are distinct counts of the filtered rows, not sums
        sub = [r for r in chosen if bucket(r, table["row_axis"], d["state"], res) == rh["id"]]
        assert as_numbers(table["row_totals"][i]) == totals(sub) if sub else table["row_totals"][i] is None
    assert operate(d["state"], {"op": "clear_selection"})["state"] == s0


def test_selected_member_without_data_under_a_filter_is_kept_and_empty(olap_alpha):
    ds, rows = olap_alpha
    s0 = initial(ds)
    nl = find(query(s0), "geo", "Netherlands")
    sliced = operate(s0, {"op": "slice", "axis": "geo", "member": ref(nl)})["state"]
    customer = next(c for c in sorted({r.customer for r in rows if r.customer})
                    if not any(r.customer == c and r.country == "Netherlands" for r in rows))
    f = operate(sliced, {"op": "filter_customers", "customers": [customer]})
    res = f["result"]
    member = find(res, "geo", "Netherlands")
    assert member["pinned"] and not member["observed"]
    plane = [c for c in res["cells"] if c["coords"]["geo"] == nl["id"]]
    assert plane and not any(c["observed"] for c in plane)
    assert res["selection"]["totals"]["lines"] == 0 and res["integrity"]["passed"]
    assert as_numbers(res["totals"]) == totals(r for r in rows if r.customer == customer)


# ── invariants 5, 8, 10: pivot and identity ──────────────────────────────────

def test_pivot_changes_presentation_only(olap_alpha):
    ds, rows = olap_alpha
    s0 = initial(ds, show_totals=True)
    r0 = query(s0)
    p = operate(s0, {"op": "pivot", "swap": ["time", "geo"]})
    r1 = p["result"]
    assert p["state"]["axis_order"] == ["geo", "time", "product"]
    assert {c["id"]: (c["revenue"], c["invoices"]) for c in r1["cells"]} == \
        {c["id"]: (c["revenue"], c["invoices"]) for c in r0["cells"]}
    assert r1["totals"] == r0["totals"]
    t0, t1 = r0["table"], r1["table"]
    assert (t1["row_axis"], t1["col_axis"]) == (t0["col_axis"], t0["row_axis"])
    for i in range(len(t0["rows"])):
        for j in range(len(t0["cols"])):
            assert t0["values"][i][j] == t1["values"][j][i]
    assert t0["grand_total"] == t1["grand_total"]
    back = operate(p["state"], {"op": "pivot", "swap": ["time", "geo"]})
    assert back["state"] == s0
    assert [c["id"] for c in back["result"]["cells"]] == [c["id"] for c in r0["cells"]]
    rotated = s0
    for _ in range(3):
        rotated = operate(rotated, {"op": "pivot", "rotate": "forward"})["state"]
    assert rotated == s0


def test_cell_ids_are_deterministic_and_unique(olap_alpha):
    ds, _ = olap_alpha
    state = initial(ds, show_totals=True)
    engine.clear_caches()
    a = query(state)
    engine.clear_caches()
    b = query(state)
    assert [(c["id"], c["coords"], c["revenue"]) for c in a["cells"]] == [(c["id"], c["coords"], c["revenue"]) for c in b["cells"]]
    ids = [c["id"] for c in a["cells"]]
    assert len(ids) == len(set(ids))
    for c in a["cells"]:
        assert c["id"] == H.cell_id(c["coords"])
        for axis, mid in c["coords"].items():
            level, key = H.parse_member_id(mid)
            if level not in ("all", "other"):
                assert H.member_id(level, key) == mid
    assert not any(c["kind"] == "base" and H.ALL_ID in c["coords"].values() for c in a["cells"])  # totals never collide


# ── customers, top-N and Other ───────────────────────────────────────────────

def test_customer_filter_scopes_every_number(olap_alpha):
    ds, rows = olap_alpha
    found = client.get("/api/olap/customers", params={"dataset_id": ds, "q": "1300"}).json()["customers"]
    assert found and all("1300" in c["key"] for c in found if c["key"])
    revenues = [Decimal(c["revenue"]) for c in found]
    assert revenues == sorted(revenues, reverse=True)
    chosen = [found[0]["key"], found[1]["key"]]
    state = initial(ds, customers=chosen)
    result = query(state)
    subset = [r for r in rows if r.customer in chosen]
    assert as_numbers(result["totals"]) == totals(subset)
    check_base_cells(subset, state, result)
    assert result["integrity"]["passed"] and result["integrity"]["scope"] == "customer filter"
    unknown = query(initial(ds, customers=[None]))
    assert as_numbers(unknown["totals"]) == totals(r for r in rows if r.customer is None)


def test_top_n_and_other_bucket(olap_wide):
    ds, rows = olap_wide
    for measure in ("revenue", "quantity", "invoices"):
        state = initial(ds, measure=measure, top_n={"product": 5, "geo": 6})
        result = query(state)
        by_product = group(rows, lambda r: r.stock_code)
        ranked = sorted(by_product, key=lambda k: (-by_product[k][measure], k))
        assert [m["key"] for m in members(result, "product")] == ranked[:5]
        other = result["axes"]["product"]["members"][-1]
        assert other["kind"] == "other" and other["count"] == len(ranked) - 5
        check_base_cells(rows, state, result)
        assert result["integrity"]["passed"]


def test_cube_size_limit(olap_wide, monkeypatch):
    ds, _ = olap_wide
    from src.config import settings
    monkeypatch.setattr(settings, "OLAP_MAX_CELLS", 50)
    res = client.post("/api/olap/query", json={"state": initial(ds)})
    assert res.status_code == 422 and res.json()["code"] == "cube_too_large"


def test_dataset_without_geography(olap_nogeo):
    ds, rows = olap_nogeo
    state = initial(ds)
    result = query(state)
    assert result["axes"]["geo"]["collapsed"] and result["grid"]["grouped_axes"] == ["time", "product"]
    assert as_numbers(result["totals"]) == totals(rows)
    check_base_cells(rows, state, result)
    err = operate(state, {"op": "drilldown", "axis": "geo"}, expect=422)
    assert err["code"] == "capability_unavailable"
    bad = client.post("/api/olap/query", json={"state": {**state, "levels": {**state["levels"], "geo": "country"}}})
    assert bad.status_code == 422 and bad.json()["code"] == "capability_unavailable"


# ── invariants 14, 15: isolation and safe failures ──────────────────────────

def test_datasets_never_mix(olap_alpha, olap_beta):
    (a, rows_a), (b, rows_b) = olap_alpha, olap_beta
    for ds, rows in ((a, rows_a), (b, rows_b), (a, rows_a)):
        state = initial(ds)
        result = query(state)
        assert result["dataset"]["dataset_id"] == ds
        assert as_numbers(result["totals"]) == totals(rows)
        check_base_cells(rows, state, result)
    france = find(query(initial(a)), "geo", "France")
    stale = initial(b, selection={"kind": "slice", "axis": "geo", "member": ref(france)})
    res = client.post("/api/olap/query", json={"state": stale})
    assert res.status_code == 422 and res.json()["code"] == "unknown_member"


def test_failures_are_explicit_and_leak_nothing(olap_alpha):
    ds, _ = olap_alpha
    cases = [
        (client.post("/api/olap/query", json={"state": {}}), 400, "dataset_not_selected"),
        (client.post("/api/olap/query", json={"state": {"dataset_id": "ds_bad"}}), 400, "invalid_dataset_id"),
        (client.post("/api/olap/query", json={"state": {"dataset_id": "ds_000000000000"}}), 404, "dataset_not_found"),
        (client.post("/api/olap/query", json={"state": {"dataset_id": ds, "levels": {"time": "week"}}}), 422, "validation_error"),
        (client.post("/api/olap/query", json={"state": {"dataset_id": ds}, "extra": 1}), 422, "validation_error"),
        (client.post("/api/olap/operate", json={"state": initial(ds), "operation": {"op": "explode"}}), 422, "validation_error"),
        (client.post("/api/olap/operate", json={"state": initial(ds), "operation": {
            "op": "slice", "axis": "geo", "member": {"level": "country", "key": "Atlantis"}}}), 422, "member_not_visible"),
        (client.get("/api/olap/meta"), 400, "dataset_not_selected"),
    ]
    for res, status, code in cases:
        assert res.status_code == status, res.text
        body = res.json()
        assert body["code"] == code
        text = res.text
        assert "Traceback" not in text and "SELECT" not in text and "fact_sales" not in text


def test_dataset_that_is_not_loaded_is_refused():
    from tests.conftest import upload_csv
    staged = upload_csv(client, "Invoice,StockCode,Quantity,InvoiceDate,Price\n1,A,1,2011-01-01 10:00:00,1.0\n", "pending.csv")
    res = client.post("/api/olap/query", json={"state": {"dataset_id": staged["dataset"]["dataset_id"]}})
    assert res.status_code == 409 and res.json()["code"] == "dataset_not_ready"


def test_unexpected_errors_never_look_successful(olap_alpha, monkeypatch):
    ds, _ = olap_alpha
    engine.clear_caches()

    def boom(*_a, **_k):
        raise RuntimeError("simulated failure")

    monkeypatch.setattr(engine, "build_view", boom)
    res = TestClient(app, raise_server_exceptions=False).post("/api/olap/query", json={"state": initial(ds)})
    assert res.status_code == 500 and res.json() == {
        "detail": "Internal server error. Details were written to the server log.", "code": "internal_error"}


def test_upload_edge_cases_reach_the_cube():
    """Quoted commas/quotes, a cancellation kept as a warning (cleaning off) or removed (cleaning on)."""
    from tests.conftest import upload_and_ingest
    csv = (
        "Invoice,StockCode,Description,Quantity,InvoiceDate,Price,Customer ID,Country\n"
        '10001,85048,"CHRISTMAS BALL, 20 LIGHTS",10,2010-12-01 10:00:00,5.0,12345,United Kingdom\n'
        '10002,85048,"ANOTHER ""SPECIAL"" ITEM",5,2010-12-01 11:00:00,4.0,12345,United Kingdom\n'
        'C10003,85048,"CANCELLED SALE",-2,2010-12-01 12:00:00,5.0,12345,United Kingdom\n'
    )
    ds, _, audit = upload_and_ingest(client, csv, "quotes.csv")
    warnings = {w["code"]: w["count"] for w in audit["manifest"]["warnings"]}
    assert warnings["cancellation"] == 1 and warnings["non_positive_quantity"] == 1
    kpi = client.get("/api/olap/kpis", params={"dataset_id": ds}).json()
    assert kpi["lines"] == 3 and Decimal(kpi["revenue"]) == Decimal("60") and kpi["invoices"] == 3
    cleaned, _, _ = upload_and_ingest(client, csv, "quotes_clean.csv", apply_cleaning=True)
    assert client.get("/api/olap/kpis", params={"dataset_id": cleaned}).json()["lines"] == 2


# ── SQL level ────────────────────────────────────────────────────────────────

def test_compiled_sql_binds_every_value():
    evil = "x'); DROP TABLE fact_sales; --"
    state = OlapState.model_validate({
        "dataset_id": "ds_0123456789ab", "customers": [evil], "levels": {"time": "year"}, "expanded": {"time": ["2010"]},
        "selection": {"kind": "dice", "geo": [{"level": "country", "key": evil}], "product": [{"level": "product", "key": evil}]},
    })
    stmts = [Q.ranking_statement(axis, state, state.pinned_keys(axis)) for axis in H.AXES]
    buckets = [Q.AxisBuckets("time", ["2011", "2010-Q4"]), Q.AxisBuckets("geo", [evil, None], 1), Q.AxisBuckets("product", [evil])]
    pivot = Q.pivot_statement("table", state, buckets[0], buckets[1], [0, 1, -1], True)
    stmts += [Q.cube_statement(state, buckets), Q.cross_tab_statement("dice", state, buckets[:2]),
              Q.totals_statement("t", state, True), Q.rollup_statement(state), pivot,
              Q.reconcile_statement(state, "time", "year", "quarter", ["2010"]), Q.customer_search_statement(evil, 5)]
    assert "SUM(CASE WHEN cb = -1 THEN revenue END) AS revenue_c2" in pivot.sql
    assert "COUNT(CASE WHEN cb = 0 THEN 1 END) AS invoices_c0" in pivot.sql
    assert "COUNT(DISTINCT invoice_no) AS invoices_all" in pivot.sql
    assert ("GROUP BY GROUPING SETS ((time_bucket.bucket, geo_bucket.bucket, f.invoice_no), "
            "(geo_bucket.bucket, f.invoice_no))") in pivot.sql
    for s in stmts:
        assert evil not in s.sql and "DROP" not in s.sql
        assert all(f"${name}" in s.sql for name in s.params)
    cube = Q.cube_statement(state, buckets).sql
    assert "GROUP BY CUBE" in cube and "GROUPING(geo_bucket.bucket)" in cube
    assert "GROUP BY ROLLUP" in Q.rollup_statement(state).sql
    assert "GROUPING SETS" in Q.cross_tab_statement("dice", state, buckets[:2]).sql


def test_tables_come_from_conditional_aggregation_and_match_grouping_sets(olap_alpha):
    ds, rows = olap_alpha
    s0 = initial(ds, top_n={"product": 5})
    r0 = query(s0)
    sl = operate(s0, {"op": "slice", "axis": "geo", "member": ref(find(r0, "geo", "France"))})["result"]
    dc = operate(s0, {"op": "dice", "geo": [ref(m) for m in members(r0, "geo")[:2]],
                      "product": [ref(m) for m in members(r0, "product")[:2]]})["result"]
    for res, kind in ((r0, "pivot"), (sl, "slice"), (dc, "dice")):
        t = res["table"]
        assert t["kind"] == kind and t["verification"]["mismatches"] == 0 and t["verification"]["values_compared"] > 4
        check = next(c for c in res["integrity"]["checks"] if c["id"] == "table.pivot")
        assert check["passed"]
        assert any(s["purpose"] == f"table:{kind}" and "CASE WHEN" in s["sql"] for s in res["sql"])
    # the pivot table's quarters/years are member keys, so periods of different years never merge
    assert [h["id"] for h in r0["table"]["rows"]] == [m["id"] for m in members(r0, "time")]
    t = r0["table"]
    expected = cross_tab(rows, s0, r0, "time", "geo")
    for i, rh in enumerate(t["rows"]):
        for j, ch in enumerate(t["cols"]):
            want = expected.get((rh["id"], ch["id"]))
            assert (t["values"][i][j] is None and want is None) or as_numbers(t["values"][i][j]) == want


def test_executed_sql_is_reported_with_timing(olap_alpha):
    ds, _ = olap_alpha
    engine.clear_caches()
    result = query(initial(ds))
    purposes = [s["purpose"] for s in result["sql"]]
    assert {"members:time", "members:geo", "members:product", "cube", "integrity:base_table", "integrity:rollup"} <= set(purposes)
    assert all(s["sql"] and s["elapsed_ms"] >= 0 and not s["cached"] for s in result["sql"])
    again = query(initial(ds))
    assert all(s["cached"] for s in again["sql"]) and again["served_from_cache"]


def test_sql_text_can_be_withheld(olap_alpha, monkeypatch):
    ds, _ = olap_alpha
    from src.config import settings
    monkeypatch.setattr(settings, "OLAP_EXPOSE_SQL", False)
    engine.clear_caches()
    result = query(initial(ds))
    assert all(s["sql"] is None and s["params"] is None and len(s["fingerprint"]) == 16 for s in result["sql"])
    engine.clear_caches()


def test_unchanged_result_is_not_resent(olap_alpha):
    ds, _ = olap_alpha
    s0 = initial(ds)
    key = query(s0)["query_key"]
    cell = next(c for c in query(s0)["cells"] if c["observed"])
    f = operate(s0, {"op": "focus_cell", "cell": cell["coords"]}, known=key)
    assert f["result"] is None and f["result_key"] == key and f["operation"]["query_changed"] is False
    assert f["state"]["focus"]["kind"] == "cell"


# ── benchmark (bundled Online Retail II; skipped when absent) ────────────────

def test_benchmark_reference_values(benchmark_dataset):
    ds = benchmark_dataset
    state = initial(ds, show_totals=True)
    engine.clear_caches()
    result = query(state)
    assert result["totals"]["revenue"] == "17374804.268000" and money(result["totals"]["revenue"]) == "17374804.27"
    assert result["totals"]["invoices"] == 36969 and result["totals"]["lines"] == 779425
    assert result["integrity"]["passed"]
    years = {m["key"]: m for m in members(result, "time")}
    cells = {c["id"]: c for c in result["cells"]}
    got = {k: money(cells[H.cell_id({"time": years[k]["id"], "geo": H.ALL_ID, "product": H.ALL_ID})]["revenue"]) for k in years}
    assert got == {"2009": "683504.01", "2010": "8374496.09", "2011": "8316804.16"}
    uk = find(result, "geo", "United Kingdom")
    sl = operate(state, {"op": "slice", "axis": "geo", "member": ref(uk)})
    assert sl["result"]["integrity"]["passed"]
    assert sl["result"]["selection"]["totals"] == sl["result"]["selection"]["cube_totals"]
    print(f"\nbenchmark: uncached view {result['elapsed_ms']} ms; slice {sl['result']['elapsed_ms']} ms")
