"""
Pydantic Schemas for Phase 3 (EDA), Phase 4 (RFM & Repeat Purchase ML) and Phase 5 (basket).

Every request names the dataset explicitly. There is no implicit "active" dataset and
no direct file-path access; unknown fields are rejected.
"""

from typing import Any, Dict, Optional

from pydantic import BaseModel, ConfigDict, Field

_DATASET_ID_DESC = "ID of a loaded dataset (from GET /api/datasets). Required."


class EDARequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dataset_id: Optional[str] = Field(default=None, description=_DATASET_ID_DESC)
    top_n: int = Field(default=10, ge=1, le=100, description="Number of top items to return.")


class RFMRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dataset_id: Optional[str] = Field(default=None, description=_DATASET_ID_DESC)
    k: int = Field(default=4, ge=2, le=10, description="Number of clusters for K-Means.")
    random_state: int = Field(default=42, description="Random seed for reproducible results.")


class RepeatPurchaseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dataset_id: Optional[str] = Field(default=None, description=_DATASET_ID_DESC)
    prediction_window_days: int = Field(default=30, ge=7, le=365, description="Forward prediction window in days.")
    random_state: int = Field(default=42, description="Random seed for deterministic splits and models.")


class MarketBasketMineRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dataset_id: Optional[str] = Field(default=None, description=_DATASET_ID_DESC)
    min_support: float = Field(default=0.02, ge=0.0001, le=1.0)
    min_confidence: float = Field(default=0.30, ge=0.01, le=1.0)
    min_lift: float = Field(default=1.0, ge=0.0)
    sample_size: Optional[int] = Field(default=15000, ge=100, le=100000)


class AnalyticsGenericResponse(BaseModel):
    status: str
    dataset_id: str
    dataset_name: str
    data: Dict[str, Any]
    error: Optional[str] = None
