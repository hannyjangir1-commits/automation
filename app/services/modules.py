"""Module lifecycle, independent versioning (max 3), outdated marking, and custom modules."""

import difflib
import re
from datetime import UTC, datetime
from typing import Any

from app.config import Settings
from app.models import (
    ChatThread,
    CustomModuleTemplate,
    ModuleVersion,
    Project,
    ProjectKnowledgeChunk,
    ProjectModule,
)
from app.security.sanitizer import sanitize_plain_text, smart_truncate, strip_markdown_plain
from app.services.ai import AIService
from app.services.projects import extract_assumptions_from_text, get_owned_project
from app.services.research import ResearchFinding, fetch_wikipedia_research
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

MAX_MODULE_VERSIONS = 3
FOUNDATIONAL_SLUGS = frozenset({"idea-customer", "startup-idea", "problem-target-customer"})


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
            ProjectModule.slug.notin_(("chatbot", "startup-blueprint")),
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

    ai = ai_service or AIService(settings, quota_key=f"user:{user_id}")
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
    preset: str = "",
    ai_service: AIService | None = None,
) -> ProjectModule:
    """Create a text-only custom or optional module using project knowledge first."""
    project = await get_owned_project(db, user_id, project_id, with_modules=True)
    if preset == "financial-planning":
        clean_title = "Financial Planning"
        base_slug = "financial-planning"
        existing_opt = next((m for m in project.modules if m.slug == "financial-planning"), None)
        if existing_opt is not None:
            return existing_opt
    else:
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
    if allow_live_research and preset != "financial-planning" and (len(knowledge) < 2 or prompt_instruction):
        findings = await fetch_wikipedia_research(f"{project.title} {clean_title}", limit=2)

    ai = ai_service or AIService(settings, quota_key=f"user:{user_id}")
    if preset == "financial-planning" and not prompt_instruction.strip():
        from app.services.seed import OPTIONAL_FINANCIAL_PLANNING_TEMPLATE

        initial_md = OPTIONAL_FINANCIAL_PLANNING_TEMPLATE
        initial_note = "Optional module starter (illustrative assumptions)"
    else:
        synthesis = await ai.synthesize_module(
            module_title=clean_title,
            module_slug=slug,
            project_title=project.title,
            project_one_liner=project.one_liner,
            project_knowledge=knowledge,
            custom_instruction=prompt_instruction,
            research_findings=findings,
        )
        initial_md = synthesis.content_markdown
        initial_note = synthesis.summary_note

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
            content_markdown=initial_md,
            generation_note=initial_note,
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


# ---------------------------------------------------------------------------
# Safe Structured Workspace View Builders (plain text / no raw HTML)
# ---------------------------------------------------------------------------

STAGE_DEFINITION: list[tuple[str, str, tuple[str, ...]]] = [
    ("discover", "Discover", ("idea-customer", "market-competitors")),
    ("validate", "Validate", ("business-model", "validation-interviews")),
    ("build", "Build & Launch", ("mvp-tech-stack", "execution-roadmap", "launch-plan")),
]

CORE_WORKFLOW_META: list[tuple[str, str, str]] = [
    ("01", "idea-customer", "Idea & Customer"),
    ("02", "market-competitors", "Market & Competitors"),
    ("03", "business-model", "Business Model"),
    ("04", "validation-interviews", "Validation & Interviews"),
    ("05", "mvp-tech-stack", "MVP & Tech Stack"),
    ("06", "execution-roadmap", "Execution Roadmap"),
    ("07", "launch-plan", "Launch Plan"),
]

# Explicit compatibility mapping preserving all 14-module production data without destructive DB migration
CANONICAL_COMPAT_GROUPS: dict[str, tuple[str, ...]] = {
    "idea-customer": ("idea-customer", "startup-idea", "problem-target-customer"),
    "market-competitors": ("market-competitors", "market-analysis", "competitor-analysis"),
    "business-model": ("business-model", "business-model-canvas"),
    "validation-interviews": ("validation-interviews", "idea-validation", "customer-interviews"),
    "mvp-tech-stack": ("mvp-tech-stack", "mvp-scope", "technology-stack"),
    "execution-roadmap": ("execution-roadmap",),
    "launch-plan": ("launch-plan", "marketing-launch-plan"),
}

LEGACY_TO_CANONICAL_SLUG: dict[str, str] = {
    legacy_slug: canonical_slug
    for canonical_slug, group in CANONICAL_COMPAT_GROUPS.items()
    for legacy_slug in group
}

LEGACY_ARCHIVE_SLUGS: tuple[str, ...] = ("startup-blueprint", "chatbot")
OPTIONAL_PRESET_SLUGS: tuple[str, ...] = ("financial-planning",)
OPTIONAL_PRESET_META: dict[str, dict[str, str]] = {
    "financial-planning": {
        "title": "Financial Planning",
        "description": "Add an illustrative pilot budget, hosting cost breakdown, and unit assumption calculator.",
    }
}

MODULE_SUBTITLES: dict[str, str] = {
    "idea-customer": "Define the core premise, pain points, target user, and key assumptions to test.",
    "market-competitors": "Analyze reachable market assumptions and compare alternatives in one matrix.",
    "business-model": "Map how you build, core value proposition, customer channels, and economics.",
    "validation-interviews": "Track experiments, keep a past-behavior script ready, and log anonymized notes.",
    "mvp-tech-stack": "Separate build-now pilot scope from later features alongside lean stack choices.",
    "execution-roadmap": "Inspect dependency-aware milestones across interactive vertical graph and timeline views.",
    "launch-plan": "Three-phase pilot rollout, acquisition channels, and launch readiness checklist.",
    "financial-planning": "Optional illustrative pilot budget, funding hypothesis, and unverified cost unknowns.",
    "startup-idea": "Legacy module (01 Idea & Customer) — preserved with full history.",
    "problem-target-customer": "Legacy module (01 Idea & Customer) — preserved with full history.",
    "business-model-canvas": "Legacy module (03 Business Model) — preserved with full history.",
    "market-analysis": "Legacy module (02 Market & Competitors) — preserved with full history.",
    "competitor-analysis": "Legacy module (02 Market & Competitors) — preserved with full history.",
    "idea-validation": "Legacy module (04 Validation & Interviews) — preserved with full history.",
    "customer-interviews": "Legacy module (04 Validation & Interviews) — preserved with full history.",
    "technology-stack": "Legacy module (05 MVP & Tech Stack) — preserved with full history.",
    "mvp-scope": "Legacy module (05 MVP & Tech Stack) — preserved with full history.",
    "marketing-launch-plan": "Legacy module (07 Launch Plan) — preserved with full history.",
    "startup-blueprint": "Archived legacy module — live Blueprint is now derived from all active modules.",
    "chatbot": "Archived legacy module — Ask AI drawer now handles contextual guidance.",
}

ANONYMIZATION_GUIDANCE = (
    "Do not enter classmates' or interviewees' real names, emails, phone numbers, or student IDs—"
    "use anonymized labels like Student #1 or Commuter A."
)


def _clean_md_inline(text: str, *, max_length: int = 320) -> str:
    """Convert a line of Markdown into safe stripped plain text without leaking ** or mid-word cuts."""
    return strip_markdown_plain(text, max_length=max_length)


def _active_version_for(mod: ProjectModule) -> ModuleVersion | None:
    if not mod.versions:
        return None
    for ver in mod.versions:
        if ver.version_number == mod.current_version_number:
            return ver
    return mod.versions[-1]


