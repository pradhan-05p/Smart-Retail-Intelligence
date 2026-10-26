"""API Routers package."""

from src.app.routers.datasets import router as datasets_router, jobs_router
from src.app.routers.profiling import router as profiling_router
from src.app.routers.analytics import router as analytics_router
from src.app.routers.warehouse import router as warehouse_router
from src.app.routers.olap import router as olap_router

__all__ = [
    "datasets_router",
    "jobs_router",
    "profiling_router",
    "analytics_router",
    "warehouse_router",
    "olap_router",
]
