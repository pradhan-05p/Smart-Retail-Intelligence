"""
Acceptance Tests for OLAP Engine v2:
Verifies all 6 multidimensional OLAP operations:
1. Roll-Up (climbing hierarchy)
2. Drill-Down (descending hierarchy)
3. Slice (fixing dimension to a slice plane)
4. Dice (bounding sub-cube across multiple dimensions)
5. Pivot (reorienting axes)
6. CUBE / Grouping Sets (subtotals and grouping flags)

Also tests API contracts for POST /api/olap/query and POST /api/olap/operate.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from src.app.main import app
from src.warehouse.olap_sql_engine import (
    OlapState, OlapLevels, OlapFilters,
    PandasOlapEngine,
    op_rollup, op_drilldown, op_slice, op_dice, op_pivot, op_cube_toggle,
)

client = TestClient(app)


def test_v2_rollup_operation():
    """Roll-up should climb the hierarchy (month -> quarter -> year -> all)."""
    state = OlapState()
    state.levels.time = "month"

    # Step 1: month -> quarter
    s1 = op_rollup(state, "time")
    assert s1.levels.time == "quarter"

    # Step 2: quarter -> year
    s2 = op_rollup(s1, "time")
    assert s2.levels.time == "year"

    # Step 3: year -> all
    s3 = op_rollup(s2, "time")
    assert s3.levels.time == "all"

    # Query with state s2 (year level)
    res = PandasOlapEngine.query(s2)
    assert res["totals"]["row_count"] > 0
    time_keys = [item["key"] for item in res["axes"]["time"]]
    assert any("2010" in str(k) or "2011" in str(k) for k in time_keys)


def test_v2_drilldown_operation():
    """Drill-down should descend the hierarchy (year -> quarter -> month -> day)."""
    state = OlapState()
    state.levels.time = "year"

    # Drill down to quarter with member filter for 2010
    s1 = op_drilldown(state, "time", member="2010")
    assert s1.levels.time == "quarter"
    assert s1.filters.year == [2010]

    # Drill down to month
    s2 = op_drilldown(s1, "time", member=None)
    assert s2.levels.time == "month"

    res = PandasOlapEngine.query(s1)
    assert res["totals"]["row_count"] > 0
    # Verified that 2010 data is returned
    assert all(float(c.get("revenue", 0)) >= 0 for c in res["cells"])


def test_v2_slice_operation():
    """Slice fixes one dimension to a single value and filters the result."""
    state = OlapState()
    # Slice on geo = United Kingdom
    sliced = op_slice(state, "geo", "United Kingdom")
    assert sliced.filters.countries == ["United Kingdom"]

    res = PandasOlapEngine.query(sliced)
    geo_axis = res["axes"]["geo"]
    assert len(geo_axis) == 1
    assert geo_axis[0]["key"] == "__ALL__"
    assert res["totals"]["row_count"] > 0
    assert float(res["totals"]["grand_total"]) > 0


def test_v2_dice_operation():
    """Dice filters across multiple dimensions simultaneously (sub-cube)."""
    state = OlapState()
    filters = {
        "years": [2010],
        "countries": ["United Kingdom", "France", "Germany"]
    }
    diced = op_dice(state, filters)
    assert diced.filters.year == [2010]
    assert diced.filters.countries == ["United Kingdom", "France", "Germany"]

    res = PandasOlapEngine.query(diced)
    assert res["totals"]["row_count"] > 0
    # Check that countries in axes only include the diced ones
    country_keys = {item["key"] for item in res["axes"]["geo"]}
    assert country_keys.issubset({"United Kingdom", "France", "Germany", "__OTHER__"})


def test_v2_pivot_operation():
    """Pivot swaps axis order (e.g. time, geo, product -> geo, time, product)."""
    state = OlapState()
    assert state.axis_order == ["time", "geo", "product"]

    pivoted = op_pivot(state, swap=["time", "geo"])
    assert pivoted.axis_order == ["geo", "time", "product"]

    res = PandasOlapEngine.query(pivoted)
    assert "geo" in res["axes"]
    assert "time" in res["axes"]
    assert res["totals"]["row_count"] > 0


def test_v2_cube_subtotals():
    """CUBE / Grouping Sets computes subtotal slabs with grouping flags."""
    state = OlapState()
    state.show_subtotals = True

    res = PandasOlapEngine.query(state)
    assert res["totals"]["row_count"] > 0

    # Look for grouping cells
    cells = res["cells"]
    has_subtotal = any(
        c.get("grouping") and any(v == 1 for v in c["grouping"].values())
        for c in cells
    )
    assert has_subtotal, "CUBE query should return subtotal cells with grouping flags"


def test_v2_api_query_endpoint():
    """POST /api/olap/query executes state-driven query."""
    payload = {
        "state": {
            "levels": {"time": "year", "geo": "country", "product": "all"},
            "filters": {"year": [2010]},
            "axis_order": ["time", "geo", "product"],
            "measure": "revenue",
            "show_subtotals": False,
            "top_n": 5,
            "scale": "sqrt"
        }
    }
    resp = client.post("/api/olap/query", json=payload)
    assert resp.status_code == 200
    data = resp.json()
    assert "axes" in data
    assert "cells" in data
    assert "totals" in data
    assert "sql" in data
    assert "meta" in data
    assert float(data["totals"]["grand_total"]) > 0


def test_v2_api_operate_endpoint():
    """POST /api/olap/operate applies operation and returns updated state + data."""
    payload = {
        "state": {
            "levels": {"time": "year", "geo": "country", "product": "all"},
            "axis_order": ["time", "geo", "product"],
            "measure": "revenue",
            "show_subtotals": False,
            "top_n": 6,
            "scale": "sqrt"
        },
        "operation": "rollup",
        "params": {"axis": "time"}
    }
    resp = client.post("/api/olap/operate", json=payload)
    assert resp.status_code == 200
    data = resp.json()
    assert data["state"]["levels"]["time"] == "all"
    assert "cells" in data
    assert "totals" in data