def compute_project_core_progress(project: Project) -> dict[str, Any]:
    """Compute core 7-module progress consistently for both new 7-module and legacy 14-module projects."""
    by_slug = {m.slug: m for m in project.modules}
    has_new_canonical = any(
        slug in by_slug for _num, slug, _title in CORE_WORKFLOW_META if slug != "execution-roadmap"
    )
    is_legacy = (not has_new_canonical) and (
        "startup-idea" in by_slug or "business-model-canvas" in by_slug
    )
    completed = 0
    for _num, canonical_slug, _title in CORE_WORKFLOW_META:
        candidates = CANONICAL_COMPAT_GROUPS.get(canonical_slug, (canonical_slug,))
        slot_populated = False
        for cslug in candidates:
            mod = by_slug.get(cslug)
            if mod is not None:
                ver = _active_version_for(mod)
                if not _is_placeholder_content(ver.content_markdown if ver else ""):
                    slot_populated = True
                    break
        if slot_populated:
            completed += 1
    total = len(CORE_WORKFLOW_META)
    return {
        "completed": completed,
        "total": total,
        "percent": int(round((completed / total) * 100)) if total else 0,
        "is_legacy": is_legacy,
    }


def resolve_project_module(
    project: Project,
    requested_slug: str,
) -> tuple[str, ProjectModule | None, list[ProjectModule], str | None]:
    """Resolve view_mode, active stored module, paired legacy modules, and canonical slot slug."""
    clean_req = (requested_slug or "").strip().lower()
    if clean_req == "blueprint":
        return "blueprint", None, [], None
    if clean_req == "full-document":
        return "full-document", None, [], None

    by_slug = {m.slug: m for m in project.modules}
    direct = by_slug.get(clean_req)
    if direct is not None:
        canonical = LEGACY_TO_CANONICAL_SLUG.get(direct.slug)
        paired = [
            by_slug[s]
            for s in CANONICAL_COMPAT_GROUPS.get(canonical or "", ())
            if s in by_slug and s != direct.slug
        ]
        return "module", direct, paired, canonical

    # Compatibility forward/reverse mapping
    canonical = clean_req if clean_req in CANONICAL_COMPAT_GROUPS else LEGACY_TO_CANONICAL_SLUG.get(clean_req)
    if canonical:
        for candidate in CANONICAL_COMPAT_GROUPS[canonical]:
            mod = by_slug.get(candidate)
            if mod is not None:
                paired = [
                    by_slug[s]
                    for s in CANONICAL_COMPAT_GROUPS[canonical]
                    if s in by_slug and s != mod.slug
                ]
                return "module", mod, paired, canonical

    # Default landing module when workspace opens without ?module=
    for _num, canonical_slug, _title in CORE_WORKFLOW_META:
        for candidate in CANONICAL_COMPAT_GROUPS[canonical_slug]:
            mod = by_slug.get(candidate)
            if mod is not None:
                paired = [
                    by_slug[s]
                    for s in CANONICAL_COMPAT_GROUPS[canonical_slug]
                    if s in by_slug and s != mod.slug
                ]
                return "module", mod, paired, canonical_slug

    fallback_mod = project.modules[0] if project.modules else None
    return "module", fallback_mod, [], None


def _is_placeholder_content(content: str) -> bool:
    if not content or not content.strip():
        return True
    lower = content.lower()
    return "not generated yet for" in lower and "use **regenerate**" in lower


def _parse_markdown_blocks(markdown_text: str) -> dict[str, Any]:
    """Safely extract headings, bullets, key-values, checklists, paragraphs, and GFM tables."""
    sections: dict[str, list[str]] = {}
    section_order: list[str] = []
    kv_items: list[dict[str, str]] = []
    bullets: list[str] = []
    numbered: list[str] = []
    checklists: list[dict[str, Any]] = []
    paragraphs: list[str] = []
    tables: list[dict[str, Any]] = []

    current_heading = "Overview"
    lines = markdown_text.splitlines()
    idx = 0
    while idx < len(lines):
        raw = lines[idx].strip()
        if not raw:
            idx += 1
            continue

        # Pipe table detection
        if raw.startswith("|") and idx + 1 < len(lines) and re.match(r"^\|[\s:|-]+\|?$", lines[idx + 1].strip()):
            headers = [_clean_md_inline(c, max_length=80) for c in raw.strip("|").split("|")]
            idx += 2
            rows: list[list[str]] = []
            while idx < len(lines) and lines[idx].strip().startswith("|"):
                cells = [_clean_md_inline(c, max_length=180) for c in lines[idx].strip().strip("|").split("|")]
                while len(cells) < len(headers):
                    cells.append("")
                rows.append(cells[: len(headers)])
                idx += 1
            if headers:
                tables.append({"headers": headers, "rows": rows})
            continue

        # Headings
        heading_match = re.match(r"^#{1,4}\s+(.+)$", raw)
        if heading_match:
            current_heading = _clean_md_inline(heading_match.group(1), max_length=100) or "Section"
            if current_heading not in sections:
                sections[current_heading] = []
                section_order.append(current_heading)
            idx += 1
            continue

        # Checklists (- [x] or - [ ])
        chk_match = re.match(r"^[-*•]\s+\[([ xX])\]\s+(.+)$", raw)
        if chk_match:
            checked = chk_match.group(1).lower() == "x"
            text = _clean_md_inline(chk_match.group(2), max_length=240)
            if text:
                checklists.append({"done": checked, "text": text, "section": current_heading})
                bullets.append(text)
                sections.setdefault(current_heading, []).append(text)
            idx += 1
            continue

        # Key-value items (- **Label:** Value or **Label:** Value)
        kv_match = re.match(r"^(?:[-*•]|\d+\.)?\s*\*\*([^*:]+):?\*\*:?\s*(.+)$", raw)
        if kv_match:
            label = _clean_md_inline(kv_match.group(1).rstrip(":"), max_length=80)
            value = _clean_md_inline(kv_match.group(2), max_length=300)
            if label and value:
                kv_items.append({"label": label, "value": value, "section": current_heading})
                bullets.append(f"{label}: {value}")
                sections.setdefault(current_heading, []).append(f"{label}: {value}")
                idx += 1
                continue

        # Numbered items
        num_match = re.match(r"^\d+[.)]\s+(.+)$", raw)
        if num_match:
            text = _clean_md_inline(num_match.group(1), max_length=280)
            if text:
                numbered.append(text)
                sections.setdefault(current_heading, []).append(text)
            idx += 1
            continue

        # Plain bullets
        bul_match = re.match(r"^[-*•]\s+(.+)$", raw)
        if bul_match:
            text = _clean_md_inline(bul_match.group(1), max_length=280)
            if text:
                bullets.append(text)
                sections.setdefault(current_heading, []).append(text)
            idx += 1
            continue

        # Plain paragraph
        if not raw.startswith("---"):
            para = _clean_md_inline(raw, max_length=500)
            if para:
                paragraphs.append(para)
                sections.setdefault(current_heading, []).append(para)
        idx += 1

    return {
        "sections": sections,
        "section_order": section_order,
        "kv_items": kv_items,
        "bullets": bullets,
        "numbered": numbered,
        "checklists": checklists,
        "paragraphs": paragraphs,
        "tables": tables,
    }


def _find_first_module(project: Project, slug: str) -> tuple[ProjectModule | None, str]:
    mod = next((m for m in project.modules if m.slug == slug), None)
    if mod is None:
        return None, ""
    ver = _active_version_for(mod)
    return mod, ver.content_markdown if ver else ""


