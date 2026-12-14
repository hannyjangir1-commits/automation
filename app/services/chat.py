"""Chat-first startup discovery service and Convert-to-Project workflow."""

from datetime import UTC, datetime

from app.config import Settings
from app.models import ChatMessage, ChatThread, Project, ProjectKnowledgeChunk, ProjectModule
from app.security.sanitizer import sanitize_plain_text, strip_markdown_plain
from app.services.ai import AIService, classify_non_substantive_input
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

    ai = ai_service or AIService(settings, quota_key=f"user:{user_id}")
    turn = await ai.run_chat_turn(
        user_message=clean_msg,
        history_excerpt=history_excerpt,
        collected_facts=dict(thread.collected_facts_json),
        current_stage=thread.stage,
        target_question_count=thread.target_question_count,
    )

    merged_facts = dict(thread.collected_facts_json)
    for k, v in turn.extracted_facts.items():
        if not v:
            continue
        cleaned_val = sanitize_plain_text(str(v), max_length=500)
        if not cleaned_val or classify_non_substantive_input(cleaned_val) is not None:
            continue
        merged_facts[sanitize_plain_text(k, max_length=40)] = cleaned_val
    thread.collected_facts_json = merged_facts
    thread.stage = turn.stage
    if (
        thread.title == "New Startup Discovery"
        and merged_facts.get("idea")
        and classify_non_substantive_input(merged_facts["idea"]) is None
    ):
        thread.title = strip_markdown_plain(merged_facts["idea"], max_length=80) or "New Startup Discovery"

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
    ai = ai_service or AIService(settings, quota_key=f"user:{user_id}")
    draft = await ai.draft_answer(
        questions=pending_questions,
        collected_facts=dict(thread.collected_facts_json),
        history_excerpt=history_excerpt,
    )
    return draft.drafted_answer, draft.validation_note


def _has_sufficient_conversion_info(thread: ChatThread) -> tuple[bool, list[str]]:
    """Verify whether the thread has enough startup signal to convert to a project."""
    substantive_messages = [
        m.content.strip()
        for m in thread.messages
        if m.role == "user" and classify_non_substantive_input(m.content) is None
    ]
    combined_words = sum(len(m.split()) for m in substantive_messages)
    facts = thread.collected_facts_json or {}

    missing_prompts: list[str] = []
    if not facts.get("idea") and combined_words < 10:
        missing_prompts.append("What is the core product or technical idea you want to build?")
    if not facts.get("problem") and not facts.get("target_customer") and len(substantive_messages) < 2:
        missing_prompts.append("Who is the target customer and what specific problem do they face?")
    if combined_words < 12 and len(facts) < 2:
        missing_prompts.append(
            "What have you built so far (or what makes your approach different from alternatives)?"
        )

    return len(missing_prompts) == 0, missing_prompts[:3]


def build_thread_recommendation(thread: ChatThread) -> dict[str, object]:
    """Derive a transparent next-step recommendation and reason from real thread state."""
    facts = thread.collected_facts_json or {}
    if thread.project_id:
        return {
            "title": "Project workspace active",
            "reason": (
                "Your conversation is linked to a project. Converting again syncs discovery "
                "context into project memory and flags downstream modules for review."
            ),
            "ready": True,
        }
    sufficient, missing = _has_sufficient_conversion_info(thread)
    if sufficient:
        has_assumption = bool(facts.get("key_assumption"))
        reason = (
            "You have captured the core idea, user problem, and key assumption to test next."
            if has_assumption
            else "You have enough context on the idea and user problem to generate an initial plan; add a key assumption if you want it tracked upfront."
        )
        return {
            "title": "Ready to create your startup plan",
            "reason": reason,
            "ready": True,
        }
    missing_hint = missing[0] if missing else "Describe your idea and target user."
    return {
        "title": "Keep clarifying before converting",
        "reason": f"Add a bit more context first — next question: {missing_hint}",
        "ready": False,
    }


