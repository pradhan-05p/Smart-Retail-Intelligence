"""
Unit and Integration Tests for Phase 3: Exploratory Data Analysis (EDA) & Business Insights.
Verifies dynamic execution across both customer-tracked and POS store-register datasets.
"""

import pytest
import pandas as pd
import numpy as np
from fastapi.testclient import TestClient

from src.app.main import app
from src.analytics.dataset_resolver import DatasetResolver
from src.analytics.eda_engine import EDAEngine
from src.config import settings

client = TestClient(app)


@pytest.fixture
def pos_sample_df() -> pd.DataFrame:
    """Simulates a POS register dataset with no customer tracking (like the user-uploaded CSV)."""
    return pd.DataFrame({
        "transaction_id": ["T001", "T002", "T003", "T004", "T005", "T006", "T007", "T008"],
        "date": [
            "2026-01-02 10:30:00",
            "2026-01-05 14:15:00",
            "2026-01-08 11:00:00",
            "2026-01-11 16:45:00",
            "2026-02-14 09:20:00",
            "2026-02-17 13:10:00",
            "2026-03-20 15:30:00",
            "2026-03-23 17:00:00",
        ],
        "product_name": ["Mouse", "Keyboard", "T-Shirt", "Jeans", "Mouse", "Keyboard", "Mouse", "Keyboard"],
        "category": ["Electronics", "Electronics", "Clothing", "Clothing", "Electronics", "Electronics", "Electronics", "Electronics"],
        "city": ["Bhubaneswar", "Kolkata", "Mumbai", "Pune", "Bhubaneswar", "Kolkata", "Bhubaneswar", "Kolkata"],
        "region": ["East", "East", "West", "West", "East", "East", "East", "East"],
        "quantity": [1, 2, 3, 4, 1, 2, 3, 4],
        "unit_price": [500.0, 900.0, 400.0, 1200.0, 500.0, 900.0, 500.0, 900.0],
        "total_sales": [500.0, 1800.0, 1200.0, 4800.0, 500.0, 1800.0, 1500.0, 3600.0],
    })


@pytest.fixture
def customer_sample_df() -> pd.DataFrame:
    """Simulates an e-commerce dataset with full customer account tracking."""
    return pd.DataFrame({
        "invoice_no": ["1001", "1002", "1003", "1004", "1005", "1006"],
        "customer_id": ["C01", "C02", "C01", "C03", "C02", "C01"],
        "invoice_date": [
            "2025-01-10 10:00:00",
            "2025-01-12 11:30:00",
            "2025-02-15 14:00:00",
            "2025-02-20 16:15:00",
            "2025-03-05 12:45:00",
            "2025-03-18 15:20:00",
        ],
        "stock_code": ["P1", "P2", "P3", "P1", "P2", "P3"],
        "description": ["Product 1", "Product 2", "Product 3", "Product 1", "Product 2", "Product 3"],
        "country": ["United Kingdom", "Germany", "United Kingdom", "France", "Germany", "United Kingdom"],
        "quantity": [2, 5, 1, 10, 3, 4],
        "unit_price": [10.0, 20.0, 50.0, 10.0, 20.0, 50.0],
        "total_revenue": [20.0, 100.0, 50.0, 100.0, 60.0, 200.0],
    })


def test_dataset_resolver_discovers_pos_columns(pos_sample_df):
    """Verifies DatasetResolver maps POS schema roles correctly."""
    mappings = DatasetResolver.discover_column_roles(pos_sample_df)
    assert mappings["date_col"] == "date"
    assert mappings["revenue_col"] == "total_sales"
    assert mappings["quantity_col"] == "quantity"
    assert mappings["unit_price_col"] == "unit_price"
    assert mappings["product_col"] == "product_name"
    assert mappings["geo_col"] in ["city", "region"]
    assert mappings["category_col"] == "category"
    assert mappings["customer_col"] is None


def test_eda_pos_dataset_execution(pos_sample_df):
    """Verifies EDA executes on POS dataset and handles missing customer tracking gracefully."""
    mappings = DatasetResolver.discover_column_roles(pos_sample_df)
    engine = EDAEngine(pos_sample_df, mappings)

    # 1. Overview KPIs
    kpis = engine.get_overview_kpis()
    assert kpis["total_revenue"] == 15700.0
    assert kpis["total_units_sold"] == 20
    assert kpis["total_transactions"] == 8
    assert kpis["has_customer_tracking"] is False
    assert kpis["average_order_value"] == round(15700.0 / 8, 2)
    assert kpis["temporal_range"]["available"] is True

    # 2. Revenue Trends
    trends = engine.get_revenue_trends()
    assert trends["available"] is True
    assert len(trends["monthly_trends"]) == 3  # Jan, Feb, Mar
    assert trends["peak_month"] is not None

    # 3. Top Products & Categories
    products = engine.get_top_products_and_categories(top_n=5)
    assert products["available"] is True
    assert len(products["top_products_by_revenue"]) > 0
    assert len(products["category_distribution"]) == 2  # Electronics & Clothing

    # 4. Seasonality
    seasonality = engine.get_temporal_seasonality()
    assert seasonality["available"] is True
    assert len(seasonality["day_of_week_distribution"]) > 0
    assert seasonality["has_hourly_granularity"] is True

    # 5. Customer Spending Distribution (Fallback to basket distribution)
    cust_dist = engine.get_customer_spending_distribution()
    assert cust_dist["available"] is False
    assert "basket_distribution" in cust_dist
    assert cust_dist["basket_distribution"]["total_baskets"] == 8

    # 6. Numerical Statistics
    stats_dict = engine.get_numerical_statistics()
    assert "total_sales" in stats_dict
    assert stats_dict["total_sales"]["mean"] > 0