def _has_interview_findings(interviews_md: str) -> list[dict[str, str]]:
    """Return recorded interview finding rows if logged under Findings / Log / Notes sections."""
    if not interviews_md or _is_placeholder_content(interviews_md):
        return []
    parsed = _parse_markdown_blocks(interviews_md)
    findings: list[dict[str, str]] = []
    for sec_name, lines in parsed["sections"].items():
        lower = sec_name.lower()
        if any(k in lower for k in ("finding", "log", "notes", "interviewee", "insight", "takeaway")):
            for line in lines:
                if "no interviews recorded" in line.lower():
                    continue
                findings.append({"section": sec_name, "summary": line})
    return findings


def _find_interview_module_and_md(project: Project) -> tuple[ProjectModule | None, str]:
    mod, md = _find_first_module(project, "validation-interviews")
    if mod is not None:
        return mod, md
    return _find_first_module(project, "customer-interviews")


def _classify_module_state(
    project: Project,
    mod: ProjectModule,
    displayed_ver: ModuleVersion | None,
) -> dict[str, Any]:
    content = displayed_ver.content_markdown if displayed_ver else ""
    is_placeholder = _is_placeholder_content(content)
    note = (displayed_ver.generation_note if displayed_ver else "") or ""
    is_manual = note == "Manual edit"
    _, interviews_md = _find_interview_module_and_md(project)
    interview_findings = _has_interview_findings(interviews_md)

    has_numbers = bool(re.search(r"(\$|₹|€|£|%|~\d|\b\d{2,}\b)", content))
    if is_placeholder:
        draft_label = "Not generated yet"
        draft_tone = "neutral"
    elif is_manual:
        draft_label = "Founder manual edit"
        draft_tone = "mint"
    elif note:
        draft_label = sanitize_plain_text(note, max_length=60)
        draft_tone = "mint"
    else:
        draft_label = "Initial draft"
        draft_tone = "neutral"

    if interview_findings:
        evidence_label = f"{len(interview_findings)} logged interview note(s)"
        evidence_tone = "mint"
    else:
        evidence_label = "Unvalidated • No interview findings yet"
        evidence_tone = "amber"

    return {
        "is_placeholder": is_placeholder,
        "is_manual": is_manual,
        "draft_label": draft_label,
        "draft_tone": draft_tone,
        "evidence_label": evidence_label,
        "evidence_tone": evidence_tone,
        "has_unverified_numbers": has_numbers and not bool(mod.source_links_json),
        "interview_findings_count": len(interview_findings),
        "stale_reason": (
            "Foundational context was updated. Review this module and click Regenerate manually if needed."
            if mod.is_outdated
            else ""
        ),
        "anonymization_advice": ANONYMIZATION_GUIDANCE,
    }


def compute_version_diff(
    versions: list[ModuleVersion],
    ver_a_num: int | None = None,
    ver_b_num: int | None = None,
) -> dict[str, Any] | None:
    """Compute safe line-by-line diff between two stored versions of a module."""
    if len(versions) < 2:
        return None
    by_num = {v.version_number: v for v in versions}
    sorted_nums = sorted(by_num.keys())
    num_a = ver_a_num if ver_a_num in by_num else sorted_nums[-2]
    num_b = ver_b_num if ver_b_num in by_num else sorted_nums[-1]
    if num_a == num_b and len(sorted_nums) >= 2:
        num_a = sorted_nums[0]
        num_b = sorted_nums[-1]

    va = by_num[num_a]
    vb = by_num[num_b]
    diff_lines = list(
        difflib.ndiff(
            va.content_markdown.splitlines(),
            vb.content_markdown.splitlines(),
        )
    )
    rendered_lines: list[dict[str, str]] = []
    added = 0
    removed = 0
    for line in diff_lines:
        if line.startswith("? "):
            continue
        if line.startswith("+ "):
            added += 1
            rendered_lines.append({"kind": "add", "prefix": "+", "text": line[2:]})
        elif line.startswith("- "):
            removed += 1
            rendered_lines.append({"kind": "remove", "prefix": "−", "text": line[2:]})
        elif line.startswith("  "):
            rendered_lines.append({"kind": "context", "prefix": " ", "text": line[2:]})

    return {
        "ver_a": num_a,
        "ver_b": num_b,
        "ver_a_date": va.created_at.strftime("%Y-%m-%d %H:%M UTC"),
        "ver_b_date": vb.created_at.strftime("%Y-%m-%d %H:%M UTC"),
        "added_count": added,
        "removed_count": removed,
        "lines": rendered_lines[:220],
        "has_changes": added > 0 or removed > 0,
    }


def _extract_pilot_budget_rows(content_markdown: str, parsed: dict[str, Any]) -> dict[str, Any]:
    """Parse pilot cost items & compute total numeric cost from explicit markdown figures."""
    rows: list[dict[str, Any]] = []
    for table in parsed["tables"]:
        for r in table["rows"]:
            if len(r) >= 2:
                rows.append(
                    {
                        "item": r[0],
                        "assumption": r[1] if len(r) > 1 else "",
                        "cost_display": r[2] if len(r) > 2 else "—",
                        "notes": r[3] if len(r) > 3 else "",
                    }
                )
    if not rows:
        for kv in parsed["kv_items"]:
            rows.append(
                {
                    "item": kv["label"],
                    "assumption": "From module notes",
                    "cost_display": kv["value"],
                    "notes": "",
                }
            )

    currency = "$"
    if "₹" in content_markdown or "inr" in content_markdown.lower():
        currency = "₹"

    total_numeric = 0.0
    parsed_numeric_count = 0
    for row in rows:
        cost_text = row["cost_display"]
        match = re.search(r"(?:[$₹]|usd|inr)?\s*([0-9]+(?:\.[0-9]+)?)", cost_text.replace(",", ""), re.I)
        if match and "revenue" not in row["item"].lower() and "milestone" not in row["item"].lower():
            val = float(match.group(1))
            total_numeric += val
            parsed_numeric_count += 1

    return {
        "rows": rows,
        "currency": currency,
        "computed_total": f"{currency}{int(total_numeric) if total_numeric.is_integer() else round(total_numeric, 2)}",
        "parsed_numeric_count": parsed_numeric_count,
    }


def _extract_bmc_zones(parsed: dict[str, Any], is_placeholder: bool) -> dict[str, Any]:
    canvas_order = [
        ("Key Partners", ("partner",)),
        ("Key Activities", ("activit",)),
        ("Key Resources", ("resource",)),
        ("Value Propositions", ("value prop", "value")),
        ("Customer Relationships", ("relationship",)),
        ("Channels", ("channel",)),
        ("Customer Segments", ("segment", "customer")),
        ("Cost Structure", ("cost", "burn", "expense")),
        ("Revenue Streams", ("revenue", "pricing", "monetiz")),
    ]
    blocks: dict[str, list[str]] = {name: [] for name, _ in canvas_order}
    other_notes: list[str] = []
    items_to_route = [f"{k['label']}: {k['value']}" for k in parsed["kv_items"]] + [
        b for b in parsed["bullets"] if not any(b.startswith(k["label"] + ":") for k in parsed["kv_items"])
    ]
    for sec, lines in parsed["sections"].items():
        for name, hints in canvas_order:
            if any(h in sec.lower() for h in hints):
                blocks[name].extend(lines[:4])
                break
    for item in items_to_route:
        if is_placeholder:
            continue
        low = item.lower()
        placed = False
        for name, hints in canvas_order:
            if any(h in low for h in hints):
                if item not in blocks[name]:
                    blocks[name].append(item)
                placed = True
                break
        if not placed and len(other_notes) < 4:
            other_notes.append(item)
    populated_count = sum(1 for v in blocks.values() if v)
    health_pct = round((populated_count / 9) * 100) if blocks else 0
    cost_lines = blocks.get("Cost Structure", [])
    est_pilot_cost = "Free-tier target ($0 host)"
    if cost_lines:
        est_pilot_cost = smart_truncate(cost_lines[0], 56)
    rev_lines = blocks.get("Revenue Streams", [])
    riskiest_block = "Revenue Streams (unverified)" if (not rev_lines or any("pre-revenue" in x.lower() or "hypothesis" in x.lower() or "$0" in x for x in rev_lines)) else "Customer Acquisition"
    return {
        "canvas_blocks": blocks,
        "other_notes": other_notes,
        "populated_count": populated_count,
        "health_pct": health_pct,
        "est_pilot_cost": est_pilot_cost,
        "riskiest_block": riskiest_block,
    }


