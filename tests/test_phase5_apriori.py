"""
Unit and Integration Tests for Phase 5: Market Basket Analysis Using Apriori Algorithm.
Verifies association rule mining, support/confidence/lift computation,
cross-sell product recommendations, and API endpoints.
"""

import pytest
import pandas as pd
from fastapi.testclient import TestClient

from src.app.main import app
from src.analytics.market_basket import MarketBasketEngine
from src.config import settings

client = TestClient(app)


@pytest.fixture
def sample_basket_df() -> pd.DataFrame:
    """Synthetic retail transactions with deliberate co-purchasing patterns."""
    return pd.DataFrame({
        "invoice_no": [
            "INV1", "INV1", "INV1",
            "INV2", "INV2",
            "INV3", "INV3", "INV3",
            "INV4", "INV4",
            "INV5", "INV5", "INV5",
            "INV6", "INV6",
            "INV7", "INV7", "INV7",
            "INV8", "INV8",
        ],
        "description": [
            # High affinity: Mouse + Keyboard + Mouse Pad
            "Wireless Mouse", "Mechanical Keyboard", "Mouse Pad",
            "Wireless Mouse", "Mechanical Keyboard",
            "Wireless Mouse", "Mechanical Keyboard", "USB Cable",
            "Wireless Mouse", "Mechanical Keyboard",
            "Wireless Mouse", "Mechanical Keyboard", "Mouse Pad",
            "T-Shirt", "Jeans",
            "T-Shirt", "Jeans", "Sneakers",
            "T-Shirt", "Jeans",
        ],
        "quantity": [1] * 20,
        "unit_price": [15.0] * 20,
    })


@pytest.fixture
def unsuited_basket_df() -> pd.DataFrame:
    """Dataset with no product column."""
    return pd.DataFrame({
        "invoice_no": ["1", "2", "3"],
        "price": [10.0, 20.0, 30.0],
    })


def test_market_basket_suitability_check(unsuited_basket_df, sample_basket_df):
    """Verifies pre-flight suitability check rejects datasets lacking required roles."""
    engine_bad = MarketBasketEngine(unsuited_basket_df)
    res_bad = engine_bad.check_suitability()
    assert res_bad["is_supported"] is False
    assert res_bad["status"] == "NOT_SUPPORTED"

    engine_good = MarketBasketEngine(sample_basket_df)
    res_good = engine_good.check_suitability()
    assert res_good["is_supported"] is True
    assert res_good["total_transactions"] == 8


def test_market_basket_apriori_rule_mining(sample_basket_df):
    """Verifies Apriori association rule mining finds expected frequent pairs and positive lift."""
    engine = MarketBasketEngine(sample_basket_df)
    result = engine.mine_rules(min_support=0.20, min_confidence=0.50, min_lift=1.0)

    assert result["is_supported"] is True
    assert result["status"] == "SUCCESS"
    assert "metadata" in result
    meta = result["metadata"]
    assert meta["algorithm"] == "Apriori"
    assert meta["total_transactions_analyzed"] == 8
    assert meta["association_rules_discovered"] > 0
    assert meta["max_lift_achieved"] > 1.0

    # Verify rules format
    rules = result["rules"]
    assert len(rules) > 0
    first_rule = rules[0]
    assert "antecedent_str" in first_rule
    assert "consequent_str" in first_rule
    assert "support" in first_rule
    assert "confidence" in first_rule
    assert "lift" in first_rule
    assert first_rule["lift"] >= 1.0

    # Top multi-item bundles
    bundles = result["top_bundles"]
    assert len(bundles) > 0
    assert bundles[0]["bundle_size"] >= 2


def test_product_recommendations(sample_basket_df):
    """Verifies cross-sell product recommendation retrieval for a given product."""
    engine = MarketBasketEngine(sample_basket_df)
    rec = engine.get_product_recommendations(product_query="Mechanical Keyboard", top_n=3)

    assert rec["recommendations_found"] > 0
    assert len(rec["recommendations"]) > 0
    rec_names = [r["recommended_product"] for r in rec["recommendations"]]
    assert "Wireless Mouse" in rec_names


def test_api_basket_endpoints(retail_dataset):
    """Market basket endpoints mine the explicitly selected, loaded dataset."""
    heart = "WHITE HANGING HEART, T-LIGHT HOLDER"  # quoted field with an embedded comma in the CSV
    lantern = "WHITE METAL LANTERN"

    mine_res = client.post(
        f"{settings.API_V1_STR}/analytics/basket/mine",
        json={"dataset_id": retail_dataset, "min_support": 0.02, "min_confidence": 0.30, "sample_size": 5000},
    )
    assert mine_res.status_code == 200, mine_res.text
    body = mine_res.json()
    assert body["dataset_id"] == retail_dataset
    data = body["data"]
    assert data["is_supported"] is True
    # The synthetic generator always puts these two products in the same basket.
    assert any(heart in rule["antecedents"] and lantern in rule["consequents"] for rule in data["rules"])

    rules_res = client.get(f"{settings.API_V1_STR}/analytics/basket/rules",
                           params={"dataset_id": retail_dataset, "min_support": 0.02})
    assert rules_res.status_code == 200

    rec_res = client.get(f"{settings.API_V1_STR}/analytics/basket/recommend",
                         params={"dataset_id": retail_dataset, "product_query": "WHITE HANGING", "top_n": 3})
    assert rec_res.status_code == 200, rec_res.text
    recommended = [r["recommended_product"] for r in rec_res.json()["data"]["recommendations"]]
    assert lantern in recommended


def test_mapped_single_item_invoices_do_not_fabricate_baskets():
    """With mapped invoice/product columns, single-item invoices give no baskets (no text splitting)."""
    df = pd.DataFrame({"invoice_no": ["1", "2", "3", "4"],
                       "description": ["SET OF 3 TINS, PANTRY", "MUG, RED", "JAR, BLUE", "BAG"]})
    engine = MarketBasketEngine(df, {"transaction_col": "invoice_no", "description_col": "description", "product_col": None})
    assert engine._prepare_transactions() == ([], 4)
    assert engine.check_suitability()["is_supported"] is False


def test_cancellations_excluded_and_rule_count_uncapped(sample_basket_df):
    """'C' invoices / non-positive quantities are not baskets; the discovered rule count is not the list cap."""
    cancels = pd.DataFrame({"invoice_no": ["C9", "C9"], "description": ["T-Shirt", "Mouse Pad"],
                            "quantity": [-1, -1], "unit_price": [15.0, 15.0]})
    engine = MarketBasketEngine(pd.concat([sample_basket_df, cancels], ignore_index=True))
    baskets, total = engine._prepare_transactions()
    assert total == 8 and all(not ("T-Shirt" in b and "Mouse Pad" in b) for b in baskets)

    full = engine.mine_rules(min_support=0.1, min_confidence=0.1, max_rules=None)["metadata"]
    capped = engine.mine_rules(min_support=0.1, min_confidence=0.1, max_rules=2)["metadata"]
    assert capped["rules_returned"] == 2
    assert capped["association_rules_discovered"] == full["association_rules_discovered"] > 2

    rec = engine.get_product_recommendations("Wireless Mouse", min_support=0.1, min_confidence=0.1)
    assert rec["thresholds"]["min_support"] == 0.1 and rec["recommendations_found"] > 0
