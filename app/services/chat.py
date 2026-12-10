"""Chat-first startup discovery service and Convert-to-Project workflow."""

from datetime import UTC, datetime

from app.config import Settings
from app.models import ChatMessage, ChatThread, Project, ProjectKnowledgeChunk, ProjectModule
from app.security.sanitizer import sanitize_plain_text
from app.services.ai import AIService
from app.services.projects import create_project_with_builtin_modules, get_owned_project
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload


class ChatRuleError(ValueError):
    """Raised when chat thread ownership or conversion preconditions fail."""


def _utcnow() -> datetime:
    return datetime.now(UTC)


async def create_chat_thread(
    db: AsyncSession,
    *,
    user_id: str,
    title: str = "New Startup Discovery",
    target_question_count: int = 4,
    project_id: str | None = None,
) -> ChatThread:
    """Start a fresh chat-first discovery conversation."""
    clamped_count = max(1, min(target_question_count, 10))
    thread = ChatThread(
        user_id=user_id,
        project_id=project_id,
        title=sanitize_plain_text(title, max_length=140) or "New Startup Discovery",
        stage="initial",
        target_question_count=clamped_count,
        collected_facts_json={},
    )
    db.add(thread)
    await db.flush()

    welcome = ChatMessage(
        thread_id=thread.id,
        user_id=user_id,
        role="assistant",
        content=(
            "Tell me about your course project, technical idea, or problem you want to explore. "
            "I'll ask a focused set of questions (1–10) to turn it into a real startup blueprint."
        ),
        questions_json=[],
        suggested_options_json=[
            "I built a course/capstone project and want to see if it can be a startup.",
            "I have a rough technical idea but haven't chosen a target customer yet.",
            "Ask me 5 quick questions to help brainstorm a student-friendly startup.",
        ],
    )
    db.add(welcome)
    await db.commit()
    return await get_owned_thread(db, user_id, thread.id)


async def get_owned_thread(db: AsyncSession, user_id: str, thread_id: str) -> ChatThread:
    """Fetch a chat thread strictly owned by user_id."""
    stmt = (
        select(ChatThread)
        .where(ChatThread.id == thread_id, ChatThread.user_id == user_id)
        .execution_options(populate_existing=True)
        .options(selectinload(ChatThread.messages))
    )
    res = await db.execute(stmt)
    thread = res.scalar_one_or_none()
    if thread is None:
        raise ChatRuleError("Chat conversation not found.")
    return thread


async def list_user_threads(db: AsyncSession, user_id: str) -> list[ChatThread]:
    """List user's recent chat conversations."""
    res = await db.execute(
        select(ChatThread)
        .where(ChatThread.user_id == user_id)
        .order_by(ChatThread.updated_at.desc())
        .limit(20)
    )
    return list(res.scalars().all())


async def send_chat_message(
    db: AsyncSession,
    settings: Settings,
    *,
    user_id: str,
    thread_id: str,
    user_message: str,
    is_draft_fill: bool = False,
    ai_service: AIService | None = None,
) -> ChatThread:
    """Process a user message, update extracted startup facts, and generate adaptive questions."""
    thread = await get_owned_thread(db, user_id, thread_id)
    clean_msg = sanitize_plain_text(user_message, max_length=4000)
    if not clean_msg:
        raise ChatRuleError("Please enter a message before sending.")

    db.add(
        ChatMessage(
            thread_id=thread.id,
            user_id=user_id,
            role="user",
            content=clean_msg,
            is_draft_fill=is_draft_fill,
        )
    )
    await db.flush()

    history_excerpt = [{"role": m.role, "content": m.content[:600]} for m in thread.messages[-8:]]
    history_excerpt.append({"role": "user", "content": clean_msg[:600]})

    ai = ai_service or AIService(settings)
    turn = await ai.run_chat_turn(
        user_message=clean_msg,
        history_excerpt=history_excerpt,
        collected_facts=dict(thread.collected_facts_json),
        current_stage=thread.stage,
        target_question_count=thread.target_question_count,
    )

    merged_facts = dict(thread.collected_facts_json)
    for k, v in turn.extracted_facts.items():
        if v:
            merged_facts[sanitize_plain_text(k, max_length=40)] = sanitize_plain_text(
                v, max_length=500
            )
    thread.collected_facts_json = merged_facts
    thread.stage = turn.stage
    if thread.title == "New Startup Discovery" and merged_facts.get("idea"):
        thread.title = merged_facts["idea"][:80].strip()

    db.add(
        ChatMessage(
            thread_id=thread.id,
            user_id=user_id,
            role="assistant",
            content=turn.assistant_message,
            questions_json=turn.questions,
            suggested_options_json=turn.possible_answers,
        )
    )
    thread.updated_at = _utcnow()
    await db.commit()
    return await get_owned_thread(db, user_id, thread.id)


async def draft_answer_for_thread(
    db: AsyncSession,
    settings: Settings,
    *,
    user_id: str,
    thread_id: str,
    ai_service: AIService | None = None,
) -> tuple[str, str]:
    """Generate a draft answer for user validation when 'Fill it yourself' is clicked."""
    thread = await get_owned_thread(db, user_id, thread_id)
    last_assistant = next(
        (m for m in reversed(thread.messages) if m.role == "assistant"),
        None,
    )
    pending_questions = last_assistant.questions_json if last_assistant else []
    history_excerpt = [{"role": m.role, "content": m.content[:400]} for m in thread.messages[-6:]]
    ai = ai_service or AIService(settings)
    draft = await ai.draft_answer(
        questions=pending_questions,
        collected_facts=dict(thread.collected_facts_json),
        history_excerpt=history_excerpt,
    )
    return draft.drafted_answer, draft.validation_note


