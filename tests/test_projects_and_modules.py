"""Project limits, pinning, duplication, archiving, module versioning, outdated & custom modules."""

import pytest
from app.config import Settings
from app.models import BUILTIN_MODULE_DEFINITIONS, User
from app.services.auth import register_user
from app.services.modules import (
    ModuleRuleError,
    create_custom_module,
    delete_custom_module_confirmed,
    delete_module_version_confirmed,
    edit_module_in_place,
    list_custom_templates,
    regenerate_module,
    rename_custom_module,
    toggle_module_sources,
)
from app.services.projects import (
    ProjectRuleError,
    archive_project,
    create_project_with_builtin_modules,
    delete_project_confirmed,
    duplicate_project,
    get_owned_project,
    list_user_projects,
    toggle_pin_project,
    unarchive_project,
)
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from tests.conftest import extract_csrf, signup_and_login_client


async def _make_user(db: AsyncSession, settings: Settings, email: str) -> User:
    user, _ = await register_user(
        db,
        settings,
        full_name="Test Founder",
        email=email,
        password="StrongPassword1!",
    )
    return user


@pytest.mark.asyncio
async def test_project_limits_pinning_duplicate_archive_and_delete(
    db_session: AsyncSession,
    test_settings: Settings,
) -> None:
    user = await _make_user(db_session, test_settings, "limits@uni.edu")
    other = await _make_user(db_session, test_settings, "other@uni.edu")

    p1 = await create_project_with_builtin_modules(db_session, user_id=user.id, title="Alpha")
    assert len(p1.modules) == len(BUILTIN_MODULE_DEFINITIONS) == 14

    # Authorization isolation: other user cannot access p1
    with pytest.raises(ProjectRuleError):
        await get_owned_project(db_session, other.id, p1.id)

    # Duplicate suffixes Project (1), Project (2)
    p1_copy1 = await duplicate_project(db_session, user.id, p1.id)
    p1_copy2 = await duplicate_project(db_session, user.id, p1_copy1.id)
    assert p1_copy1.title == "Alpha (1)"
    assert p1_copy2.title == "Alpha (2)"

    # Create up to 5 working projects
    p4 = await create_project_with_builtin_modules(db_session, user_id=user.id, title="Delta")
    p5 = await create_project_with_builtin_modules(db_session, user_id=user.id, title="Epsilon")

    with pytest.raises(ProjectRuleError, match="Working project limit"):
        await create_project_with_builtin_modules(db_session, user_id=user.id, title="Sixth")

    # Max 2 pinned, ordered pinned first
    await toggle_pin_project(db_session, user.id, p1.id)
    await toggle_pin_project(db_session, user.id, p4.id)
    with pytest.raises(ProjectRuleError, match="pin at most 2"):
        await toggle_pin_project(db_session, user.id, p5.id)

    working, _archived = await list_user_projects(db_session, user.id)
    assert [p.id for p in working[:2]] == [p4.id, p1.id] or {
        working[0].id,
        working[1].id,
    } == {p1.id, p4.id}

    # Archiving unpins automatically and allows max 3 archived
    archived_p1 = await archive_project(db_session, user.id, p1.id)
    assert archived_p1.status == "archived"
    assert archived_p1.is_pinned is False
    await archive_project(db_session, user.id, p1_copy1.id)
    await archive_project(db_session, user.id, p1_copy2.id)

    with pytest.raises(ProjectRuleError, match="Archived project limit"):
        await archive_project(db_session, user.id, p4.id)

    # Fill working back to 5 and verify unarchive respects working cap
    p_new1 = await create_project_with_builtin_modules(db_session, user_id=user.id, title="Zeta")
    await create_project_with_builtin_modules(db_session, user_id=user.id, title="Eta")
    await create_project_with_builtin_modules(db_session, user_id=user.id, title="Theta")
    with pytest.raises(ProjectRuleError, match="Working project limit"):
        await unarchive_project(db_session, user.id, p1.id)

    # Strong delete confirmation required
    with pytest.raises(ProjectRuleError, match="confirmation failed"):
        await delete_project_confirmed(db_session, user.id, p_new1.id, "Wrong Name")
    await delete_project_confirmed(db_session, user.id, p_new1.id, "Zeta")


