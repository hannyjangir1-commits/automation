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
    assert len(p1.modules) == len(BUILTIN_MODULE_DEFINITIONS) == 7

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
    idea_mod = next(m for m in proj.modules if m.slug == "idea-customer")
    mvp_mod = next(m for m in proj.modules if m.slug == "mvp-tech-stack")

    # Manual edit does not create a new version, and marks downstream modules outdated
    edited = await edit_module_in_place(
        db_session,
        user_id=user.id,
        project_id=proj.id,
        module_id=idea_mod.id,
        target_version_number=1,
        new_content="## Idea & Customer\n\nUpdated core concept for student startups.",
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
    assert "SeatScout" in dash.text
    assert "Course-to-Startup Launchpad" not in dash.text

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


@pytest.mark.asyncio
async def test_seeded_seatscout_preserves_existing_accounts_and_avoids_fake_evidence(
    db_session: AsyncSession,
    test_settings: Settings,
) -> None:
    from app.services.seed import ensure_sample_project_for_user

    existing_user = await _make_user(db_session, test_settings, "existing@uni.edu")
    existing_proj = await create_project_with_builtin_modules(
        db_session,
        user_id=existing_user.id,
        title="Existing Custom Project",
        one_liner="Kept intact",
    )
    # Existing account with a project is not given a duplicate SeatScout seed
    seeded_for_existing = await ensure_sample_project_for_user(db_session, existing_user.id)
    assert seeded_for_existing is None
    assert existing_proj.title == "Existing Custom Project"

    fresh_user = await _make_user(db_session, test_settings, "fresh@uni.edu")
    seatscout = await ensure_sample_project_for_user(db_session, fresh_user.id)
    assert seatscout is not None
    assert seatscout.title == "SeatScout"
    assert len(seatscout.modules) == 7

    validation_mod = next(m for m in seatscout.modules if m.slug == "validation-interviews")
    idea_mod = next(m for m in seatscout.modules if m.slug == "idea-customer")
    assert "illustrative assumption" in idea_mod.versions[0].content_markdown.lower()
    assert "## findings" not in validation_mod.versions[0].content_markdown.lower()
    assert "Not tested" in validation_mod.versions[0].content_markdown
    assert "Passed" not in validation_mod.versions[0].content_markdown


@pytest.mark.asyncio
async def test_p3_all_7_modules_blueprint_ask_ai_compare_regen_export_and_ownership(
    client: AsyncClient,
) -> None:
    import html as py_html
    import json as py_json
    import re

    await signup_and_login_client(client, email="p3.founder@uni.edu")
    dash = await client.get("/dashboard")
    assert dash.status_code == 200
    assert "p2-card-quick-actions" not in dash.text
    assert "/7 core modules" in dash.text
    proj_match = re.search(r"/projects/([0-9a-f-]{36})", dash.text)
    assert proj_match is not None
    project_id = proj_match.group(1)

    # All 7 core workflow module routes render cleanly with Preview default and Ask AI drawer
    for slug, expected_title in BUILTIN_MODULE_DEFINITIONS:
        resp = await client.get(f"/projects/{project_id}?module={slug}")
        assert resp.status_code == 200, f"Module {slug} failed to render"
        assert expected_title in py_html.unescape(resp.text)

    # Validation & Interviews seeded empty state (0 logged, no fabricated findings)
    int_resp = await client.get(f"/projects/{project_id}?module=validation-interviews")
    assert "No interviews recorded yet." in int_resp.text
    assert "0 logged" in int_resp.text

    # MVP & Tech Stack tabs and Execution Roadmap interactive graph + inspector
    mvp_resp = await client.get(f"/projects/{project_id}?module=mvp-tech-stack")
    assert "MVP Scope" in mvp_resp.text and "Tech Architecture" in mvp_resp.text
    road_resp = await client.get(f"/projects/{project_id}?module=execution-roadmap")
    assert "Graph View" in road_resp.text and "Timeline View" in road_resp.text
    assert "data-roadmap-node" in road_resp.text and "data-roadmap-inspector" in road_resp.text
    launch_resp = await client.get(f"/projects/{project_id}?module=launch-plan")
    assert "Phase 1" in launch_resp.text and "Acquisition Channels" in launch_resp.text

    # Derived Executive Blueprint route (read-only executive summary, not editable module)
    bp_resp = await client.get(f"/projects/{project_id}?module=blueprint")
    assert bp_resp.status_code == 200
    assert "Derived Executive Summary" in bp_resp.text
    assert "7 Core Modules" in bp_resp.text

    # Full Document route renders all 7 modules together cleanly
    full_resp = await client.get(f"/projects/{project_id}?module=full-document")
    assert full_resp.status_code == 200
    assert "Complete Project Document" in full_resp.text
    assert "Full Startup Plan" in full_resp.text

    # Find idea-customer module ID, check Preview-default & clean initial hidden states + deduped privacy
    idea_page = await client.get(f"/projects/{project_id}?module=idea-customer")
    assert 'id="p3-editor-section" data-p3-mode-panel="edit" hidden' in idea_page.text
    assert "data-module-chat" in idea_page.text
    assert "Privacy &amp; anonymization advice: Privacy &amp; anonymization reminder:" not in idea_page.text
    assert 'data-p3-dirty-badge hidden' in idea_page.text
    assert 'data-chat-error-box hidden role="alert"' in idea_page.text
    assert "Conduct first 15 customer interviews" in idea_page.text
    assert "illustrative assumption" in idea_page.text.lower()
    mod_match = re.search(rf"/projects/{project_id}/modules/([0-9a-f-]{{36}})/edit", idea_page.text)
    assert mod_match is not None
    idea_mod_id = mod_match.group(1)
    csrf = extract_csrf(idea_page.text)

    # Manual edit in place preserves v1 count and rejects empty edits safely
    empty_edit = await client.post(
        f"/projects/{project_id}/modules/{idea_mod_id}/edit",
        data={"csrf_token": csrf, "version_number": "1", "content_markdown": "   "},
        follow_redirects=True,
    )
    assert empty_edit.status_code == 200
    assert "cannot be empty" in empty_edit.text.lower()

    # Regenerate to v2 and v3; 4th stays on idea-customer and shows max-version error
    regen2 = await client.post(
        f"/projects/{project_id}/modules/{idea_mod_id}/regenerate",
        data={"csrf_token": csrf, "custom_instruction": "Clarify library quiet-seat focus."},
        follow_redirects=True,
    )
    assert regen2.status_code == 200
    assert "Generated v2" in regen2.text

    regen3 = await client.post(
        f"/projects/{project_id}/modules/{idea_mod_id}/regenerate",
        data={"csrf_token": csrf},
        follow_redirects=True,
    )
    assert regen3.status_code == 200
    assert "Generated v3" in regen3.text

    regen4 = await client.post(
        f"/projects/{project_id}/modules/{idea_mod_id}/regenerate",
        data={"csrf_token": csrf},
        follow_redirects=True,
    )
    assert regen4.status_code == 200
    assert "Maximum 3 versions reached" in regen4.text
    assert "Idea &amp; Customer" in regen4.text or "Idea & Customer" in regen4.text

    # Version compare view renders v1 vs v2 diff cleanly & selecting v1 is read-only
    cmp_resp = await client.get(f"/projects/{project_id}?module=idea-customer&compare_a=1&compare_b=2")
    assert cmp_resp.status_code == 200
    assert "Compare Module Versions" in cmp_resp.text

    select_v1 = await client.post(
        f"/projects/{project_id}/modules/{idea_mod_id}/version/1",
        data={"csrf_token": csrf},
        follow_redirects=True,
    )
    assert select_v1.status_code == 200
    assert "Read-only historical snapshot" in select_v1.text

    # Editing read-only historical v1 must be rejected cleanly
    edit_old_v1 = await client.post(
        f"/projects/{project_id}/modules/{idea_mod_id}/edit",
        data={
            "csrf_token": csrf,
            "version_number": "1",
            "content_markdown": "Attempting overwrite on read-only v1",
        },
        follow_redirects=True,
    )
    assert edit_old_v1.status_code == 200
    assert "read-only" in edit_old_v1.text.lower()

    # Manual edit on latest v3 marks downstream mvp-tech-stack stale/outdated
    await client.post(
        f"/projects/{project_id}/modules/{idea_mod_id}/version/3",
        data={"csrf_token": csrf},
    )
    await client.post(
        f"/projects/{project_id}/modules/{idea_mod_id}/edit",
        data={
            "csrf_token": csrf,
            "version_number": "3",
            "content_markdown": "## Idea & Customer\n\n- **Focus:** Updated v3 library pilot brief.",
        },
    )
    stale_check = await client.get(f"/projects/{project_id}?module=mvp-tech-stack")
    assert "Outdated" in py_html.unescape(stale_check.text)
    assert "data-p3-search-text" in stale_check.text

    # Optional Financial Planning preset + Custom text-only module creation
    fin_create = await client.post(
        f"/projects/{project_id}/modules/custom",
        data={"csrf_token": csrf, "preset": "financial-planning", "title": "", "prompt_instruction": ""},
        follow_redirects=True,
    )
    assert fin_create.status_code == 200
    assert "Financial Planning" in fin_create.text

    custom_create = await client.post(
        f"/projects/{project_id}/modules/custom",
        data={
            "csrf_token": csrf,
            "title": "Library Approval Notes",
            "prompt_instruction": "Checklist to pitch the head librarian.",
            "save_as_template": "true",
        },
        follow_redirects=True,
    )
    assert custom_create.status_code == 200
    assert "Library Approval Notes" in custom_create.text

    # Export JSON and Markdown include dates, open assumptions, blueprint summary, and module contents
    exp_json = await client.get(f"/projects/{project_id}/export?fmt=json")
    assert exp_json.status_code == 200
    payload = py_json.loads(exp_json.text)
    assert "exported_at" in payload and "updated_at" in payload
    assert "blueprint_summary" in payload
    assert "open_assumptions" in payload and len(payload["open_assumptions"]) >= 1
    assert "sources" in payload

    exp_md = await client.get(f"/projects/{project_id}/export?fmt=markdown")
    assert exp_md.status_code == 200
    assert "Open Assumptions" in exp_md.text
    assert "SeatScout" in exp_md.text

    # Ownership isolation: sign out and sign up another user -> cannot access previous project
    await client.post("/auth/signout", data={"csrf_token": csrf})
    await signup_and_login_client(client, email="intruder.p3@uni.edu")
    stolen = await client.get(f"/projects/{project_id}", follow_redirects=True)
    assert stolen.status_code == 200
    assert "Project not found" in stolen.text


@pytest.mark.asyncio
async def test_legacy_14_module_project_compatibility_and_lossless_export(
    client: AsyncClient,
    db_session: AsyncSession,
    test_settings: Settings,
) -> None:
    import json as py_json

    from app.models import LEGACY_MODULE_DEFINITIONS, ModuleVersion, Project, ProjectModule
    from app.security.sanitizer import strip_markdown_plain

    # Verify strip_markdown_plain avoids leaked Markdown ** and mid-word slicing
    cleaned = strip_markdown_plain("**Campus Pilot:** **Students need quiet seats", max_length=28)
    assert "**" not in cleaned
    assert not cleaned.endswith("stu...") and not cleaned.endswith("stude...")

    await signup_and_login_client(client, email="legacy.founder@uni.edu")
    from app.models import User as UserModel
    from sqlalchemy import select

    user = (
        await db_session.execute(select(UserModel).where(UserModel.email == "legacy.founder@uni.edu"))
    ).scalar_one()

    legacy_proj = Project(
        user_id=user.id,
        title="Legacy14Plan",
        one_liner="Pre-overhaul 14-module workspace preserved losslessly.",
        status="working",
    )
    db_session.add(legacy_proj)
    await db_session.flush()

    for idx, (slug, title) in enumerate(LEGACY_MODULE_DEFINITIONS, start=1):
        mod = ProjectModule(
            project_id=legacy_proj.id,
            user_id=user.id,
            slug=slug,
            title=title,
            is_custom=False,
            sort_order=idx,
            current_version_number=2 if slug == "startup-idea" else 1,
        )
        db_session.add(mod)
        await db_session.flush()
        db_session.add(
            ModuleVersion(
                module_id=mod.id,
                user_id=user.id,
                version_number=1,
                content_markdown=f"## {title}\n\n- **Preserved v1:** Historical {slug} data.",
            )
        )
        if slug == "startup-idea":
            db_session.add(
                ModuleVersion(
                    module_id=mod.id,
                    user_id=user.id,
                    version_number=2,
                    content_markdown="## Startup Idea\n\n- **Preserved v2:** Updated concept kept intact.",
                )
            )
    await db_session.commit()

    # Requesting new canonical slug ?module=idea-customer resolves to legacy startup-idea with paired link
    idea_view = await client.get(f"/projects/{legacy_proj.id}?module=idea-customer")
    assert idea_view.status_code == 200
    assert "Preserved v2" in idea_view.text
    assert "Problem &amp; Target Customer" in idea_view.text or "Problem & Target Customer" in idea_view.text
    assert "Legacy Archive" in idea_view.text

    # Removed legacy modules remain accessible read-write/readable in Legacy Archive (no data loss)
    chatbot_view = await client.get(f"/projects/{legacy_proj.id}?module=chatbot")
    assert chatbot_view.status_code == 200
    assert "Historical chatbot data" in chatbot_view.text
    assert "Discovery Summary (Legacy)" in chatbot_view.text
    assert "Editing this foundational module manually flags downstream modules outdated" not in chatbot_view.text

    bp_legacy_view = await client.get(f"/projects/{legacy_proj.id}?module=startup-blueprint")
    assert bp_legacy_view.status_code == 200
    assert "Historical startup-blueprint data" in bp_legacy_view.text

    # Dashboard shows 7/7 core progress & JSON export preserves all 14 legacy modules + versions
    dash = await client.get("/dashboard")
    assert "7/7 core modules" in dash.text

    exp = await client.get(f"/projects/{legacy_proj.id}/export?fmt=json")
    assert exp.status_code == 200
    data = py_json.loads(exp.text)
    assert len(data["modules"]) == 14
    startup_exp = next(m for m in data["modules"] if m["slug"] == "startup-idea")
    assert len(startup_exp["versions"]) == 2


@pytest.mark.asyncio
async def test_shared_shell_monochrome_tokens_templates_contact_and_sitemap(
    client: AsyncClient,
) -> None:
    import re
    from pathlib import Path

    # 1. CSS & font token hygiene: zero green-tinted darks or amber/cyan aliases; Phase 2 emerald + neutral zinc + Google fonts
    css_text = (Path(__file__).resolve().parent.parent / "app" / "static" / "css" / "venturelume.css").read_text(encoding="utf-8")
    css_low = css_text.lower()
    for forbidden in ("#0b110e", "#101914", "#14201a", "#192820", "--accent-amber", "--accent-cyan"):
        assert forbidden not in css_low
    for required_tok in ("#fafaf9", "#059669", "#10b981", "#18181b", "plus jakarta sans", "jetbrains mono", "vl-will-reveal"):
        assert required_tok in css_low

    # 2. Public SEO / legal hygiene: /contact, /sitemap.xml, updated /robots.txt, Google Fonts CSP, Phase 2 asset tag
    contact = await client.get("/contact")
    assert contact.status_code == 200
    assert "Contact Venturelume" in contact.text

    sitemap = await client.get("/sitemap.xml")
    assert sitemap.status_code == 200
    assert "<urlset" in sitemap.text
    assert "/contact</loc>" in sitemap.text
    assert "/dashboard" not in sitemap.text

    robots = await client.get("/robots.txt")
    assert "Disallow: /templates" in robots.text
    assert "Sitemap:" in robots.text

    landing = await client.get("/")
    assert "venturelume.css?v=20261214-v3" in landing.text
    assert "fonts.googleapis.com" in landing.text
    assert "fonts.googleapis.com" in landing.headers.get("content-security-policy", "")
    assert "vl-prompt-halo" in landing.text
    assert "HOW WE BUILD" in landing.text
    assert "vl-dot-grid" in landing.text
    assert "stays preserved cleanly" not in landing.text
    assert "phase1" not in landing.text.lower()
    assert 'name="csrf-token"' in landing.text
    assert "/contact" in landing.text

    # 3. Split auth + 4-bar password strength meter + SVG eye toggle + general email example
    signin = await client.get("/auth/signin")
    assert "auth-split-grid" in signin.text
    assert "auth-readiness-ring" in signin.text
    assert "p1-auth-wave" not in signin.text
    assert "founder@example.com" in signin.text
    assert "you@university.edu" not in signin.text
    assert "data-pw-icon-show" in signin.text
    assert "/theme" not in signin.text

    signup = await client.get("/auth/signup")
    assert "data-pw-strength-meter" in signup.text
    assert 'data-pw-bar="4"' in signup.text

    # 4. Authenticated shared shell across Dashboard, Chat, Templates, Guide, Settings, and Project
    await signup_and_login_client(client, email="shell.founder@example.com")

    guide = await client.get("/guide?reopen=1")
    assert guide.status_code == 200
    assert "SeatScout-style" not in guide.text
    assert "Skip to workspace" in guide.text
    assert "Start discovery chat" in guide.text

    dash = await client.get("/dashboard")
    assert dash.status_code == 200
    assert "data-app-shell" in dash.text
    assert "site-header" not in dash.text
    assert "Active (1/5)" in dash.text
    assert "/templates" in dash.text
    assert "data-app-search-open" in dash.text
    assert 'action="/theme"' not in dash.text

    proj_match = re.search(r"/projects/([0-9a-f-]{36})", dash.text)
    assert proj_match is not None
    project_id = proj_match.group(1)

    workspace = await client.get(f"/projects/{project_id}?module=idea-customer")
    assert workspace.status_code == 200
    assert "data-app-shell" in workspace.text
    assert "p3-concept-hero" in workspace.text
    assert 'id="p3-markdown-source"' not in workspace.text
    assert "data-p3-editor-cancel" in workspace.text
    assert "project_overview" not in workspace.text
    assert "Prior chunks" not in workspace.text

    chat_entry = await client.get("/chat", follow_redirects=True)
    assert chat_entry.status_code == 200
    assert "data-app-shell" in chat_entry.text
    assert "/4 brief fields" in chat_entry.text
    assert "Local Fallback" in chat_entry.text or "AI Active" in chat_entry.text
    assert "not market validation" in chat_entry.text.lower()

    profile = await client.get("/profile")
    assert profile.status_code == 200
    assert "data-app-shell" in profile.text
    assert "p1-theme-preview-box" in profile.text
    assert "Danger Zone" in profile.text

    # 5. Working /templates route: create a custom template, view it on /templates, and delete with confirmation
    csrf = extract_csrf(dash.text)
    await client.post(
        f"/projects/{project_id}/modules/custom",
        data={
            "csrf_token": csrf,
            "title": "Lab Mentor Outreach",
            "prompt_instruction": "Draft 3 outreach prompts for campus lab coordinators.",
            "save_as_template": "true",
        },
        follow_redirects=True,
    )
    tmpl_page = await client.get("/templates")
    assert tmpl_page.status_code == 200
    assert "Financial Planning" in tmpl_page.text
    assert "Lab Mentor Outreach" in tmpl_page.text

    del_match = re.search(r"/templates/([0-9a-f-]{36})/delete", tmpl_page.text)
    assert del_match is not None
    del_resp = await client.post(
        f"/templates/{del_match.group(1)}/delete",
        data={"csrf_token": csrf, "confirm_delete": "yes"},
        follow_redirects=True,
    )
    assert del_resp.status_code == 200
    assert "Template deleted" in del_resp.text


@pytest.mark.asyncio
async def test_phase2_module_render_and_inline_persistence(
    client: AsyncClient,
) -> None:
    import html
    import re

    await signup_and_login_client(client, email="phase2.modules@example.com")
    dash = await client.get("/dashboard")
    proj_match = re.search(r"/projects/([0-9a-f-]{36})", dash.text)
    assert proj_match is not None
    project_id = proj_match.group(1)

    expected_hooks = {
        "idea-customer": ("p3-concept-hero", "Top Untested Assumptions"),
        "market-competitors": ("p3-kpi-bar", "is-featured-col", "data-p3-export-csv", "data-p3-add-competitor-form"),
        "business-model": ("p3-health-strip", "HOW WE BUILD", "CORE VALUE ENGINE", "WHO WE SERVE", "p3-econ-card"),
        "validation-interviews": ("p3-exp-metric", "0 logged", "data-p3-log-interview-form"),
        "mvp-tech-stack": ("data-p3-mvp-tabs", "is-now-col", "Core Stack:"),
        "execution-roadmap": ("vl-dot-grid", "data-rm-zoom", "data-p3-save-milestone-form", "p3-rm-subnode"),
        "launch-plan": ("p3-phase-stepper", "data-p3-checklist-toggle", "data-p3-add-task-form", "data-p3-add-channel-form"),
    }

    for slug, markers in expected_hooks.items():
        resp = await client.get(f"/projects/{project_id}?module={slug}")
        assert resp.status_code == 200
        for m in markers:
            assert m in resp.text, f"Missing {m} in {slug}"
        if slug == "mvp-tech-stack":
            assert "stripe" not in resp.text.lower()

    # Exercise persistent anonymized interview logging via in-place edit (does not auto-create v2)
    val_resp = await client.get(f"/projects/{project_id}?module=validation-interviews")
    csrf = extract_csrf(val_resp.text)
    mod_match = re.search(rf"/projects/{project_id}/modules/([0-9a-f-]{{36}})/edit", val_resp.text)
    assert mod_match is not None
    val_mod_id = mod_match.group(1)
    ta_match = re.search(r'id="module_editor"[^>]*>([\s\S]*?)</textarea>', val_resp.text)
    assert ta_match is not None
    existing_md = html.unescape(ta_match.group(1))
    updated_val_md = existing_md.strip() + "\n\n### Findings (Anonymized)\n- **Student #1 (Commuter):** Walked three floors twice before finding an outlet.\n"
    edit_val = await client.post(
        f"/projects/{project_id}/modules/{val_mod_id}/edit",
        data={"csrf_token": csrf, "version_number": "1", "content_markdown": updated_val_md},
        follow_redirects=True,
    )
    assert edit_val.status_code == 200
    assert "1 logged" in edit_val.text
    assert "v1 of 3" in edit_val.text
    assert "Student #1 (Commuter)" in edit_val.text

    # Exercise persistent roadmap milestone completion toggle (v1 preserved in place)
    rm_resp = await client.get(f"/projects/{project_id}?module=execution-roadmap")
    rm_mod_id = re.search(rf"/projects/{project_id}/modules/([0-9a-f-]{{36}})/edit", rm_resp.text).group(1)
    rm_md = html.unescape(re.search(r'id="module_editor"[^>]*>([\s\S]*?)</textarea>', rm_resp.text).group(1))
    updated_rm_md = rm_md.replace("- [ ] **1.", "- [x] **1.", 1)
    edit_rm = await client.post(
        f"/projects/{project_id}/modules/{rm_mod_id}/edit",
        data={"csrf_token": csrf, "version_number": "1", "content_markdown": updated_rm_md},
        follow_redirects=True,
    )
    assert edit_rm.status_code == 200
    assert "Completed" in edit_rm.text
    assert "v1 of 3" in edit_rm.text