async def update_thread_facts(
    db: AsyncSession,
    *,
    user_id: str,
    thread_id: str,
    facts_patch: dict[str, str],
) -> ChatThread:
    """Persist user edits to the discovery brief's collected facts."""
    thread = await get_owned_thread(db, user_id, thread_id)
    merged = dict(thread.collected_facts_json or {})
    allowed_keys = ("idea", "problem", "target_customer", "key_assumption")
    for key in allowed_keys:
        if key in facts_patch:
            cleaned = sanitize_plain_text(facts_patch[key], max_length=500)
            if cleaned:
                merged[key] = cleaned
            else:
                merged.pop(key, None)
    thread.collected_facts_json = merged
    if merged.get("idea") and thread.title == "New Startup Discovery":
        thread.title = strip_markdown_plain(merged["idea"], max_length=80) or "New Startup Discovery"
    thread.updated_at = _utcnow()
    await db.commit()
    return await get_owned_thread(db, user_id, thread.id)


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
    edited_facts: dict[str, str] | None = None,
) -> tuple[bool, Project | None, ChatThread, str]:
    """Convert chat to a project's Chatbot module, or ask clarifying questions if info is lacking."""
    thread = await get_owned_thread(db, user_id, thread_id)
    if edited_facts:
        merged = dict(thread.collected_facts_json or {})
        for key in ("idea", "problem", "target_customer", "key_assumption"):
            if key in edited_facts:
                cleaned = sanitize_plain_text(edited_facts[key], max_length=500)
                if cleaned:
                    merged[key] = cleaned
        thread.collected_facts_json = merged
        await db.flush()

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
    assumption_text = facts.get("key_assumption") or ""

    if thread.project_id:
        project = await get_owned_project(db, user_id, thread.project_id, with_modules=True)
        # Preserve legacy chatbot modules if present; otherwise sync discovery chunk into Ask AI memory
        chatbot_mod: ProjectModule | None = next(
            (m for m in project.modules if m.slug == "chatbot"),
            None,
        )
        if chatbot_mod and chatbot_mod.versions:
            latest = chatbot_mod.versions[-1]
            latest.content_markdown = transcript_md
            latest.generation_note = "Updated from discovery conversation"
        for mod in project.modules:
            if mod.slug not in {"chatbot", "startup-idea", "idea-customer"}:
                mod.is_outdated = True
        chunk_lines = [
            f"Idea: {idea_text}",
            f"Problem: {problem_text}",
            f"Target: {customer_text}",
        ]
        if assumption_text:
            chunk_lines.append(f"Key Assumption: {assumption_text}")
        db.add(
            ProjectKnowledgeChunk(
                project_id=project.id,
                user_id=user_id,
                source_label="discovery_sync",
                is_untrusted_external=False,
                content_text="\n".join(chunk_lines),
            )
        )
        thread.stage = "converted"
        await db.commit()
        return True, project, await get_owned_thread(db, user_id, thread.id), "Project updated!"

    title = (
        sanitize_plain_text(custom_project_title, max_length=140)
        or strip_markdown_plain(thread.title, max_length=80)
        or "Student Startup Concept"
    )
    initial_contents: dict[str, str] = {
        "idea-customer": (
            f"## Idea & Customer\n\n"
            f"- **Core Concept:** {idea_text}\n"
            f"- **Problem:** {problem_text}\n"
            f"- **Primary Customer:** {customer_text}\n"
            "- **Evidence Status:** Not yet interviewed (0 interviews recorded).\n"
        ),
        "mvp-tech-stack": (
            f"## MVP & Tech Stack\n\n"
            f"- **Pilot Goal:** Test {idea_text} with the smallest single-cohort prototype first.\n\n"
            "### Build Now\n"
            "- Core workflow proving value for the primary customer segment.\n\n"
            "### Out of Scope\n"
            "- Premature automation, paid integrations, or multi-segment scaling."
        ),
    }
    if assumption_text:
        initial_contents["validation-interviews"] = (
            "## Validation & Interviews\n\n"
            "### Experiments\n"
            "| Hypothesis (assumption) | Method | Success criterion | Result | Decision |\n"
            "| --- | --- | --- | --- | --- |\n"
            f"| {assumption_text} | Interview 10–15 target users | Clear repeat pain reported unprompted | Not tested | Prepare interviews |\n\n"
            "### Behavioral Interview Script\n"
            "1. Tell me about the last time you ran into this problem.\n"
            "2. What workaround did you try and how long did it take?\n"
            "3. What made that experience frustrating?"
        )
    summary_parts = [f"Problem: {problem_text}", f"Target Customer: {customer_text}"]
    if assumption_text:
        summary_parts.append(f"Key Assumption: {assumption_text}")
    project = await create_project_with_builtin_modules(
        db,
        user_id=user_id,
        title=title,
        one_liner=strip_markdown_plain(idea_text, max_length=280),
        summary="\n".join(summary_parts),
        initial_module_contents=initial_contents,
    )
    # Persist transcript in project knowledge memory for Ask AI contextual drawer (no Chatbot module)
    db.add(
        ProjectKnowledgeChunk(
            project_id=project.id,
            user_id=user_id,
            source_label="discovery_transcript",
            is_untrusted_external=False,
            content_text=strip_markdown_plain(transcript_md, max_length=2400),
        )
    )
    thread.project_id = project.id
    thread.stage = "converted"
    await db.commit()
    project = await get_owned_project(db, user_id, project.id, with_modules=True)
    await db.refresh(project, attribute_names=["knowledge_chunks"])
    return (
        True,
        project,
        await get_owned_thread(db, user_id, thread.id),
        "Converted conversation into a Venturelume startup project!",
    )
