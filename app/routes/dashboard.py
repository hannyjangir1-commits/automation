"""Dashboard route showing pinned (max 2), working (max 5), and archived (max 3) projects."""

from fastapi import APIRouter, Depends, Form, Query, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.db import get_db
from app.models import CustomModuleTemplate, User
from app.routes.deps import (
    base_template_context,
    get_app_settings,
    require_user,
    templates,
)
from app.services.chat import list_user_threads
from app.services.modules import (
    OPTIONAL_PRESET_META,
    compute_project_core_progress,
    list_custom_templates,
)
from app.services.projects import (
    MAX_ARCHIVED_PROJECTS,
    MAX_PINNED_PROJECTS,
    MAX_WORKING_PROJECTS,
    list_user_projects,
    load_shell_navigation,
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
    working, archived = await list_user_projects(db, user.id, with_modules=True)
    threads = await list_user_threads(db, user.id)
    shell_nav = await load_shell_navigation(db, user.id)
    pinned_count = sum(1 for p in working if p.is_pinned)
    progress_by_id = {p.id: compute_project_core_progress(p) for p in [*working, *archived]}
    return templates.TemplateResponse(
        request,
        "dashboard.html",
        base_template_context(
            request,
            settings,
            user,
            working_projects=working,
            archived_projects=archived,
            progress_by_id=progress_by_id,
            recent_threads=threads[:5],
            shell_nav=shell_nav,
            pinned_count=pinned_count,
            max_working=MAX_WORKING_PROJECTS,
            max_archived=MAX_ARCHIVED_PROJECTS,
            max_pinned=MAX_PINNED_PROJECTS,
            notice=notice,
            error=error,
            tour_active=bool(tour),
        ),
    )


@router.get("/templates", response_class=HTMLResponse)
async def templates_library(
    request: Request,
    notice: str = Query(default=""),
    error: str = Query(default=""),
    user: User = Depends(require_user),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_app_settings),
) -> HTMLResponse:
    """Render saved custom module templates and built-in optional module presets."""
    working, _archived = await list_user_projects(db, user.id, with_modules=False)
    custom_templates = await list_custom_templates(db, user.id)
    shell_nav = await load_shell_navigation(db, user.id)
    return templates.TemplateResponse(
        request,
        "templates.html",
        base_template_context(
            request,
            settings,
            user,
            working_projects=working,
            custom_templates=custom_templates,
            optional_presets=OPTIONAL_PRESET_META,
            shell_nav=shell_nav,
            notice=notice,
            error=error,
        ),
    )


@router.post("/templates/{template_id}/delete")
async def delete_custom_template_route(
    template_id: str,
    confirm_delete: str = Form(""),
    user: User = Depends(require_user),
    db: AsyncSession = Depends(get_db),
) -> RedirectResponse:
    """Delete a user-saved reusable custom module template with explicit confirmation."""
    if confirm_delete != "yes":
        return RedirectResponse(
            url="/templates?error=Confirm+template+deletion+before+removing",
            status_code=status.HTTP_303_SEE_OTHER,
        )
    res = await db.execute(
        select(CustomModuleTemplate).where(
            CustomModuleTemplate.id == template_id,
            CustomModuleTemplate.user_id == user.id,
        )
    )
    tmpl = res.scalar_one_or_none()
    if tmpl is None:
        return RedirectResponse(
            url="/templates?error=Template+not+found",
            status_code=status.HTTP_303_SEE_OTHER,
        )
    await db.delete(tmpl)
    await db.commit()
    return RedirectResponse(
        url="/templates?notice=Template+deleted",
        status_code=status.HTTP_303_SEE_OTHER,
    )