def _has_sufficient_conversion_info(thread: ChatThread) -> tuple[bool, list[str]]:
    """Verify whether the thread has enough startup signal to convert to a project."""
    user_messages = [m.content.strip() for m in thread.messages if m.role == "user"]
    combined_words = sum(len(m.split()) for m in user_messages)
    facts = thread.collected_facts_json or {}

    missing_prompts: list[str] = []
    if not facts.get("idea") and combined_words < 10:
        missing_prompts.append("What is the core product or technical idea you want to build?")
    if not facts.get("problem") and not facts.get("target_customer") and len(user_messages) < 2:
        missing_prompts.append("Who is the target customer and what specific problem do they face?")
    if combined_words < 12 and len(facts) < 2:
        missing_prompts.append(
            "What have you built so far (or what makes your approach different from alternatives)?"
        )

    return len(missing_prompts) == 0, missing_prompts[:3]


def _render_chatbot_transcript_markdown(thread: ChatThread) -> str:
    lines = [f"## Chatbot Discovery Transcript: {thread.title}", ""]
    for msg in thread.messages:
        speaker = "Founder" if msg.role == "user" else "Venturelume AI"
        lines.append(f"### {speaker}")
        lines.append(msg.content)
        if msg.questions_json:
            lines.append("")
            for idx, q in enumerate(msg.questions_json, start=1):
                lines.append(f"{idx}. {q}")
        lines.append("")
    return "\n".join(lines)


async def convert_thread_to_project(
    db: AsyncSession,
    *,
    user_id: str,
    thread_id: str,
    custom_project_title: str = "",
) -> tuple[bool, Project | None, ChatThread, str]:
    """Convert chat to a project's Chatbot module, or ask clarifying questions if info is lacking."""
    thread = await get_owned_thread(db, user_id, thread_id)
    sufficient, missing_questions = _has_sufficient_conversion_info(thread)

    if not sufficient:
        db.add(
            ChatMessage(
                thread_id=thread.id,
                user_id=user_id,
                role="assistant",
                content=(
                    "We need a little more context before converting this into a structured "
                    "startup project. Answer these quick questions first:"
                ),
                questions_json=missing_questions,
                suggested_options_json=[],
            )
        )
        thread.stage = "followup"
        await db.commit()
        updated_thread = await get_owned_thread(db, user_id, thread.id)
        return (
            False,
            None,
            updated_thread,
            "Need a bit more detail first — check the clarifying questions below.",
        )

    facts = thread.collected_facts_json or {}
    transcript_md = _render_chatbot_transcript_markdown(thread)
    idea_text = facts.get("idea") or next(
        (m.content for m in thread.messages if m.role == "user"),
        thread.title,
    )
    problem_text = facts.get("problem") or "Problem statement captured from discovery chat."
    customer_text = facts.get("target_customer") or "Early adopter segment defined in chat."

    if thread.project_id:
        project = await get_owned_project(db, user_id, thread.project_id, with_modules=True)
        chatbot_mod: ProjectModule | None = next(
            (m for m in project.modules if m.slug == "chatbot"),
            None,
        )
        if chatbot_mod and chatbot_mod.versions:
            latest = chatbot_mod.versions[-1]
            latest.content_markdown = transcript_md
            latest.generation_note = "Updated from Chatbot discovery thread"
        for mod in project.modules:
            if mod.slug not in {"chatbot", "startup-idea"}:
                mod.is_outdated = True
        db.add(
            ProjectKnowledgeChunk(
                project_id=project.id,
                user_id=user_id,
                source_label="chatbot_sync",
                is_untrusted_external=False,
                content_text=f"Idea: {idea_text}\nProblem: {problem_text}\nTarget: {customer_text}",
            )
        )
        thread.stage = "converted"
        await db.commit()
        return True, project, await get_owned_thread(db, user_id, thread.id), "Project updated!"

    title = (
        sanitize_plain_text(custom_project_title, max_length=140)
        or sanitize_plain_text(thread.title, max_length=80)
        or "Student Startup Concept"
    )
    initial_contents = {
        "startup-idea": (
            f"## Startup Idea\n\n**Core Concept:** {idea_text}\n\n"
            "Synthesized from your initial Venturelume chat discovery."
        ),
        "problem-target-customer": (
            f"## Problem & Target Customer\n\n"
            f"- **Problem:** {problem_text}\n"
            f"- **Target Customer:** {customer_text}\n"
        ),
        "chatbot": transcript_md,
    }
    project = await create_project_with_builtin_modules(
        db,
        user_id=user_id,
        title=title,
        one_liner=idea_text[:280],
        summary=f"Problem: {problem_text}\nTarget Customer: {customer_text}",
        initial_module_contents=initial_contents,
    )
    thread.project_id = project.id
    thread.stage = "converted"
    await db.commit()
    return (
        True,
        project,
        await get_owned_thread(db, user_id, thread.id),
        "Converted conversation into a Venturelume startup project!",
    )