def _extract_experiments_list(parsed: dict[str, Any], is_placeholder: bool) -> list[dict[str, str]]:
    kv_map = {k["label"].lower(): k["value"] for k in parsed["kv_items"]}
    experiments: list[dict[str, str]] = []
    if parsed["tables"]:
        for idx_r, r in enumerate(parsed["tables"][0]["rows"], start=1):
            experiments.append(
                {
                    "id": f"E{idx_r}",
                    "hypothesis": r[0],
                    "method": r[1] if len(r) > 1 else "Focused test",
                    "criterion": r[2] if len(r) > 2 else "Define pass threshold",
                    "result": r[3] if len(r) > 3 else "Not tested",
                    "decision": r[4] if len(r) > 4 else "Pending",
                }
            )
    elif not is_placeholder:
        hyp = kv_map.get("hypothesis") or kv_map.get("primary assumption to test") or (parsed["bullets"][0] if parsed["bullets"] else "")
        test_method = kv_map.get("test") or kv_map.get("experiment") or "Interview 10–15 target users"
        crit = kv_map.get("success criterion") or kv_map.get("criterion") or "Document explicit pass/fail criteria in Markdown"
        res_text = kv_map.get("result") or "Not tested"
        if hyp:
            experiments.append(
                {
                    "id": "E1",
                    "hypothesis": hyp,
                    "method": test_method,
                    "criterion": crit,
                    "result": res_text,
                    "decision": "Pending evidence",
                }
            )
    return experiments


def _extract_interviews_parts(parsed: dict[str, Any], is_placeholder: bool) -> tuple[list[str], list[dict[str, str]]]:
    script_questions: list[str] = []
    interview_logs: list[dict[str, str]] = []
    for sec_name, lines in parsed["sections"].items():
        low = sec_name.lower()
        if any(k in low for k in ("finding", "log", "notes", "insight")):
            for line in lines:
                if "no interviews recorded" not in line.lower():
                    interview_logs.append({"section": sec_name, "summary": line})
        elif "experiment" not in low:
            for line in lines:
                if not is_placeholder and len(script_questions) < 10 and "target sample" not in line.lower():
                    script_questions.append(line)
    if not script_questions and not is_placeholder:
        script_questions = (parsed["numbered"] or parsed["bullets"])[:10]
    return script_questions, interview_logs


def _extract_roadmap_milestones(parsed: dict[str, Any], is_placeholder: bool) -> list[dict[str, Any]]:
    milestones: list[dict[str, Any]] = []
    if is_placeholder:
        return milestones
    raw_items: list[tuple[str, bool]] = [(c["text"], bool(c["done"])) for c in parsed["checklists"]]
    if not raw_items:
        raw_items = [(f"{kv['label']}: {kv['value']}", "done" in kv["value"].lower()) for kv in parsed["kv_items"]]
    if not raw_items:
        raw_items = [(line, False) for line in parsed["bullets"] + parsed["numbered"]]

    for idx_m, (raw_text, is_done) in enumerate(raw_items[:8], start=1):
        parts = [p.strip() for p in raw_text.split("|")]
        head_title = parts[0]
        owner = "Founder"
        target = f"Week {idx_m}"
        priority = "High" if idx_m in {1, 2} else "Medium"
        depends_on = "None" if idx_m == 1 else f"Step {idx_m - 1}"
        branches: list[str] = []
        for extra in parts[1:]:
            if ":" in extra:
                ek, ev = extra.split(":", 1)
                ek_low = ek.strip().lower()
                if "owner" in ek_low:
                    owner = ev.strip()
                elif "target" in ek_low or "week" in ek_low:
                    target = ev.strip()
                elif "priority" in ek_low:
                    priority = ev.strip()
                elif "depend" in ek_low:
                    depends_on = ev.strip()
                elif "branch" in ek_low or "sub" in ek_low:
                    branches = [b.strip() for b in ev.split(",") if b.strip()][:4]
        status = "Completed" if is_done else ("In Progress" if idx_m == 1 else "Planned")
        title_clean = smart_truncate(head_title.split(":", 1)[0] if ":" in head_title else head_title, 70)
        summary_clean = head_title.split(":", 1)[1].strip() if ":" in head_title else head_title
        if not branches and summary_clean:
            clauses = [c.strip(" .") for c in re.split(r",| and ", summary_clean) if len(c.strip()) > 3]
            branches = [smart_truncate(c, 34) for c in clauses[:2]]
        milestones.append(
            {
                "step": idx_m,
                "title": title_clean,
                "summary": summary_clean,
                "owner": owner,
                "target": target,
                "priority": priority,
                "depends_on": depends_on,
                "status": status,
                "done": bool(is_done),
                "branches": branches,
                "criteria": branches or ([summary_clean] if summary_clean else []),
            }
        )
    return milestones


def _extract_mvp_and_stack(
    project: Project,
    parsed: dict[str, Any],
    is_placeholder: bool,
) -> dict[str, Any]:
    build_now: list[str] = []
    later: list[str] = []
    out_of_scope: list[str] = []
    for sec, lines in parsed["sections"].items():
        low = sec.lower()
        if any(k in low for k in ("out of scope", "won't", "exclude", "not in")):
            out_of_scope.extend(lines)
        elif any(k in low for k in ("later", "next", "phase 2", "backlog")):
            later.extend(lines)
        elif (
            any(k in low for k in ("build now", "scope", "mvp"))
            and "tech" not in low
            and not is_placeholder
        ):
            build_now.extend(lines)
    if not build_now and not is_placeholder and parsed["bullets"]:
        build_now = [b for b in parsed["bullets"] if "goal" not in b.lower()][:4]

    stack_rows: list[dict[str, str]] = []
    if parsed["tables"]:
        for r in parsed["tables"][0]["rows"]:
            stack_rows.append(
                {
                    "layer": r[0],
                    "choice": r[1] if len(r) > 1 else "—",
                    "reason": r[2] if len(r) > 2 else "",
                }
            )
    elif not is_placeholder:
        for kv in parsed["kv_items"]:
            if any(k in kv["label"].lower() for k in ("frontend", "backend", "database", "hosting", "availability", "stack")):
                stack_rows.append(
                    {
                        "layer": kv["label"],
                        "choice": kv["value"].split(",", 1)[0].strip(),
                        "reason": kv["value"],
                    }
                )
    kv_low = {r["layer"].lower(): r["choice"] for r in stack_rows}
    return {
        "build_now": build_now[:6],
        "later": later[:6],
        "out_of_scope": out_of_scope[:6],
        "pilot_goal": next(
            (k["value"] for k in parsed["kv_items"] if "goal" in k["label"].lower()),
            project.one_liner or "Validate core workflow before adding scope.",
        ),
        "stack_rows": stack_rows,
        "frontend_node": kv_low.get("frontend", "Web templates / UI"),
        "backend_node": kv_low.get("backend", kv_low.get("api", "Python FastAPI")),
        "database_node": kv_low.get("database", kv_low.get("hosting", "PostgreSQL / Free tier")),
        "skipped_node": out_of_scope[0] if out_of_scope else "Physical hardware skipped",
    }


