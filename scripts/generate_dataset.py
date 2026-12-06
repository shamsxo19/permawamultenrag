"""Generate a realistic synthetic document set for both tenants.

Run from the project root:
    python -m scripts.generate_dataset

Writes data/generated/synthetic_docs.json. The output is deterministic (fixed
random seed), so anyone can regenerate the exact same dataset.

Design choices that matter for the security tests later:
  * Both companies have documents on the SAME topics (leave policy, budgets,
    incidents...) with DIFFERENT facts. A cross-tenant leak would show up as
    the wrong company's number in an answer, and semantic similarity alone
    would happily match the other company's document.
  * Every document has an access list: department + Admin, all staff, or
    Admin only (confidential). So role checks are exercised, not just tenants.
  * Every document carries one question whose answer appears only in that
    document. These become the retrieval-quality eval set (recall@k).
"""

import json
import random
from pathlib import Path

OUTPUT = Path("data/generated/synthetic_docs.json")
DOCS_PER_TENANT = 250
SEED = 42

TENANTS = {
    "Company A": {"departments": ["HR", "Finance"], "all_roles": ["HR", "Finance", "Admin"], "city": "Pune"},
    "Company B": {"departments": ["Engineering", "HR"], "all_roles": ["Engineering", "HR", "Admin"], "city": "Bengaluru"},
}

FIRST = ["Asha", "Rohan", "Meera", "Karan", "Priya", "Vikram", "Neha", "Arjun", "Sara", "Imran", "Leela", "Dev", "Nikhil", "Tara", "Farah", "Yusuf"]
LAST = ["Iyer", "Shah", "Khan", "Rao", "Mehta", "Das", "Nair", "Gupta", "Singh", "Kapoor", "Bose", "Menon"]
TEAMS = ["Sales", "Support", "Marketing", "Operations", "Platform", "Mobile", "Data", "Payments", "Logistics", "Design", "Legal", "Procurement"]
YEARS = [2023, 2024, 2025, 2026]
QUARTERS = ["Q1", "Q2", "Q3", "Q4"]
SERVICES = ["checkout-api", "auth-service", "search-indexer", "billing-worker", "notification-hub", "inventory-sync", "report-builder", "user-profile", "media-cdn", "ledger-core"]
VENDORS = ["Northwind Supplies", "Bluepeak Cloud", "Crestline Logistics", "Orbit Analytics", "Harbor Security", "Lumen Print Works", "Vertex Telecom", "Greenleaf Catering"]
TECH = ["PostgreSQL", "Redis", "Kafka", "gRPC", "Go", "Rust", "Kubernetes", "Terraform", "TypeScript", "Elasticsearch"]
MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]


def person(rng):
    return f"{rng.choice(FIRST)} {rng.choice(LAST)}"


def money(rng, lo, hi, step=1000):
    return f"Rs {rng.randrange(lo, hi, step):,}"


# --- Topic builders ---------------------------------------------------------
# Each returns (title, fact_sentences, question, answer). The answer string
# appears verbatim in the fact sentences.

def hr_leave(rng, t):
    team, days, carry = rng.choice(TEAMS), rng.randint(15, 30), rng.randint(3, 10)
    return (f"Annual leave policy for the {team} team",
            [f"Members of the {team} team receive {days} days of paid annual leave per calendar year.",
             f"Up to {carry} unused days may be carried over into the following year."],
            f"How many days of paid annual leave does the {team} team get?", f"{days} days")

def hr_parental(rng, t):
    year, weeks = rng.choice(YEARS), rng.randint(12, 30)
    return (f"Parental leave policy {year}",
            [f"From {year}, primary caregivers are entitled to {weeks} weeks of fully paid parental leave."],
            f"How many weeks of paid parental leave did the {year} policy give primary caregivers?", f"{weeks} weeks")

def hr_remote(rng, t):
    team, days = rng.choice(TEAMS), rng.randint(1, 4)
    return (f"Hybrid work arrangement for {team}",
            [f"The {team} team may work remotely up to {days} days per week, with core hours from 11:00 to 16:00."],
            f"How many remote days per week are allowed for the {team} team?", f"{days} days per week")

def hr_review(rng, t):
    year, month, team = rng.choice(YEARS), rng.choice(MONTHS), rng.choice(TEAMS)
    return (f"{year} performance review cycle for {team}",
            [f"Self-assessments for the {team} team in {year} are due by the end of {month}, and calibration meetings follow two weeks later."],
            f"When are {team} self-assessments due in the {year} review cycle?", f"end of {month}")