def test_eda_customer_tracked_dataset(customer_sample_df):
    """Verifies customer distribution and Pareto 80/20 when customer accounts are present."""
    mappings = DatasetResolver.discover_column_roles(customer_sample_df)
    engine = EDAEngine(customer_sample_df, mappings)

    cust_dist = engine.get_customer_spending_distribution()
    assert cust_dist["available"] is True
    assert cust_dist["total_customers_analyzed"] == 3
    assert "spend_summary" in cust_dist
    assert "pareto_analysis" in cust_dist
    assert len(cust_dist["top_10_customers"]) == 3
    # Customer C01 spent 20 + 50 + 200 = 270
    assert cust_dist["top_10_customers"][0]["customer_id"] == "C01"
    assert cust_dist["top_10_customers"][0]["total_spend"] == 270.0


def test_api_eda_endpoints_with_selected_dataset(retail_dataset):
    """Tests EDA REST endpoints against an explicitly selected, loaded dataset."""
    params = {"dataset_id": retail_dataset}
    res = client.get(f"{settings.API_V1_STR}/analytics/eda/overview", params=params)
    assert res.status_code == 200
    data = res.json()
    assert data["status"] == "success" and data["dataset_id"] == retail_dataset
    assert data["data"]["total_revenue"] > 0
    assert data["data"]["has_customer_tracking"] is True

    res = client.get(f"{settings.API_V1_STR}/analytics/eda/trends", params=params)
    assert res.status_code == 200
    assert len(res.json()["data"]["monthly_trends"]) >= 8

    res = client.get(f"{settings.API_V1_STR}/analytics/eda/products", params={**params, "top_n": 5})
    assert res.status_code == 200
    assert len(res.json()["data"]["top_products_by_revenue"]) == 5

    res = client.get(f"{settings.API_V1_STR}/analytics/eda/geography", params={**params, "top_n": 5})
    assert res.status_code == 200
    assert res.json()["data"]["total_distinct_regions"] == 8

    res = client.get(f"{settings.API_V1_STR}/analytics/eda/seasonality", params=params)
    assert res.status_code == 200
    assert "day_of_week_distribution" in res.json()["data"]

    res = client.get(f"{settings.API_V1_STR}/analytics/eda/customer-distribution", params=params)
    assert res.status_code == 200
    assert res.json()["data"]["available"] is True

    post_res = client.post(f"{settings.API_V1_STR}/analytics/eda/run", json={"dataset_id": retail_dataset, "top_n": 5})
    assert post_res.status_code == 200
    report = post_res.json()["data"]
    for key in ("overview_kpis", "revenue_trends", "top_products_and_categories", "continuous_variable_statistics"):
        assert key in report


def test_api_eda_refuses_missing_dataset():
    res = client.get(f"{settings.API_V1_STR}/analytics/eda/overview")
    assert res.status_code == 400
    assert res.json()["code"] == "dataset_not_selected"


def test_price_only_column_is_not_treated_as_revenue():
    """A bare unit-price column must not be summed as revenue (Stage 1 finding C1)."""
    df = pd.DataFrame({
        "order_id": ["1", "2", "3"],
        "item": ["A", "B", "C"],
        "qty": [10, 1, 2],
        "price": [2.0, 5.0, 1.5],
        "order_date": ["2025-01-01", "2025-01-02", "2025-01-03"],
    })
    resolved, meta = DatasetResolver.resolve_dataset(df=df)
    rev_col = meta["column_mappings"]["revenue_col"]
    assert rev_col != "price"
    assert resolved[rev_col].sum() == 10 * 2.0 + 1 * 5.0 + 2 * 1.5


def test_eda_sku_grouping_unknown_members_and_gap_growth():
    """Products group by SKU, NULL members become 'Unknown' / 'Unknown country' (shares add up), growth skips month gaps."""
    df = pd.DataFrame({
        "invoice_no": ["1", "2", "3", "4"],
        "stock_code": ["A1", "A1", "B2", None],
        "description": ["MUG RED", "RED MUG", "JAR", "BAG"],
        "product_name": ["RED MUG", "RED MUG", "JAR", None],
        "country": ["UK", None, "UK", "FR"],
        "invoice_date": pd.to_datetime(["2025-01-05", "2025-02-05", "2025-04-05", "2025-04-06"]),
        "total_revenue": [10.0, 20.0, 30.0, 40.0],
    })
    mappings = {"transaction_col": "invoice_no", "product_col": "stock_code", "description_col": "description",
                "product_name_col": "product_name", "geo_col": "country", "date_col": "invoice_date",
                "revenue_col": "total_revenue", "quantity_col": None, "customer_col": None, "category_col": None}
    eng = EDAEngine(df, mappings)

    prods = eng.get_top_products_and_categories()["top_products_by_revenue"]
    mug = next(p for p in prods if p.get("stock_code") == "A1")
    assert mug["product"] == "RED MUG" and mug["revenue"] == 30.0
    assert round(sum(p["revenue_share_pct"] for p in prods), 2) == 100.0

    geo = eng.get_geographic_insights()["geography_breakdown"]
    assert any(g["region"] == "Unknown country" and g["revenue"] == 20.0 for g in geo)
    assert round(sum(g["revenue_share_pct"] for g in geo), 2) == 100.0

    months = {m["period"]: m for m in eng.get_revenue_trends()["monthly_trends"]}
    assert months["2025-02"]["growth_rate_pct"] == 100.0
    assert months["2025-04"]["gap_before"] is True and months["2025-04"]["growth_rate_pct"] is None
    assert round(sum(m["revenue_share_pct"] for m in months.values()), 2) == 100.0
