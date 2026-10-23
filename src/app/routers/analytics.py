"""
Analytics and Machine Learning Router for Smart Retail Intelligence Engine.
Provides endpoints for Phase 3 (Exploratory Data Analysis) and Phase 4 (RFM & Repeat Purchase ML).
Fully supports dynamic dataset switching across active registry datasets and custom file uploads.
"""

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


@router.get("/eda/overview", summary="Get core retail overview KPIs")
def get_eda_overview(dataset_id: Optional[str] = Query(None, description="Registered dataset ID. Defaults to active.")):
    try:
        df, meta = DatasetResolver.resolve_dataset(dataset_id=dataset_id)
        engine = EDAEngine(df, meta["column_mappings"])
        kpis = engine.get_overview_kpis()
        return {
            "status": "success",
            "dataset_id": meta["dataset_id"],
            "dataset_name": meta["name"],
            "data": kpis,
        }
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.get("/eda/trends", summary="Get monthly and quarterly revenue trends")
def get_eda_trends(dataset_id: Optional[str] = Query(None, description="Registered dataset ID. Defaults to active.")):
    try:
        df, meta = DatasetResolver.resolve_dataset(dataset_id=dataset_id)
        engine = EDAEngine(df, meta["column_mappings"])
        trends = engine.get_revenue_trends()
        return {
            "status": "success",
            "dataset_id": meta["dataset_id"],
            "dataset_name": meta["name"],
            "data": trends,
        }
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.get("/eda/products", summary="Get top products and category distribution")
def get_eda_products(
    dataset_id: Optional[str] = Query(None, description="Registered dataset ID. Defaults to active."),
    top_n: int = Query(10, ge=1, le=100, description="Number of top products to return."),
):
    try:
        df, meta = DatasetResolver.resolve_dataset(dataset_id=dataset_id)
        engine = EDAEngine(df, meta["column_mappings"])
        products = engine.get_top_products_and_categories(top_n=top_n)
        return {
            "status": "success",
            "dataset_id": meta["dataset_id"],
            "dataset_name": meta["name"],
            "data": products,
        }
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.get("/eda/geography", summary="Get geographic sales breakdown")
def get_eda_geography(
    dataset_id: Optional[str] = Query(None, description="Registered dataset ID. Defaults to active."),
    top_n: int = Query(10, ge=1, le=100, description="Number of top regions to return."),
):
    try:
        df, meta = DatasetResolver.resolve_dataset(dataset_id=dataset_id)
        engine = EDAEngine(df, meta["column_mappings"])
        geo = engine.get_geographic_insights(top_n=top_n)
        return {
            "status": "success",
            "dataset_id": meta["dataset_id"],
            "dataset_name": meta["name"],
            "data": geo,
        }
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.get("/eda/seasonality", summary="Get temporal seasonality (day of week & hourly)")
def get_eda_seasonality(dataset_id: Optional[str] = Query(None, description="Registered dataset ID. Defaults to active.")):
    try:
        df, meta = DatasetResolver.resolve_dataset(dataset_id=dataset_id)
        engine = EDAEngine(df, meta["column_mappings"])
        seasonality = engine.get_temporal_seasonality()
        return {
            "status": "success",
            "dataset_id": meta["dataset_id"],
            "dataset_name": meta["name"],
            "data": seasonality,
        }
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.get("/eda/customer-distribution", summary="Get customer spending distribution and Pareto 80/20")
def get_eda_customer_distribution(dataset_id: Optional[str] = Query(None, description="Registered dataset ID. Defaults to active.")):
    try:
        df, meta = DatasetResolver.resolve_dataset(dataset_id=dataset_id)
        engine = EDAEngine(df, meta["column_mappings"])
        distribution = engine.get_customer_spending_distribution()
        return {
            "status": "success",
            "dataset_id": meta["dataset_id"],
            "dataset_name": meta["name"],
            "data": distribution,
        }
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.post("/eda/run", summary="Generate comprehensive full EDA report")
def run_full_eda(request: EDARequest):
    try:
        df, meta = DatasetResolver.resolve_dataset(
            dataset_id=request.dataset_id,
            file_path=request.file_path,
        )
        engine = EDAEngine(df, meta["column_mappings"])
        report = engine.generate_full_eda_report(dataset_name=meta["name"])
        return {
            "status": "success",
            "dataset_id": meta["dataset_id"],
            "dataset_name": meta["name"],
            "data": report,
        }
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.post("/rfm/run", summary="Run K-Means customer RFM segmentation")
def run_rfm_clustering(request: RFMRunRequest):
    try:
        df, meta = DatasetResolver.resolve_dataset(
            dataset_id=request.dataset_id,
            file_path=request.file_path,
        )
        engine = RFMEngine(df, meta["column_mappings"])
        result = engine.run_rfm_clustering(k=request.k, random_state=request.random_state)
        return {
            "status": "success" if result.get("is_supported", False) else "unsupported",
            "dataset_id": meta["dataset_id"],
            "dataset_name": meta["name"],
            "data": result,
        }
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.get("/rfm/segments", summary="Quick fetch of customer RFM segments")
def get_rfm_segments(
    dataset_id: Optional[str] = Query(None, description="Registered dataset ID. Defaults to active."),
    k: int = Query(4, ge=2, le=10, description="Number of clusters."),
):
    try:
        df, meta = DatasetResolver.resolve_dataset(dataset_id=dataset_id)
        engine = RFMEngine(df, meta["column_mappings"])
        result = engine.run_rfm_clustering(k=k, random_state=42)
        return {
            "status": "success" if result.get("is_supported", False) else "unsupported",
            "dataset_id": meta["dataset_id"],
            "dataset_name": meta["name"],
            "data": result,
        }
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.post("/repeat-purchase/train", summary="Train 30-day repeat purchase classification models")
def train_repeat_purchase_ml(request: RepeatPurchaseRequest):
    try:
        df, meta = DatasetResolver.resolve_dataset(
            dataset_id=request.dataset_id,
            file_path=request.file_path,
        )
        engine = RepeatPurchaseML(df, meta["column_mappings"])
        result = engine.train_and_evaluate(
            prediction_window_days=request.prediction_window_days,
            random_state=request.random_state,
        )
        return {
            "status": "success" if result.get("is_supported", False) else "unsupported",
            "dataset_id": meta["dataset_id"],
            "dataset_name": meta["name"],
            "data": result,
        }
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.post("/basket/mine", summary="Mine association rules using Apriori algorithm")
def mine_market_basket_rules(request: MarketBasketMineRequest):
    try:
        from src.analytics.market_basket import MarketBasketEngine
        df, meta = DatasetResolver.resolve_dataset(
            dataset_id=request.dataset_id,
            file_path=request.file_path,
        )
        engine = MarketBasketEngine(df, meta["column_mappings"])
        result = engine.mine_rules(
            min_support=request.min_support,
            min_confidence=request.min_confidence,
            min_lift=request.min_lift,
            sample_size=request.sample_size,
        )
        return {
            "status": "success" if result.get("is_supported", False) else "unsupported",
            "dataset_id": meta["dataset_id"],
            "dataset_name": meta["name"],
            "data": result,
        }
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.get("/basket/rules", summary="Quick fetch of association rules")
def get_basket_rules(
    dataset_id: Optional[str] = Query(None, description="Registered dataset ID. Defaults to active."),
    min_support: float = Query(0.02, ge=0.0001, le=1.0, description="Minimum support threshold."),
    min_confidence: float = Query(0.30, ge=0.01, le=1.0, description="Minimum confidence threshold."),
    min_lift: float = Query(1.0, ge=0.0, description="Minimum lift threshold."),
):
    try:
        from src.analytics.market_basket import MarketBasketEngine
        df, meta = DatasetResolver.resolve_dataset(dataset_id=dataset_id)
        engine = MarketBasketEngine(df, meta["column_mappings"])
        result = engine.mine_rules(
            min_support=min_support,
            min_confidence=min_confidence,
            min_lift=min_lift,
        )
        return {
            "status": "success" if result.get("is_supported", False) else "unsupported",
            "dataset_id": meta["dataset_id"],
            "dataset_name": meta["name"],
            "data": result,
        }
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.get("/basket/recommend", summary="Get cross-sell recommendations for a product")
def get_product_recommendations(
    product_query: str = Query(..., description="Product name or SKU to get recommendations for."),
    dataset_id: Optional[str] = Query(None, description="Registered dataset ID. Defaults to active."),
    top_n: int = Query(5, ge=1, le=20, description="Number of companion recommendations to return."),
):
    try:
        from src.analytics.market_basket import MarketBasketEngine
        df, meta = DatasetResolver.resolve_dataset(dataset_id=dataset_id)
        engine = MarketBasketEngine(df, meta["column_mappings"])
        result = engine.get_product_recommendations(product_query=product_query, top_n=top_n)
        return {
            "status": "success",
            "dataset_id": meta["dataset_id"],
            "dataset_name": meta["name"],
            "data": result,
        }
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))

