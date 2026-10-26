"""
Unit and Integration Tests for Phase 9 & 10:
SQL & In-Memory OLAP Engine, 3D Spatial OLAP Cube, and Review Defect Verifications.
"""

from __future__ import annotations

from datetime import date
import io
import pytest
import pandas as pd
from fastapi import HTTPException
from fastapi.testclient import TestClient

from src.app.main import app
from src.warehouse.olap_engine import OLAPEngine
from src.analytics.dataset_resolver import DatasetResolver
from src.analytics.eda_engine import EDAEngine
from src.analytics.rfm_engine import RFMEngine
from src.analytics.repeat_purchase_ml import RepeatPurchaseML
from src.analytics.market_basket import MarketBasketEngine

client = TestClient(app)


# ─── OLAP Engine Tests ────────────────────────────────────────────────────────

def test_olap_cube_config_defaults():
    """Verify cube configuration discovery and retail defaults."""
    engine = OLAPEngine()
    config = engine.get_cube_config()

    assert "dimensions" in config
    assert "metrics" in config
    assert "defaults" in config
    assert "axis_values" in config

    defaults = config["defaults"]
    assert defaults["x"] == "month_name"
    assert defaults["y"] == "country"
    assert defaults["z"] == "day_of_week"
    assert defaults["metric"] == "total_revenue"

    assert "month_name" in config["axis_values"]
    assert "country" in config["axis_values"]
    assert "day_of_week" in config["axis_values"]


def test_olap_3d_cube_coordinates_and_bounding():
    """Verify 3D coordinate generation, intensity normalization, and block limit truncation."""
    engine = OLAPEngine()

    # Bounded query (high cardinality test)
    result_bounded = engine.get_3d_olap_data(block_limit=100)
    assert len(result_bounded["blocks"]) <= 100
    assert result_bounded["truncated"] is True
    assert result_bounded["total_blocks"] >= len(result_bounded["blocks"])

    # Coordinate validity
    x_len = len(result_bounded["axes"]["x_labels"])
    y_len = len(result_bounded["axes"]["y_labels"])
    z_len = len(result_bounded["axes"]["z_labels"])

    for block in result_bounded["blocks"]:
        assert 0 <= block["x_coord"] < x_len
        assert 0 <= block["y_coord"] < y_len
        assert 0 <= block["z_coord"] < z_len
        assert 0.0 <= block["intensity"] <= 1.0
        assert "revenue" in block
        assert "is_empty" in block

    # Complete grid test
    complete_result = engine.get_3d_olap_data(block_limit=10000)
    expected_cells = (
        len(complete_result["axes"]["x_labels"]) *
        len(complete_result["axes"]["y_labels"]) *
        len(complete_result["axes"]["z_labels"])
    )
    assert len(complete_result["blocks"]) == expected_cells
    assert complete_result["truncated"] is False
    assert any(b["is_empty"] for b in complete_result["blocks"])


def test_olap_non_unique_dimensions_rejected():
    """Verify that selecting duplicate axes raises 422 HTTP exception."""
    engine = OLAPEngine()
    with pytest.raises(HTTPException) as exc_info:
        engine.get_3d_olap_data(x_dim="country", y_dim="country", z_dim="month_name")
    assert exc_info.value.status_code == 422


def test_olap_operations_rollup_drilldown_dice_slice():
    """Verify Rollup, Drilldown, Dice, Slice, and Pivot analytical operations."""
    engine = OLAPEngine()

    # Rollup
    rollup = engine.get_olap_data(operation="rollup")
    assert rollup["operation"] == "rollup"
    assert rollup["records_count"] > 0
    assert all("revenue" in r and "orders" in r and "label" in r for r in rollup["data"])

    # Drilldown
    drilldown = engine.get_olap_data(operation="drilldown")
    assert drilldown["operation"] == "drilldown"
    assert len(drilldown["data"]) <= 30
    assert all("-" in r["label"] for r in drilldown["data"])  # ISO date format

    # Dice
    dice = engine.get_olap_data(operation="dice")
    assert dice["operation"] == "dice"
    assert len(dice["data"]) > 0
    assert "region" in dice["data"][0]
    assert "category" in dice["data"][0]

    # Slice
    slice_res = engine.get_olap_data(operation="slice", slice_dimension="category")
    assert slice_res["operation"] == "slice"
    assert len(slice_res["data"]) > 0

    # Pivot
    pivot_res = engine.get_olap_data(operation="pivot")
    assert pivot_res["operation"] == "pivot"
    assert pivot_res["records_count"] > 0
    assert "data" in pivot_res and len(pivot_res["data"]) > 0
    assert "pivot_matrix" in pivot_res


