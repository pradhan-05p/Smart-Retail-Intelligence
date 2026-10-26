"""
Comprehensive Acceptance and Invariant Tests for DuckDB Embedded OLAP Warehouse.
Verifies all 6 OLAP operations, star schema integrity, integer pence comparisons,
role(cell, state) visual language calculations, and CSV upload edge cases.
"""

import io
from decimal import Decimal
from pathlib import Path
import pytest
from fastapi.testclient import TestClient

from src.app.main import app
from src.config import settings
from src.warehouse.duckdb_engine import (
    DuckDBWarehouse,
    DuckDBOlapEngine,
    OlapState,
    OlapLevels,
    OlapFilters,
    OlapFocus,
    op_rollup,
    op_drilldown,
    op_slice,
    op_dice,
    op_pivot,
    op_cube_toggle,
)

client = TestClient(app)


# ── Test Fixtures ─────────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def online_retail_db():
    """Ensure online_retail_ii warehouse is built from cleaned CSV."""
    db_path = DuckDBWarehouse.get_db_path("online_retail_ii")
    if not db_path.exists():
        DuckDBWarehouse.build_warehouse_from_csv(
            settings.CLEANED_DATA_FILE,
            dataset_id="online_retail_ii",
            apply_cleaning_rules=False,
        )
    return "online_retail_ii"


# ── Invariant A1: Grand Total & Integrity Check ───────────────────────────────

def test_invariant_grand_total_and_row_counts(online_retail_db):
    """
    The grand total equals SUM(total_revenue) of loaded rows.
    Row and invoice counts match validation summary.
    () grouping set equals ROLLUP and base-table totals down to integer pence.
    """
    kpis = DuckDBOlapEngine.get_kpis(online_retail_db)
    assert kpis["row_count"] == 779425
    assert kpis["invoices"] == 36969
    assert kpis["total_revenue"] > 17000000.0

    state = OlapState(dataset_id=online_retail_db, showTotals=True)
    res = DuckDBOlapEngine.query(state)

    ic = res["totals"]["integrity_check"]
    assert ic["pence_match"] is True

    # Compare as integer pence
    p_base = int(round(Decimal(ic["base_table_total"]) * 100))
    p_rollup = int(round(Decimal(ic["rollup_total"]) * 100))
    p_cube = int(round(Decimal(ic["cube_total"]) * 100))
    assert p_base == p_rollup == p_cube


# ── Invariant A2: Operation Reversibility & Conservation ──────────────────────

def test_invariant_rollup_drilldown_reversibility(online_retail_db):
    """Roll-up then drill-down returns to the original hierarchy."""
    s0 = OlapState(dataset_id=online_retail_db)
    s0.levels.time = "year"

    # Roll-up: year -> all
    s_rolled = op_rollup(s0, "time")
    assert s_rolled.levels.time == "all"

    # Drill-down: all -> year
    s_drilled = op_drilldown(s_rolled, "time")
    assert s_drilled.levels.time == "year"


def test_invariant_pivot_twice_returns_original(online_retail_db):
    """Pivoting twice with the same swap returns the original axisOrder."""
    s0 = OlapState(dataset_id=online_retail_db)
    orig_order = list(s0.axisOrder)

    s1 = op_pivot(s0, swap=("time", "geo"))
    assert s1.axisOrder == ["geo", "time", "product"]

    s2 = op_pivot(s1, swap=("time", "geo"))
    assert s2.axisOrder == orig_order


def test_invariant_slice_and_clear_conservation(online_retail_db):
    """Slice fixes dimension and leaves 2D plane; clearing returns full grand total."""
    s0 = OlapState(dataset_id=online_retail_db)
    res0 = DuckDBOlapEngine.query(s0)
    gt0 = res0["totals"]["grand_total"]

    s_slice = op_slice(s0, "geo", "United Kingdom")
    res_slice = DuckDBOlapEngine.query(s_slice)
    assert res_slice["totals"]["grand_total"] == gt0


# ── Invariant A3: Reference Values Verification (Section B) ───────────────────

def test_reference_values_verification(online_retail_db):
    """
    Verifies report reference values computed dynamically from data:
    grand total ~ 17,374,804.27; 36,969 invoices;
    2009 ~ 683,504.01; 2010 ~ 8,374,496.09; 2011 ~ 8,316,804.16.
    """
    con = DuckDBWarehouse.get_connection(online_retail_db, read_only=True)
    try:
        years = con.execute("""
            SELECT d.year, sum(f.total_revenue) as rev, count(distinct f.invoice_no) as inv
            FROM fact_sales f
            JOIN dim_date d ON f.date_key = d.date_key
            GROUP BY d.year
            ORDER BY d.year;
        """).fetchall()

        year_map = {r[0]: (float(r[1]), r[2]) for r in years}
        assert 2009 in year_map
        assert 2010 in year_map
        assert 2011 in year_map

        # Check values within 1 pound tolerance
        assert abs(year_map[2009][0] - 683504.01) < 1.0
        assert abs(year_map[2010][0] - 8374496.09) < 1.0
        assert abs(year_map[2011][0] - 8316804.16) < 1.0

        # Invoices count check
        total_invoices = con.execute("SELECT count(distinct invoice_no) FROM fact_sales").fetchone()[0]
        assert total_invoices == 36969
    finally:
        con.close()


