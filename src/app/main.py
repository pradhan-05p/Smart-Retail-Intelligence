"""
FastAPI application entry point for the Smart Retail Intelligence Engine.

Data flows through one ingestion pipeline (``src/ingestion``) into an isolated DuckDB
star schema per dataset; every analytics and OLAP endpoint names its dataset
explicitly. No dataset is loaded or selected implicitly.

Security note: the API has no authentication. It binds to 127.0.0.1 by default and is
intended for local, single-user use. Put it behind an authenticating reverse proxy
before exposing it on a network.
"""

import datetime
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.requests import ClientDisconnect

from src.config import settings
from src.app.middleware import BodySizeLimitMiddleware, OriginCheckMiddleware
from src.app.routers.datasets import router as datasets_router, jobs_router
from src.app.routers.profiling import router as profiling_router, PROFILE_UPLOAD_LIMIT
from src.app.routers.analytics import router as analytics_router
from src.app.routers.warehouse import router as warehouse_router
from src.app.routers.olap import router as olap_router
from src.ingestion.errors import IngestionError

logger = logging.getLogger("sri.app")
APP_VERSION = "2.1.0"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    from src.ingestion.service import get_ingestion_service, shutdown_ingestion_service

    get_ingestion_service()  # runs registry migrations + crash recovery at startup
    try:
        yield
    finally:
        shutdown_ingestion_service()  # cancels running jobs; a new service is created on next use


app = FastAPI(
    title=settings.PROJECT_NAME,
    description=(
        "Retail analytics platform: universal CSV ingestion with transparent data-quality "
        "auditing, a per-dataset DuckDB star-schema warehouse, EDA, RFM/ML, market basket "
        "analysis and an interactive OLAP cube."
    ),
    version=APP_VERSION,
    docs_url="/docs",
    redoc_url="/redoc",
    lifespan=lifespan,
    openapi_tags=[
        {"name": "Datasets & Ingestion", "description": "Upload, inspect, map, load, audit and delete datasets."},
        {"name": "Dataset Profiling (stateless)", "description": "Phase 1 profiling of an uploaded sample (nothing stored)."},
        {"name": "Analytics & Machine Learning", "description": "EDA, RFM clustering, repeat-purchase ML, market basket analysis."},
        {"name": "Phase 6: Data Warehouse & ETL", "description": "Optional, opt-in export to a Supabase star schema."},
        {"name": "Phase 9: SQL & In-Memory OLAP Engine", "description": "Multidimensional OLAP queries on the selected dataset."},
        {"name": "Health", "description": "Application health checks."},
        {"name": "Dashboard", "description": "Static browser dashboard routes."},
    ],
)

# ─── Middleware ───────────────────────────────────────────────────────────────

app.add_middleware(
    BodySizeLimitMiddleware,
    default_limit=settings.MAX_REQUEST_BODY_BYTES,
    route_limits=[
        (f"{settings.API_V1_STR}/datasets/uploads", settings.MAX_UPLOAD_BYTES),
        (f"{settings.API_V1_STR}/datasets/profile/upload", PROFILE_UPLOAD_LIMIT),
        (f"{settings.API_V1_STR}/datasets/inspect", PROFILE_UPLOAD_LIMIT),
        (f"{settings.API_V1_STR}/datasets/feasibility", PROFILE_UPLOAD_LIMIT),
    ],
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.BACKEND_CORS_ORIGINS,
    allow_credentials=False,
    allow_methods=["GET", "POST", "DELETE"],
    allow_headers=["Content-Type"],
)
app.add_middleware(OriginCheckMiddleware, allowed_origins=settings.BACKEND_CORS_ORIGINS)
# Large JSON responses (OLAP cells, audits) compress well; small ones are sent as-is.
app.add_middleware(GZipMiddleware, minimum_size=4096)


# ─── Error handling (no stack traces, paths or SQL in responses) ─────────────

@app.exception_handler(IngestionError)
async def ingestion_error_handler(_request: Request, exc: IngestionError):
    return JSONResponse(status_code=exc.status_code, content=exc.to_payload())


