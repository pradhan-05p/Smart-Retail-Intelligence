"""
FastAPI Application Entry Point for Smart Retail Intelligence Engine.
"""

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
import datetime

from src.config import settings
from src.app.routers.datasets import router as datasets_router
from src.app.routers.preprocessing import router as preprocessing_router
from src.app.routers.analytics import router as analytics_router

app = FastAPI(
    title=settings.PROJECT_NAME,
    description="Backend API and Analytical Engine for Data Warehousing, OLAP, and Retail Data Mining.",
    version="1.0.0",
    docs_url="/docs",
    redoc_url="/redoc",
)

# CORS Middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.BACKEND_CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

from pathlib import Path
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse

STATIC_DIR = Path(__file__).resolve().parent / "static"
if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

# Mount Routers
app.include_router(datasets_router, prefix=settings.API_V1_STR)
app.include_router(preprocessing_router, prefix=settings.API_V1_STR)
app.include_router(analytics_router, prefix=settings.API_V1_STR)


@app.get("/", tags=["Dashboard"])
def root():
    index_file = STATIC_DIR / "index.html"
    if index_file.exists():
        return FileResponse(index_file)
    return {
        "project": settings.PROJECT_NAME,
        "version": "1.0.0",
        "status": "running",
        "docs": "/docs",
        "api_v1": settings.API_V1_STR,
    }


@app.get("/dashboard", tags=["Dashboard"])
def dashboard():
    index_file = STATIC_DIR / "index.html"
    if index_file.exists():
        return FileResponse(index_file)
    return {"status": "dashboard initializing"}


@app.get(f"{settings.API_V1_STR}/health", tags=["Health"])
def health_check():
    return {
        "status": "healthy",
        "timestamp": datetime.datetime.now().isoformat(),
        "environment": settings.ENVIRONMENT,
        "database_configured": bool(settings.SUPABASE_URL or settings.DATABASE_URL),
    }


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("src.app.main:app", host=settings.HOST, port=settings.PORT, reload=True)