def _extract_launch_plan(project: Project, parsed: dict[str, Any], is_placeholder: bool) -> dict[str, Any]:
    phases: list[dict[str, str]] = []
    for sec_name, lines in parsed["sections"].items():
        if "phase" in sec_name.lower() or re.match(r"^\d+\.\s*phase", sec_name.lower()):
            phases.append(
                {
                    "title": sec_name,
                    "summary": lines[0] if lines else "Define pilot launch window.",
                    "status": "Active" if len(phases) == 0 else "Scheduled",
                }
            )
    channels: list[dict[str, str]] = []
    if parsed["tables"]:
        for r in parsed["tables"][0]["rows"]:
            channels.append(
                {
                    "channel": r[0],
                    "action": r[1] if len(r) > 1 else "—",
                    "metric": r[2] if len(r) > 2 else "Track response rate",
                }
            )
    elif not is_placeholder:
        for kv in parsed["kv_items"]:
            if "message" not in kv["label"].lower():
                channels.append({"channel": kv["label"], "action": kv["value"], "metric": "Pilot learning"})

    checklist = [{"text": c["text"], "done": bool(c["done"])} for c in parsed["checklists"]]
    if not checklist and not is_placeholder:
        for b in parsed["sections"].get("Launch Checklist", []):
            checklist.append({"text": b, "done": False})
    launch_msg = next(
        (k["value"] for k in parsed["kv_items"] if "message" in k["label"].lower()),
        project.one_liner or "Clear single-sentence value proposition for pilot users.",
    )
    done_count = sum(1 for item in checklist if item["done"])
    return {
        "phases": phases[:3],
        "channels": channels[:6],
        "checklist": checklist[:10],
        "checklist_done": done_count,
        "checklist_total": len(checklist[:10]),
        "launch_message": launch_msg,
    }


def _extract_market_and_competitors(
    project: Project,
    content: str,
    parsed: dict[str, Any],
    is_placeholder: bool,
) -> dict[str, Any]:
    kv_low = {k["label"].lower(): k["value"] for k in parsed["kv_items"]}
    tam_text = next((v for k, v in kv_low.items() if k.startswith("tam")), "Estimate broad total addressable pool (illustrative).")
    sam_text = next((v for k, v in kv_low.items() if k.startswith("sam")), "Narrow to regional/campus segment (illustrative).")
    som_text = next((v for k, v in kv_low.items() if k.startswith("som")), "Focused single-pilot user target (0 paying).")

    nums = re.findall(r"(\d[\d,]{1,8})\s*(users|students|teams|campuses|customers|%)", content, re.I)
    pool_default = nums[0][0].replace(",", "") if nums else ""
    pct_match = re.search(r"(\d{1,3})\s*%", content)
    pct_default = pct_match.group(1) if pct_match else ""

    comp_headers: list[str] = []
    comp_rows: list[dict[str, Any]] = []
    segments_table: dict[str, Any] | None = None
    is_column_matrix = False
    featured_col_idx = -1
    for tbl in parsed["tables"]:
        first_header = tbl["headers"][0].lower() if tbl["headers"] else ""
        if "criteria" in first_header or "alternative" in first_header or "competitor" in first_header:
            comp_headers = tbl["headers"]
            is_column_matrix = "criteria" in first_header
            if is_column_matrix:
                for col_i, h in enumerate(comp_headers):
                    hl = h.lower()
                    if col_i > 0 and (project.title.lower() in hl or "our product" in hl or "seatscout" in hl):
                        featured_col_idx = col_i
                        break
            for r in tbl["rows"]:
                comp_rows.append(
                    {
                        "name": r[0],
                        "cells": r[1:],
                        "strength": r[1] if len(r) > 1 else "—",
                        "gap": r[2] if len(r) > 2 else "To verify",
                        "is_proposal": project.title.lower() in r[0].lower(),
                    }
                )
        elif segments_table is None:
            segments_table = tbl

    if not comp_rows and not is_placeholder:
        for kv in parsed["kv_items"]:
            if not any(kv["label"].lower().startswith(p) for p in ("tam", "sam", "som", "different", "target pool", "reach")):
                comp_rows.append(
                    {
                        "name": kv["label"],
                        "cells": [kv["value"]],
                        "strength": "Existing workaround / option",
                        "gap": kv["value"],
                        "is_proposal": False,
                    }
                )

    diff_hyp = next(
        (kv["value"] for kv in parsed["kv_items"] if any(w in kv["label"].lower() for w in ("different", "positioning", "hypothesis", "edge"))),
        "",
    )
    if not diff_hyp and parsed["paragraphs"]:
        diff_hyp = parsed["paragraphs"][-1]

    research_items = list(parsed["sections"].get("Research Needed", []))
    return {
        "tam_text": tam_text,
        "sam_text": sam_text,
        "som_text": som_text,
        "pool_default": pool_default,
        "pct_default": pct_default,
        "segments_table": segments_table,
        "research_items": research_items[:4],
        "comp_headers": comp_headers,
        "competitor_rows": comp_rows,
        "is_column_matrix": is_column_matrix,
        "featured_col_idx": featured_col_idx,
        "differentiation_hypothesis": diff_hyp,
    }


