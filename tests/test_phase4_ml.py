"""
Unit and Integration Tests for Phase 4: Customer Segmentation (RFM K-Means) & Repeat Purchase ML.
Verifies dynamic compatibility, suitability guardrails on POS data, zero-leakage temporal split,
and academic model benchmarking.
"""

import pytest
import pandas as pd
import numpy as np
from fastapi.testclient import TestClient

from src.app.main import app
from src.analytics.dataset_resolver import DatasetResolver
from src.analytics.rfm_engine import RFMEngine
from src.analytics.repeat_purchase_ml import RepeatPurchaseML
from src.config import settings

client = TestClient(app)


@pytest.fixture
def pos_dataset() -> pd.DataFrame:
    """POS dataset lacking customer identifiers."""
    return pd.DataFrame({
        "transaction_id": ["T1", "T2", "T3", "T4", "T5"],
        "date": ["2026-01-01", "2026-01-02", "2026-01-03", "2026-01-04", "2026-01-05"],
        "product": ["P1", "P2", "P3", "P4", "P5"],
        "quantity": [1, 2, 1, 3, 2],
        "total_sales": [10.0, 20.0, 15.0, 30.0, 25.0],
    })


@pytest.fixture
def customer_rfm_df() -> pd.DataFrame:
    """E-commerce customer dataset with 20 distinct customers across diverse recency and spend."""
    np.random.seed(42)
    records = []
    base_date = pd.Timestamp("2025-01-01")

    for cust_idx in range(1, 21):
        cust_id = f"CUST_{cust_idx:03d}"
        n_purchases = np.random.randint(1, 8)
        for _ in range(n_purchases):
            day_offset = np.random.randint(0, 90)
            p_date = base_date + pd.Timedelta(days=day_offset)
            qty = np.random.randint(1, 10)
            price = round(np.random.uniform(5.0, 100.0), 2)
            records.append({
                "invoice_no": f"INV_{len(records)+1}",
                "customer_id": cust_id,
                "invoice_date": p_date,
                "quantity": qty,
                "unit_price": price,
                "total_revenue": round(qty * price, 2),
            })

    return pd.DataFrame(records)


@pytest.fixture
def longitudinal_customer_df() -> pd.DataFrame:
    """Longitudinal dataset spanning 120 days with 40 customers to test repeat purchase prediction."""
    np.random.seed(42)
    records = []
    base_date = pd.Timestamp("2025-01-01")

    for cust_idx in range(1, 41):
        cust_id = f"CUST_{cust_idx:03d}"
        # Some customers buy only early, some buy frequently throughout the 120 days
        is_repeat = (cust_idx % 2 == 0)
        n_orders = np.random.randint(4, 12) if is_repeat else np.random.randint(1, 3)

        for _ in range(n_orders):
            # Observation window (0-90 days), Prediction window (91-120 days)
            if is_repeat:
                day_offset = np.random.randint(10, 118)
            else:
                day_offset = np.random.randint(5, 75)  # only in observation window

            p_date = base_date + pd.Timedelta(days=day_offset)
            qty = np.random.randint(1, 5)
            price = round(np.random.uniform(10.0, 50.0), 2)
            records.append({
                "invoice_no": f"INV_{len(records)+1}",
                "customer_id": cust_id,
                "invoice_date": p_date,
                "quantity": qty,
                "unit_price": price,
                "total_revenue": round(qty * price, 2),
            })

    return pd.DataFrame(records)


def test_rfm_suitability_rejection_on_pos_data(pos_dataset):
    """Verifies RFM Engine gracefully returns NOT_SUPPORTED on POS data instead of crashing."""
    engine = RFMEngine(pos_dataset)
    suitability = engine.check_suitability()
    assert suitability["is_supported"] is False
    assert suitability["status"] == "NOT_SUPPORTED"
    assert "missing_fields" in suitability

    # Run clustering directly also returns refusal
    result = engine.run_rfm_clustering(k=4)
    assert result["is_supported"] is False
    assert result["status"] == "NOT_SUPPORTED"