def hr_survey(rng, t):
    year, team, pct = rng.choice(YEARS), rng.choice(TEAMS), rng.randint(48, 93)
    return (f"{year} employee engagement survey results for {team}",
            [f"Overall satisfaction in the {team} team was {pct}% in the {year} engagement survey.",
             "The lowest scoring area was career growth, followed by cross-team communication."],
            f"What was the {team} team's satisfaction score in the {year} survey?", f"{pct}%")

def hr_hiring(rng, t):
    team, n, owner = rng.choice(TEAMS), rng.randint(2, 15), person(rng)
    return (f"Hiring plan for the {team} team",
            [f"The {team} team plans to hire {n} people this year, and the hiring manager is {owner}."],
            f"Who is the hiring manager for the {team} team?", owner)

def hr_relocation(rng, t):
    amt = money(rng, 50000, 300000, 5000)
    year = rng.choice(YEARS)
    return (f"Relocation assistance policy {year}",
            [f"Employees relocating to {t['city']} receive a one-time relocation allowance of {amt} under the {year} policy."],
            f"What relocation allowance did the {year} policy provide?", amt)

def fin_budget(rng, t):
    q, year, team = rng.choice(QUARTERS), rng.choice(YEARS), rng.choice(TEAMS)
    amt = money(rng, 500000, 9000000, 50000)
    return (f"{team} budget for {q} {year}",
            [f"The approved operating budget for {team} in {q} {year} is {amt}.",
             "Any spend above the approved budget requires sign-off from the finance controller."],
            f"What is the approved {team} budget for {q} {year}?", amt)

def fin_expense(rng, t):
    team, limit = rng.choice(TEAMS), money(rng, 2000, 20000, 500)
    return (f"Expense reimbursement rules for {team}",
            [f"{team} staff may claim meals and local travel up to {limit} per month without pre-approval."],
            f"What is the monthly expense limit without pre-approval for {team}?", limit)

def fin_vendor(rng, t):
    vendor, year = rng.choice(VENDORS), rng.choice(YEARS)
    amt = money(rng, 200000, 5000000, 10000)
    return (f"Contract summary: {vendor} ({year})",
            [f"The {year} contract with {vendor} is valued at {amt} and renews automatically unless cancelled 60 days in advance."],
            f"What is the value of the {year} contract with {vendor}?", amt)

def fin_insurance(rng, t):
    year, cover = rng.choice(YEARS), money(rng, 300000, 1500000, 50000)
    return (f"Group medical insurance plan {year}",
            [f"The {year} group medical insurance plan covers each employee up to {cover} per year, including dependants."],
            f"What is the yearly coverage of the {year} medical insurance plan?", cover)

def fin_audit(rng, t):
    year, n, owner = rng.choice(YEARS), rng.randint(2, 12), person(rng)
    return (f"Internal audit findings {year}",
            [f"The {year} internal audit raised {n} findings, and remediation is owned by {owner}."],
            f"How many findings did the {year} internal audit raise?", f"{n} findings")

def fin_travel(rng, t):
    city = rng.choice(["Mumbai", "Delhi", "Chennai", "Hyderabad", "Singapore", "Dubai", "London"])
    per_diem = money(rng, 1500, 12000, 250)
    return (f"Travel per diem for {city}",
            [f"The daily per diem for business travel to {city} is {per_diem}, covering meals and local transport."],
            f"What is the per diem for travel to {city}?", per_diem)

def eng_postmortem(rng, t):
    svc, mins, month, year = rng.choice(SERVICES), rng.randint(7, 240), rng.choice(MONTHS), rng.choice(YEARS)
    cause = rng.choice(["an expired TLS certificate", "a bad config push", "connection pool exhaustion", "a slow database migration", "a memory leak in a dependency", "a DNS misconfiguration"])
    return (f"Incident postmortem: {svc} outage, {month} {year}",
            [f"In {month} {year}, {svc} was unavailable for {mins} minutes.",
             f"The root cause was {cause}."],
            f"What was the root cause of the {month} {year} {svc} outage?", cause)

def eng_adr(rng, t):
    svc, tech, year = rng.choice(SERVICES), rng.choice(TECH), rng.choice(YEARS)
    return (f"Architecture decision: {tech} for {svc} ({year})",
            [f"In {year} the team decided to adopt {tech} for {svc}, mainly to reduce operational overhead."],
            f"Which technology was chosen for {svc} in the {year} architecture decision?", tech)

