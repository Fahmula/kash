"""Kash main FastAPI application entry point."""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from kash.config import check_production_secrets, get_settings
from kash.db.session import close_db, init_db, seed_initial_defaults
from kash.services import formatting

settings = get_settings()
logger = logging.getLogger("kash")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Create the schema and default categories/rules on startup; dispose the engine on exit."""
    check_production_secrets(settings)
    await init_db()
    await seed_initial_defaults()
    from kash.web.routes.settings import load_display_settings

    await load_display_settings()
    sync_task = _start_sync_schedule()
    yield
    if sync_task:
        sync_task.cancel()
    await close_db()


def _start_sync_schedule() -> asyncio.Task[None] | None:
    """Background bank sync at SYNC_SCHEDULE_HOURS in SYNC_TIMEZONE (off when empty)."""
    from kash.services import scheduler
    from kash.web.deps import get_bank_providers, get_data_provider

    try:
        hours = scheduler.parse_hours(settings.sync_schedule_hours)
    except ValueError:
        logger.error(
            "Invalid SYNC_SCHEDULE_HOURS=%r; automatic sync is off", settings.sync_schedule_hours
        )
        return None
    if not hours:
        return None
    return asyncio.create_task(
        scheduler.run_forever(hours, settings.sync_timezone, get_data_provider, get_bank_providers)
    )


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
templates.env.globals["display"] = formatting.current  # {{ display().theme }}
templates.env.filters["money"] = (
    formatting.money
)  # {{ amount | money }}, money(0), money(sign=True)
templates.env.filters["day"] = formatting.day  # Sep 27 / 27 Sep
templates.env.filters["fulldate"] = formatting.fulldate  # Sep 27, 2026 / 27 Sep 2026
templates.env.filters["clock"] = formatting.clock  # 3:05 PM / 15:05
app.state.templates = templates

from kash.web.middleware import AuthMiddleware  # noqa: E402

app.add_middleware(AuthMiddleware)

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
