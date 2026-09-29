"""Simple navigation pages."""

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from kash.web.deps import get_templates

router = APIRouter()


@router.get("/more", response_class=HTMLResponse)
async def more(request: Request) -> HTMLResponse:
    """Mobile navigation hub."""
    return get_templates(request).TemplateResponse(
        request=request, name="pages/more.html", context={"active_page": "more"}
    )
