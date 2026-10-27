"""
Stage 1 review-defect checks on the bundled Online Retail II benchmark (EDA, RFM,
repeat-purchase ML, market basket). Moved here unchanged from the former
test_phase9_10_olap.py when the legacy pandas OLAP engine was retired; the OLAP
tests now live in test_olap_state.py, test_olap_engine.py and test_olap_stress.py.

The benchmark is loaded through the normal ingestion pipeline (``benchmark_dataset``)
and the tests skip when the bundled CSV is absent.
"""

from __future__ import annotations

import pytest

from src.analytics.dataset_resolver import DatasetResolver
from src.analytics.eda_engine import EDAEngine
from src.analytics.market_basket import MarketBasketEngine
from src.analytics.repeat_purchase_ml import RepeatPurchaseML
from src.analytics.rfm_engine import RFMEngine


def _benchmark_frame(dataset_id):
    df, meta = DatasetResolver.resolve_dataset(dataset_id)
    return df, meta["column_mappings"]


def test_defect_1_sku_catalog_count_is_4631(benchmark_dataset):
    """4,631 unique stock codes vs 5,241 unique line descriptions: products are stock codes."""
    df, roles = _benchmark_frame(benchmark_dataset)
    kpis = EDAEngine(df, roles).get_overview_kpis()
    assert kpis["distinct_skus"] == 4631
    assert kpis["total_unique_products"] == 4631
    assert kpis["distinct_descriptions"] == 5241
    assert kpis["total_transactions"] == 36969
    assert round(kpis["average_order_value"], 2) == 469.98


def test_defect_2_customer_12346_not_champions(benchmark_dataset):
    """Customer 12346 (recency 326 days, £77,556.46) is At Risk, not Champions."""
    df, roles = _benchmark_frame(benchmark_dataset)
    clustering = RFMEngine(df, roles).run_rfm_clustering(k=4)
    c12346 = next(x for x in clustering["sample_customer_assignments"] if str(x["customer_id"]) == "12346")
    assert c12346["recency"] == 326
    assert c12346["segment_name"] == "At Risk"


def test_defect_3_repeat_purchase_metrics_and_baseline(benchmark_dataset):
    """The baseline ROC-AUC is measured, and feature importances sum to 100%."""
    df, roles = _benchmark_frame(benchmark_dataset)
    eval_res = RepeatPurchaseML(df, roles).train_and_evaluate()
    assert eval_res["models"]["baseline"]["roc_auc"] >= 0.5
    total_pct = sum(item["importance_pct"] for item in eval_res["feature_importance"]["random_forest_importances"])
    assert pytest.approx(total_pct, 0.01) == 100.0


def test_defect_4_market_basket_threshold_integrity(benchmark_dataset):
    """Apriori keeps the requested support/confidence (no silent adaptive lowering)."""
    df, roles = _benchmark_frame(benchmark_dataset)
    metadata = MarketBasketEngine(df, roles).mine_rules(
        min_support=0.03, min_confidence=0.30, sample_size=5000, allow_adaptive_fallback=False)["metadata"]
    assert metadata["requested_min_support"] == metadata["effective_min_support"] == 0.03
    assert metadata["requested_min_confidence"] == metadata["effective_min_confidence"] == 0.30
    assert metadata["threshold_adjusted"] is False


def test_defect_5_aov_documentation_and_badge(benchmark_dataset):
    """AOV = total revenue / distinct invoices (£469.98 on the benchmark)."""
    df, roles = _benchmark_frame(benchmark_dataset)
    kpis = EDAEngine(df, roles).get_overview_kpis()
    calc_aov = round(kpis["total_revenue"] / kpis["total_transactions"], 2)
    assert kpis["average_order_value"] == calc_aov == 469.98
