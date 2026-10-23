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


def test_api_eda_endpoints_with_active_dataset():
    """Tests EDA REST endpoints against the active dataset."""
    # Overview
    res = client.get(f"{settings.API_V1_STR}/analytics/eda/overview")
    assert res.status_code == 200
    data = res.json()
    assert data["status"] == "success"
    assert "total_revenue" in data["data"]
    assert "total_transactions" in data["data"]

    # Trends
    res = client.get(f"{settings.API_V1_STR}/analytics/eda/trends")
    assert res.status_code == 200
    assert "monthly_trends" in res.json()["data"]

    # Products
    res = client.get(f"{settings.API_V1_STR}/analytics/eda/products?top_n=5")
    assert res.status_code == 200
    assert "top_products_by_revenue" in res.json()["data"]

    # Geography
    res = client.get(f"{settings.API_V1_STR}/analytics/eda/geography?top_n=5")
    assert res.status_code == 200
    assert "geography_breakdown" in res.json()["data"]

    # Seasonality
    res = client.get(f"{settings.API_V1_STR}/analytics/eda/seasonality")
    assert res.status_code == 200
    assert "day_of_week_distribution" in res.json()["data"]

    # Customer Distribution
    res = client.get(f"{settings.API_V1_STR}/analytics/eda/customer-distribution")
    assert res.status_code == 200
    assert "available" in res.json()["data"]

    # Full Run POST
    post_res = client.post(
        f"{settings.API_V1_STR}/analytics/eda/run",
        json={"top_n": 5},
    )
    assert post_res.status_code == 200
    report = post_res.json()["data"]
    assert "overview_kpis" in report
    assert "revenue_trends" in report
    assert "top_products_and_categories" in report
    assert "continuous_variable_statistics" in report
