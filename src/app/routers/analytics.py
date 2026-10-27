"""
Analytics and Machine Learning Router (Phases 3-5).

Every endpoint works on the dataset named by ``dataset_id`` and reads its published
star schema (see ``src/analytics/warehouse_frames.py``). Missing, unknown or
not-yet-loaded datasets return 400 / 404 / 409 with a clear message; nothing falls
back to a default benchmark.
"""

from contextlib import contextmanager
from typing import Optional

from fastapi import APIRouter, HTTPException, Query, status

from src.analytics.dataset_resolver import DatasetResolver
from src.analytics.eda_engine import EDAEngine
from src.analytics.rfm_engine import RFMEngine
from src.analytics.repeat_purchase_ml import RepeatPurchaseML
from src.app.schemas.analytics_schemas import (
    EDARequest,
    RFMRunRequest,
    RepeatPurchaseRequest,
    MarketBasketMineRequest,
)

router = APIRouter(prefix="/analytics", tags=["Analytics & Machine Learning"])

_DATASET_QUERY = "ID of a loaded dataset (required)."


@contextmanager
def _engine_errors():
    """Translate data-dependent engine errors into 400s; unexpected errors become logged 500s."""
    try:
        yield
    except (ValueError, KeyError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Analysis could not run: {exc}")


def _envelope(meta, data, supported: Optional[bool] = None):
    state = "success" if supported is None or supported else "unsupported"
    return {"status": state, "dataset_id": meta["dataset_id"], "dataset_name": meta["name"], "data": data}


@router.get("/eda/overview", summary="Get core retail overview KPIs")
def get_eda_overview(dataset_id: Optional[str] = Query(None, description=_DATASET_QUERY)):
    df, meta = DatasetResolver.resolve_dataset(dataset_id=dataset_id)
    with _engine_errors():
        data = EDAEngine(df, meta["column_mappings"]).get_overview_kpis()
    return _envelope(meta, data)


@router.get("/eda/trends", summary="Get monthly and quarterly revenue trends")
def get_eda_trends(dataset_id: Optional[str] = Query(None, description=_DATASET_QUERY)):
    df, meta = DatasetResolver.resolve_dataset(dataset_id=dataset_id)
    with _engine_errors():
        data = EDAEngine(df, meta["column_mappings"]).get_revenue_trends()
    return _envelope(meta, data)


@router.get("/eda/products", summary="Get top products and category distribution")
def get_eda_products(
    dataset_id: Optional[str] = Query(None, description=_DATASET_QUERY),
    top_n: int = Query(10, ge=1, le=100),
):
    df, meta = DatasetResolver.resolve_dataset(dataset_id=dataset_id)
    with _engine_errors():
        data = EDAEngine(df, meta["column_mappings"]).get_top_products_and_categories(top_n=top_n)
    return _envelope(meta, data)


@router.get("/eda/geography", summary="Get geographic sales breakdown")
def get_eda_geography(
    dataset_id: Optional[str] = Query(None, description=_DATASET_QUERY),
    top_n: int = Query(10, ge=1, le=100),
):
    df, meta = DatasetResolver.resolve_dataset(dataset_id=dataset_id)
    with _engine_errors():
        data = EDAEngine(df, meta["column_mappings"]).get_geographic_insights(top_n=top_n)
    return _envelope(meta, data)


@router.get("/eda/seasonality", summary="Get temporal seasonality (day of week & hourly)")
def get_eda_seasonality(dataset_id: Optional[str] = Query(None, description=_DATASET_QUERY)):
    df, meta = DatasetResolver.resolve_dataset(dataset_id=dataset_id)
    with _engine_errors():
        data = EDAEngine(df, meta["column_mappings"]).get_temporal_seasonality()
    return _envelope(meta, data)


@router.get("/eda/customer-distribution", summary="Get customer spending distribution and Pareto 80/20")
def get_eda_customer_distribution(dataset_id: Optional[str] = Query(None, description=_DATASET_QUERY)):
    df, meta = DatasetResolver.resolve_dataset(dataset_id=dataset_id)
    with _engine_errors():
        data = EDAEngine(df, meta["column_mappings"]).get_customer_spending_distribution()
    return _envelope(meta, data)


@router.post("/eda/run", summary="Generate comprehensive full EDA report")
def run_full_eda(request: EDARequest):
    df, meta = DatasetResolver.resolve_dataset(dataset_id=request.dataset_id)
    with _engine_errors():
        data = EDAEngine(df, meta["column_mappings"]).generate_full_eda_report(dataset_name=meta["name"])
    return _envelope(meta, data)


@router.post("/rfm/run", summary="Run K-Means customer RFM segmentation")
def run_rfm_clustering(request: RFMRunRequest):
    df, meta = DatasetResolver.resolve_dataset(dataset_id=request.dataset_id)
    with _engine_errors():
        result = RFMEngine(df, meta["column_mappings"]).run_rfm_clustering(
            k=request.k, random_state=request.random_state)
    return _envelope(meta, result, result.get("is_supported", False))


@router.get("/rfm/segments", summary="Quick fetch of customer RFM segments")
def get_rfm_segments(
    dataset_id: Optional[str] = Query(None, description=_DATASET_QUERY),
    k: int = Query(4, ge=4, le=4, description="Fixed at 4: segment names map one archetype per cluster."),
):
    df, meta = DatasetResolver.resolve_dataset(dataset_id=dataset_id)
    with _engine_errors():
        result = RFMEngine(df, meta["column_mappings"]).run_rfm_clustering(k=k, random_state=42)
    return _envelope(meta, result, result.get("is_supported", False))


@router.post("/repeat-purchase/train", summary="Train repeat purchase classification models")
def train_repeat_purchase_ml(request: RepeatPurchaseRequest):
    df, meta = DatasetResolver.resolve_dataset(dataset_id=request.dataset_id)
    with _engine_errors():
        result = RepeatPurchaseML(df, meta["column_mappings"]).train_and_evaluate(
            prediction_window_days=request.prediction_window_days, random_state=request.random_state)
    return _envelope(meta, result, result.get("is_supported", False))


@router.post("/basket/mine", summary="Mine association rules using Apriori algorithm")
def mine_market_basket_rules(request: MarketBasketMineRequest):
    from src.analytics.market_basket import MarketBasketEngine

    df, meta = DatasetResolver.resolve_dataset(dataset_id=request.dataset_id)
    with _engine_errors():
        result = MarketBasketEngine(df, meta["column_mappings"]).mine_rules(
            min_support=request.min_support, min_confidence=request.min_confidence,
            min_lift=request.min_lift, sample_size=request.sample_size)
    return _envelope(meta, result, result.get("is_supported", False))


@router.get("/basket/rules", summary="Quick fetch of association rules")
def get_basket_rules(
    dataset_id: Optional[str] = Query(None, description=_DATASET_QUERY),
    min_support: float = Query(0.02, ge=0.0001, le=1.0),
    min_confidence: float = Query(0.30, ge=0.01, le=1.0),
    min_lift: float = Query(1.0, ge=0.0),
):
    from src.analytics.market_basket import MarketBasketEngine

    df, meta = DatasetResolver.resolve_dataset(dataset_id=dataset_id)
    with _engine_errors():
        result = MarketBasketEngine(df, meta["column_mappings"]).mine_rules(
            min_support=min_support, min_confidence=min_confidence, min_lift=min_lift)
    return _envelope(meta, result, result.get("is_supported", False))


@router.get("/basket/recommend", summary="Get cross-sell recommendations for a product")
def get_product_recommendations(
    product_query: str = Query(..., min_length=1, max_length=200),
    dataset_id: Optional[str] = Query(None, description=_DATASET_QUERY),
    top_n: int = Query(5, ge=1, le=20),
    min_support: float = Query(0.02, ge=0.0001, le=1.0),
    min_confidence: float = Query(0.30, ge=0.01, le=1.0),
    min_lift: float = Query(1.0, ge=0.0),
):
    from src.analytics.market_basket import MarketBasketEngine

    df, meta = DatasetResolver.resolve_dataset(dataset_id=dataset_id)
    with _engine_errors():
        result = MarketBasketEngine(df, meta["column_mappings"]).get_product_recommendations(
            product_query=product_query, top_n=top_n, min_support=min_support,
            min_confidence=min_confidence, min_lift=min_lift)
    return _envelope(meta, result)
