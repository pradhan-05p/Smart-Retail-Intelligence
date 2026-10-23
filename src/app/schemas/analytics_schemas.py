"""
Pydantic Schemas for Phase 3 (EDA) and Phase 4 (RFM & Repeat Purchase ML).
"""

from typing import Dict, List, Optional, Any, Union
from pydantic import BaseModel, Field


class EDARequest(BaseModel):
    dataset_id: Optional[str] = Field(
        default=None,
        description="Dataset identifier registered in DatasetRegistry. Defaults to active dataset if omitted.",
    )
    file_path: Optional[str] = Field(
        default=None,
        description="Optional direct file path to custom CSV/Excel dataset.",
    )
    top_n: int = Field(
        default=10,
        description="Number of top items to return for products, categories, and geographies.",
    )


class RFMRunRequest(BaseModel):
    dataset_id: Optional[str] = Field(
        default=None,
        description="Dataset identifier. Defaults to active dataset.",
    )
    file_path: Optional[str] = Field(
        default=None,
        description="Optional direct file path.",
    )
    k: int = Field(
        default=4,
        description="Number of clusters for K-Means (DMDW benchmark standard is 4).",
    )
    random_state: int = Field(
        default=42,
        description="Random seed for reproducible academic results.",
    )


class RepeatPurchaseRequest(BaseModel):
    dataset_id: Optional[str] = Field(
        default=None,
        description="Dataset identifier. Defaults to active dataset.",
    )
    file_path: Optional[str] = Field(
        default=None,
        description="Optional direct file path.",
    )
    prediction_window_days: int = Field(
        default=30,
        description="Forward observation window in days for binary repeat purchase classification.",
    )
    random_state: int = Field(
        default=42,
        description="Random seed for deterministic train-test splitting and models.",
    )


class MarketBasketMineRequest(BaseModel):
    dataset_id: Optional[str] = Field(
        default=None,
        description="Dataset identifier. Defaults to active dataset.",
    )
    file_path: Optional[str] = Field(
        default=None,
        description="Optional direct file path.",
    )
    min_support: float = Field(
        default=0.02,
        ge=0.0001,
        le=1.0,
        description="Minimum support threshold for Apriori frequent itemsets.",
    )
    min_confidence: float = Field(
        default=0.30,
        ge=0.01,
        le=1.0,
        description="Minimum confidence threshold for association rules.",
    )
    min_lift: float = Field(
        default=1.0,
        ge=0.0,
        description="Minimum lift threshold for association rules.",
    )
    sample_size: Optional[int] = Field(
        default=15000,
        description="Optional transaction cap for ultra-fast mining on huge datasets.",
    )


class AnalyticsGenericResponse(BaseModel):
    status: str
    dataset_id: str
    dataset_name: str
    data: Dict[str, Any]
    error: Optional[str] = None