def test_rfm_clustering_on_customer_dataset(customer_rfm_df):
    """Verifies end-to-end K-Means customer RFM segmentation with k=4, scaling, and segment labeling."""
    engine = RFMEngine(customer_rfm_df)
    suitability = engine.check_suitability()
    assert suitability["is_supported"] is True

    result = engine.run_rfm_clustering(k=4, random_state=42)
    assert result["is_supported"] is True
    assert result["status"] == "SUCCESS"

    # Verify model metadata
    meta = result["model_metadata"]
    assert meta["algorithm"] == "K-Means"
    assert meta["k_clusters"] == 4
    assert meta["total_customers_clustered"] == 20
    assert meta["log_transformed"] is True
    assert "silhouette_score" in meta

    # Verify segments
    segments = result["segments"]
    assert len(segments) == 4
    total_share = sum(s["customer_share_pct"] for s in segments)
    assert 99.0 <= total_share <= 101.0

    # Verify canonical segment names are assigned
    seg_names = {s["segment_name"] for s in segments}
    assert any(name in seg_names for name in ["Champions", "Loyal Customers", "At Risk", "Hibernating / Inactive"])

    # Verify customer assignments preview
    assignments = result["sample_customer_assignments"]
    assert len(assignments) > 0
    assert "recency" in assignments[0]
    assert "frequency" in assignments[0]
    assert "monetary" in assignments[0]
    assert "segment_name" in assignments[0]


def test_repeat_purchase_ml_suitability_rejections(pos_dataset, customer_rfm_df):
    """Verifies Repeat Purchase ML checks both customer tracking and longitudinal span >= 60 days."""
    # 1. POS dataset (missing customer ID)
    engine_pos = RepeatPurchaseML(pos_dataset)
    res_pos = engine_pos.check_suitability()
    assert res_pos["is_supported"] is False
    assert res_pos["status"] == "NOT_SUPPORTED"

    # 2. Dataset with only 5 days span
    short_span_df = customer_rfm_df.head(10).copy()
    engine_short = RepeatPurchaseML(short_span_df)
    res_short = engine_short.check_suitability()
    assert res_short["is_supported"] is False


def test_repeat_purchase_ml_temporal_split_and_training(longitudinal_customer_df):
    """Verifies zero-leakage observation/prediction split and ML training for repeat purchases."""
    engine = RepeatPurchaseML(longitudinal_customer_df)
    suitability = engine.check_suitability()
    assert suitability["is_supported"] is True

    # Check temporal split
    X, y, window_meta = engine.prepare_features_and_target(prediction_window_days=30)
    assert len(X) == len(y)
    assert window_meta["prediction_window_days"] == 30
    assert "recency_days" in X.columns
    assert "monetary_total" in X.columns
    assert "frequency" in X.columns

    # Train models
    eval_result = engine.train_and_evaluate(prediction_window_days=30, random_state=42)
    assert eval_result["is_supported"] is True
    assert eval_result["status"] == "SUCCESS"

    # Model comparison table
    comparison = eval_result["model_comparison"]
    assert len(comparison) == 3
    model_names = [c["model"] for c in comparison]
    assert "Baseline (Majority Class)" in model_names[0]
    assert "Logistic Regression" in model_names[1]
    assert "Random Forest" in model_names[2]

    # Evaluation metrics
    lr = eval_result["models"]["logistic_regression"]
    rf = eval_result["models"]["random_forest"]
    assert "accuracy" in lr and "roc_auc" in lr
    assert "confusion_matrix" in lr
    assert "accuracy" in rf and "roc_auc" in rf
    assert "confusion_matrix" in rf

    # Feature importance
    feat_imp = eval_result["feature_importance"]
    assert len(feat_imp["logistic_regression_coefficients"]) == 6
    assert len(feat_imp["random_forest_importances"]) == 6
    assert "academic_interpretation" in eval_result


