"""
FastAPI Application Entry Point for Smart Retail Intelligence Engine.
Phases 1-7: Dataset Discovery, Preprocessing, EDA, RFM/ML, Basket Analysis,
            Star-Schema ETL (Supabase), and Integrated Backend API.
"""

import datetime
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse

from src.config import settings
from src.app.routers.datasets import router as datasets_router
from src.app.routers.preprocessing import router as preprocessing_router
from src.app.routers.analytics import router as analytics_router
from src.app.routers.warehouse import router as warehouse_router
from src.app.routers.olap import router as olap_router

# ─── Application Factory ─────────────────────────────────────────────────────

app = FastAPI(
    title=settings.PROJECT_NAME,
    description=(
        "End-to-End Retail Analytics Platform — Data Warehouse, OLAP, and Data Mining. "
        "Phases 1-7: Dataset Profiling → Preprocessing → EDA → RFM/ML → "
        "Market Basket Analysis → Supabase Star Schema ETL → Integrated API. "
        "Phases 9-10: SQL & In-Memory OLAP Engine and Interactive 3D OLAP Cube."
    ),
    version="2.0.0",
    docs_url="/docs",
    redoc_url="/redoc",
    openapi_tags=[
        {"name": "Dataset Discovery & Profiling",     "description": "Phase 1: Upload, profile, and assess datasets."},
        {"name": "Preprocessing & Registry",          "description": "Phase 2: Clean, validate, and register retail datasets."},
        {"name": "Analytics & Machine Learning",      "description": "Phases 3-5: EDA, RFM clustering, repeat-purchase ML, market basket analysis."},
        {"name": "Phase 6: Data Warehouse & ETL",     "description": "Phase 6-7: Supabase star schema, idempotent ETL loader, and warehouse KPI queries."},
        {"name": "Phase 9: SQL & In-Memory OLAP Engine", "description": "Phases 9-10: Multidimensional OLAP operations and 3D cube visualizer."},
        {"name": "Health",                            "description": "Application and database health checks."},
        {"name": "Dashboard",                         "description": "Static browser dashboard routes."},
    ],
)

# ─── CORS Middleware ──────────────────────────────────────────────────────────

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.BACKEND_CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ─── Static File Serving ──────────────────────────────────────────────────────

STATIC_DIR = Path(__file__).resolve().parent / "static"
if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

# ─── Routers ─────────────────────────────────────────────────────────────────

app.include_router(datasets_router,      prefix=settings.API_V1_STR)
app.include_router(preprocessing_router, prefix=settings.API_V1_STR)
app.include_router(analytics_router,     prefix=settings.API_V1_STR)
app.include_router(warehouse_router,     prefix=settings.API_V1_STR)  # Phase 6 & 7
app.include_router(olap_router,          prefix=settings.API_V1_STR)  # Phase 9 & 10 (/api/olap/...)
app.include_router(olap_router,          prefix="/api/v1")            # Versioned compatibility


# ─── Dashboard Routes ─────────────────────────────────────────────────────────

@app.get("/", tags=["Dashboard"])
def root():
    index_file = STATIC_DIR / "index.html"
    if index_file.exists():
        return FileResponse(index_file)
    return {
        "project": settings.PROJECT_NAME,
        "version": "2.0.0",
        "status": "running",
        "docs": "/docs",
        "api_v1": settings.API_V1_STR,
        "phases_complete": [1, 2, 3, 4, 5, 6, 7, 9, 10],
    }


@app.get("/dashboard", tags=["Dashboard"])
def dashboard():
    index_file = STATIC_DIR / "index.html"
    if index_file.exists():
        return FileResponse(index_file)
    return {"status": "dashboard initializing"}


# ─── Health Check ────────────────────────────────────────────────────────────

@app.get(f"{settings.API_V1_STR}/health", tags=["Health"])
def health_check():
    """
    System health check. Reports environment, Supabase connectivity,
    and warehouse schema status.
    """
    supabase_configured = bool(settings.SUPABASE_URL and settings.SUPABASE_KEY)
    db_configured = bool(settings.DATABASE_URL and "[YOUR-PASSWORD]" not in settings.DATABASE_URL)

    warehouse_status = None
    if supabase_configured:
        try:
            from src.warehouse.etl_engine import StarSchemaETL
            warehouse_status = StarSchemaETL.check_schema_status()
        except Exception:
            warehouse_status = {"configured": True, "schema_ready": False, "message": "Schema check failed."}

    return {
        "status": "healthy",
        "timestamp": datetime.datetime.now().isoformat(),
        "environment": settings.ENVIRONMENT,
        "version": "2.0.0",
        "supabase_configured": supabase_configured,
        "database_url_configured": db_configured,
        "warehouse": warehouse_status,
        "phases_complete": [1, 2, 3, 4, 5, 6, 7, 9, 10],
    }


# ─── Entry Point ─────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("src.app.main:app", host=settings.HOST, port=settings.PORT, reload=True)
