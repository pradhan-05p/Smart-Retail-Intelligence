"""
Optional cloud export (Supabase / PostgreSQL) router.

The per-dataset DuckDB warehouse built by ``src/ingestion`` is the single source of
truth. This router can *export* a loaded dataset to a Supabase star schema. The export
path has not been verified against a live project (see STAGE2 report, H5), so the
write operations (``/migrate`` and ``/etl/run``) are disabled unless
``ENABLE_CLOUD_EXPORT=true``. The local application never needs cloud credentials.

  - GET  /api/warehouse/status      — Cloud star-schema provisioning status & row counts
  - POST /api/warehouse/migrate     — Run migrations/001_star_schema.sql (opt-in)
  - POST /api/warehouse/etl/run     — Export a loaded dataset (opt-in)
  - GET  /api/warehouse/etl/preview — Preview what an export would send (read-only)
  - GET  /api/warehouse/summary     — Aggregate KPIs read from the cloud fact table
"""

from typing import Optional
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query, status

from src.config import settings, get_supabase_client
from src.analytics.dataset_resolver import DatasetResolver
from src.ingestion.errors import IngestionError
from src.warehouse.etl_engine import StarSchemaETL


def _require_cloud_export() -> None:
    if not settings.ENABLE_CLOUD_EXPORT:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Cloud export is disabled. The local DuckDB warehouse is the source of truth; "
                   "set ENABLE_CLOUD_EXPORT=true to opt in to the (unverified) Supabase export.",
        )
from src.app.schemas.warehouse_schemas import (
    ETLRunRequest,
    ETLPreviewRequest,
    MigrationRunRequest,
    WarehouseGenericResponse,
)

router = APIRouter(prefix="/warehouse", tags=["Phase 6: Data Warehouse & ETL"])


# ─── 1. Schema Status ─────────────────────────────────────────────────────────

@router.get(
    "/status",
    summary="Check star-schema provisioning status and row counts",
    response_description="Table existence flags and row counts for all star-schema tables.",
)
def get_warehouse_status():
    """
    Returns the provisioning status of the Supabase star-schema tables
    (dim_date, dim_customer, dim_product, dim_geography, fact_sales)
    along with current row counts.
    """
    try:
        status_report = StarSchemaETL.check_schema_status()
        return {
            "status": "success",
            "data": status_report,
        }
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"Cloud warehouse request failed: {type(exc).__name__}.")


# ─── 2. Migration ─────────────────────────────────────────────────────────────