def build_module_structured_view(
    project: Project,
    mod: ProjectModule,
    displayed_ver: ModuleVersion | None,
    linked_threads: list[ChatThread],
) -> dict[str, Any]:
    """Build safe structured view data tailored to the 7 core workflow modules, optional Financial Planning, custom, and legacy modules."""
    content = displayed_ver.content_markdown if displayed_ver else ""
    is_placeholder = _is_placeholder_content(content)
    parsed = _parse_markdown_blocks(content)
    assumptions = extract_assumptions_from_text(content, limit=6)
    subtitle = MODULE_SUBTITLES.get(
        mod.slug,
        "Text-only custom module grounded in your project knowledge and editable Markdown.",
    )
    chunks = [
        {
            "label": c.source_label,
            "is_untrusted": c.is_untrusted_external,
            "text": _clean_md_inline(c.content_text, max_length=240),
        }
        for c in (project.knowledge_chunks or [])[:8]
    ]

    effective_treatment = "financial-planning" if mod.slug == "financial-planning" else ("custom" if mod.is_custom else mod.slug)
    base: dict[str, Any] = {
        "treatment": effective_treatment,
        "subtitle": subtitle,
        "is_placeholder": is_placeholder,
        "parsed": parsed,
        "assumptions": assumptions,
        "knowledge_chunks": chunks,
    }

    if effective_treatment == "custom":
        return base

    if mod.slug == "idea-customer":
        _, interviews_md = _find_interview_module_and_md(project)
        findings = _has_interview_findings(interviews_md)
        kv_map = {k["label"].lower(): k["value"] for k in parsed["kv_items"]}
        told_items = [
            f"{kv['label']}: {kv['value']}" for kv in parsed["kv_items"]
        ] or parsed["bullets"][:4] or parsed["paragraphs"][:3]
        if not told_items and project.one_liner:
            told_items = [project.one_liner]
        direction_title = (
            smart_truncate(parsed["paragraphs"][0], 120)
            if parsed["paragraphs"]
            else (project.one_liner or "Refine your core product focus in discovery chat.")
        )
        direction_body = (
            parsed["paragraphs"][1]
            if len(parsed["paragraphs"]) > 1
            else (
                _clean_md_inline(project.summary, max_length=280)
                if project.summary
                else "Keep scope lean and test user demand before writing extra features."
            )
        )
        customer_title = (
            kv_map.get("primary customer")
            or kv_map.get("target customer")
            or ("Regular library students" if project.is_seed else "Primary target user")
        )
        pain_text = kv_map.get("core need") or kv_map.get("core pain") or kv_map.get("problem") or "Clarify the core user friction in Markdown."
        workaround = kv_map.get("current workarounds") or kv_map.get("current workaround") or "Manual workarounds (verify via interviews)"
        base.update(
            {
                "what_you_told_us": [] if is_placeholder else told_items[:4],
                "suggested_direction_title": "" if is_placeholder else direction_title,
                "suggested_direction_body": "" if is_placeholder else direction_body,
                "still_unanswered": assumptions[:3],
                "primary_thread_id": linked_threads[0].id if linked_threads else "",
                "customer_title": "Not defined yet" if is_placeholder else customer_title,
                "customer_summary": parsed["paragraphs"][0] if parsed["paragraphs"] else project.one_liner,
                "job_to_be_done": pain_text,
                "workaround": workaround,
                "kv_tags": parsed["kv_items"][:4],
                "findings": findings,
            }
        )
        return base

    if mod.slug == "market-competitors":
        base.update(_extract_market_and_competitors(project, content, parsed, is_placeholder))
        return base

    if mod.slug == "business-model":
        base.update(_extract_bmc_zones(parsed, is_placeholder))
        return base

    if mod.slug == "validation-interviews":
        experiments = _extract_experiments_list(parsed, is_placeholder)
        script_questions, interview_logs = _extract_interviews_parts(parsed, is_placeholder)
        base.update(
            {
                "experiments": experiments,
                "spotlight": experiments[0] if experiments else None,
                "script_questions": script_questions,
                "findings": interview_logs,
            }
        )
        return base

    if mod.slug == "mvp-tech-stack":
        base.update(_extract_mvp_and_stack(project, parsed, is_placeholder))
        return base

    if mod.slug == "launch-plan":
        base.update(_extract_launch_plan(project, parsed, is_placeholder))
        return base

    # Legacy 14-module compatibility treatments + shared execution-roadmap & financial-planning
    if mod.slug == "startup-idea":
        told_items = [
            f"{kv['label']}: {kv['value']}" for kv in parsed["kv_items"]
        ] or parsed["bullets"][:4] or parsed["paragraphs"][:3]
        if not told_items and project.one_liner:
            told_items = [project.one_liner]
        direction_title = (
            smart_truncate(parsed["paragraphs"][0], 120)
            if parsed["paragraphs"]
            else (project.one_liner or "Refine your core product focus in discovery chat.")
        )
        direction_body = (
            parsed["paragraphs"][1]
            if len(parsed["paragraphs"]) > 1
            else (
                _clean_md_inline(project.summary, max_length=280)
                if project.summary
                else "Keep scope lean and test user demand before writing extra features."
            )
        )
        base.update(
            {
                "what_you_told_us": [] if is_placeholder else told_items[:4],
                "suggested_direction_title": "" if is_placeholder else direction_title,
                "suggested_direction_body": "" if is_placeholder else direction_body,
                "still_unanswered": assumptions[:4],
                "primary_thread_id": linked_threads[0].id if linked_threads else "",
            }
        )
        return base

    if mod.slug == "problem-target-customer":
        _, interviews_md = _find_interview_module_and_md(project)
        findings = _has_interview_findings(interviews_md)
        kv_map = {k["label"].lower(): k["value"] for k in parsed["kv_items"]}
        customer_title = (
            kv_map.get("primary customer")
            or kv_map.get("target customer")
            or (parsed["kv_items"][0]["value"] if parsed["kv_items"] else "")
        )
        pain_text = kv_map.get("core pain") or kv_map.get("job to be done") or kv_map.get("problem") or ""
        workaround = kv_map.get("current workaround") or kv_map.get("alternatives") or "Manual workaround (verify via interviews)"
        base.update(
            {
                "customer_title": customer_title or ("Not defined yet" if is_placeholder else "Primary target user"),
                "customer_summary": (parsed["paragraphs"][0] if parsed["paragraphs"] else project.one_liner),
                "job_to_be_done": pain_text or "Clarify the specific job to be done in Markdown.",
                "workaround": workaround,
                "kv_tags": parsed["kv_items"][:4],
                "findings": findings,
            }
        )
        return base

    if mod.slug == "business-model-canvas":
        base.update(_extract_bmc_zones(parsed, is_placeholder))
        return base

    if mod.slug == "market-analysis":
        nums = re.findall(r"(\d[\d,]{1,8})\s*(users|students|teams|campuses|customers|%)", content, re.I)
        pool_default = nums[0][0].replace(",", "") if nums else ""
        pct_match = re.search(r"(\d{1,3})\s*%", content)
        pct_default = pct_match.group(1) if pct_match else ""
        base.update(
            {
                "pool_default": pool_default,
                "pct_default": pct_default,
                "segments_table": parsed["tables"][0] if parsed["tables"] else None,
                "research_items": parsed["bullets"][:4],
                "takeaway": parsed["paragraphs"][-1] if parsed["paragraphs"] else "",
            }
        )
        return base

    if mod.slug == "competitor-analysis":
        base.update(_extract_market_and_competitors(project, content, parsed, is_placeholder))
        return base

    if mod.slug == "idea-validation":
        experiments = _extract_experiments_list(parsed, is_placeholder)
        base.update({"experiments": experiments, "spotlight": experiments[0] if experiments else None})
        return base

    if mod.slug == "customer-interviews":
        script_questions, interview_logs = _extract_interviews_parts(parsed, is_placeholder)
        base.update({"script_questions": script_questions, "findings": interview_logs})
        return base

    if mod.slug in {"technology-stack", "mvp-scope"}:
        base.update(_extract_mvp_and_stack(project, parsed, is_placeholder))
        return base

    if mod.slug == "financial-planning":
        budget = _extract_pilot_budget_rows(content, parsed)
        kv_low = {k["label"].lower(): k["value"] for k in parsed["kv_items"]}
        revenue_confirmed = kv_low.get("confirmed revenue", f"{budget['currency']}0 (pre-pilot)")
        funding_hyp = kv_low.get("break-even milestone") or kv_low.get("funding hypothesis") or kv_low.get("revenue model") or "Institution / pilot support after validation"
        base.update(
            {
                "budget": budget,
                "confirmed_revenue": revenue_confirmed,
                "funding_hypothesis": funding_hyp,
                "unknowns": assumptions[:4] or ["Willingness to pay beyond initial campus pilot."],
            }
        )
        return base

    if mod.slug == "marketing-launch-plan":
        base.update(_extract_launch_plan(project, parsed, is_placeholder))
        return base

    if mod.slug == "execution-roadmap":
        base.update({"milestones": _extract_roadmap_milestones(parsed, is_placeholder)})
        return base

    if mod.slug == "startup-blueprint":
        _, interviews_md = _find_interview_module_and_md(project)
        findings = _has_interview_findings(interviews_md)
        outdated_count = sum(1 for m in project.modules if m.is_outdated)
        _, mvp_md = _find_first_module(project, "mvp-scope")
        _, bmc_md = _find_first_module(project, "business-model-canvas")
        _, val_md = _find_first_module(project, "idea-validation")
        mvp_parsed = _parse_markdown_blocks(mvp_md)
        bmc_parsed = _parse_markdown_blocks(bmc_md)
        val_parsed = _parse_markdown_blocks(val_md)
        plan_rows = [
            {"label": "Product", "value": f"{project.title} — {project.one_liner or 'Draft project'}"},
            {"label": "MVP", "value": (mvp_parsed["bullets"][0] if mvp_parsed["bullets"] and not _is_placeholder_content(mvp_md) else "Pending MVP Scope")},
            {"label": "Business Model", "value": (bmc_parsed["bullets"][0] if bmc_parsed["bullets"] and not _is_placeholder_content(bmc_md) else "Pending Business Model")},
            {"label": "Validation Plan", "value": (val_parsed["bullets"][0] if val_parsed["bullets"] and not _is_placeholder_content(val_md) else "Pending Validation")},
            {"label": "Evidence Status", "value": f"{len(findings)} logged interview note(s)" if findings else "Untested (0 interviews logged yet)"},
        ]
        base.update(
            {
                "executive_summary": (parsed["paragraphs"][0] if parsed["paragraphs"] and not is_placeholder else project.summary or project.one_liner),
                "validation_status": "With interviews" if findings else "Untested",
                "outdated_count": outdated_count,
                "plan_rows": plan_rows,
                "toc": ["1. Executive Summary", "2. The Plan at a Glance", "3. Evidence & Next Action", "4. Supporting Modules"],
            }
        )
        return base

    if mod.slug == "chatbot":
        thread_excerpts: list[dict[str, Any]] = []
        for t in linked_threads[:3]:
            msgs = [
                {
                    "role": m.role,
                    "content": _clean_md_inline(m.content, max_length=260),
                    "is_draft_fill": m.is_draft_fill,
                }
                for m in (t.messages or [])[-4:]
            ]
            thread_excerpts.append(
                {
                    "id": t.id,
                    "title": t.title,
                    "stage": t.stage,
                    "facts": t.collected_facts_json or {},
                    "messages": msgs,
                }
            )
        base.update({"thread_excerpts": thread_excerpts})
        return base

    return base