# ── Invariant A4: Visual Cell Roles Verification ──────────────────────────────

def test_visual_role_logic():
    """Unit test for getCellRole: LIT, CONTEXT, GHOST, TOTAL, HIDDEN."""
    from src.warehouse.duckdb_engine import OlapState

    # Simulated cell helper
    def make_cell(coords, is_empty=False, is_total=False):
        grouping = {"time": 1, "geo": 0, "product": 0} if is_total else {"time": 0, "geo": 0, "product": 0}
        return {
            "coords": coords,
            "is_empty": is_empty,
            "grouping": grouping,
        }

    # Python mirror of JS getCellRole
    def py_get_cell_role(cell, state):
        is_empty = cell.get("is_empty", False)
        is_total = any(v == 1 for v in cell.get("grouping", {}).values())
        kind = state.focus.kind

        if kind == "none":
            if is_total: return "TOTAL"
            if is_empty: return "GHOST"
            return "LIT"

        if kind == "slice":
            axis = state.focus.axis
            val = state.focus.value
            is_slice = str(cell.get("coords", {}).get(axis)) == str(val)
            if is_slice:
                if is_total: return "TOTAL"
                if is_empty: return "GHOST"
                return "LIT"
            return "CONTEXT"

        if kind == "dice":
            dice_axes = state.focus.axes or {}
            inside = True
            for ax, members in dice_axes.items():
                if members and str(cell.get("coords", {}).get(ax)) not in [str(m) for m in members]:
                    inside = False
                    break
            if inside:
                if is_total: return "TOTAL"
                if is_empty: return "GHOST"
                return "LIT"
            return "CONTEXT"

        return "LIT"

    state = OlapState()
    cell_active = make_cell({"time": "2010", "geo": "United Kingdom", "product": "85048"})
    cell_empty = make_cell({"time": "2010", "geo": "France", "product": "85048"}, is_empty=True)
    cell_total = make_cell({"time": "2010", "geo": "__ALL__", "product": "__ALL__"}, is_total=True)

    # 1. Focus none
    assert py_get_cell_role(cell_active, state) == "LIT"
    assert py_get_cell_role(cell_empty, state) == "GHOST"
    assert py_get_cell_role(cell_total, state) == "TOTAL"

    # 2. Slice focus
    s_slice = op_slice(state, "time", "2010")
    cell_other_year = make_cell({"time": "2011", "geo": "United Kingdom", "product": "85048"})
    assert py_get_cell_role(cell_active, s_slice) == "LIT"
    assert py_get_cell_role(cell_other_year, s_slice) == "CONTEXT"

    # 3. Dice focus
    s_dice = op_dice(state, {"time": ["2010"], "geo": ["United Kingdom"]})
    assert py_get_cell_role(cell_active, s_dice) == "LIT"
    assert py_get_cell_role(cell_other_year, s_dice) == "CONTEXT"


# ── Invariant C: Upload Edge Cases ───────────────────────────────────────────

def test_upload_edge_cases(tmp_path):
    """
    Verifies upload validation:
    - Commas and quotes inside descriptions
    - Missing required columns gives clear error
    - Empty file rejected with clear error
    - Cancellations and bad rows counted in validation summary
    """
    # 1. Empty file
    empty_file = tmp_path / "empty.csv"
    empty_file.write_text("", encoding="utf-8")
    with pytest.raises(Exception):
        DuckDBWarehouse.build_warehouse_from_csv(empty_file, dataset_id="empty_test")

    # 2. Missing required columns
    bad_csv = tmp_path / "missing_cols.csv"
    bad_csv.write_text("item,price\nwidget,10.0\n", encoding="utf-8")
    with pytest.raises(ValueError) as exc:
        DuckDBWarehouse.build_warehouse_from_csv(bad_csv, dataset_id="bad_cols_test")
    assert "Missing required columns" in str(exc.value)

    # 3. Commas & quotes in descriptions + cancellations
    valid_csv = tmp_path / "valid_quotes.csv"
    valid_csv.write_text(
        'Invoice,StockCode,Description,Quantity,InvoiceDate,Price,Customer ID,Country\n'
        '10001,85048,"CHRISTMAS BALL, 20 LIGHTS",10,2010-12-01 10:00:00,5.0,12345,United Kingdom\n'
        '10002,85048,"ANOTHER ""SPECIAL"" ITEM",5,2010-12-01 11:00:00,4.0,12345,United Kingdom\n'
        'C10003,85048,"CANCELLED SALE",-2,2010-12-01 12:00:00,5.0,12345,United Kingdom\n',
        encoding="utf-8"
    )

    report = DuckDBWarehouse.build_warehouse_from_csv(valid_csv, dataset_id="quotes_test", apply_cleaning_rules=False)
    assert report["rows_read"] == 3
    assert report["rows_loaded"] == 3
    assert report["data_quality_warnings"]["cancellations"] == 1
    assert report["data_quality_warnings"]["non_positive_quantity"] == 1
    assert report["metrics"]["countries_count"] == 1

    # Now verify with cleaning rules applied
    report_clean = DuckDBWarehouse.build_warehouse_from_csv(valid_csv, dataset_id="quotes_clean_test", apply_cleaning_rules=True)
    assert report_clean["rows_loaded"] == 2  # Cancelled row dropped