@router.post(
    "/migrate",
    summary="Run star-schema DDL migration via Supabase SQL execution",
    response_description="Migration execution result with step-by-step DDL log.",
)
def run_migration(request: MigrationRunRequest):
    """
    Executes migrations/001_star_schema.sql against Supabase PostgreSQL.

    This is idempotent: CREATE TABLE IF NOT EXISTS means re-running is safe.
    Requires `confirm: true` in the request body as a safety guard.
    Requires SUPABASE_SERVICE_ROLE_KEY to be configured.
    """
    if not request.confirm:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Safety guard: set `confirm: true` to execute the migration.",
        )
    _require_cloud_export()

    migration_file = Path(__file__).resolve().parent.parent.parent.parent / "migrations" / "001_star_schema.sql"
    if not migration_file.exists():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="The star-schema migration file is missing from this installation.",
        )

    sql = migration_file.read_text(encoding="utf-8")

    client = get_supabase_client(use_service_role=True)
    if client is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Supabase not configured. Set SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY in .env.",
        )

    # Check if direct PostgreSQL connection is available via DATABASE_URL
    db_url = settings.DATABASE_URL
    if db_url and "[YOUR-PASSWORD]" not in db_url and "localhost" not in db_url:
        try:
            import psycopg2
            conn = psycopg2.connect(db_url)
            conn.autocommit = True
            with conn.cursor() as cur:
                cur.execute(sql)
            conn.close()
            return {
                "status": "success",
                "data": {
                    "method": "psycopg2_direct",
                    "migration_file": str(migration_file.name),
                    "message": "All star-schema tables and indexes migrated successfully via PostgreSQL connection.",
                    "errors": [],
                },
            }
        except Exception as pg_err:
            pass  # Fall through to Supabase RPC / manual instructions

    try:
        # Execute DDL via Supabase RPC
        # Supabase supports raw SQL via the REST API for service role keys using the pg extension
        # We split statements and execute via the supabase-py sql() helper or rpc
        statements = [s.strip() for s in sql.split(";") if s.strip() and not s.strip().startswith("--")]
        executed = []
        errors = []

        for i, stmt in enumerate(statements):
            try:
                client.rpc("exec_ddl", {"sql": stmt}).execute()
                executed.append(f"Statement {i + 1}: OK")
            except Exception as e:
                # Fallback: attempt via postgrest direct call for simple DDL
                err_msg = str(e)
                # If it's "function does not exist" for exec_ddl, note that migration
                # must be run directly in Supabase SQL Editor
                if "exec_ddl" in err_msg or "function" in err_msg.lower():
                    errors.append(
                        f"Statement {i + 1}: exec_ddl RPC not available. "
                        "Please run 001_star_schema.sql manually in the Supabase SQL Editor."
                    )
                    break
                errors.append(f"Statement {i + 1}: {err_msg}")

        return {
            "status": "success" if not errors else "partial",
            "data": {
                "migration_file": str(migration_file.name),
                "statements_attempted": len(statements),
                "statements_executed": len(executed),
                "executed": executed,
                "errors": errors,
                "note": (
                    "If exec_ddl RPC is unavailable, copy migrations/001_star_schema.sql "
                    "content and run it in the Supabase Dashboard → SQL Editor."
                    if errors else None
                ),
            },
        }
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"Cloud warehouse request failed: {type(exc).__name__}.")


# ─── 3. ETL Run ───────────────────────────────────────────────────────────────

@router.post(
    "/etl/run",
    summary="Trigger idempotent bulk ETL from a cleaned dataset into star schema",
    response_description="ETL audit report with dimension upsert counts and fact row loads.",
)
def run_etl(request: ETLRunRequest):
    """
    Loads a cleaned retail dataset into the Supabase PostgreSQL star schema.

    Steps:
      1. Resolve dataset (by ID or file path).
      2. Upsert all 4 dimension tables (idempotent).
      3. Resolve surrogate dimension keys.
      4. Batch-upsert fact_sales rows (idempotent via UNIQUE constraint).

    Re-running with the same data is safe — no duplicates will be created.
    """
    _require_cloud_export()
    df, meta = DatasetResolver.resolve_dataset(dataset_id=request.dataset_id)
    try:
        etl = StarSchemaETL(
            df=df,
            dataset_id=meta["dataset_id"],
            batch_size=request.batch_size,
        )
        report = etl.run()

        http_status = "success" if report["status"] == "SUCCESS" else (
            "not_configured" if report["status"] == "NOT_CONFIGURED" else "error"
        )

        return {
            "status": http_status,
            "dataset_id": meta["dataset_id"],
            "dataset_name": meta["name"],
            "data": report,
        }
    except IngestionError:
        raise
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Export failed: {type(exc).__name__}.")


# ─── 4. ETL Preview ──────────────────────────────────────────────────────────

