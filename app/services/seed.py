"""Seed helper using the approved SeatScout campus library seat finder sample across 7 core modules."""

from app.models import Project
from app.services.projects import create_project_with_builtin_modules
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

SAMPLE_SEED_CONTENTS: dict[str, str] = {
    "idea-customer": (
        "## Idea & Customer\n\n"
        "SeatScout is a campus library seat finder helping students spot quiet, power-equipped desks via recent QR check-ins before walking across campus.\n\n"
        "- **Core Concept:** Single-library seat status web board updated through manual QR check-ins (zero physical sensors).\n"
        "- **Primary Customer:** Regular campus library students and commuter undergraduates.\n"
        "- **Core Need:** Quickly locate an open quiet desk with a power outlet during mid-day peaks and exam weeks.\n"
        "- **Frequency:** ~3–5 visits per week (illustrative assumption to verify).\n"
        "- **Current Workarounds:** Walking floor-to-floor (~10–15 min illustrative assumption), messaging friends in group chats, or leaving notebooks to hold spots.\n"
        "- **Evidence Status:** Not yet interviewed (0 interviews recorded).\n\n"
        "### Top 3 Assumptions to Test\n"
        "- **Assumption:** Seat-hunting during peak hours happens often enough that students want a pre-arrival check.\n"
        "- **Assumption:** Students will submit brief QR check-ins without monetary incentives.\n"
        "- **Assumption:** Campus library staff will permit non-invasive QR cards at study tables for a 2-week trial."
    ),
    "market-competitors": (
        "## Market & Competitors\n\n"
        "- **TAM (Illustrative assumption):** 4,000+ higher-ed & campus libraries needing drop-in quiet study visibility.\n"
        "- **SAM (Illustrative assumption):** ~25 regional commuter universities where mid-day library crowding peaks.\n"
        "- **SOM (Illustrative assumption):** ~300 daily pilot users at 1 campus library (25% reach of ~1,200 weekly regulars; 0 paying customers).\n\n"
        "### Research Needed\n"
        "- Verify actual campus enrollment and library gate footfall counts.\n"
        "- Confirm approval authority with library operations leadership.\n\n"
        "### Competitor Comparison Matrix\n"
        "| Criteria | SeatScout | Library Room Portal | IoT Desk Sensors | Campus Group Chats |\n"
        "| --- | --- | --- | --- | --- |\n"
        "| Drop-in quiet desks | Instant status & freshness age | Group rooms only | Desk occupancy only | Ad-hoc texts |\n"
        "| Zero hardware | Software-only QR web flow | Web portal | Expensive sensor installs | Free chats |\n"
        "| Power & quiet filters | Quiet zone + outlet tags | Floor schedule only | Raw seat counts | Unstructured |\n"
        "| Student crowdsource | Quick 2-tap QR check-in | Admin-only updates | Hardware dependent | Depends on friends inside |\n\n"
        "- **Differentiation Hypothesis:** Keeping drop-in seat updates clearly timestamped without hardware gives students faster pre-walk confidence than room portals or group chats."
    ),
    "business-model": (
        "## Business Model\n\n"
        "- **Key Partners:** Campus library staff and student academic societies.\n"
        "- **Key Activities:** Maintain check-in freshness expiration and filter stale reports cleanly.\n"
        "- **Key Resources:** Library floor zone map and voluntary student check-in participation.\n"
        "- **Value Propositions:** Find available quiet or powered library seats in seconds without hardware sensors.\n"
        "- **Customer Relationships:** Lightweight accuracy thumbs-up/down feedback inside the check-in flow.\n"
        "- **Channels:** Approved library entrance QR flyers and engineering/study student club channels.\n"
        "- **Customer Segments:** Daily campus library users, commuter students between classes, and library operations staff.\n"
        "- **Cost Structure:** Free-tier hosting ($0/month target) plus illustrative printed table QR cards (~₹300 assumption).\n"
        "- **Revenue Streams:** Pre-revenue pilot ($0 confirmed); post-validation campus library or student-affairs micro-grant hypothesis."
    ),
    "validation-interviews": (
        "## Validation & Interviews\n\n"
        "### Experiments\n"
        "| Hypothesis (assumption) | Method | Success criterion | Result | Decision |\n"
        "| --- | --- | --- | --- | --- |\n"
        "| Regular library users repeatedly lose time hunting for seats | Interview 15 students | 8 of 15 describe seat-hunting friction unprompted | Not tested | Prepare interviews |\n"
        "| Students will submit brief QR check-ins during a 1-library trial | 2-week single-library manual QR prototype | >=60% of check-ins stay accurate within 30 min (assumption) | Not tested | Run after interviews |\n"
        "| Students check the board before walking across campus | Repeat visit check during week 2 | >=40% returning pilot visitors (illustrative target) | Not tested | Post-pilot check |\n\n"
        "### Behavioral Interview Script\n"
        "Target sample (assumption): Interview 15 campus library users before building production features. Keep notes anonymized (Student #1, Commuter A).\n\n"
        "1. Tell me about the last time you went to the campus library to study.\n"
        "2. How did you decide which floor or area to walk to first?\n"
        "3. What happened the last time your preferred seats were all full?\n"
        "4. Have you tried anything else to check crowding beforehand?"
    ),
    "mvp-tech-stack": (
        "## MVP & Tech Stack\n\n"
        "- **Pilot Goal:** Test whether single-library manual QR check-ins stay fresh enough to help students pick open quiet seats.\n\n"
        "### Build Now\n"
        "- Single pilot campus library floor map with quiet and power-outlet filters.\n"
        "- Timestamped QR check-in buttons (Available, Mostly full, Full).\n"
        "- Automatic staleness expiry marking unrefreshed zones Unknown after 30 minutes.\n\n"
        "### Later\n"
        "- Additional campus library branches and study halls.\n"
        "- Opt-in seat opening alerts during finals week.\n\n"
        "### Out of Scope\n"
        "- Physical occupancy sensors, cameras, or Bluetooth beacons.\n"
        "- Holding or reserving drop-in study desks remotely.\n\n"
        "### Tech Architecture\n"
        "| Layer | Choice | Rationale |\n"
        "| --- | --- | --- |\n"
        "| Frontend | Jinja2 + minimal JS | Fast mobile-friendly QR landing and filter controls |\n"
        "| Backend | Python FastAPI | Clean validation, fast iteration, free-tier compatible |\n"
        "| Database | PostgreSQL | Reliable storage for floor zones, reports, and timestamps |\n"
        "| Availability | Manual QR check-ins | Zero hardware spend required for one-library pilot |"
    ),
    "execution-roadmap": (
        "## Execution Roadmap\n\n"
        "- [ ] **1. Validate Problem (Discovery):** Conduct 15 anonymized interviews with library regulars and obtain one library coordinator's permission. | Owner: Founder | Target: Week 1 | Priority: High | Depends on: None | Branches: Interview 15 Students, Library Staff Approval\n"
        "- [ ] **2. Prepare Single-Library Pilot Spec (Build):** Finalize zone map, QR table card print layout, and 30-minute staleness expiry logic. | Owner: Founder | Target: Week 2 | Priority: High | Depends on: 1. Validate Problem | Branches: QR Check-in API, Quiet & Power Filters\n"
        "- [ ] **3. Run 2-Week QR Library Trial (Pilot):** Deploy table QR cards at one campus library and monitor report freshness and repeat usage. | Owner: Founder | Target: Weeks 3–4 | Priority: Medium | Depends on: 2. Prepare Single-Library Pilot Spec | Branches: Print 40 Table Cards, Track Repeat Check-ins\n"
        "- [ ] **4. Evidence Go / Revise Gate (Decision):** Review interview notes and pilot freshness against success criteria before expanding to a second branch. | Owner: Founder | Target: Week 4 | Priority: High | Depends on: 3. Run 2-Week QR Library Trial | Branches: Freshness Audit, Campus Expansion Decision"
    ),
    "launch-plan": (
        "## Launch Plan\n\n"
        "- **Launch Message:** Find a quiet, powered library desk before you walk across campus.\n\n"
        "### Phase 1: Beta Cohort\n"
        "- Days 1–7 (Assumption): Share with 15–20 interviewed study regulars for baseline feedback.\n\n"
        "### Phase 2: Single-Library QR Rollout\n"
        "- Days 8–14 (Assumption): Place approved table cards across primary quiet/power zones.\n\n"
        "### Phase 3: Midterms & Finals Check\n"
        "- Days 15–30 (Assumption): Evaluate peak-week check-in accuracy and library staff feedback.\n\n"
        "### Acquisition Channels\n"
        "| Channel | Action | Metric / Assumption |\n"
        "| --- | --- | --- |\n"
        "| Library entrance & desks | Place approved QR flyer at quiet zone tables | Effort: Low · Impact: High |\n"
        "| Student engineering & study clubs | 2-minute live walk-through for members | Effort: Low · Impact: Medium |\n"
        "| Post-check-in accuracy prompt | Ask 'Was this status still accurate?' | Effort: Medium · Impact: High |\n\n"
        "### Launch Checklist\n"
        "- [ ] Print trial QR table cards after confirming library approval\n"
        "- [ ] Set up simple campus student-group announcement template\n"
        "- [ ] Confirm stale report expiry behaves cleanly past 30 minutes\n"
        "- [ ] Review anonymized pilot check-in feedback after Week 1"
    ),
}

OPTIONAL_FINANCIAL_PLANNING_TEMPLATE = (
    "## Financial Planning\n\n"
    "Illustrative pilot budget for validation only (not a verified financial forecast; unpaid founder time excluded).\n\n"
    "| Item | Assumptions | Cost (Free-tier / INR) | Notes |\n"
    "| --- | --- | --- | --- |\n"
    "| Hosting & database | Free-tier web service + PostgreSQL | ₹0 | Verify free-tier sleep and row limits first |\n"
    "| Printed QR table cards | ~10 table tents at ~₹30 (illustrative assumption) | ₹300 | Placed only with site approval |\n"
    "| Custom domain | Excluded during pilot | Excluded | Optional after validation |\n\n"
    "- **Confirmed Revenue:** ₹0 (pre-pilot)\n"
    "- **Funding Hypothesis:** University innovation micro-grant or campus sponsorship post-validation.\n"
    "- **Unknown:** Willingness of institutional sponsors to fund ongoing operations."
)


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
