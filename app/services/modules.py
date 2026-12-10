"""Module lifecycle, independent versioning (max 3), outdated marking, and custom modules."""

import re
from datetime import UTC, datetime

from app.config import Settings
from app.models import (
    CustomModuleTemplate,
    ModuleVersion,
    Project,
    ProjectKnowledgeChunk,
    ProjectModule,
)
from app.security.sanitizer import sanitize_plain_text
from app.services.ai import AIService
from app.services.projects import get_owned_project
from app.services.research import ResearchFinding, fetch_wikipedia_research
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

MAX_MODULE_VERSIONS = 3
FOUNDATIONAL_SLUGS = frozenset({"startup-idea", "problem-target-customer", "chatbot"})


class ModuleRuleError(ValueError):
    """Raised when module versioning, read-only, or confirmation rules are violated."""


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _slugify(title: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
    return slug[:56] or "custom-module"


async def get_owned_module(
    db: AsyncSession,
    user_id: str,
    project_id: str,
    module_id: str,
) -> ProjectModule:
    """Fetch a module strictly scoped to user_id and project_id."""
    stmt = (
        select(ProjectModule)
        .where(
            ProjectModule.id == module_id,
            ProjectModule.project_id == project_id,
            ProjectModule.user_id == user_id,
        )
        .execution_options(populate_existing=True)
        .options(selectinload(ProjectModule.versions))
    )
    res = await db.execute(stmt)
    module = res.scalar_one_or_none()
    if module is None:
        raise ModuleRuleError("Module not found.")
    return module


async def _get_project_knowledge(
    db: AsyncSession,
    project: Project,
    user_id: str,
) -> list[str]:
    res = await db.execute(
        select(ProjectKnowledgeChunk)
        .where(
            ProjectKnowledgeChunk.project_id == project.id,
            ProjectKnowledgeChunk.user_id == user_id,
        )
        .order_by(ProjectKnowledgeChunk.created_at.desc())
        .limit(10)
    )
    chunks = [c.content_text for c in res.scalars().all()]
    if not chunks and (project.one_liner or project.summary):
        chunks.append(f"{project.title}: {project.one_liner}\n{project.summary}".strip())
    return chunks


async def _mark_downstream_outdated(
    db: AsyncSession,
    project_id: str,
    user_id: str,
    edited_slug: str,
) -> None:
    """Mark downstream modules outdated instead of ever auto-regenerating them."""
    if edited_slug not in FOUNDATIONAL_SLUGS:
        return
    res = await db.execute(
        select(ProjectModule).where(
            ProjectModule.project_id == project_id,
            ProjectModule.user_id == user_id,
            ProjectModule.slug != edited_slug,
            ProjectModule.slug != "chatbot",
        )
    )
    for mod in res.scalars().all():
        mod.is_outdated = True


async def edit_module_in_place(
    db: AsyncSession,
    *,
    user_id: str,
    project_id: str,
    module_id: str,
    target_version_number: int,
    new_content: str,
) -> ProjectModule:
    """Manually edit the latest version in-place (never creates a new version; old versions read-only)."""
    module = await get_owned_module(db, user_id, project_id, module_id)
    latest_version_num = max((v.version_number for v in module.versions), default=1)
    if target_version_number != latest_version_num:
        raise ModuleRuleError(
            f"Version {target_version_number} is read-only. Only the latest version "
            f"(v{latest_version_num}) can be edited."
        )

    clean_content = new_content.strip()[:40000]
    if not clean_content:
        raise ModuleRuleError("Module content cannot be empty.")

    target_ver = next((v for v in module.versions if v.version_number == latest_version_num), None)
    if target_ver is None:
        raise ModuleRuleError("Active module version not found.")

    target_ver.content_markdown = clean_content
    target_ver.generation_note = "Manual edit"
    module.current_version_number = latest_version_num
    module.is_outdated = False

    project = await get_owned_project(db, user_id, project_id)
    project.updated_at = _utcnow()

    await _mark_downstream_outdated(db, project_id, user_id, module.slug)
    await db.commit()
    return await get_owned_module(db, user_id, project_id, module_id)


async def select_module_version(
    db: AsyncSession,
    *,
    user_id: str,
    project_id: str,
    module_id: str,
    version_number: int,
) -> ProjectModule:
    """Switch the displayed version for viewing (old versions remain read-only)."""
    module = await get_owned_module(db, user_id, project_id, module_id)
    if not any(v.version_number == version_number for v in module.versions):
        raise ModuleRuleError("Requested version does not exist.")
    module.current_version_number = version_number
    await db.commit()
    return await get_owned_module(db, user_id, project_id, module_id)


async def regenerate_module(
    db: AsyncSession,
    settings: Settings,
    *,
    user_id: str,
    project_id: str,
    module_id: str,
    use_live_research: bool = False,
    custom_instruction: str = "",
    ai_service: AIService | None = None,
) -> ProjectModule:
    """Explicit user regeneration: creates a new version (max 3) and clears outdated status."""
    module = await get_owned_module(db, user_id, project_id, module_id)
    if len(module.versions) >= MAX_MODULE_VERSIONS:
        raise ModuleRuleError(
            f"Maximum {MAX_MODULE_VERSIONS} versions reached for {module.title}. "
            "Delete an older version (with confirmation) before regenerating."
        )

    project = await get_owned_project(db, user_id, project_id)
    knowledge = await _get_project_knowledge(db, project, user_id)

    findings: list[ResearchFinding] = []
    if use_live_research or (module.is_custom and len(knowledge) < 2):
        findings = await fetch_wikipedia_research(f"{project.title} {module.title}", limit=2)

    ai = ai_service or AIService(settings)
    synthesis = await ai.synthesize_module(
        module_title=module.title,
        module_slug=module.slug,
        project_title=project.title,
        project_one_liner=project.one_liner,
        project_knowledge=knowledge,
        custom_instruction=custom_instruction,
        research_findings=findings,
    )

    next_ver_num = max((v.version_number for v in module.versions), default=0) + 1
    new_ver = ModuleVersion(
        module_id=module.id,
        user_id=user_id,
        version_number=next_ver_num,
        content_markdown=synthesis.content_markdown,
        generation_note=synthesis.summary_note,
    )
    db.add(new_ver)
    module.current_version_number = next_ver_num
    module.is_outdated = False
    if findings:
        module.source_links_json = [
            {"title": f.title, "url": f.url, "source": f.source_name} for f in findings
        ]

    project.updated_at = _utcnow()
    await db.commit()
    return await get_owned_module(db, user_id, project_id, module_id)


async def delete_module_version_confirmed(
    db: AsyncSession,
    *,
    user_id: str,
    project_id: str,
    module_id: str,
    version_number: int,
    confirmed: bool,
) -> ProjectModule:
    """Delete a version with explicit confirmation and compact-renumber remaining versions 1..k."""
    if not confirmed:
        raise ModuleRuleError("Please confirm version deletion.")

    module = await get_owned_module(db, user_id, project_id, module_id)
    if len(module.versions) <= 1:
        raise ModuleRuleError("Cannot delete the only remaining version of a module.")

    target = next((v for v in module.versions if v.version_number == version_number), None)
    if target is None:
        raise ModuleRuleError("Version not found.")

    await db.delete(target)
    await db.flush()

    remaining = sorted(
        [v for v in module.versions if v.id != target.id],
        key=lambda v: v.version_number,
    )
    # Use temporary negative numbers to avoid unique constraint collision during renumbering
    for idx, ver in enumerate(remaining, start=1):
        ver.version_number = -idx
    await db.flush()
    for idx, ver in enumerate(remaining, start=1):
        ver.version_number = idx

    module.current_version_number = len(remaining)
    await db.commit()
    return await get_owned_module(db, user_id, project_id, module_id)


async def create_custom_module(
    db: AsyncSession,
    settings: Settings,
    *,
    user_id: str,
    project_id: str,
    title: str,
    prompt_instruction: str = "",
    save_as_template: bool = False,
    allow_live_research: bool = True,
    show_sources: bool = False,
    ai_service: AIService | None = None,
) -> ProjectModule:
    """Create a text-only custom module using project knowledge first and live research fallback."""
    project = await get_owned_project(db, user_id, project_id, with_modules=True)
    clean_title = sanitize_plain_text(title, max_length=120)
    if len(clean_title) < 2:
        raise ModuleRuleError("Custom module title must be at least 2 characters.")

    base_slug = _slugify(clean_title)
    existing_slugs = {m.slug for m in project.modules}
    slug = base_slug
    counter = 1
    while slug in existing_slugs:
        slug = f"{base_slug[:50]}-{counter}"
        counter += 1

    knowledge = await _get_project_knowledge(db, project, user_id)
    findings: list[ResearchFinding] = []
    if allow_live_research and (len(knowledge) < 2 or prompt_instruction):
        findings = await fetch_wikipedia_research(f"{project.title} {clean_title}", limit=2)

    ai = ai_service or AIService(settings)
    synthesis = await ai.synthesize_module(
        module_title=clean_title,
        module_slug=slug,
        project_title=project.title,
        project_one_liner=project.one_liner,
        project_knowledge=knowledge,
        custom_instruction=prompt_instruction,
        research_findings=findings,
    )

    next_sort = max((m.sort_order for m in project.modules), default=-1) + 1
    module = ProjectModule(
        project_id=project.id,
        user_id=user_id,
        slug=slug,
        title=clean_title,
        sort_order=next_sort,
        is_custom=True,
        current_version_number=1,
        is_outdated=False,
        show_sources=show_sources,
        source_links_json=[
            {"title": f.title, "url": f.url, "source": f.source_name} for f in findings
        ],
    )
    db.add(module)
    await db.flush()

    db.add(
        ModuleVersion(
            module_id=module.id,
            user_id=user_id,
            version_number=1,
            content_markdown=synthesis.content_markdown,
            generation_note=synthesis.summary_note,
        )
    )

    if save_as_template:
        db.add(
            CustomModuleTemplate(
                user_id=user_id,
                title=clean_title,
                prompt_instruction=sanitize_plain_text(prompt_instruction, max_length=2000),
            )
        )

    project.updated_at = _utcnow()
    await db.commit()
    return await get_owned_module(db, user_id, project_id, module.id)


async def rename_custom_module(
    db: AsyncSession,
    *,
    user_id: str,
    project_id: str,
    module_id: str,
    new_title: str,
) -> ProjectModule:
    """Rename a custom module (built-in module names remain standard)."""
    module = await get_owned_module(db, user_id, project_id, module_id)
    if not module.is_custom:
        raise ModuleRuleError("Only custom modules can be renamed.")
    clean_title = sanitize_plain_text(new_title, max_length=120)
    if len(clean_title) < 2:
        raise ModuleRuleError("Module title must be at least 2 characters.")
    module.title = clean_title
    await db.commit()
    return await get_owned_module(db, user_id, project_id, module_id)


async def delete_custom_module_confirmed(
    db: AsyncSession,
    *,
    user_id: str,
    project_id: str,
    module_id: str,
    confirmed: bool,
) -> None:
    """Delete a custom module with confirmation and compactly renumber module sort orders."""
    if not confirmed:
        raise ModuleRuleError("Please confirm custom module deletion.")

    module = await get_owned_module(db, user_id, project_id, module_id)
    if not module.is_custom:
        raise ModuleRuleError("Built-in modules cannot be deleted.")

    await db.delete(module)
    await db.flush()

    res = await db.execute(
        select(ProjectModule)
        .where(ProjectModule.project_id == project_id, ProjectModule.user_id == user_id)
        .order_by(ProjectModule.sort_order)
    )
    for idx, mod in enumerate(res.scalars().all()):
        mod.sort_order = idx
    await db.commit()


async def toggle_module_sources(
    db: AsyncSession,
    *,
    user_id: str,
    project_id: str,
    module_id: str,
) -> ProjectModule:
    """Toggle visibility of external research source links (hidden by default)."""
    module = await get_owned_module(db, user_id, project_id, module_id)
    module.show_sources = not module.show_sources
    await db.commit()
    return await get_owned_module(db, user_id, project_id, module_id)


async def list_custom_templates(db: AsyncSession, user_id: str) -> list[CustomModuleTemplate]:
    """Return user's reusable custom module templates."""
    res = await db.execute(
        select(CustomModuleTemplate)
        .where(CustomModuleTemplate.user_id == user_id)
        .order_by(CustomModuleTemplate.created_at.desc())
    )
    return list(res.scalars().all())