def build_derived_blueprint(
    project: Project,
    module_entries: dict[str, dict[str, Any]],
    core_progress: dict[str, Any],
    interview_findings: list[dict[str, str]],
    next_action: dict[str, Any],
) -> dict[str, Any]:
    """Derive a read-only Executive Blueprint directly from current project modules and facts."""
    plan_rows: list[dict[str, str]] = []
    for num, canonical_slug, label in CORE_WORKFLOW_META:
        candidates = CANONICAL_COMPAT_GROUPS.get(canonical_slug, (canonical_slug,))
        chosen_entry = next((module_entries[s] for s in candidates if s in module_entries), None)
        summary_val = "Pending generation or edit"
        slug_link = canonical_slug
        if chosen_entry is not None:
            mod = chosen_entry["module"]
            slug_link = mod.slug
            ver = chosen_entry["active_version"]
            content = ver.content_markdown if ver else ""
            if not chosen_entry["is_placeholder"]:
                parsed = _parse_markdown_blocks(content)
                summary_val = (
                    (parsed["bullets"][0] if parsed["bullets"] else None)
                    or (parsed["paragraphs"][0] if parsed["paragraphs"] else None)
                    or smart_truncate(_clean_md_inline(content, max_length=180), 160)
                )
        plan_rows.append(
            {
                "num": num,
                "label": label,
                "slug": slug_link,
                "value": _clean_md_inline(summary_val, max_length=200),
            }
        )

    outdated_count = sum(1 for m in project.modules if m.is_outdated)
    return {
        "executive_summary": _clean_md_inline(
            project.summary or project.one_liner or f"Startup blueprint for {project.title}.",
            max_length=500,
        ),
        "core_completed": core_progress["completed"],
        "core_total": core_progress["total"],
        "core_percent": core_progress["percent"],
        "validation_status": (
            f"{len(interview_findings)} logged interview note(s)"
            if interview_findings
            else "Untested (0 interviews logged)"
        ),
        "outdated_count": outdated_count,
        "next_action": next_action,
        "plan_rows": plan_rows,
    }


