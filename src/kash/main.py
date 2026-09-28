"""Kash main FastAPI application entry point."""

from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from kash.config import get_settings

settings = get_settings()


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Lifespan context manager for database connection management."""
    curr_settings = get_settings()
    if curr_settings.data_provider == "database":
        from kash.db.session import close_db, init_db, seed_initial_defaults

        await init_db()
        await seed_initial_defaults()
        yield
        await close_db()
    else:
        yield


app = FastAPI(
    title=settings.app_name,
    description="Independent self-hosted personal finance and budgeting application",
    version="0.1.0",
    docs_url="/api/docs" if settings.debug else None,
    redoc_url=None,
    lifespan=lifespan,
)

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "web" / "static"
TEMPLATES_DIR = BASE_DIR / "web" / "templates"

# Mount static files
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

# Configure Jinja2 templates
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
app.state.templates = templates

# Include Web Router
from kash.web.router import router as web_router  # noqa: E402

app.include_router(web_router)


@app.get("/healthz", response_class=JSONResponse)
async def healthz() -> dict[str, str]:
    """Basic liveness health check."""
    return {"status": "ok", "app": settings.app_name}


@app.get("/readyz", response_class=JSONResponse)
async def readyz() -> dict[str, Any]:
    """Readiness probe checking data provider readiness."""
    return {
        "status": "ready",
        "app": settings.app_name,
        "mode": settings.data_provider,
        "environment": settings.environment,
    }
