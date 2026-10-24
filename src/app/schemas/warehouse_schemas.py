"""
Pydantic Schemas for Phase 6 (Star Schema ETL) and Phase 7 (Warehouse API).
"""

from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field


# ─── Phase 6: ETL Request / Response ─────────────────────────────────────────

class ETLRunRequest(BaseModel):
    """Request to trigger a star-schema ETL load from a registered dataset."""
    dataset_id: Optional[str] = Field(
        default=None,
        description="Registered dataset ID to ETL into the star schema. Defaults to active dataset.",
    )
    file_path: Optional[str] = Field(
        default=None,
        description="Optional direct file path to a cleaned CSV/Excel file to ETL.",
    )
    batch_size: Optional[int] = Field(
        default=None,
        ge=10,
        le=5000,
        description="Override the ETL batch size (rows per Supabase upsert call). Defaults to ETL_BATCH_SIZE in .env.",
    )


class ETLPreviewRequest(BaseModel):
    """Request to preview ETL dimension statistics before loading."""
    dataset_id: Optional[str] = Field(
        default=None,
        description="Registered dataset ID to preview. Defaults to active dataset.",
    )
    file_path: Optional[str] = Field(
        default=None,
        description="Optional direct file path to a cleaned CSV/Excel file to preview.",
    )


class DimensionUpsertStats(BaseModel):
    dim_date: int = 0
    dim_customer: int = 0
    dim_product: int = 0
    dim_geography: int = 0


class ETLAuditReport(BaseModel):
    status: str
    dataset_id: str
    started_at: str
    completed_at: Optional[str]
    source_rows: int
    source_rows_after_prep: Optional[int]
    dimensions_upserted: Dict[str, int]
    fact_rows_sent: int
    etl_steps: List[str]
    errors: List[str]


# ─── Phase 7: Warehouse Status ────────────────────────────────────────────────

class TableStatus(BaseModel):
    exists: bool
    row_count: Optional[int] = None
    error: Optional[str] = None


class WarehouseStatusResponse(BaseModel):
    configured: bool
    schema_ready: bool
    message: str
    tables: Dict[str, Any]


# ─── Phase 7: Migration Request ──────────────────────────────────────────────

class MigrationRunRequest(BaseModel):
    """Request to execute the SQL migration against Supabase (via supabase-py RPC)."""
    confirm: bool = Field(
        default=False,
        description="Set to true to confirm you want to run the DDL migration. Safety guard.",
    )


# ─── Generic Warehouse Response ──────────────────────────────────────────────

class WarehouseGenericResponse(BaseModel):
    status: str
    data: Dict[str, Any]
    error: Optional[str] = None