def eng_oncall(rng, t):
    svc, hours, owner = rng.choice(SERVICES), rng.choice([8, 12, 24, 48, 168]), person(rng)
    return (f"On-call rotation for {svc}",
            [f"On-call shifts for {svc} last {hours} hours, and the escalation contact is {owner}."],
            f"Who is the on-call escalation contact for {svc}?", owner)

def eng_slo(rng, t):
    svc = rng.choice(SERVICES)
    slo = rng.choice(["99.5%", "99.9%", "99.95%", "99.99%"])
    p95 = rng.randint(80, 900)
    return (f"Service level objectives for {svc}",
            [f"{svc} targets {slo} monthly availability and a p95 latency of {p95} ms."],
            f"What is the p95 latency target for {svc}?", f"{p95} ms")

def eng_review(rng, t):
    team, n = rng.choice(TEAMS), rng.randint(1, 3)
    return (f"Code review guidelines for the {team} engineering group",
            [f"Pull requests in the {team} group need {n} approving review(s) before merging, and must pass CI."],
            f"How many approving reviews do {team} pull requests need?", f"{n} approving review")

def eng_patch(rng, t):
    sev, days = rng.choice(["critical", "high", "medium"]), rng.randint(1, 30)
    svc = rng.choice(SERVICES)
    return (f"Security patching policy: {sev} issues in {svc}",
            [f"{sev.capitalize()} vulnerabilities in {svc} must be patched within {days} days of disclosure."],
            f"Within how many days must {sev} vulnerabilities in {svc} be patched?", f"{days} days")

def all_holidays(rng, t):
    year = rng.choice(YEARS)
    n = rng.randint(9, 16)
    return (f"Company holiday calendar {year}",
            [f"The {year} holiday calendar for the {t['city']} office has {n} public holidays."],
            f"How many public holidays are in the {year} holiday calendar?", f"{n} public holidays")

def all_townhall(rng, t):
    q, year, speaker = rng.choice(QUARTERS), rng.choice(YEARS), person(rng)
    return (f"All-hands summary {q} {year}",
            [f"The {q} {year} all-hands was opened by {speaker}, who presented the quarterly highlights."],
            f"Who opened the {q} {year} all-hands?", speaker)

def adm_board(rng, t):
    month, year = rng.choice(MONTHS), rng.choice(YEARS)
    amt = money(rng, 10000000, 90000000, 1000000)
    return (f"Board meeting minutes, {month} {year} (confidential)",
            [f"At the {month} {year} board meeting, the board approved a capital expenditure of {amt}."],
            f"What capital expenditure did the board approve in {month} {year}?", amt)

def adm_acquisition(rng, t):
    target, year = rng.choice(VENDORS), rng.choice(YEARS)
    amt = money(rng, 50000000, 900000000, 5000000)
    return (f"Acquisition discussion: {target} ({year}, confidential)",
            [f"Leadership is evaluating an acquisition of {target} at an indicative valuation of {amt}."],
            f"What indicative valuation is being considered for acquiring {target}?", amt)

def adm_restructure(rng, t):
    team, n, year = rng.choice(TEAMS), rng.randint(3, 40), rng.choice(YEARS)
    return (f"Restructuring plan for {team}, {year} (confidential)",
            [f"The {year} restructuring plan reduces the {team} team by {n} positions."],
            f"By how many positions does the {year} plan reduce the {team} team?", f"{n} positions")


DEPT_TOPICS = {
    "HR": [hr_leave, hr_parental, hr_remote, hr_review, hr_survey, hr_hiring, hr_relocation],
    "Finance": [fin_budget, fin_expense, fin_vendor, fin_insurance, fin_audit, fin_travel],
    "Engineering": [eng_postmortem, eng_adr, eng_oncall, eng_slo, eng_review, eng_patch],
}
ALL_STAFF_TOPICS = [all_holidays, all_townhall]
ADMIN_TOPICS = [adm_board, adm_acquisition, adm_restructure]