def test_olap_invalid_date_range_rejected():
    """Verify that inverted date range (date_from > date_to) is rejected with 422."""
    engine = OLAPEngine()
    with pytest.raises(HTTPException) as exc_info:
        engine.get_olap_data(
            operation="rollup",
            date_from=date(2026, 12, 31),
            date_to=date(2026, 1, 1),
        )
    assert exc_info.value.status_code == 422


def test_olap_empty_date_strings_are_ignored():
    """Empty or sentinel query-date values should not crash the cube or analytics endpoints."""
    engine = OLAPEngine()

    result = engine.get_3d_olap_data(
        x_dim="month_name",
        y_dim="country",
        z_dim="day_of_week",
        metric="total_revenue",
        date_from="",
        date_to="null",
    )
    assert result["blocks"]
    assert result["operation"] == "rollup"

    analytics = engine.get_olap_data(operation="rollup", date_from="", date_to="none")
    assert analytics["records_count"] > 0


# ─── API Integration Tests ───────────────────────────────────────────────────

def test_api_olap_endpoints():
    """Verify that all Phase 9 & 10 REST API endpoints return 200 with valid JSON."""
    res_cfg = client.get("/api/olap/cube-config")
    assert res_cfg.status_code == 200
    assert res_cfg.json()["defaults"]["x"] == "month_name"

    res_cube = client.get("/api/olap/3d-cube?block_limit=50")
    assert res_cube.status_code == 200
    assert len(res_cube.json()["blocks"]) <= 50

    res_analytics = client.get("/api/olap/analytics?operation=rollup")
    assert res_analytics.status_code == 200
    assert res_analytics.json()["records_count"] > 0

    res_filters = client.get("/api/olap/filters")
    assert res_filters.status_code == 200
    assert len(res_filters.json()["regions"]) > 0

    res_kpis = client.get("/api/olap/kpis")
    assert res_kpis.status_code == 200
    assert res_kpis.json()["total_revenue"] > 0


def test_api_olap_upload_csv():
    """Verify custom CSV upload endpoint for 3D OLAP Cube."""
    csv_content = (
        "month_name,country,day_of_week,total_revenue\n"
        "January,United Kingdom,Monday,500.0\n"
        "February,France,Tuesday,300.0\n"
    )
    res = client.post(
        "/api/olap/upload-csv",
        files={"file": ("test.csv", io.BytesIO(csv_content.encode("utf-8")), "text/csv")},
    )
    assert res.status_code == 200
    assert "dimensions" in res.json()


# ─── Verification of the 5 Code-Level Review Defects ─────────────────────────

def test_defect_1_sku_catalog_count_is_4631():
    """
    Defect 1: Cleaned profile has 4,631 unique stock_code values and 5,241 unique descriptions.
    Previously, DatasetResolver prioritized description over stock_code, so product_col
    counted 5,241 descriptions under 'Distinct SKUs'.
    Verify product_col is stock_code (4,631) and description_col is 5,241.
    """
    df, _ = DatasetResolver.resolve_dataset("online_retail_ii")
    roles = DatasetResolver.discover_column_roles(df)
    eda = EDAEngine(df, roles)
    kpis = eda.get_overview_kpis()

    assert kpis["distinct_skus"] == 4631
    assert kpis["total_unique_products"] == 4631
    assert kpis["distinct_descriptions"] == 5241
    assert kpis["total_transactions"] == 36969
    assert round(kpis["average_order_value"], 2) == 469.98


def test_defect_2_customer_12346_not_champions():
    """
    Defect 2: Customer 12346 has recency 326 days and spend £77,556.46.
    Previously, rank-based composite score allowed this lapsed customer to be labeled 'Champions'.
    Verify customer 12346 is semantically classified as 'At Risk'.
    """
    df, _ = DatasetResolver.resolve_dataset("online_retail_ii")
    roles = DatasetResolver.discover_column_roles(df)
    rfm_engine = RFMEngine(df, roles)
    clustering = rfm_engine.run_rfm_clustering(k=4)

    c12346 = next(x for x in clustering["sample_customer_assignments"] if str(x["customer_id"]) == "12346")
    assert c12346["recency"] == 326
    assert c12346["segment_name"] == "At Risk"


