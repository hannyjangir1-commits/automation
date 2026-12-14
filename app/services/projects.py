"""Project management service enforcing limits, pinning, duplication, archiving, and export."""

import re
from datetime import UTC, datetime
from typing import Any

from app.models import (
    BUILTIN_MODULE_DEFINITIONS,
    ChatThread,
    ModuleVersion,
    Project,
    ProjectKnowledgeChunk,
    ProjectModule,
)
from app.security.sanitizer import sanitize_plain_text, strip_markdown_plain
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

MAX_WORKING_PROJECTS = 5
MAX_ARCHIVED_PROJECTS = 3
MAX_PINNED_PROJECTS = 2


class ProjectRuleError(ValueError):
    """Raised when a project limit, ownership check, or confirmation fails."""


def _utcnow() -> datetime:
    return datetime.now(UTC)


async def _count_user_projects(
    db: AsyncSession,
    user_id: str,
    *,
    status: str | None = None,
    pinned_only: bool = False,
) -> int:
    stmt = select(func.count(Project.id)).where(Project.user_id == user_id)
    if status is not None:
        stmt = stmt.where(Project.status == status)
    if pinned_only:
        stmt = stmt.where(Project.is_pinned.is_(True))
    result = await db.execute(stmt)
    return int(result.scalar_one())


async def list_user_projects(
    db: AsyncSession,
    user_id: str,
    *,
    with_modules: bool = False,
) -> tuple[list[Project], list[Project]]:
    """Return (working_projects, archived_projects) with pinned first then recently updated."""
    stmt = (
        select(Project)
        .where(Project.user_id == user_id)
        .order_by(
            Project.is_pinned.desc(),
            Project.pinned_at.desc(),
            Project.updated_at.desc(),
        )
    )
    if with_modules:
        stmt = stmt.options(
            selectinload(Project.modules).selectinload(ProjectModule.versions),
        )
    result = await db.execute(stmt)
    all_projects = list(result.scalars().all())
    working = [p for p in all_projects if p.status == "working"]
    archived = [p for p in all_projects if p.status == "archived"]
    return working, archived


async def load_shell_navigation(
    db: AsyncSession,
    user_id: str,
    *,
    limit: int = 5,
) -> dict[str, list[dict[str, Any]]]:
    """Return pinned-first recent working projects and recent discovery threads for the shared sidebar."""
    proj_res = await db.execute(
        select(Project)
        .where(Project.user_id == user_id, Project.status == "working")
        .order_by(
            Project.is_pinned.desc(),
            Project.pinned_at.desc(),
            Project.updated_at.desc(),
        )
        .limit(limit)
    )
    thread_res = await db.execute(
        select(ChatThread)
        .where(ChatThread.user_id == user_id)
        .order_by(ChatThread.updated_at.desc())
        .limit(limit)
    )
    return {
        "projects": [
            {
                "id": p.id,
                "title": p.title,
                "is_pinned": p.is_pinned,
            }
            for p in proj_res.scalars().all()
        ],
        "threads": [
            {
                "id": t.id,
                "title": t.title,
                "project_id": t.project_id,
            }
            for t in thread_res.scalars().all()
        ],
    }


async def get_owned_project(
    db: AsyncSession,
    user_id: str,
    project_id: str,
    *,
    with_modules: bool = False,
) -> Project:
    """Fetch a project strictly scoped to user_id."""
    stmt = (
        select(Project)
        .where(Project.id == project_id, Project.user_id == user_id)
        .execution_options(populate_existing=True)
    )
    if with_modules:
        stmt = stmt.options(
            selectinload(Project.modules).selectinload(ProjectModule.versions),
            selectinload(Project.knowledge_chunks),
        )
    result = await db.execute(stmt)
    project = result.scalar_one_or_none()
    if project is None:
        raise ProjectRuleError("Project not found.")
    return project


async def list_project_threads(
    db: AsyncSession,
    user_id: str,
    project_id: str,
    *,
    limit: int = 8,
) -> tuple[list[ChatThread], list[ChatThread]]:
    """Return (linked_project_threads, recent_user_threads) scoped to user_id."""
    linked_res = await db.execute(
        select(ChatThread)
        .where(ChatThread.user_id == user_id, ChatThread.project_id == project_id)
        .options(selectinload(ChatThread.messages))
        .order_by(ChatThread.updated_at.desc())
        .limit(limit)
    )
    recent_res = await db.execute(
        select(ChatThread)
        .where(ChatThread.user_id == user_id)
        .order_by(ChatThread.updated_at.desc())
        .limit(limit)
    )
    return list(linked_res.scalars().all()), list(recent_res.scalars().all())