@pytest.mark.asyncio
async def test_module_versioning_outdated_and_custom_modules(
    db_session: AsyncSession,
    test_settings: Settings,
) -> None:
    user = await _make_user(db_session, test_settings, "modules@uni.edu")
    proj = await create_project_with_builtin_modules(
        db_session,
        user_id=user.id,
        title="CampusBot",
        one_liner="Helps CS students convert term repos into startups.",
    )
    idea_mod = next(m for m in proj.modules if m.slug == "startup-idea")
    mvp_mod = next(m for m in proj.modules if m.slug == "mvp-scope")

    # Manual edit does not create a new version, and marks downstream modules outdated
    edited = await edit_module_in_place(
        db_session,
        user_id=user.id,
        project_id=proj.id,
        module_id=idea_mod.id,
        target_version_number=1,
        new_content="## Startup Idea\n\nUpdated core concept for student startups.",
    )
    assert len(edited.versions) == 1
    refreshed = await get_owned_project(db_session, user.id, proj.id, with_modules=True)
    refreshed_mvp = next(m for m in refreshed.modules if m.id == mvp_mod.id)
    assert refreshed_mvp.is_outdated is True
    assert len(refreshed_mvp.versions) == 1  # Never auto-regenerated!

    # Explicit regeneration creates v2 and v3 (max 3), clears outdated
    v2 = await regenerate_module(
        db_session, test_settings, user_id=user.id, project_id=proj.id, module_id=mvp_mod.id
    )
    assert v2.current_version_number == 2
    assert v2.is_outdated is False
    v3 = await regenerate_module(
        db_session, test_settings, user_id=user.id, project_id=proj.id, module_id=mvp_mod.id
    )
    assert len(v3.versions) == 3

    with pytest.raises(ModuleRuleError, match="Maximum 3 versions"):
        await regenerate_module(
            db_session, test_settings, user_id=user.id, project_id=proj.id, module_id=mvp_mod.id
        )

    # Old versions are read-only
    with pytest.raises(ModuleRuleError, match="read-only"):
        await edit_module_in_place(
            db_session,
            user_id=user.id,
            project_id=proj.id,
            module_id=mvp_mod.id,
            target_version_number=1,
            new_content="Trying to edit old v1",
        )

    # Delete version v2 with confirmation -> compact renumbering (1, 2)
    after_del = await delete_module_version_confirmed(
        db_session,
        user_id=user.id,
        project_id=proj.id,
        module_id=mvp_mod.id,
        version_number=2,
        confirmed=True,
    )
    assert [v.version_number for v in after_del.versions] == [1, 2]

    # Custom text-only module with reusable template & hidden sources toggle
    custom = await create_custom_module(
        db_session,
        test_settings,
        user_id=user.id,
        project_id=proj.id,
        title="Campus Pilot Checklist",
        prompt_instruction="List 5 steps to pilot with a CS lab.",
        save_as_template=True,
        allow_live_research=False,
    )
    assert custom.is_custom is True
    assert custom.show_sources is False
    toggled = await toggle_module_sources(
        db_session, user_id=user.id, project_id=proj.id, module_id=custom.id
    )
    assert toggled.show_sources is True

    templates = await list_custom_templates(db_session, user.id)
    assert len(templates) == 1 and templates[0].title == "Campus Pilot Checklist"

    renamed = await rename_custom_module(
        db_session,
        user_id=user.id,
        project_id=proj.id,
        module_id=custom.id,
        new_title="Department Pilot Plan",
    )
    assert renamed.title == "Department Pilot Plan"

    await delete_custom_module_confirmed(
        db_session, user_id=user.id, project_id=proj.id, module_id=custom.id, confirmed=True
    )


@pytest.mark.asyncio
async def test_dashboard_and_project_workspace_routes(client: AsyncClient) -> None:
    await signup_and_login_client(client, email="ui.builder@uni.edu")
    dash = await client.get("/dashboard")
    assert dash.status_code == 200
    assert "Course-to-Startup Launchpad" in dash.text

    csrf = extract_csrf(dash.text)
    create_resp = await client.post(
        "/projects/create",
        data={
            "csrf_token": csrf,
            "title": "LabSync",
            "one_liner": "Shared lab equipment booking for undergrads",
        },
        follow_redirects=True,
    )
    assert create_resp.status_code == 200
    assert "Startup Blueprint" in create_resp.text