def test_api_analytics_endpoints_rfm_and_repeat_purchase(retail_dataset):
    """RFM and repeat-purchase endpoints run on an explicitly selected, loaded dataset."""
    rfm_res = client.post(
        f"{settings.API_V1_STR}/analytics/rfm/run",
        json={"dataset_id": retail_dataset, "k": 4, "random_state": 42},
    )
    assert rfm_res.status_code == 200, rfm_res.text
    rfm_body = rfm_res.json()
    assert rfm_body["dataset_id"] == retail_dataset
    assert rfm_body["data"]["is_supported"] is True
    assert rfm_body["data"]["status"] == "SUCCESS"
    assert len(rfm_body["data"]["segments"]) == 4
    # 60 synthetic customers; lines without a customer id belong to no customer and are not clustered
    assert rfm_body["data"]["model_metadata"]["total_customers_clustered"] == 60

    seg_res = client.get(f"{settings.API_V1_STR}/analytics/rfm/segments",
                         params={"dataset_id": retail_dataset, "k": 4})
    assert seg_res.status_code == 200

    rp_res = client.post(
        f"{settings.API_V1_STR}/analytics/repeat-purchase/train",
        json={"dataset_id": retail_dataset, "prediction_window_days": 30, "random_state": 42},
    )
    assert rp_res.status_code == 200, rp_res.text
    assert rp_res.json()["dataset_id"] == retail_dataset
    assert "data" in rp_res.json()

    # k is validated by the request schema (2..10) and unknown fields are rejected
    bad = client.post(f"{settings.API_V1_STR}/analytics/rfm/run", json={"dataset_id": retail_dataset, "k": 1})
    assert bad.status_code == 422
    extra = client.post(f"{settings.API_V1_STR}/analytics/rfm/run", json={"dataset_id": retail_dataset, "file_path": "x"})
    assert extra.status_code == 422


def test_rfm_recency_guardrail_and_segment_cards_match_assignments():
    """Every customer with recency > 180d is At Risk/Hibernating, and cards are built from final labels."""
    rng = np.random.default_rng(0)
    rows = []
    base = pd.Timestamp("2024-01-01")
    for c in range(300):
        for _ in range(rng.integers(1, 6)):
            rows.append({"invoice_no": f"I{len(rows)}", "customer_id": f"C{c}",
                         "invoice_date": base + pd.Timedelta(days=int(rng.integers(0, 400))),
                         "quantity": 1, "total_revenue": float(rng.uniform(5, 500))})
    # a cancellation-only customer has no purchase and is excluded, not clustered
    rows.append({"invoice_no": "C999", "customer_id": "CX", "invoice_date": base, "quantity": -1, "total_revenue": -50.0})
    engine = RFMEngine(pd.DataFrame(rows))
    result = engine.run_rfm_clustering(k=4)
    rfm_meta = result["model_metadata"]
    assert rfm_meta["eligibility"]["excluded_no_purchase_customers"] == 1
    assert rfm_meta["total_customers_clustered"] == 300

    rfm = engine.compute_rfm_table()
    assert len(rfm) == 300
    assigned = {a["customer_id"]: a for a in result["sample_customer_assignments"]}
    for a in assigned.values():
        if a["recency"] > 180:
            assert a["segment_name"] in ("At Risk", "Hibernating / Inactive")
    assert sum(s["customer_count"] for s in result["segments"]) == 300
    names = [s["segment_name"] for s in result["segments"]]
    assert len(names) == len(set(names))


def test_repeat_purchase_ignores_cancellations_and_reports_undefined_auc(longitudinal_customer_df):
    """A cancellation in the prediction window is not a repurchase; one-class AUC is None, not 0.5."""
    engine = RepeatPurchaseML(longitudinal_customer_df)
    _, y, meta = engine.prepare_features_and_target(prediction_window_days=30)
    lapsed = next(c for c in ["CUST_001", "CUST_003", "CUST_005"])
    late = pd.Timestamp(meta["max_date"])
    extra = pd.DataFrame([{"invoice_no": "C1", "customer_id": lapsed, "invoice_date": late,
                           "quantity": -1, "unit_price": 10.0, "total_revenue": -10.0}])
    _, y2, _ = RepeatPurchaseML(pd.concat([longitudinal_customer_df, extra], ignore_index=True)).prepare_features_and_target(30)
    assert int(y2.sum()) == int(y.sum())

    from src.analytics.repeat_purchase_ml import _auc
    assert _auc(np.array([1, 1, 1]), np.array([0.2, 0.5, 0.9])) is None

    res = engine.train_and_evaluate()
    split = res["train_test_split"]
    assert split["train_positive"] + split["train_negative"] == split["train_samples"]
    assert ("Stratified" in split["evaluation_method"]) == split["stratified"]