async def create_project_with_builtin_modules(
    db: AsyncSession,
    *,
    user_id: str,
    title: str,
    one_liner: str = "",
    summary: str = "",
    initial_module_contents: dict[str, str] | None = None,
    is_seed: bool = False,
    pin: bool = False,
) -> Project:
    """Create a working project with all 7 core workflow modules initialized at v1."""
    working_count = await _count_user_projects(db, user_id, status="working")
    if working_count >= MAX_WORKING_PROJECTS:
        raise ProjectRuleError(
            f"Working project limit reached ({MAX_WORKING_PROJECTS}). "
            "Archive or delete an existing working project first."
        )

    should_pin = False
    pinned_at = None
    if pin:
        pinned_count = await _count_user_projects(db, user_id, pinned_only=True)
        if pinned_count < MAX_PINNED_PROJECTS:
            should_pin = True
            pinned_at = _utcnow()

    clean_title = sanitize_plain_text(title, max_length=140) or "Untitled Startup"
    clean_one_liner = sanitize_plain_text(one_liner, max_length=300)
    clean_summary = sanitize_plain_text(summary, max_length=6000)

    project = Project(
        user_id=user_id,
        title=clean_title,
        one_liner=clean_one_liner,
        summary=clean_summary,
        status="working",
        is_pinned=should_pin,
        pinned_at=pinned_at,
        is_seed=is_seed,
    )
    db.add(project)
    await db.flush()

    contents_map = initial_module_contents or {}
    for idx, (slug, mod_title) in enumerate(BUILTIN_MODULE_DEFINITIONS):
        module = ProjectModule(
            project_id=project.id,
            user_id=user_id,
            slug=slug,
            title=mod_title,
            sort_order=idx,
            is_custom=False,
            current_version_number=1,
            is_outdated=False,
            show_sources=False,
            source_links_json=[],
        )
        db.add(module)
        await db.flush()

        body = contents_map.get(slug) or (
            f"## {mod_title}\n\n"
            f"Not generated yet for **{clean_title}**. Use **Regenerate** to synthesize "
            "this module from your project knowledge, or edit it manually."
        )
        db.add(
            ModuleVersion(
                module_id=module.id,
                user_id=user_id,
                version_number=1,
                content_markdown=body,
                generation_note="Initial module setup",
            )
        )

    if clean_summary or clean_one_liner:
        db.add(
            ProjectKnowledgeChunk(
                project_id=project.id,
                user_id=user_id,
                source_label="project_overview",
                is_untrusted_external=False,
                content_text=f"{clean_title}: {clean_one_liner}\n{clean_summary}".strip(),
            )
        )

    await db.commit()
    return await get_owned_project(db, user_id, project.id, with_modules=True)


async def _next_duplicate_title(db: AsyncSession, user_id: str, base_title: str) -> str:
    stripped_base = re.sub(r"\s+\(\d+\)$", "", base_title).strip() or "Project"
    res = await db.execute(select(Project.title).where(Project.user_id == user_id))
    existing_titles = {row[0] for row in res.all()}

    counter = 1
    while True:
        candidate = f"{stripped_base} ({counter})"
        if len(candidate) > 140:
            candidate = f"{stripped_base[: 140 - len(f' ({counter})')]} ({counter})"
        if candidate not in existing_titles:
            return candidate
        counter += 1


async def duplicate_project(db: AsyncSession, user_id: str, project_id: str) -> Project:
    """Duplicate a project, all its modules, versions, and knowledge chunks as Title (N)."""
    working_count = await _count_user_projects(db, user_id, status="working")
    if working_count >= MAX_WORKING_PROJECTS:
        raise ProjectRuleError(
            f"Working project limit reached ({MAX_WORKING_PROJECTS}). "
            "Cannot duplicate until you archive or delete a working project."
        )

    source = await get_owned_project(db, user_id, project_id, with_modules=True)
    new_title = await _next_duplicate_title(db, user_id, source.title)

    copy_proj = Project(
        user_id=user_id,
        title=new_title,
        one_liner=source.one_liner,
        summary=source.summary,
        status="working",
        is_pinned=False,
        pinned_at=None,
        is_seed=False,
    )
    db.add(copy_proj)
    await db.flush()

    for mod in source.modules:
        new_mod = ProjectModule(
            project_id=copy_proj.id,
            user_id=user_id,
            slug=mod.slug,
            title=mod.title,
            sort_order=mod.sort_order,
            is_custom=mod.is_custom,
            current_version_number=mod.current_version_number,
            is_outdated=mod.is_outdated,
            show_sources=mod.show_sources,
            source_links_json=list(mod.source_links_json),
        )
        db.add(new_mod)
        await db.flush()
        for ver in mod.versions:
            db.add(
                ModuleVersion(
                    module_id=new_mod.id,
                    user_id=user_id,
                    version_number=ver.version_number,
                    content_markdown=ver.content_markdown,
                    generation_note=ver.generation_note,
                )
            )

    chunk_res = await db.execute(
        select(ProjectKnowledgeChunk).where(
            ProjectKnowledgeChunk.project_id == source.id,
            ProjectKnowledgeChunk.user_id == user_id,
        )
    )
    for chunk in chunk_res.scalars().all():
        db.add(
            ProjectKnowledgeChunk(
                project_id=copy_proj.id,
                user_id=user_id,
                source_label=chunk.source_label,
                is_untrusted_external=chunk.is_untrusted_external,
                content_text=chunk.content_text,
                embedding_json=chunk.embedding_json,
            )
        )

    await db.commit()
    return await get_owned_project(db, user_id, copy_proj.id, with_modules=True)