@router.get(
    "/etl/preview",
    summary="Preview ETL dimension statistics without loading to database",
    response_description="Dimension cardinality preview for a dataset before ETL.",
)
def preview_etl(
    dataset_id: Optional[str] = Query(None, description="ID of a loaded dataset (required)."),
):
    """
    Returns a dry-run summary of what would be exported:
      - Number of unique dates, customers, products, countries, and fact rows.
    Does NOT write anything to Supabase.
    """
    df, meta = DatasetResolver.resolve_dataset(dataset_id=dataset_id)
    try:
        etl = StarSchemaETL(df=df, dataset_id=meta["dataset_id"])
        prepped = etl._prepare_df()

        date_col = StarSchemaETL.COL_DATE
        inv_col = StarSchemaETL.COL_INVOICE
        cust_col = StarSchemaETL.COL_CUSTOMER
        stock_col = StarSchemaETL.COL_STOCK
        country_col = StarSchemaETL.COL_COUNTRY

        return {
            "status": "success",
            "dataset_id": meta["dataset_id"],
            "dataset_name": meta["name"],
            "data": {
                "preview_mode": True,
                "source_rows": len(df),
                "rows_after_prep": len(prepped),
                "unique_dates": prepped[date_col].dt.date.nunique() if date_col in prepped.columns else 0,
                "unique_customers": prepped[cust_col].nunique() if cust_col in prepped.columns else 0,
                "unique_products": prepped[stock_col].nunique() if stock_col in prepped.columns else 0,
                "unique_countries": prepped[country_col].nunique() if country_col in prepped.columns else 0,
                "unique_invoices": prepped[inv_col].nunique() if inv_col in prepped.columns else 0,
                "estimated_fact_rows": len(prepped),
                "etl_batch_size": settings.ETL_BATCH_SIZE,
                "estimated_batches": max(1, len(prepped) // settings.ETL_BATCH_SIZE),
                "columns_available": list(prepped.columns),
                "cloud_export_enabled": settings.ENABLE_CLOUD_EXPORT,
            },
        }
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Preview failed: {type(exc).__name__}.")


@router.post(
    "/etl/preview",
    summary="Preview ETL dimension statistics via POST request",
    response_description="Dimension cardinality preview for a dataset before ETL.",
)
def preview_etl_post(request: ETLPreviewRequest):
    """POST variant of /etl/preview (dataset_id in the request body)."""
    return preview_etl(dataset_id=request.dataset_id)


# ─── 5. Warehouse Summary ─────────────────────────────────────────────────────

@router.get(
    "/summary",
    summary="Read aggregate KPIs directly from the Supabase star schema fact table",
    response_description="Revenue, transaction, customer, and product KPIs from fact_sales.",
)
def get_warehouse_summary():
    """
    Queries the Supabase fact_sales table for aggregate business KPIs:
      - Total revenue, total transactions, unique customers, unique products.
      - Top 5 countries by revenue.
      - Monthly revenue trend (last 12 months).

    Requires the star schema to be populated (run /warehouse/etl/run first).
    """
    client = get_supabase_client(use_service_role=True)
    if client is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Supabase not configured. Set SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY in .env.",
        )

    try:
        # Aggregate from fact_sales
        facts = client.table("fact_sales").select(
            "total_revenue,quantity,invoice_no,customer_key,product_key,geography_key,date_key"
        ).execute()

        if not facts.data:
            return {
                "status": "success",
                "data": {
                    "message": "fact_sales table is empty. Run /warehouse/etl/run to load data.",
                    "total_revenue": 0,
                    "total_transactions": 0,
                    "unique_customers": 0,
                    "unique_products": 0,
                    "fact_rows": 0,
                },
            }

        import pandas as pd
        df_facts = pd.DataFrame(facts.data)
        df_facts["total_revenue"] = pd.to_numeric(df_facts["total_revenue"], errors="coerce").fillna(0)

        summary = {
            "fact_rows": len(df_facts),
            "total_revenue": round(float(df_facts["total_revenue"].sum()), 2),
            "total_transactions": df_facts["invoice_no"].nunique(),
            "unique_customers": df_facts["customer_key"].nunique(),
            "unique_products": df_facts["product_key"].nunique(),
            "unique_geographies": df_facts["geography_key"].nunique(),
            "avg_order_value": round(
                float(df_facts.groupby("invoice_no")["total_revenue"].sum().mean()), 2
            ) if len(df_facts) > 0 else 0,
        }

        return {"status": "success", "data": summary}

    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"Cloud warehouse request failed: {type(exc).__name__}.")
