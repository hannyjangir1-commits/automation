"""Project workspace, module versioning, custom modules, and export routes."""

import json
from urllib.parse import quote_plus

from fastapi import APIRouter, Depends, Form, Query, Request, status
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.db import get_db
from app.models import User
from app.routes.deps import (
    base_template_context,
    enforce_rate_limit,
    get_app_settings,
    require_user,
    templates,
)
from app.services.ai import AIService
from app.services.modules import (
    MAX_MODULE_VERSIONS,
    ModuleRuleError,
    build_project_workspace_context,
    create_custom_module,
    delete_custom_module_confirmed,
    delete_module_version_confirmed,
    edit_module_in_place,
    get_owned_module,
    list_custom_templates,
    regenerate_module,
    rename_custom_module,
    resolve_project_module,
    select_module_version,
    toggle_module_sources,
)
from app.services.projects import (
    ProjectRuleError,
    archive_project,
    create_project_with_builtin_modules,
    delete_project_confirmed,
    duplicate_project,
    export_project_data,
    get_owned_project,
    list_project_threads,
    load_shell_navigation,
    toggle_pin_project,
    unarchive_project,
)

router = APIRouter(prefix="/projects")


@router.post("/create")
async def create_project_route(
    title: str = Form(...),
    one_liner: str = Form(""),
    summary: str = Form(""),
    user: User = Depends(require_user),
    db: AsyncSession = Depends(get_db),
) -> RedirectResponse:
    try:
        project = await create_project_with_builtin_modules(
            db,
            user_id=user.id,
            title=title,
            one_liner=one_liner,
            summary=summary,
        )
    except ProjectRuleError as exc:
        return RedirectResponse(
            url=f"/dashboard?error={quote_plus(str(exc))}",
            status_code=status.HTTP_303_SEE_OTHER,
        )
    return RedirectResponse(
        url=f"/projects/{project.id}?notice=Project+created",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.get("/{project_id}", response_class=HTMLResponse)
async def project_workspace(
    request: Request,
    project_id: str,
    module: str = Query(default="idea-customer"),
    compare_a: int | None = Query(default=None),
    compare_b: int | None = Query(default=None),
    notice: str = Query(default=""),
    error: str = Query(default=""),
    user: User = Depends(require_user),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_app_settings),
) -> Response:
    """Render project workspace with 7 core workflow modules, optional/custom modules, Blueprint, and 14-module compatibility."""
    try:
        project = await get_owned_project(db, user.id, project_id, with_modules=True)
    except ProjectRuleError:
        return RedirectResponse(
            url="/dashboard?error=Project+not+found",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    view_mode, active_module, paired_modules, canonical_slot = resolve_project_module(
        project, module
    )

    custom_templates = await list_custom_templates(db, user.id)
    linked_threads, recent_threads = await list_project_threads(db, user.id, project.id)
    shell_nav = await load_shell_navigation(db, user.id)
    workspace = build_project_workspace_context(
        project,
        active_module,
        view_mode=view_mode,
        paired_modules=paired_modules,
        canonical_slot=canonical_slot,
        linked_threads=linked_threads,
        recent_threads=recent_threads,
        compare_a=compare_a,
        compare_b=compare_b,
    )
    return templates.TemplateResponse(
        request,
        "project.html",
        base_template_context(
            request,
            settings,
            user,
            project=project,
            active_module=active_module,
            custom_templates=custom_templates,
            shell_nav=shell_nav,
            max_versions=MAX_MODULE_VERSIONS,
            workspace=workspace,
            notice=notice,
            error=error,
        ),
    )


@router.post("/{project_id}/duplicate")
async def duplicate_project_route(
    project_id: str,
    user: User = Depends(require_user),
    db: AsyncSession = Depends(get_db),
) -> RedirectResponse:
    try:
        copy_proj = await duplicate_project(db, user.id, project_id)
    except ProjectRuleError as exc:
        return RedirectResponse(
            url=f"/dashboard?error={quote_plus(str(exc))}",
            status_code=status.HTTP_303_SEE_OTHER,
        )
    return RedirectResponse(
        url=f"/dashboard?notice={quote_plus(f'Duplicated as {copy_proj.title}')}",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.post("/{project_id}/pin")
async def pin_project_route(
    project_id: str,
    user: User = Depends(require_user),
    db: AsyncSession = Depends(get_db),
) -> RedirectResponse:
    try:
        proj = await toggle_pin_project(db, user.id, project_id)
        msg = "Project pinned" if proj.is_pinned else "Project unpinned"
    except ProjectRuleError as exc:
        return RedirectResponse(
            url=f"/dashboard?error={quote_plus(str(exc))}",
            status_code=status.HTTP_303_SEE_OTHER,
        )
    return RedirectResponse(
        url=f"/dashboard?notice={quote_plus(msg)}",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.post("/{project_id}/archive")
async def archive_project_route(
    project_id: str,
    user: User = Depends(require_user),
    db: AsyncSession = Depends(get_db),
) -> RedirectResponse:
    try:
        await archive_project(db, user.id, project_id)
    except ProjectRuleError as exc:
        return RedirectResponse(
            url=f"/dashboard?error={quote_plus(str(exc))}",
            status_code=status.HTTP_303_SEE_OTHER,
        )
    return RedirectResponse(
        url="/dashboard?notice=Project+archived",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.post("/{project_id}/unarchive")
async def unarchive_project_route(
    project_id: str,
    user: User = Depends(require_user),
    db: AsyncSession = Depends(get_db),
) -> RedirectResponse:
    try:
        await unarchive_project(db, user.id, project_id)
    except ProjectRuleError as exc:
        return RedirectResponse(
            url=f"/dashboard?error={quote_plus(str(exc))}",
            status_code=status.HTTP_303_SEE_OTHER,
        )
    return RedirectResponse(
        url="/dashboard?notice=Project+restored+to+working",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.post("/{project_id}/delete")
async def delete_project_route(
    project_id: str,
    confirmation_title: str = Form(...),
    user: User = Depends(require_user),
    db: AsyncSession = Depends(get_db),
) -> RedirectResponse:
    try:
        await delete_project_confirmed(db, user.id, project_id, confirmation_title)
    except ProjectRuleError as exc:
        return RedirectResponse(
            url=f"/dashboard?error={quote_plus(str(exc))}",
            status_code=status.HTTP_303_SEE_OTHER,
        )
    return RedirectResponse(
        url="/dashboard?notice=Project+permanently+deleted",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.get("/{project_id}/export")
async def export_project_route(
    project_id: str,
    fmt: str = Query(default="markdown"),
    user: User = Depends(require_user),
    db: AsyncSession = Depends(get_db),
) -> Response:
    try:
        payload, markdown_doc = await export_project_data(db, user.id, project_id)
    except ProjectRuleError:
        return RedirectResponse(
            url="/dashboard?error=Project+not+found",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    if fmt == "json":
        return Response(
            content=json.dumps(payload, indent=2),
            media_type="application/json",
            headers={
                "Content-Disposition": f'attachment; filename="venturelume-{project_id[:8]}.json"',
            },
        )
    return Response(
        content=markdown_doc,
        media_type="text/markdown; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="venturelume-{project_id[:8]}.md"',
        },
    )


@router.post("/{project_id}/modules/custom")
async def create_custom_module_route(
    request: Request,
    project_id: str,
    title: str = Form(""),
    prompt_instruction: str = Form(""),
    preset: str = Form(""),
    save_as_template: bool = Form(False),
    allow_live_research: bool = Form(True),
    user: User = Depends(require_user),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_app_settings),
) -> RedirectResponse:
    await enforce_rate_limit(request, bucket="module_gen", limit=20, window_seconds=60)
    try:
        mod = await create_custom_module(
            db,
            settings,
            user_id=user.id,
            project_id=project_id,
            title=title,
            prompt_instruction=prompt_instruction,
            save_as_template=save_as_template,
            allow_live_research=allow_live_research,
            show_sources=False,
            preset=preset.strip().lower(),
        )
    except (ProjectRuleError, ModuleRuleError) as exc:
        return RedirectResponse(
            url=f"/projects/{project_id}?error={quote_plus(str(exc))}",
            status_code=status.HTTP_303_SEE_OTHER,
        )
    return RedirectResponse(
        url=f"/projects/{project_id}?module={mod.slug}&notice={quote_plus(f'{mod.title} added')}",
        status_code=status.HTTP_303_SEE_OTHER,
    )


async def _module_error_redirect(
    db: AsyncSession,
    *,
    user_id: str,
    project_id: str,
    module_id: str,
    error_message: str,
) -> RedirectResponse:
    module_param = ""
    try:
        mod = await get_owned_module(db, user_id, project_id, module_id)
        module_param = f"module={quote_plus(mod.slug)}&"
    except ModuleRuleError:
        module_param = ""
    return RedirectResponse(
        url=f"/projects/{project_id}?{module_param}error={quote_plus(error_message)}",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.post("/{project_id}/modules/{module_id}/edit")
async def edit_module_route(
    project_id: str,
    module_id: str,
    version_number: int = Form(...),
    content_markdown: str = Form(""),
    user: User = Depends(require_user),
    db: AsyncSession = Depends(get_db),
) -> RedirectResponse:
    try:
        mod = await edit_module_in_place(
            db,
            user_id=user.id,
            project_id=project_id,
            module_id=module_id,
            target_version_number=version_number,
            new_content=content_markdown,
        )
    except (ProjectRuleError, ModuleRuleError) as exc:
        return await _module_error_redirect(
            db,
            user_id=user.id,
            project_id=project_id,
            module_id=module_id,
            error_message=str(exc),
        )
    return RedirectResponse(
        url=f"/projects/{project_id}?module={mod.slug}&notice=Saved+manual+edit+(no+new+version)",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.post("/{project_id}/modules/{module_id}/regenerate")
async def regenerate_module_route(
    request: Request,
    project_id: str,
    module_id: str,
    use_live_research: bool = Form(False),
    custom_instruction: str = Form(""),
    user: User = Depends(require_user),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_app_settings),
) -> RedirectResponse:
    await enforce_rate_limit(request, bucket="module_regen", limit=15, window_seconds=60)
    try:
        mod = await regenerate_module(
            db,
            settings,
            user_id=user.id,
            project_id=project_id,
            module_id=module_id,
            use_live_research=use_live_research,
            custom_instruction=custom_instruction,
        )
    except (ProjectRuleError, ModuleRuleError) as exc:
        return await _module_error_redirect(
            db,
            user_id=user.id,
            project_id=project_id,
            module_id=module_id,
            error_message=str(exc),
        )
    return RedirectResponse(
        url=f"/projects/{project_id}?module={mod.slug}&notice={quote_plus(f'Generated v{mod.current_version_number}')}",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.post("/{project_id}/modules/{module_id}/chat", response_class=JSONResponse)
async def module_chat_route(
    request: Request,
    project_id: str,
    module_id: str,
    message: str = Form(...),
    user: User = Depends(require_user),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_app_settings),
) -> JSONResponse:
    """Answer a focused module question without changing stored content."""
    await enforce_rate_limit(request, bucket="module_chat", limit=20, window_seconds=60)
    clean_message = message.strip()
    if not clean_message or len(clean_message) > 1800:
        return JSONResponse({"error": "Ask a focused question up to 1800 characters."}, status_code=422)
    try:
        project = await get_owned_project(db, user.id, project_id, with_modules=True)
        module = await get_owned_module(db, user.id, project_id, module_id)
    except ProjectRuleError:
        return JSONResponse({"error": "Project not found."}, status_code=404)
    except ModuleRuleError:
        return JSONResponse({"error": "Module not found."}, status_code=404)

    latest = max(module.versions, key=lambda version: version.version_number, default=None)
    knowledge = [project.one_liner, project.summary]
    ai_result = await AIService(settings, quota_key=f"user:{user.id}").answer_module_question(
        module_title=module.title,
        module_slug=module.slug,
        project_title=project.title,
        project_knowledge=[item for item in knowledge if item],
        current_output=latest.content_markdown if latest else "No output generated yet.",
        question=clean_message,
    )
    return JSONResponse(ai_result.model_dump())


@router.post("/{project_id}/modules/{module_id}/version/{version_number}")
async def select_version_route(
    project_id: str,
    module_id: str,
    version_number: int,
    user: User = Depends(require_user),
    db: AsyncSession = Depends(get_db),
) -> RedirectResponse:
    try:
        mod = await select_module_version(
            db,
            user_id=user.id,
            project_id=project_id,
            module_id=module_id,
            version_number=version_number,
        )
    except (ProjectRuleError, ModuleRuleError) as exc:
        return RedirectResponse(
            url=f"/projects/{project_id}?error={quote_plus(str(exc))}",
            status_code=status.HTTP_303_SEE_OTHER,
        )
    return RedirectResponse(
        url=f"/projects/{project_id}?module={mod.slug}",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.post("/{project_id}/modules/{module_id}/version/{version_number}/delete")
async def delete_version_route(
    project_id: str,
    module_id: str,
    version_number: int,
    confirm_delete: str = Form(""),
    user: User = Depends(require_user),
    db: AsyncSession = Depends(get_db),
) -> RedirectResponse:
    try:
        mod = await delete_module_version_confirmed(
            db,
            user_id=user.id,
            project_id=project_id,
            module_id=module_id,
            version_number=version_number,
            confirmed=confirm_delete == "yes",
        )
    except (ProjectRuleError, ModuleRuleError) as exc:
        return RedirectResponse(
            url=f"/projects/{project_id}?error={quote_plus(str(exc))}",
            status_code=status.HTTP_303_SEE_OTHER,
        )
    return RedirectResponse(
        url=f"/projects/{project_id}?module={mod.slug}&notice=Version+deleted+and+renumbered",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.post("/{project_id}/modules/{module_id}/rename")
async def rename_custom_module_route(
    project_id: str,
    module_id: str,
    new_title: str = Form(...),
    user: User = Depends(require_user),
    db: AsyncSession = Depends(get_db),
) -> RedirectResponse:
    try:
        mod = await rename_custom_module(
            db,
            user_id=user.id,
            project_id=project_id,
            module_id=module_id,
            new_title=new_title,
        )
    except (ProjectRuleError, ModuleRuleError) as exc:
        return RedirectResponse(
            url=f"/projects/{project_id}?error={quote_plus(str(exc))}",
            status_code=status.HTTP_303_SEE_OTHER,
        )
    return RedirectResponse(
        url=f"/projects/{project_id}?module={mod.slug}&notice=Custom+module+renamed",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.post("/{project_id}/modules/{module_id}/delete")
async def delete_custom_module_route(
    project_id: str,
    module_id: str,
    confirm_delete: str = Form(""),
    user: User = Depends(require_user),
    db: AsyncSession = Depends(get_db),
) -> RedirectResponse:
    try:
        await delete_custom_module_confirmed(
            db,
            user_id=user.id,
            project_id=project_id,
            module_id=module_id,
            confirmed=confirm_delete == "yes",
        )
    except (ProjectRuleError, ModuleRuleError) as exc:
        return RedirectResponse(
            url=f"/projects/{project_id}?error={quote_plus(str(exc))}",
            status_code=status.HTTP_303_SEE_OTHER,
        )
    return RedirectResponse(
        url=f"/projects/{project_id}?notice=Custom+module+deleted",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.post("/{project_id}/modules/{module_id}/toggle-sources")
async def toggle_sources_route(
    project_id: str,
    module_id: str,
    user: User = Depends(require_user),
    db: AsyncSession = Depends(get_db),
) -> RedirectResponse:
    try:
        mod = await toggle_module_sources(
            db,
            user_id=user.id,
            project_id=project_id,
            module_id=module_id,
        )
    except (ProjectRuleError, ModuleRuleError) as exc:
        return RedirectResponse(
            url=f"/projects/{project_id}?error={quote_plus(str(exc))}",
            status_code=status.HTTP_303_SEE_OTHER,
        )
    return RedirectResponse(
        url=f"/projects/{project_id}?module={mod.slug}",
        status_code=status.HTTP_303_SEE_OTHER,
    )