async def toggle_pin_project(db: AsyncSession, user_id: str, project_id: str) -> Project:
    """Pin or unpin a working project (max 2 pinned)."""
    project = await get_owned_project(db, user_id, project_id)
    if project.is_pinned:
        project.is_pinned = False
        project.pinned_at = None
    else:
        if project.status != "working":
            raise ProjectRuleError("Archived projects cannot be pinned. Unarchive it first.")
        pinned_count = await _count_user_projects(db, user_id, pinned_only=True)
        if pinned_count >= MAX_PINNED_PROJECTS:
            raise ProjectRuleError(
                f"You can pin at most {MAX_PINNED_PROJECTS} projects. Unpin one first."
            )
        project.is_pinned = True
        project.pinned_at = _utcnow()

    await db.commit()
    await db.refresh(project)
    return project


async def archive_project(db: AsyncSession, user_id: str, project_id: str) -> Project:
    """Move a working project to archived (max 3 archived; auto-unpins)."""
    project = await get_owned_project(db, user_id, project_id)
    if project.status == "archived":
        return project

    archived_count = await _count_user_projects(db, user_id, status="archived")
    if archived_count >= MAX_ARCHIVED_PROJECTS:
        raise ProjectRuleError(
            f"Archived project limit reached ({MAX_ARCHIVED_PROJECTS}). "
            "Delete an archived project before archiving another."
        )

    project.status = "archived"
    project.is_pinned = False
    project.pinned_at = None
    await db.commit()
    await db.refresh(project)
    return project


async def unarchive_project(db: AsyncSession, user_id: str, project_id: str) -> Project:
    """Restore an archived project to working (max 5 working)."""
    project = await get_owned_project(db, user_id, project_id)
    if project.status == "working":
        return project

    working_count = await _count_user_projects(db, user_id, status="working")
    if working_count >= MAX_WORKING_PROJECTS:
        raise ProjectRuleError(
            f"Working project limit reached ({MAX_WORKING_PROJECTS}). "
            "Archive or delete a working project before restoring this one."
        )

    project.status = "working"
    await db.commit()
    await db.refresh(project)
    return project


async def delete_project_confirmed(
    db: AsyncSession,
    user_id: str,
    project_id: str,
    confirmation_title: str,
) -> None:
    """Permanently delete a project only when confirmation_title matches the project's exact title."""
    project = await get_owned_project(db, user_id, project_id)
    if confirmation_title.strip() != project.title.strip():
        raise ProjectRuleError(
            "Delete confirmation failed: please type the exact project title to confirm."
        )
    await db.delete(project)
    await db.commit()


def extract_assumptions_from_text(text: str, *, limit: int = 8) -> list[str]:
    """Extract open assumptions, hypotheses, and unanswered questions as clean plain text."""
    if not text:
        return []
    markers = (
        "assumption",
        "hypothesis",
        "unanswered",
        "illustrative",
        "not yet",
        "untested",
        "validate",
        "estimate",
        "target",
        "unknown",
        "?",
    )
    results: list[str] = []
    seen: set[str] = set()
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or line.startswith("---"):
            continue
        cleaned = re.sub(r"^[-*•\d.)\s\[\]xX]+", "", line)
        cleaned = strip_markdown_plain(cleaned, max_length=220)
        if len(cleaned) < 10:
            continue
        lower = cleaned.lower()
        if any(m in lower for m in markers):
            key = lower[:80]
            if key not in seen:
                seen.add(key)
                results.append(cleaned)
                if len(results) >= limit:
                    break
    return results