@app.exception_handler(RequestValidationError)
async def validation_error_handler(_request: Request, exc: RequestValidationError):
    """FastAPI's 422 body (``detail`` = list of field errors) plus the common machine-readable ``code``."""
    errors = jsonable_encoder(exc.errors(), custom_encoder={Exception: str})
    for err in errors:
        err.pop("input", None)  # never echo request payloads back
        err.pop("url", None)
    return JSONResponse(status_code=422, content={"detail": errors, "code": "validation_error"})


def _is_client_disconnect(exc: BaseException) -> bool:
    """The browser went away (page reload, aborted fetch on dataset switch): not a server error."""
    if isinstance(exc, ClientDisconnect):
        return True
    return type(exc).__name__ == "ClientDisconnected" and type(exc).__module__.startswith("uvicorn")


@app.exception_handler(Exception)
async def unhandled_error_handler(request: Request, exc: Exception):
    if _is_client_disconnect(exc):
        logger.info("Client disconnected during %s %s", request.method, request.url.path)
    else:
        logger.exception("Unhandled error on %s %s", request.method, request.url.path)
    return JSONResponse(
        status_code=500,
        content={"detail": "Internal server error. Details were written to the server log.", "code": "internal_error"},
    )


# ─── Static files & routers ───────────────────────────────────────────────────

STATIC_DIR = Path(__file__).resolve().parent / "static"
if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

app.include_router(datasets_router, prefix=settings.API_V1_STR)
app.include_router(jobs_router, prefix=settings.API_V1_STR)
app.include_router(profiling_router, prefix=settings.API_V1_STR)
app.include_router(analytics_router, prefix=settings.API_V1_STR)
app.include_router(warehouse_router, prefix=settings.API_V1_STR)
app.include_router(olap_router, prefix=settings.API_V1_STR)


@app.get("/", tags=["Dashboard"])
def root():
    landing = STATIC_DIR / "landing.html"
    if landing.exists():
        return FileResponse(landing)
    return {"project": settings.PROJECT_NAME, "version": APP_VERSION, "status": "running", "docs": "/docs"}


@app.get("/dashboard", tags=["Dashboard"])
def dashboard():
    index_file = STATIC_DIR / "index.html"
    if index_file.exists():
        return FileResponse(index_file)
    return {"status": "dashboard initializing"}


@app.get(f"{settings.API_V1_STR}/health", tags=["Health"])
def health_check():
    """Application health: registry availability, dataset counts and optional cloud configuration."""
    from src.ingestion.service import get_ingestion_service

    registry_ok = True
    datasets = ready = 0
    try:
        listing = get_ingestion_service().registry.list_datasets()
        datasets = len(listing)
        ready = sum(1 for d in listing if d.get("current_version") is not None)
    except Exception:
        registry_ok = False
        logger.exception("Registry health check failed")

    supabase_configured = bool(settings.SUPABASE_URL and settings.SUPABASE_KEY)
    warehouse_status = None
    if supabase_configured and settings.ENABLE_CLOUD_EXPORT:
        try:
            from src.warehouse.etl_engine import StarSchemaETL
            warehouse_status = StarSchemaETL.check_schema_status()
        except Exception:
            warehouse_status = {"configured": True, "schema_ready": False, "message": "Schema check failed."}

    return {
        "status": "healthy" if registry_ok else "degraded",
        "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
        "environment": settings.ENVIRONMENT,
        "version": APP_VERSION,
        "ingestion": {
            "registry_available": registry_ok,
            "datasets_registered": datasets,
            "datasets_ready": ready,
            "max_datasets": settings.MAX_DATASETS,
            "max_upload_bytes": settings.MAX_UPLOAD_BYTES,
        },
        "warehouse_engine": "duckdb (one isolated database per dataset version)",
        "supabase_configured": supabase_configured,
        "cloud_export_enabled": settings.ENABLE_CLOUD_EXPORT,
        "warehouse": warehouse_status,
        "phases_complete": [1, 2, 3, 4, 5, 6, 7, 9, 10],
    }


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("src.app.main:app", host=settings.HOST, port=settings.PORT, reload=False)
