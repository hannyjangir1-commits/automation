"""Seed helper using the approved sample startup idea for technical students."""

from app.models import Project
from app.services.projects import create_project_with_builtin_modules
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

SAMPLE_SEED_CONTENTS: dict[str, str] = {
    "startup-idea": (
        "## Startup Idea\n\n"
        "**Concept:** A platform helping technical students turn course projects into startup "
        "opportunities.\n\n"
        "Millions of computer science and engineering students build working prototypes for "
        "capstones, hackathons, and term labs—then abandon them after grading because they lack "
        "business translation, customer discovery habits, and an actionable MVP launch plan."
    ),
    "problem-target-customer": (
        "## Problem & Target Customer\n\n"
        "- **Primary Customer:** Junior/senior CS, engineering, and data science students with "
        "completed course repos or hackathon demos.\n"
        "- **Core Pain:** They know how to ship code, not how to define target customers, price "
        "an offer, run discovery interviews, or structure a business model."
    ),
    "business-model-canvas": (
        "## Business Model Canvas\n\n"
        "- **Value Proposition:** Plain-English AI startup mentorship anchored to a student's "
        "existing technical codebase.\n"
        "- **Channels:** University entrepreneurship clubs, GitHub student packs, hackathon partners.\n"
        "- **Revenue Model:** Free tier for individual student builders; campus/incubator cohort licenses."
    ),
    "market-analysis": (
        "## Market Analysis\n\n"
        "- **Beachhead:** Technical undergraduates and grad students across top 200 engineering "
        "campuses.\n"
        "- **Trigger Event:** End-of-semester capstone demos and weekend hackathons."
    ),
    "competitor-analysis": (
        "## Competitor Analysis\n\n"
        "- **Generic AI Chatbots:** Lack structured startup workflows, versioning, and project memory.\n"
        "- **Traditional Incubators:** Selective, slow, and intimidating for first-time builders."
    ),
    "idea-validation": (
        "## Idea Validation\n\n"
        "- **Hypothesis:** At least 30% of student teams with a working course demo will complete "
        "a structured validation plan if guided step-by-step in under 20 minutes.\n"
        "- **Test:** Run a 2-week campus pilot with 15 capstone teams."
    ),
    "customer-interviews": (
        "## Customer Interviews\n\n"
        "1. Walk me through the last class project you felt proud of—what happened after grading?\n"
        "2. What stopped you from putting it in front of real users outside class?\n"
        "3. Which business step felt most confusing or overwhelming?"
    ),
    "technology-stack": (
        "## Technology Stack\n\n"
        "- **Backend:** Python 3.12+, FastAPI, Jinja2, HTMX, SQLAlchemy 2, PostgreSQL + pgvector.\n"
        "- **AI:** Free-tier Gemini primary with structured JSON outputs.\n"
        "- **Hosting:** Free tiers on Render, Cloudflare, and Supabase."
    ),
    "mvp-scope": (
        "## MVP Scope\n\n"
        "- Chat-first idea discovery (1–10 adaptive questions).\n"
        "- One-click Convert to Project into 14 structured modules.\n"
        "- Independent module versioning (max 3) and markdown/JSON export."
    ),
    "financial-planning": (
        "## Financial Planning\n\n"
        "- **v1 Burn:** $0/month infrastructure using Supabase, Render, and Gemini free tiers.\n"
        "- **Break-even Milestone:** 5 university incubator pilot licenses."
    ),
    "marketing-launch-plan": (
        "## Marketing & Launch Plan\n\n"
        "- **Week 1:** Demo Day partner booth at local engineering capstone showcase.\n"
        "- **Week 2:** Publish 3 real student project-to-startup teardown blueprints."
    ),
    "execution-roadmap": (
        "## Execution Roadmap\n\n"
        "- **Days 1–14:** Ship chat-first MVP + 14-module workspace.\n"
        "- **Days 15–30:** Onboard 20 student builders and measure module completion."
    ),
    "startup-blueprint": (
        "## Startup Blueprint\n\n"
        "Light the path from idea to startup by meeting technical students where they already are: "
        "curious, capable of building, and one structured conversation away from their first real users."
    ),
    "chatbot": (
        "## Chatbot Discovery Summary\n\n"
        "Seeded from the Venturelume reference concept: *A platform helping technical students "
        "turn course projects into startup opportunities.*"
    ),
}


async def ensure_sample_project_for_user(db: AsyncSession, user_id: str) -> Project | None:
    """Create the sample student startup project if the user currently has zero projects."""
    existing = await db.execute(select(Project.id).where(Project.user_id == user_id).limit(1))
    if existing.scalar_one_or_none() is not None:
        return None

    return await create_project_with_builtin_modules(
        db,
        user_id=user_id,
        title="Course-to-Startup Launchpad",
        one_liner="A platform helping technical students turn course projects into startup opportunities.",
        summary=(
            "Sample Venturelume project demonstrating how a student capstone or hackathon repo "
            "evolves across all 14 startup modules."
        ),
        initial_module_contents=SAMPLE_SEED_CONTENTS,
        is_seed=True,
        pin=True,
    )