async def export_project_data(
    db: AsyncSession,
    user_id: str,
    project_id: str,
) -> tuple[dict[str, Any], str]:
    """Return (json_payload, markdown_document) including contents, dates, sources, and open assumptions."""
    project = await get_owned_project(db, user_id, project_id, with_modules=True)
    exported_at = _utcnow()
    md_lines = [
        f"# {project.title}",
        "",
        f"- **Status:** {project.status} | **Pinned:** {'Yes' if project.is_pinned else 'No'}",
        f"- **Created:** {project.created_at.strftime('%Y-%m-%d %H:%M UTC')} | **Updated:** {project.updated_at.strftime('%Y-%m-%d %H:%M UTC')}",
        f"- **Exported:** {exported_at.strftime('%Y-%m-%d %H:%M UTC')}",
        "",
    ]
    if project.one_liner:
        md_lines.extend([f"*{project.one_liner}*", ""])
    if project.summary:
        md_lines.extend([project.summary, ""])

    all_assumptions: list[str] = []
    seen_assumptions: set[str] = set()
    all_sources: list[dict[str, str]] = []
    seen_urls: set[str] = set()

    modules_json: list[dict[str, Any]] = []
    for mod in project.modules:
        active_ver = next(
            (v for v in mod.versions if v.version_number == mod.current_version_number),
            mod.versions[-1] if mod.versions else None,
        )
        content = active_ver.content_markdown if active_ver else ""
        mod_assumptions = extract_assumptions_from_text(content, limit=6)
        for item in mod_assumptions:
            key = item.lower()[:80]
            if key not in seen_assumptions:
                seen_assumptions.add(key)
                all_assumptions.append(f"[{mod.title}] {item}")

        mod_sources = [
            {
                "title": strip_markdown_plain(str(src.get("title", "")), max_length=200),
                "url": str(src.get("url", "")),
                "source": strip_markdown_plain(str(src.get("source", "")), max_length=80),
            }
            for src in (mod.source_links_json or [])
            if isinstance(src, dict) and src.get("url")
        ]
        for src in mod_sources:
            if src["url"] not in seen_urls:
                seen_urls.add(src["url"])
                all_sources.append(src)

        ver_date = (
            active_ver.created_at.strftime("%Y-%m-%d %H:%M UTC")
            if active_ver
            else mod.updated_at.strftime("%Y-%m-%d %H:%M UTC")
        )
        stale_note = " | Outdated (needs manual review)" if mod.is_outdated else ""
        md_lines.extend(
            [
                "---",
                "",
                f"## {mod.title} (v{mod.current_version_number})",
                f"*Version date: {ver_date} | Updated: {mod.updated_at.strftime('%Y-%m-%d %H:%M UTC')}{stale_note}*",
                "",
                content,
                "",
            ]
        )
        if mod_sources:
            md_lines.append("### Research Sources")
            for src in mod_sources:
                md_lines.append(f"- {src['source']}: {src['title']} ({src['url']})")
            md_lines.append("")
        if mod_assumptions:
            md_lines.append("### Open Assumptions")
            for assumption in mod_assumptions:
                md_lines.append(f"- {assumption}")
            md_lines.append("")

        modules_json.append(
            {
                "slug": mod.slug,
                "title": mod.title,
                "is_custom": mod.is_custom,
                "current_version_number": mod.current_version_number,
                "is_outdated": mod.is_outdated,
                "created_at": mod.created_at.isoformat(),
                "updated_at": mod.updated_at.isoformat(),
                "sources": mod_sources,
                "open_assumptions": mod_assumptions,
                "versions": [
                    {
                        "version_number": v.version_number,
                        "content_markdown": v.content_markdown,
                        "generation_note": v.generation_note,
                        "created_at": v.created_at.isoformat(),
                        "updated_at": v.updated_at.isoformat(),
                    }
                    for v in mod.versions
                ],
            }
        )

    if all_assumptions:
        md_lines.extend(["---", "", "## Open Assumptions Across Modules", ""])
        for item in all_assumptions:
            md_lines.append(f"- {item}")
        md_lines.append("")

    if all_sources:
        md_lines.extend(["---", "", "## External Research Sources", ""])
        for src in all_sources:
            md_lines.append(f"- [{src['source']}] {src['title']} — {src['url']}")
        md_lines.append("")

    # Include derived executive summary snapshot in exports alongside stored modules
    blueprint_summary = {
        "title": f"{project.title} — Derived Executive Blueprint",
        "summary": project.summary or project.one_liner,
        "module_count": len(modules_json),
        "populated_modules": sum(
            1
            for m in modules_json
            if m["versions"]
            and "not generated yet for"
            not in str(m["versions"][-1].get("content_markdown", "")).lower()
        ),
    }

    payload: dict[str, Any] = {
        "exported_at": exported_at.isoformat(),
        "id": project.id,
        "title": project.title,
        "one_liner": project.one_liner,
        "summary": project.summary,
        "status": project.status,
        "is_pinned": project.is_pinned,
        "created_at": project.created_at.isoformat(),
        "updated_at": project.updated_at.isoformat(),
        "blueprint_summary": blueprint_summary,
        "open_assumptions": all_assumptions,
        "sources": all_sources,
        "modules": modules_json,
    }
    return payload, "\n".join(md_lines)
