"""Seed helper using the approved SeatScout campus library seat finder sample concept."""

from app.models import Project
from app.services.projects import create_project_with_builtin_modules
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

SAMPLE_SEED_CONTENTS: dict[str, str] = {
    "startup-idea": (
        "## Startup Idea\n\n"
        "- **Campus study-space problem (illustrative assumption):** Students may spend ~10–15 minutes walking across "
        "library floors during peak hours looking for a quiet desk with power (frequency still unverified).\n"
        "- **Builder skills:** Comfortable with Python, FastAPI, SQL, and lightweight web templates.\n"
        "- **Low-cost pilot:** Start at one campus library using manual QR check-ins before buying hardware.\n\n"
        "Start with one campus library and manual QR check-ins. A focused single-building pilot lets "
        "students report and check recent seat availability so you can validate real demand first.\n\n"
        "- **Open question:** How often do regular library users struggle to find seats each week?\n"
        "- **Open question:** Will students submit brief QR check-ins without incentives?\n"
        "- **Open question:** Does library staff approve placing pilot QR cards at study tables?"
    ),
    "problem-target-customer": (
        "## Problem & Target Customer\n\n"
        "A university student who commutes to campus or studies in the main library between classes.\n\n"
        "- **Primary Customer:** Commuter and regular library students.\n"
        "- **Core Pain:** Walking floor-to-floor to find a quiet desk with working power outlets.\n"
        "- **Current Workaround:** Walk between floors or message friends in group chats.\n"
        "- **Evidence Status:** Not yet interviewed (0 interviews recorded).\n\n"
        "### Illustrative Assumptions to Validate\n"
        "- **Assumption:** Commuter students often have ~60-minute gaps between classes.\n"
        "- **Assumption:** Access to charging and quiet zones matters most during mid-day peaks.\n"
        "- **Assumption:** Existing room-booking tools omit open drop-in study desks."
    ),
    "business-model-canvas": (
        "## Business Model Canvas\n\n"
        "- **Key Partners:** Campus library staff and student academic societies.\n"
        "- **Key Activities:** Maintain QR report freshness and filter outdated seat updates.\n"
        "- **Key Resources:** Library floor zones and voluntary student seat check-ins.\n"
        "- **Value Propositions:** Find suitable quiet or powered library seats in seconds via recent reports.\n"
        "- **Customer Relationships:** Lightweight in-app accuracy feedback and quick report buttons.\n"
        "- **Channels:** Library entrance QR posters (with permission) and student club announcements.\n"
        "- **Customer Segments:** Daily campus library students; secondarily library operations staff.\n"
        "- **Cost Structure:** Free-tier hosting ($0/month target) plus illustrative printed QR cards.\n"
        "- **Revenue Streams:** Pre-revenue pilot; institutional library sponsorship hypothesis post-validation.\n"
        "- **Assumptions (illustrative):** 1 pilot library, 8-week test horizon, 0 paying customers in v1."
    ),
    "market-analysis": (
        "## Market Analysis\n\n"
        "- **Target pool (illustrative assumption):** 8000 campus students\n"
        "- **Reach rate (illustrative assumption):** 25% regular library users\n\n"
        "| Segment | Description | Example size (assumption) | Relevance to SeatScout |\n"
        "| --- | --- | --- | --- |\n"
        "| Regular library users | Students studying in the library weekly | ~2,000 (25% of 8,000) | Core early contributors |\n"
        "| Commuters | Students on campus between lectures | ~1,200 (15% of 8,000) | High peak-hour seat urgency |\n"
        "| Exam-week visitors | Heavy seasonal users during finals | ~1,600 (20% of 8,000) | Peak overflow test group |\n\n"
        "### Research Needed\n"
        "- Verify actual campus enrollment and daily library gate footfall.\n"
        "- Identify purchasing or pilot approval authority (library leadership or student affairs).\n\n"
        "Illustrative estimate only: ~2,000 potential users in a single campus pilot—not paying customers or verified research."
    ),
    "competitor-analysis": (
        "## Competitor Analysis\n\n"
        "| Alternative | Strength | Gap to investigate |\n"
        "| --- | --- | --- |\n"
        "| Walking through library | Ground-truth observation | May waste ~10–15 minutes carrying bags (illustrative assumption to verify) |\n"
        "| Messaging friends | Familiar and zero setup | Depends on friends already being inside |\n"
        "| Group room booking | Supports scheduled team rooms | Excludes individual drop-in quiet desks |\n"
        "| SeatScout proposal | Quiet/power filters + freshness timestamps | Student check-in participation untested |\n\n"
        "- **Differentiation Hypothesis:** If SeatScout keeps desk reports clearly timestamped and filterable, students will check it before walking across campus."
    ),
    "idea-validation": (
        "## Idea Validation\n\n"
        "| Hypothesis (assumption) | Method | Success criterion | Result | Decision |\n"
        "| --- | --- | --- | --- | --- |\n"
        "| Regular library users repeatedly lose time hunting for seats | Interview 15 students | 8 of 15 describe seat-hunting friction unprompted | Not tested | Prepare interviews |\n"
        "| Students will submit brief QR check-ins during a 1-library trial | 2-week single-library manual QR prototype | >=60% of pilot check-ins stay accurate within 30 min (assumption) | Not tested | Run after interviews |"
    ),
    "customer-interviews": (
        "## Customer Interviews\n\n"
        "Target sample (assumption): Interview 15 campus library users before writing production features. Keep notes anonymized (Student #1, Commuter A).\n\n"
        "### Behavioral Interview Script\n"
        "1. Tell me about the last time you went to the campus library to study.\n"
        "2. How did you decide which floor or area to walk to first?\n"
        "3. What happened the last time your preferred seats were all full?\n"
        "4. Have you tried anything else to check crowding beforehand?"
    ),
    "technology-stack": (
        "## Technology Stack\n\n"
        "| Layer | Choice | Reason |\n"
        "| --- | --- | --- |\n"
        "| Backend | Python FastAPI | Fast development, clean validation, easy free-tier deploy |\n"
        "| Frontend | Jinja2 + minimal JS | Accessible mobile-friendly scan and seat board pages |\n"
        "| Database | PostgreSQL | Reliable relational tables for zones, seats, and timestamps |\n"
        "| Availability | Manual QR check-ins | Zero hardware sensors required for one-library pilot |"
    ),
    "mvp-scope": (
        "## MVP Scope\n\n"
        "- **Pilot Goal:** Validate whether single-library QR check-ins stay fresh enough to help students find quiet powered desks.\n\n"
        "## Build Now\n"
        "- One pilot campus library floor plan and quiet/power filters.\n"
        "- Timestamped QR check-in buttons (`Available`, `Mostly full`, `Full`).\n"
        "- Automatic stale indicator (`Updated 25 min ago` -> `Unknown` after expiry).\n\n"
        "## Later\n"
        "- Additional campus buildings and study halls.\n"
        "- Optional opt-in availability alerts.\n\n"
        "## Out of Scope\n"
        "- Physical seat sensors or cameras.\n"
        "- Seat reservations or holding desks."
    ),
    "financial-planning": (
        "## Financial Planning\n\n"
        "Illustrative pilot budget for validation only (not a verified projection; unpaid founder time tracked separately).\n\n"
        "| Item | Assumptions | Cost (INR / Free-tier) | Notes |\n"
        "| --- | --- | --- | --- |\n"
        "| Hosting & database | Free-tier web service + PostgreSQL | ₹0 | Verify free-tier sleep/row limits first |\n"
        "| Pilot QR table cards | ~10 printed table tents at ~₹30 (assumption) | ₹300 | Placed only with library approval |\n"
        "| Custom domain | Excluded during discovery pilot | Excluded | Optional post-pilot |\n\n"
        "- **Confirmed Revenue:** ₹0 (pre-pilot)\n"
        "- **Funding Hypothesis:** University library or student innovation micro-grant if pilot succeeds.\n"
        "- **Unknown:** Willingness of library administration to sponsor ongoing maintenance."
    ),
    "marketing-launch-plan": (
        "## Marketing & Launch Plan\n\n"
        "| Channel | Action | Metric / Assumption |\n"
        "| --- | --- | --- |\n"
        "| Library entrance | Approved QR flyer at quiet zone entry | ~200 scans over 2 weeks (assumption) |\n"
        "| Student societies | 2-minute demo to 2 engineering clubs | ~30 initial testers (assumption) |\n"
        "| In-app check-in prompt | Ask 'Was this status accurate?' | >=4.0/5 perceived accuracy target |\n\n"
        "- **Launch Message:** Find a quiet, powered study spot before you walk across campus."
    ),
    "execution-roadmap": (
        "## Execution Roadmap\n\n"
        "- [ ] Interview 15 campus library users and record anonymized pain patterns.\n"
        "- [ ] Request permission from one library coordinator for a 2-week QR table test.\n"
        "- [ ] Ship minimal single-library FastAPI board with 30-minute stale expiration.\n"
        "- [ ] Run 2-week pilot (~150–300 student visits assumption) and measure check-in freshness.\n"
        "- [ ] Make explicit go / revise / stop decision based on repeat usage and feedback."
    ),
    "startup-blueprint": (
        "## Startup Blueprint\n\n"
        "SeatScout helps campus students find quiet, power-equipped library desks using recent, timestamped QR check-ins. "
        "Start small in one library with zero hardware cost, and verify demand first: next step is conducting your first "
        "15 customer interviews before building automation."
    ),
    "chatbot": (
        "## Chatbot Discovery Summary\n\n"
        "Seeded example project **SeatScout** (campus library seat finder). Core assumptions remain unvalidated until "
        "15 student discovery interviews and library permission are completed."
    ),
}


async def ensure_sample_project_for_user(db: AsyncSession, user_id: str) -> Project | None:
    """Create the sample SeatScout project only if the user currently has zero projects."""
    existing = await db.execute(select(Project.id).where(Project.user_id == user_id).limit(1))
    if existing.scalar_one_or_none() is not None:
        return None

    return await create_project_with_builtin_modules(
        db,
        user_id=user_id,
        title="SeatScout",
        one_liner="Campus library seat finder helping students spot quiet powered desks with QR check-ins.",
        summary=(
            "Illustrative Venturelume sample workspace for SeatScout: pilot in one campus library using manual QR "
            "check-ins, starting with 15 student discovery interviews. Assumptions marked illustrative until tested."
        ),
        initial_module_contents=SAMPLE_SEED_CONTENTS,
        is_seed=True,
        pin=True,
    )
