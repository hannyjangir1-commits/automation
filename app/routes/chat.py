"""Chat-first discovery routes with HTMX updates, 'Fill it yourself', and Convert to Project."""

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
from app.services.chat import (
    ChatRuleError,
    build_thread_recommendation,
    convert_thread_to_project,
    create_chat_thread,
    draft_answer_for_thread,
    get_owned_thread,
    list_user_threads,
    send_chat_message,
    update_thread_facts,
)
from app.services.projects import ProjectRuleError, load_shell_navigation

router = APIRouter(prefix="/chat")


@router.get("", response_class=HTMLResponse)
async def chat_entry(
    request: Request,
    user: User = Depends(require_user),
    db: AsyncSession = Depends(get_db),
) -> RedirectResponse:
    """Open latest chat thread or create a fresh one."""
    threads = await list_user_threads(db, user.id)
    if threads:
        return RedirectResponse(url=f"/chat/{threads[0].id}", status_code=status.HTTP_303_SEE_OTHER)
    thread = await create_chat_thread(db, user_id=user.id)
    return RedirectResponse(url=f"/chat/{thread.id}", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/new")
async def start_new_chat(
    question_count: int = Form(4),
    project_id: str = Form(""),
    user: User = Depends(require_user),
    db: AsyncSession = Depends(get_db),
) -> RedirectResponse:
    """Create a new chat-first discovery session with chosen initial question count (1-10)."""
    thread = await create_chat_thread(
        db,
        user_id=user.id,
        target_question_count=question_count,
        project_id=project_id.strip() or None,
    )
    return RedirectResponse(url=f"/chat/{thread.id}", status_code=status.HTTP_303_SEE_OTHER)


@router.get("/{thread_id}", response_class=HTMLResponse)
async def chat_view(
    request: Request,
    thread_id: str,
    notice: str = Query(default=""),
    error: str = Query(default=""),
    user: User = Depends(require_user),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_app_settings),
) -> Response:
    """Render the chat-first workspace with always-visible Convert to Project action."""
    try:
        thread = await get_owned_thread(db, user.id, thread_id)
    except ChatRuleError:
        return RedirectResponse(
            url="/dashboard?error=Conversation+not+found",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    threads = await list_user_threads(db, user.id)
    shell_nav = await load_shell_navigation(db, user.id)
    recommendation = build_thread_recommendation(thread)
    ai_live_configured = bool(
        settings.gemini_api_key.get_secret_value()
        or settings.hf_api_key.get_secret_value()
        or settings.deepseek_api_key.get_secret_value()
    )
    return templates.TemplateResponse(
        request,
        "chat.html",
        base_template_context(
            request,
            settings,
            user,
            thread=thread,
            threads=threads,
            shell_nav=shell_nav,
            recommendation=recommendation,
            ai_live_configured=ai_live_configured,
            notice=notice,
            error=error,
        ),
    )


@router.post("/{thread_id}/message", response_class=HTMLResponse)
async def chat_send_message(
    request: Request,
    thread_id: str,
    message: str = Form(...),
    is_draft_fill: bool = Form(False),
    user: User = Depends(require_user),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_app_settings),
) -> Response:
    """Handle chat message submit via HTMX partial or standard form POST."""
    await enforce_rate_limit(request, bucket="chat_ai", limit=25, window_seconds=60)
    try:
        thread = await send_chat_message(
            db,
            settings,
            user_id=user.id,
            thread_id=thread_id,
            user_message=message,
            is_draft_fill=is_draft_fill,
        )
    except ChatRuleError as exc:
        if request.headers.get("HX-Request") == "true":
            return HTMLResponse(f'<div class="alert alert-error">{exc}</div>', status_code=400)
        return RedirectResponse(
            url=f"/chat/{thread_id}?error={quote_plus(str(exc))}",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    if request.headers.get("HX-Request") == "true":
        return templates.TemplateResponse(
            request,
            "partials/chat_messages.html",
            base_template_context(
                request,
                settings,
                user,
                thread=thread,
                recommendation=build_thread_recommendation(thread),
                hx_oob=True,
            ),
        )
    return RedirectResponse(url=f"/chat/{thread_id}", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/{thread_id}/draft")
async def chat_draft_fill(
    request: Request,
    thread_id: str,
    user: User = Depends(require_user),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_app_settings),
) -> JSONResponse:
    """Generate a best-guess answer draft when user clicks 'Fill it yourself'."""
    await enforce_rate_limit(request, bucket="chat_draft", limit=20, window_seconds=60)
    try:
        draft_text, note = await draft_answer_for_thread(
            db,
            settings,
            user_id=user.id,
            thread_id=thread_id,
        )
    except ChatRuleError as exc:
        return JSONResponse({"detail": str(exc)}, status_code=404)
    return JSONResponse({"drafted_answer": draft_text, "validation_note": note})


@router.post("/{thread_id}/facts")
async def chat_update_facts(
    thread_id: str,
    fact_idea: str = Form(""),
    fact_problem: str = Form(""),
    fact_target_customer: str = Form(""),
    fact_key_assumption: str = Form(""),
    user: User = Depends(require_user),
    db: AsyncSession = Depends(get_db),
) -> RedirectResponse:
    """Persist founder edits to the editable discovery brief summary."""
    try:
        await update_thread_facts(
            db,
            user_id=user.id,
            thread_id=thread_id,
            facts_patch={
                "idea": fact_idea,
                "problem": fact_problem,
                "target_customer": fact_target_customer,
                "key_assumption": fact_key_assumption,
            },
        )
    except ChatRuleError as exc:
        return RedirectResponse(
            url=f"/chat/{thread_id}?error={quote_plus(str(exc))}",
            status_code=status.HTTP_303_SEE_OTHER,
        )
    return RedirectResponse(
        url=f"/chat/{thread_id}?notice=Discovery+brief+saved",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.post("/{thread_id}/convert")
async def chat_convert_to_project(
    request: Request,
    thread_id: str,
    project_title: str = Form(""),
    fact_idea: str = Form(""),
    fact_problem: str = Form(""),
    fact_target_customer: str = Form(""),
    fact_key_assumption: str = Form(""),
    user: User = Depends(require_user),
    db: AsyncSession = Depends(get_db),
) -> RedirectResponse:
    """Convert chat conversation into a project (or ask clarifying questions if insufficient info)."""
    edited_facts: dict[str, str] = {}
    if fact_idea.strip():
        edited_facts["idea"] = fact_idea
    if fact_problem.strip():
        edited_facts["problem"] = fact_problem
    if fact_target_customer.strip():
        edited_facts["target_customer"] = fact_target_customer
    if fact_key_assumption.strip():
        edited_facts["key_assumption"] = fact_key_assumption

    try:
        converted, project, _thread, message = await convert_thread_to_project(
            db,
            user_id=user.id,
            thread_id=thread_id,
            custom_project_title=project_title,
            edited_facts=edited_facts or None,
        )
    except (ChatRuleError, ProjectRuleError) as exc:
        return RedirectResponse(
            url=f"/chat/{thread_id}?error={quote_plus(str(exc))}",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    if not converted or project is None:
        return RedirectResponse(
            url=f"/chat/{thread_id}?notice={quote_plus(message)}",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    return RedirectResponse(
        url=f"/projects/{project.id}?notice={quote_plus(message)}",
        status_code=status.HTTP_303_SEE_OTHER,
    )