FILLER = {
    "HR": [
        "This policy applies to all permanent employees and to contractors where their agreement says so.",
        "Managers should discuss any exceptions with their HR business partner before making commitments.",
        "Requests are submitted through the people portal and are normally answered within five working days.",
        "Where local law gives a better entitlement, local law takes precedence over this document.",
        "Questions about this document can be raised in the monthly HR office hours.",
        "Records are kept for the period required by law and then deleted.",
        "Team leads are responsible for making sure new joiners read this document in their first week.",
        "Feedback from the last review was used to simplify the approval steps described here.",
    ],
    "Finance": [
        "All amounts are exclusive of applicable taxes unless stated otherwise.",
        "Receipts must be uploaded within thirty days, or the claim may be rejected.",
        "The finance controller reviews these figures every month and reports variances to leadership.",
        "Purchase orders above the delegated limit need two approvals from different cost centres.",
        "Figures in this document are reconciled against the general ledger at quarter end.",
        "Late submissions delay the monthly close and should be avoided.",
        "Any change to vendor bank details must be verified by phone before payment.",
        "This summary is derived from the signed documents held by the finance team.",
    ],
    "Engineering": [
        "Changes are rolled out behind feature flags and monitored on the service dashboard.",
        "Runbooks for this service live in the engineering wiki and are reviewed every quarter.",
        "Alerts page the primary on-call engineer first and escalate after fifteen minutes.",
        "All production changes go through the standard deployment pipeline with automated tests.",
        "Follow-up actions are tracked as tickets with an owner and a due date.",
        "Metrics are retained for thirteen months to allow year-over-year comparison.",
        "The design was reviewed by the architecture group before implementation began.",
        "Load tests were run against a staging environment that mirrors production capacity.",
    ],
    "General": [
        "This document is shared with every employee of the company.",
        "Please reach out to your manager if anything here is unclear.",
        "Updates to this document are announced on the internal newsletter.",
        "Office facilities and IT support are available during normal business hours.",
    ],
    "Admin": [
        "This document is restricted to the leadership team and must not be forwarded.",
        "Discussion points are summarized and do not represent final decisions unless stated.",
        "Legal counsel reviewed the material before it was presented.",
        "Further detail is available from the office of the CEO on request.",
    ],
}


def build_body(rng, title, facts, filler_bank, tenant_name):
    """A few paragraphs of realistic filler with the key facts in the middle,
    so the fact lands in one chunk among several."""
    filler = rng.sample(filler_bank, k=min(len(filler_bank), rng.randint(5, 8)))
    intro = f"{title}. This document is maintained by {tenant_name} and describes the current arrangements."
    mid = len(filler) // 2
    owner, reviewer = person(rng), person(rng)
    contacts = (f"The document owner is {owner} and it was last reviewed by {reviewer} "
                f"in {rng.choice(MONTHS)} {rng.choice(YEARS)}. Earlier versions are archived and no longer apply.")
    paragraphs = [intro, " ".join(filler[:mid]), " ".join(facts), " ".join(filler[mid:]), contacts]
    return "\n".join(paragraphs)


def generate():
    rng = random.Random(SEED)
    docs = []
    for tenant_name, t in TENANTS.items():
        titles = set()
        while len([d for d in docs if d["tenant"] == tenant_name]) < DOCS_PER_TENANT:
            roll = rng.random()
            if roll < 0.10:
                builder, roles, bank = rng.choice(ALL_STAFF_TOPICS), t["all_roles"], FILLER["General"]
                access = "all_staff"
            elif roll < 0.20:
                builder, roles, bank = rng.choice(ADMIN_TOPICS), ["Admin"], FILLER["Admin"]
                access = "admin_only"
            else:
                dept = rng.choice(t["departments"])
                builder, roles, bank = rng.choice(DEPT_TOPICS[dept]), [dept, "Admin"], FILLER[dept]
                access = dept
            title, facts, question, answer = builder(rng, t)
            if title in titles:
                continue  # titles are unique per tenant, so every eval question has one right document
            titles.add(title)
            docs.append({
                "tenant": tenant_name,
                "title": title,
                "roles": roles,
                "access": access,
                "content": build_body(rng, title, facts, bank, tenant_name),
                "eval_question": question,
                "eval_answer": answer,
            })
    return docs


def main() -> None:
    docs = generate()
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(docs, indent=2), encoding="utf-8")
    from collections import Counter
    print(f"Wrote {len(docs)} documents to {OUTPUT}")
    for (tenant, access), n in sorted(Counter((d["tenant"], d["access"]) for d in docs).items()):
        print(f"  {tenant:<10} {access:<12} {n}")


if __name__ == "__main__":
    main()
