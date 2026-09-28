"""Kash main FastAPI application entry point."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from kash.config import get_settings
from kash.db.session import close_db, init_db, seed_initial_defaults

settings = get_settings()


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Create the schema and default categories/rules on startup; dispose the engine on exit."""
    await init_db()
    await seed_initial_defaults()
    yield
    await close_db()


app = FastAPI(
    title=settings.app_name,
    description="Self-hosted personal finance and budgeting application",
    version="0.1.0",
    docs_url="/api/docs" if settings.debug else None,
    redoc_url=None,
    lifespan=lifespan,
)

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "web" / "static"
TEMPLATES_DIR = BASE_DIR / "web" / "templates"

app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
templates.env.globals["owner_name"] = settings.owner_name.strip()
app.state.templates = templates

from kash.web.router import router as web_router  # noqa: E402

app.include_router(web_router)


@app.get("/healthz", response_class=JSONResponse)
async def healthz() -> dict[str, str]:
    """Basic liveness health check."""
    return {"status": "ok", "app": settings.app_name}


@app.get("/readyz", response_class=JSONResponse)
async def readyz() -> dict[str, Any]:
    """Readiness probe."""
    database = "sqlite" if settings.database_url.startswith("sqlite") else "postgresql"
    return {
        "status": "ready",
        "app": settings.app_name,
        "database": database,
        "environment": settings.environment,
    }