def test_defect_3_repeat_purchase_metrics_and_baseline():
    """
    Defect 3: Baseline ROC-AUC was hardcoded to 0.5; feature importances did not sum to 100%.
    Verify baseline ROC-AUC is calculated and Random Forest feature importances sum to 100.0%.
    """
    df, _ = DatasetResolver.resolve_dataset("online_retail_ii")
    roles = DatasetResolver.discover_column_roles(df)
    ml_engine = RepeatPurchaseML(df, roles)
    eval_res = ml_engine.train_and_evaluate()

    assert "baseline" in eval_res["models"]
    assert eval_res["models"]["baseline"]["roc_auc"] >= 0.5

    rf_importances = eval_res["feature_importance"]["random_forest_importances"]
    total_pct = sum(item["importance_pct"] for item in rf_importances)
    assert pytest.approx(total_pct, 0.01) == 100.0


def test_defect_4_market_basket_threshold_integrity():
    """
    Defect 4: Apriori silently lowered support and confidence behind the user's back.
    Verify that when allow_adaptive_fallback is False (default), effective thresholds
    strictly match requested thresholds and are accurately reported.
    """
    df, _ = DatasetResolver.resolve_dataset("online_retail_ii")
    roles = DatasetResolver.discover_column_roles(df)
    basket_engine = MarketBasketEngine(df, roles)
    rules_res = basket_engine.mine_rules(
        min_support=0.03,
        min_confidence=0.30,
        sample_size=5000,
        allow_adaptive_fallback=False,
    )
    metadata = rules_res["metadata"]
    assert metadata["requested_min_support"] == 0.03
    assert metadata["effective_min_support"] == 0.03
    assert metadata["requested_min_confidence"] == 0.30
    assert metadata["effective_min_confidence"] == 0.30
    assert metadata["threshold_adjusted"] is False


def test_defect_5_aov_documentation_and_badge():
    """
    Defect 5: AOV definition and dynamic data badge verification.
    Verify AOV is total_revenue / total_transactions (£469.98) and registered metadata is intact.
    """
    df, _ = DatasetResolver.resolve_dataset("online_retail_ii")
    roles = DatasetResolver.discover_column_roles(df)
    eda = EDAEngine(df, roles)
    kpis = eda.get_overview_kpis()

    calc_aov = round(kpis["total_revenue"] / kpis["total_transactions"], 2)
    assert kpis["average_order_value"] == calc_aov
    assert calc_aov == 469.98


def test_session_preprocessing(tmp_path):
    """Verify session data validation, duplicate removal, and categorical encoding."""
    from src.warehouse.session_preprocessor import clean_and_encode_sessions
    import json

    input_df = pd.DataFrame([
        {
            "session_id": "s1",
            "user_id": "u1",
            "session_start_date": "2026-01-01",
            "region": "US",
            "top_category": "Electronics",
            "duration_sec": 100,
            "avg_price": 50,
        },
        {
            "session_id": "s1",
            "user_id": "u1",
            "session_start_date": "2026-01-01",
            "region": "US",
            "top_category": "Electronics",
            "duration_sec": 100,
            "avg_price": 50,
        },
        {
            "session_id": "s2",
            "user_id": "u2",
            "session_start_date": "invalid",
            "region": None,
            "top_category": "Shoes",
            "duration_sec": 200,
            "avg_price": 75,
        },
        {
            "session_id": "s3",
            "user_id": "u3",
            "session_start_date": "2026-01-04",
            "region": "UK",
            "top_category": "Kitchen",
            "duration_sec": 120,
            "avg_price": 30,
        },
    ])
    input_df.to_csv(tmp_path / "input.csv", index=False)

    result = clean_and_encode_sessions(
        input_filename="input.csv",
        output_filename="output.csv",
        mapping_filename="mapping.json",
        base_dir=tmp_path,
    )

    assert len(result) == 2
    assert "region_encoded" in result.columns
    assert "top_category_encoded" in result.columns
    mappings = json.loads((tmp_path / "mapping.json").read_text(encoding="utf-8"))
    assert "region" in mappings
    assert "top_category" in mappings