def build_project_workspace_context(
    project: Project,
    active_module: ProjectModule | None,
    *,
    view_mode: str = "module",
    paired_modules: list[ProjectModule] | None = None,
    canonical_slot: str | None = None,
    linked_threads: list[ChatThread] | None = None,
    recent_threads: list[ChatThread] | None = None,
    compare_a: int | None = None,
    compare_b: int | None = None,
) -> dict[str, Any]:
    """Assemble full structured context for the 7-module workspace with 14-module compatibility."""
    threads = linked_threads or []
    recent = recent_threads or []
    by_slug = {m.slug: m for m in project.modules}
    core_progress = compute_project_core_progress(project)
    slot_num_by_slug = {slug: num for num, slug, _title in CORE_WORKFLOW_META}
    slot_title_by_slug = {slug: title for _num, slug, title in CORE_WORKFLOW_META}

    # Build searchable entries for every stored module (never discarding legacy data)
    module_entries: dict[str, dict[str, Any]] = {}
    for idx, mod in enumerate(project.modules, start=1):
        ver = _active_version_for(mod)
        content = ver.content_markdown if ver else ""
        search_blob = _clean_md_inline(f"{mod.title} {mod.slug} {content}", max_length=1200).lower()
        c_slot = LEGACY_TO_CANONICAL_SLUG.get(mod.slug)
        module_entries[mod.slug] = {
            "module": mod,
            "number": slot_num_by_slug.get(c_slot or "", f"{idx:02d}"),
            "display_title": slot_title_by_slug.get(c_slot or "", mod.title)
            if core_progress["is_legacy"] and c_slot
            else mod.title,
            "active_version": ver,
            "is_placeholder": _is_placeholder_content(content),
            "search_blob": search_blob,
            "canonical_slot": c_slot,
        }

    # 3 core workflow stage groups (Discover, Validate, Build & Launch)
    stage_groups: list[dict[str, Any]] = []
    primary_used_slugs: set[str] = set()
    for stage_key, stage_label, canonical_slugs in STAGE_DEFINITION:
        stage_mods: list[dict[str, Any]] = []
        for cslug in canonical_slugs:
            candidates = CANONICAL_COMPAT_GROUPS.get(cslug, (cslug,))
            primary_slug = next((s for s in candidates if s in module_entries), None)
            if primary_slug is not None:
                entry = dict(module_entries[primary_slug])
                entry["number"] = slot_num_by_slug[cslug]
                entry["display_title"] = slot_title_by_slug[cslug]
                # Combine search blob of paired legacy modules so sidebar search finds both
                paired_blobs = [
                    module_entries[s]["search_blob"]
                    for s in candidates
                    if s in module_entries and s != primary_slug
                ]
                if paired_blobs:
                    entry["search_blob"] = " ".join([entry["search_blob"], *paired_blobs])
                stage_mods.append(entry)
                primary_used_slugs.add(primary_slug)
        if stage_mods:
            stage_groups.append({"key": stage_key, "label": stage_label, "modules": stage_mods})

    optional_and_custom_mods = [
        module_entries[m.slug]
        for m in project.modules
        if (m.is_custom or m.slug in OPTIONAL_PRESET_SLUGS) and m.slug not in primary_used_slugs
    ]
    if optional_and_custom_mods:
        stage_groups.append(
            {"key": "optional", "label": "Optional & Custom", "modules": optional_and_custom_mods}
        )

    optional_slugs_used = {e["module"].slug for e in optional_and_custom_mods}
    legacy_archive_mods = []
    for m in project.modules:
        if (
            not m.is_custom
            and m.slug not in primary_used_slugs
            and m.slug not in optional_slugs_used
        ):
            entry = dict(module_entries[m.slug])
            if m.slug == "chatbot":
                entry["display_title"] = "Discovery Summary (Legacy)"
            legacy_archive_mods.append(entry)

    # Project memory summary from real overview, discovery transcript, and linked thread facts
    memory_facts: list[dict[str, str]] = []
    if project.one_liner:
        memory_facts.append(
            {"label": "Core concept", "value": _clean_md_inline(project.one_liner, max_length=180)}
        )
    for t in threads[:2]:
        for k, v in (t.collected_facts_json or {}).items():
            if v and len(memory_facts) < 5:
                memory_facts.append(
                    {
                        "label": _clean_md_inline(k.replace("_", " ").title(), max_length=40),
                        "value": _clean_md_inline(str(v), max_length=180),
                    }
                )
    memory_label_map = {
        "discovery_transcript": "Discovery notes",
        "discovery_sync": "Synced discovery brief",
    }
    for chunk in (project.knowledge_chunks or [])[:3]:
        if len(memory_facts) < 6 and chunk.source_label != "project_overview":
            friendly_label = memory_label_map.get(
                chunk.source_label,
                _clean_md_inline(chunk.source_label.replace("_", " ").title(), max_length=40),
            )
            memory_facts.append(
                {
                    "label": friendly_label + (" (External)" if chunk.is_untrusted_external else ""),
                    "value": _clean_md_inline(chunk.content_text, max_length=180),
                }
            )

    # Next action & reason strictly derived from real module state
    outdated_mods = [m for m in project.modules if m.is_outdated]
    placeholder_mods: list[ProjectModule] = []
    for m in project.modules:
        if m.is_custom or m.slug in LEGACY_ARCHIVE_SLUGS:
            continue
        ver_m = _active_version_for(m)
        if _is_placeholder_content(ver_m.content_markdown if ver_m is not None else ""):
            placeholder_mods.append(m)
    interview_mod, interviews_md = _find_interview_module_and_md(project)
    interview_findings = _has_interview_findings(interviews_md)
    interviews_slug = interview_mod.slug if interview_mod else "validation-interviews"

    if outdated_mods:
        target = outdated_mods[0]
        next_action = {
            "title": f"Review outdated module: {target.title}",
            "reason": "Foundational project edits flagged downstream modules outdated for manual review.",
            "target_slug": target.slug,
            "cta": f"Open {target.title}",
        }
    elif placeholder_mods:
        target = placeholder_mods[0]
        next_action = {
            "title": f"Draft or generate {target.title}",
            "reason": f"{len(placeholder_mods)} core module(s) still contain initial setup placeholder text.",
            "target_slug": target.slug,
            "cta": f"Open {target.title}",
        }
    elif not interview_findings:
        next_action = {
            "title": "Conduct first 15 customer interviews",
            "reason": "No interview findings are logged yet; talk to ~15 target users to validate problem frequency before building.",
            "target_slug": interviews_slug,
            "cta": "Prepare interviews",
        }
    else:
        next_action = {
            "title": "Review Startup Blueprint & export snapshot",
            "reason": "Core modules and interview notes are populated—verify alignment across sections.",
            "target_slug": "blueprint",
            "cta": "Open Blueprint",
        }

    # Global Ask AI fallback target module (used when viewing Blueprint or Full Document)
    chat_target_module = active_module or next(
        (by_slug[s] for s in CANONICAL_COMPAT_GROUPS["idea-customer"] if s in by_slug),
        project.modules[0] if project.modules else None,
    )

    # Active module detailed state
    active_state: dict[str, Any] = {}
    structured_view: dict[str, Any] = {}
    version_diff: dict[str, Any] | None = None
    change_impact: dict[str, Any] = {}
    if active_module is not None:
        displayed_ver = _active_version_for(active_module)
        active_state = _classify_module_state(project, active_module, displayed_ver)
        structured_view = build_module_structured_view(
            project, active_module, displayed_ver, threads
        )
        version_diff = compute_version_diff(
            list(active_module.versions or []),
            ver_a_num=compare_a,
            ver_b_num=compare_b,
        )
        ver_count = len(active_module.versions or [])
        next_ver = max((v.version_number for v in active_module.versions), default=0) + 1
        is_foundational = active_module.slug in FOUNDATIONAL_SLUGS
        change_impact = {
            "current_count": ver_count,
            "max_versions": MAX_MODULE_VERSIONS,
            "at_limit": ver_count >= MAX_MODULE_VERSIONS,
            "next_version_number": next_ver,
            "remaining_after": max(0, MAX_MODULE_VERSIONS - ver_count - 1),
            "is_foundational": is_foundational,
            "summary": (
                f"Creates read-only snapshot v{next_ver} of {MAX_MODULE_VERSIONS} max using your project knowledge. "
                "Existing versions remain untouched."
            ),
            "downstream_note": (
                "Note: Editing this foundational module manually flags downstream modules outdated for review."
                if is_foundational
                else "Regenerating this module updates only its own version history."
            ),
        }

    # Full Document list & Export preview totals
    full_document_items: list[dict[str, Any]] = []
    total_sources = 0
    total_assumptions = 0
    populated_count = 0
    for idx, mod in enumerate(project.modules, start=1):
        ver = _active_version_for(mod)
        content = ver.content_markdown if ver else ""
        is_ph = _is_placeholder_content(content)
        if not is_ph:
            populated_count += 1
        mod_assumptions = extract_assumptions_from_text(content, limit=4)
        total_assumptions += len(mod_assumptions)
        total_sources += len(mod.source_links_json or [])
        full_document_items.append(
            {
                "number": idx,
                "module": mod,
                "version": ver,
                "content": content,
                "is_placeholder": is_ph,
                "assumptions": mod_assumptions,
                "sources": list(mod.source_links_json or []),
            }
        )

    blueprint = build_derived_blueprint(
        project, module_entries, core_progress, interview_findings, next_action
    )

    return {
        "view_mode": view_mode,
        "core_progress": core_progress,
        "stage_groups": stage_groups,
        "legacy_archive_mods": legacy_archive_mods,
        "paired_modules": paired_modules or [],
        "canonical_slot": canonical_slot,
        "canonical_slot_title": slot_title_by_slug.get(canonical_slot or "", ""),
        "canonical_slot_num": slot_num_by_slug.get(canonical_slot or "", ""),
        "has_financial_planning": "financial-planning" in by_slug,
        "default_module_slug": (
            "idea-customer"
            if "idea-customer" in by_slug
            else (next((m.slug for m in project.modules), "idea-customer"))
        ),
        "chat_target_module": chat_target_module,
        "blueprint": blueprint,
        "memory_facts": memory_facts,
        "next_action": next_action,
        "active_state": active_state,
        "structured_view": structured_view,
        "version_diff": version_diff,
        "change_impact": change_impact,
        "linked_threads": threads,
        "recent_threads": recent,
        "full_document_items": full_document_items,
        "export_summary": {
            "module_count": len(project.modules),
            "populated_count": populated_count,
            "total_sources": total_sources,
            "total_assumptions": total_assumptions,
            "updated_at_str": project.updated_at.strftime("%Y-%m-%d %H:%M UTC"),
        },
        "module_slugs_count": len(by_slug),
    }
