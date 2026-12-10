"""Dashboard route showing pinned (max 2), working (max 5), and archived (max 3) projects."""

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import HTMLResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.db import get_db
from app.models import User
from app.routes.deps import (
    base_template_context,
    get_app_settings,
    require_user,
    templates,
)
from app.services.chat import list_user_threads
from app.services.projects import (
    MAX_ARCHIVED_PROJECTS,
    MAX_PINNED_PROJECTS,
    MAX_WORKING_PROJECTS,
    list_user_projects,
)

router = APIRouter()


@router.get("/dashboard", response_class=HTMLResponse)
async def dashboard(
    request: Request,
    notice: str = Query(default=""),
    error: str = Query(default=""),
    tour: int = Query(default=0),
    user: User = Depends(require_user),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_app_settings),
) -> HTMLResponse:
    """Render user dashboard with pinned-first ordering and project capacity indicators."""
    working, archived = await list_user_projects(db, user.id)
    threads = await list_user_threads(db, user.id)
    pinned_count = sum(1 for p in working if p.is_pinned)
    return templates.TemplateResponse(
        request,
        "dashboard.html",
        base_template_context(
            request,
            settings,
            user,
            working_projects=working,
            archived_projects=archived,
            recent_threads=threads[:5],
            pinned_count=pinned_count,
            max_working=MAX_WORKING_PROJECTS,
            max_archived=MAX_ARCHIVED_PROJECTS,
            max_pinned=MAX_PINNED_PROJECTS,
            notice=notice,
            error=error,
            tour_active=bool(tour),
        ),
    )
