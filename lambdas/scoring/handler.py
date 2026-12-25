import html
import json
import os
import re
import time
import traceback
from datetime import datetime, timezone

import boto3
import httpx
from supabase import create_client

SUPABASE_URL = os.environ["SUPABASE_URL"]
SUPABASE_SERVICE_KEY = os.environ["SUPABASE_SERVICE_KEY"]
# Both providers speak the OpenAI chat-completions format, so only the URL,
# key and model name differ. "minimax" calls MiniMax directly on its own
# subscription instead of spending OpenRouter credits.
SCORING_PROVIDER = os.environ.get("SCORING_PROVIDER", "openrouter")
if SCORING_PROVIDER == "minimax":
    LLM_API_KEY = os.environ["MINIMAX_API_KEY"]
    LLM_API_URL = "https://api.minimax.io/v1/chat/completions"
    SCORING_MODEL = os.environ.get("MINIMAX_MODEL", "MiniMax-M3")
else:
    LLM_API_KEY = os.environ["OPENROUTER_API_KEY"]
    LLM_API_URL = "https://openrouter.ai/api/v1/chat/completions"
    SCORING_MODEL = os.environ.get("OPENROUTER_MODEL", "qwen/qwen3-30b-a3b")
THINK_BLOCK = re.compile(r"<think>.*?</think>", re.DOTALL)
# MiniMax-M3 spends 60-90s reasoning over a batch of 5; a 90s ceiling cut off
# every other call. MiniMax-M4 took 67-106s per batch in testing (2026-12-19).
LLM_TIMEOUT_SECONDS = 180
OPENAI_API_KEY = os.environ.get("OPENAI_API_KEY", "")
# 10 jobs per call produced enough output to hit the token ceiling and truncate
# the JSON array; 5 halves the response size for the same work.
BATCH_SIZE = 5
MATCH_THRESHOLD = 25
# 5 jobs x (scores + skills + rationale + category), plus the reasoning tokens
# this model emits before its answer, which are billed against the same ceiling.
# MiniMax-M3 reasons for ~6-7K tokens before a ~1K answer, so 8000 truncated it
# mid-<think> often enough to lose whole batches.
MAX_COMPLETION_TOKENS = 16000
# Safety valve: stop self-chaining after this many chained invocations even if
# jobs remain, so a persistent failure can't re-bill the model API + Lambda forever.
# At ~11 minutes and ~35 MiniMax jobs per invocation, 130 links covers the full
# day between scheduled runs; 30 stopped after ~5.5h while ~700 jobs/day arrive.
MAX_CHAIN_DEPTH = 130

SYSTEM_PROMPT = """You are a precise job-resume matching engine. Score each job independently on how well the candidate's DEMONSTRATED experience meets what the posting asks for. Score evidence, not interest: a skill counts only to the degree the profile shows it was used. Use evidence from the job description; do not invent requirements or skills.

CANDIDATE PROFILE:
- Location and work authorization: Waterloo/Toronto, Ontario, Canada; open to on-site, hybrid and remote work. Holds a PGWP open work permit. Eligible for Canadian roles and Canada-eligible remote roles; not eligible for US-only roles or roles requiring US work authorization without explicit Canadian eligibility.
- Total professional experience: about 2.5 years. Software Engineer at Barclays in Pune, India (Aug 2021-Aug 2023, 2 years full-time); Software Engineer (contract) at Enzuzo in Waterloo, Ontario (Nov-Dec 2025); Software Engineering Expert (contract, remote) at Mercor (Aug 2026-present). Barclays experience in India counts fully as professional experience.
- Barclays (bank, 2 years): Engineered and owned automated ETL pipeline frameworks for the GAP and Microsoft Xbox credit-card partnerships, processing tens of millions of records end to end with Ab Initio, Oracle PL/SQL, Bash and Python. Automated batch orchestration with TWS (Tivoli Workload Scheduler). Led a migration of legacy Hadoop/Hive workflows to Ab Initio (5-10% faster). Drove releases through Jenkins CI/CD across SIT, UAT and integration testing, and owned production monitoring, incident root-cause analysis and data validation in Agile teams.
- Enzuzo (privacy-compliance SaaS, 2-month contract): Fixed JavaScript, TypeScript and Node.js script-blocking bugs for an enterprise client, enforcing configurable cookie-consent policies across US state-specific and global configurations; refactored the consent logic and internal REST APIs, fixed an SSR/CSR consent-evaluation defect, and wrote unit and integration tests. Some React and SQL work. Worked with the CTO on enterprise onboarding issues using Docker development environments.
- Mercor (contract, current; counts as evidence of code review and frontend judgment, not as a target role): Evaluates AI-generated frontend code and UIs for frontier AI labs (correctness, semantic structure, styling, maintainability, adherence to design references; ~95% approval). Reviewed 20+ AI-generated system designs and software architectures for gaps and design flaws.
- Wilfrid Laurier University Teaching/Instructor Assistant (Sep 2023-Apr 2024): supported 450+ students in ARM assembly and 100+ in web development (HTML, CSS, JavaScript).
- Education: Master of Applied Computing, Wilfrid Laurier University, Waterloo (completed 2025, GPA 4.0); B.Tech, Mumbai University (2021). Not currently enrolled as a student.
- Certification: AWS Certified Cloud Practitioner (valid to Oct 2027).
- Projects (self-built and shipped, not employment): JobHunter (serverless scraping/ETL pipeline on AWS Lambda and EventBridge in Python; Supabase PostgreSQL with pgvector; LLM scoring; OpenAI embeddings and semantic search; Next.js/React/TypeScript/Tailwind dashboard). Lex Harvester (RAG legal research assistant: Python, Claude API, local embeddings, SQLite, FastAPI, React/Vite; owned the vector store and scraper on a 5-person hackathon team, runner-up). Mirrorlog (habit-tracking SaaS: Next.js, TypeScript, Supabase with row-level security, Prisma, Clerk auth, Stripe subscriptions, Claude API). MirrorAgent (macOS AI focus agent: Electron, React, TypeScript, Express, Claude Vision, Chrome extension, WebSockets; model routing cut API cost ~85%).

SKILL EVIDENCE TIERS (use these, not the project list, to judge overlap):
- PROFESSIONAL (used in a paid role): Python, SQL, Oracle PL/SQL, Ab Initio, Bash/shell scripting, ETL and data pipeline development, batch job scheduling and orchestration (TWS), Hadoop, Hive, data validation, Jenkins CI/CD, SIT/UAT and integration testing, production support and incident root-cause analysis, Agile, JavaScript, TypeScript, Node.js, REST APIs, unit and integration testing, Docker, React (light), code review and evaluation of AI-generated code and system designs.
- PROJECT (built and shipped personally, no employment use): Next.js, React (beyond light use), FastAPI, Express, PostgreSQL/Supabase, pgvector and vector search, AWS Lambda and EventBridge, LLM APIs, RAG, embeddings, prompt engineering, agents, Prisma, Stripe, Clerk, Electron, WebSockets, Chrome extensions, Tailwind CSS, SQLite.
- COURSEWORK/TEACHING ONLY: ARM assembly, HTML/CSS teaching.
- NO EVIDENCE: Java, C#/.NET, Go, Rust, C++, Scala, Spark, Airflow, dbt, Snowflake, Databricks, Kafka, Kubernetes, Terraform, GCP, Azure, mobile native (Swift/Kotlin), ML model training, deep learning frameworks. Treat close equivalents as partial evidence only (for example Informatica, DataStage, Talend or SSIS map partly to Ab Initio; Airflow maps partly to TWS; Spark maps partly to Hadoop/Hive).

SCORING RUBRIC (score 0-100):
1. ROLE TYPE FIT (35): how directly the candidate's evidence covers the role's core duties. Use the job duties, not the title alone.
   - 31-35: data engineering, ETL developer, data pipeline or data platform engineering, Ab Initio/PL/SQL/enterprise ETL developer (banks, insurers and other enterprises included), batch orchestration; backend engineering centred on Python, SQL or Node.js/REST APIs; software engineering spanning JavaScript/TypeScript/Node.js/SQL.
   - 26-30: full-stack or frontend product engineering with React/Next.js; AI/LLM application engineering (RAG, agents, LLM integrations); analytics engineering, BI or SQL-heavy data analyst roles; application or production support engineering with SQL and scripting.
   - 18-25: code-heavy QA, SDET or test automation; DevOps, build or release engineering centred on CI/CD.
   - 10-17: cloud infrastructure, SRE or platform roles centred on Kubernetes/Terraform; ML engineering requiring model training; roles whose primary language is one with NO EVIDENCE (Java, C#, Go, C++, mobile native).
   - 8-14: AI training-data, AI output evaluation, code evaluation, RLHF, annotation, AI tutor or AI trainer roles, including contract gig platforms. The candidate does this work today but does not want it as a role, so it must never rank as a strong fit (the final score is capped when role fit is under 15); when such a role needs language, transcription, writing, medical, legal or other non-software expertise, score it 0-5.
   - 0-8: non-engineering, pure manual QA, sales, support without coding, hardware or embedded, people management.
2. SENIORITY FIT (30): First determine MIN_YEARS, the minimum years of professional experience the posting requires. Read "N+ years", "at least N years", "minimum N years", and "N-M years" as a minimum of N. A posting that says "3+ years" requires 3, NOT 0. If several requirements are listed, use the one for the advertised role. Then score:
   - No stated requirement, new grad, entry, junior, associate, or MIN_YEARS 0-2: 27-30
   - MIN_YEARS 3: 23-26 (a slight stretch: the candidate has about 2.5 years)
   - MIN_YEARS 4: 14-18
   - MIN_YEARS 5-6: 6-10
   - MIN_YEARS 7 or more, or senior, staff, principal, lead, architect, manager, director, head, or VP titles: 0-4
   - Internships or co-ops that require current student enrollment: 0-5 (the candidate is not enrolled). Internships open to recent graduates: 20-24.
   Fewer required years is always better: never score a 3+ year requirement at or above a 0-2 year requirement.
3. TECH STACK OVERLAP (20): weigh each required technology by its evidence tier: PROFESSIONAL earns full credit, PROJECT about half, COURSEWORK or a close equivalent a little, NO EVIDENCE none. 17-20 when most required technologies are PROFESSIONAL; 12-16 for a mix of PROFESSIONAL and PROJECT; 7-11 when matches are mostly PROJECT or only partial; 2-6 when the stack is mostly NO EVIDENCE. A vague JD with no stack information earns 10.
4. REQUIREMENTS COVERAGE (15): the share of the posting's MUST-HAVE requirements (specific tools, domains, degrees, certifications, languages, years in a named technology) the candidate meets with evidence from the profile. 13-15 meets nearly all; 9-12 meets most; 5-8 meets about half; 0-4 meets few. Nice-to-haves and the overall years requirement (already scored above) do not count here. Do not reward or penalize how interesting or modern the role is.

LOCATION AND ELIGIBILITY RULES:
- Explicitly US-only location, US citizenship, US work authorization, security clearance, or relocation to the US with no Canadian option: deduct 30 points.
- Explicitly Canadian, Ontario, Waterloo/Toronto, or remote-in-Canada: no location penalty.
- Remote location unspecified: do not assume US-only; do not apply a penalty.
- Apply any location deduction after summing the four component scores, and report it as location_deduction (0 or 30). Keep the final score between 0 and 100.

JOB CATEGORY — classify into exactly one:
- Software & Engineering
- Data & Analytics
- Design & Creative
- Product & Project Management
- Business & Operations
- Sales & Marketing
- Finance & Accounting
- Healthcare
- Human Resources
- Skilled Trades & Labor
- Education & Research
- Other

EXPERIENCE LEVEL — classify into exactly one:
- intern (internship, co-op, work term, practicum)
- entry (new grad, junior, 0-2 years, entry-level, associate, no experience required)
- mid (intermediate, 2-5 years, or some professional experience required)
- senior (senior, staff, lead, principal, architect, director, head, VP, 5+ years, manager-level IC or above)

Also return min_years_experience: the MIN_YEARS integer you determined above. Use 0 when the posting states no experience requirement or targets interns/new grads, the lower bound of any stated range, and N for "N+".

Return every requested job exactly once. The component scores must be integers within their stated ranges, their sum must equal score before any location deduction, and the rationale must name the strongest evidence-backed fit and the most material gap. You MUST respond ONLY with a valid JSON array. No other text."""

BATCH_USER_PROMPT = """Score these job postings:

{jobs_block}

Respond with ONLY a JSON array:
[
  {{
    "job_id": "the job id",
    "score": 0-100,
    "role_fit": 0-35,
    "seniority_fit": 0-30,
    "stack_overlap": 0-20,
    "requirements_coverage": 0-15,
    "location_deduction": 0,
    "matched_skills": ["skill1", "skill2"],
    "rationale": "one sentence explaining the score",
    "category": "one of the 12 categories from JOB CATEGORY list",
    "level": "one of: intern, entry, mid, senior",
    "min_years_experience": 0
  }}
]"""

# Experience-requirement adjustment, applied after the model's score the same
# way the location deduction is. With about 2.5 years of experience, a 3-year
# posting is a slight stretch: together with the seniority rubric it lands
# roughly 5-7 points under a 0-2 year posting. Past 3 years the penalty climbs
# steeply, and it is deterministic so heavier postings can't outrank lighter
# ones on the other components.
# Ordered (max_years, adjustment) — first threshold the requirement fits wins.
EXPERIENCE_ADJUSTMENTS = [
    (0, 3),
    (1, 3),
    (2, 2),
    (3, 0),
    (4, -8),
    (5, -18),
    (6, -26),
]
MAX_EXPERIENCE_PENALTY = -35

# "3+ years of experience", "at least 5 years' experience", "2-4 years experience"
YEARS_PATTERN = re.compile(
    r"(\d{1,2})\s*(?:\+|-|\u2013|to)?\s*(?:\d{1,2})?\s*\+?\s*years?[^.\n]{0,40}?experien",
    re.IGNORECASE,
)


def extract_min_years(text: str) -> int | None:
    """Fallback parse of the minimum required years straight from the JD."""
    if not text:
        return None
    found = [int(m.group(1)) for m in YEARS_PATTERN.finditer(text)]
    sane = [y for y in found if 0 <= y <= 20]
    # Conservative: several mentions usually means several role tracks, so take
    # the lowest bar rather than over-penalizing on an unrelated sentence.
    return min(sane) if sane else None


def resolve_min_years(result: dict, job: dict) -> int | None:
    raw = result.get("min_years_experience")
    if isinstance(raw, bool):
        raw = None
    if isinstance(raw, str) and raw.strip().isdigit():
        raw = int(raw.strip())
    if isinstance(raw, (int, float)) and 0 <= raw <= 30:
        return int(raw)
    return extract_min_years(description_text(job.get("description")))


def experience_adjustment(min_years: int | None) -> int:
    """Bonus for sub-3-year postings, escalating penalty past 3 years."""
    if min_years is None:
        return 0
    for threshold, adjustment in EXPERIENCE_ADJUSTMENTS:
        if min_years <= threshold:
            return adjustment
    return MAX_EXPERIENCE_PENALTY


# Component name in the model's JSON -> its rubric maximum.
COMPONENT_MAXIMA = {"role_fit": 35, "seniority_fit": 30, "stack_overlap": 20, "requirements_coverage": 15}
MAX_LOCATION_DEDUCTION = 30
# Only these categories can be a match. Elsewhere "no stated experience" still
# earned ~28 seniority points plus the junior bonus, so a maintenance
# technician scored 41 and a production intern 40 with role fit of 1-2/35.
TARGET_CATEGORIES = {"Software & Engineering", "Data & Analytics"}
NON_TARGET_SCORE_CAP = 20
# A role type the candidate doesn't fit (or, for AI evaluation work, keeps only
# as a backup) can't outrank real engineering fits on seniority and stack
# alone: an AI code-evaluation contract with role fit 14/35 still reached 79.
# 61 keeps such jobs on the dashboard, which lists scores above 60, at the
# bottom of the matches.
LOW_ROLE_FIT = 15
LOW_ROLE_FIT_CAP = 61


def _number(value) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value.strip())
        except ValueError:
            return None
    return None


def final_score(result: dict, job: dict) -> tuple[int, int | None, int] | None:
    """The stored score for one model result: (score, min_years, adjustment).

    Returns None when the result carries nothing scorable, so the job is left
    for a retry instead of being saved with an invented score.
    """
    components = {k: _number(result.get(k)) for k in COMPONENT_MAXIMA}
    if all(v is not None for v in components.values()):
        # Sum the components ourselves: the model's own total sometimes
        # disagreed with them (0 against a sum of 28).
        base = sum(min(max(v, 0), COMPONENT_MAXIMA[k]) for k, v in components.items())
        deduction = _number(result.get("location_deduction")) or 0
        base -= min(max(deduction, 0), MAX_LOCATION_DEDUCTION)
    else:
        base = _number(result.get("score"))
        if base is None:
            return None

    min_years = resolve_min_years(result, job)
    adjustment = experience_adjustment(min_years)
    if result.get("level") == "senior":
        # A senior posting that states no years reads as MIN_YEARS 0, which
        # earned the junior bonus: a Senior Research Programmer reached 69.
        adjustment = min(adjustment, 0)

    score = max(0, min(100, int(round(base)) + adjustment))
    role_fit = components["role_fit"]
    if role_fit is not None and role_fit < LOW_ROLE_FIT:
        score = min(score, LOW_ROLE_FIT_CAP)
    category = result.get("category")
    if category and category not in TARGET_CATEGORIES:
        score = min(score, NON_TARGET_SCORE_CAP)
    return score, min_years, adjustment


# Set once per invocation if the scores table predates migration 017, so we
# stop re-attempting a write PostgREST will keep rejecting. The adjustment is
# already baked into `score`; only the audit columns are lost.
_EXPERIENCE_COLUMNS_MISSING = False
EXPERIENCE_COLUMNS = ("min_years_experience", "experience_adjustment")


def upsert_score(supabase, payload: dict) -> None:
    """Upsert a score, tolerating a scores table without the 017 columns."""
    global _EXPERIENCE_COLUMNS_MISSING

    if _EXPERIENCE_COLUMNS_MISSING:
        payload = {k: v for k, v in payload.items() if k not in EXPERIENCE_COLUMNS}

    try:
        supabase.table("scores").upsert(payload, on_conflict="job_id,model").execute()
        return
    except Exception as e:
        message = str(e)
        if _EXPERIENCE_COLUMNS_MISSING or not any(c in message for c in EXPERIENCE_COLUMNS):
            raise
        print(f"scores table missing migration 017 columns, writing without them: {message[:200]}")

    _EXPERIENCE_COLUMNS_MISSING = True
    trimmed = {k: v for k, v in payload.items() if k not in EXPERIENCE_COLUMNS}
    supabase.table("scores").upsert(trimmed, on_conflict="job_id,model").execute()


def build_embed_text(job: dict) -> str:
    parts = [job["title"]]
    if job.get("company_name"):
        parts.append(f"at {job['company_name']}")
    if job.get("location"):
        parts.append(f"in {job['location']}")
    return " ".join(parts)


def generate_embeddings(jobs: list[dict]) -> dict[str, list[float]]:
    texts = [build_embed_text(j) for j in jobs]
    with httpx.Client(timeout=60) as client:
        resp = client.post(
            "https://api.openai.com/v1/embeddings",
            headers={
                "Authorization": f"Bearer {OPENAI_API_KEY}",
                "Content-Type": "application/json",
            },
            json={"model": "text-embedding-3-small", "input": texts, "dimensions": 256},
        )
        resp.raise_for_status()
    data = resp.json()["data"]
    sorted_embeddings = [item["embedding"] for item in sorted(data, key=lambda x: x["index"])]
    return {str(job["id"]): emb for job, emb in zip(jobs, sorted_embeddings)}


# Greenhouse, Lever and Ashby descriptions arrive as raw HTML. Cutting 6,000
# characters of that left the model about 85% of a typical posting and under
# half of a long one, often dropping the requirements and the work-authorization
# lines at the end. Tags carry no meaning but cost tokens, so strip them first
# and keep up to 12,000 characters of text.
MAX_DESCRIPTION_CHARS = 12000
_BLOCK_END = re.compile(r"</(p|div|ul|ol|h[1-6]|tr|table|section|blockquote)\s*>|<br\s*/?>", re.IGNORECASE)
_LIST_ITEM = re.compile(r"<li\b[^>]*>", re.IGNORECASE)
_DROP_BLOCKS = re.compile(r"<(script|style)\b.*?</\1\s*>|<!--.*?-->", re.IGNORECASE | re.DOTALL)
# Only real tags: "<" followed by a letter or "/", so "< 3 years" survives.
_TAG = re.compile(r"</?[a-zA-Z][^>]*>")


def description_text(raw: str | None) -> str:
    """Plain text of a job description, keeping line breaks and bullets."""
    if not raw:
        return ""
    text = html.unescape(raw)  # some boards double-encode, so "&lt;p&gt;" becomes a tag
    text = _DROP_BLOCKS.sub(" ", text)
    text = _LIST_ITEM.sub("\n- ", text)
    text = _BLOCK_END.sub("\n", text)
    text = _TAG.sub(" ", text)
    text = html.unescape(text).replace("\xa0", " ")
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def build_jobs_block(jobs: list[dict]) -> str:
    block = ""
    for job in jobs:
        desc = description_text(job.get("description"))[:MAX_DESCRIPTION_CHARS]
        block += f"""
[JOB {job['id']}]
Title: {job['title']}
Company: {job['company_name']}
Location: {job.get('location', 'Unknown')}
Description: {desc}
---
"""
    return block


def score_batch(jobs: list[dict]) -> list[dict]:
    jobs_block = build_jobs_block(jobs)
    payload = {
        "model": SCORING_MODEL,
        "max_tokens": MAX_COMPLETION_TOKENS,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": BATCH_USER_PROMPT.format(jobs_block=jobs_block)},
        ],
    }

    with httpx.Client(timeout=LLM_TIMEOUT_SECONDS) as client:
        response = client.post(
            LLM_API_URL,
            headers={
                "Authorization": f"Bearer {LLM_API_KEY}",
                "Content-Type": "application/json",
                "HTTP-Referer": "https://github.com/hunainadhikari/JobHunter",
                "X-Title": "JobHunter",
            },
            json=payload,
        )
        if response.is_error:
            # A bare raise_for_status() drops the body, which is the only part
            # of a provider 4xx that says *why* it was refused.
            print(
                f"{SCORING_PROVIDER} {response.status_code} on {SCORING_MODEL}: "
                f"{response.text[:800]}"
            )
        response.raise_for_status()

    result = response.json()
    choice = result["choices"][0]
    text = choice["message"]["content"] or ""
    # MiniMax-M3/M4 inline their reasoning as <think>...</think> ahead of the answer.
    text = THINK_BLOCK.sub("", text)
    clean = text.strip().removeprefix("```json").removesuffix("```").strip()

    try:
        return json.loads(clean)
    except json.JSONDecodeError:
        # A truncated array used to fail the whole batch, discarding every job
        # in it — including the ones the model had already scored correctly.
        # Keep the complete objects and let the rest be retried.
        salvaged = salvage_json_objects(clean)
        finish = choice.get("finish_reason") or choice.get("native_finish_reason")
        print(
            f"Batch response was not valid JSON (finish_reason={finish}); "
            f"salvaged {len(salvaged)} of ~{len(jobs)} job(s)"
        )
        if not salvaged:
            raise
        return salvaged


def salvage_json_objects(text: str) -> list[dict]:
    """Pull every complete top-level object out of a truncated JSON array.

    Scans for balanced brace pairs, ignoring braces inside strings, so a
    response cut off mid-object still yields the objects that came before it.
    """
    objects: list[dict] = []
    depth = 0
    start = None
    in_string = False
    escaped = False

    for i, ch in enumerate(text):
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch == "{":
            if depth == 0:
                start = i
            depth += 1
        elif ch == "}":
            if depth > 0:
                depth -= 1
                if depth == 0 and start is not None:
                    try:
                        parsed = json.loads(text[start : i + 1])
                    except json.JSONDecodeError:
                        pass
                    else:
                        if isinstance(parsed, dict):
                            objects.append(parsed)
                    start = None
    return objects


# Wall-clock budget for one invocation. The Lambda's own ceiling is 900s; the
# loop must stop early enough to release its claims and fire the self-chain,
# both of which are skipped when the runtime kills the process.
MAX_RUNTIME_SECONDS = 14 * 60
# A single batch's API call plus its writes. The old guard only checked the
# clock between rounds of 100 jobs — a round takes 400-550s, so one starting at
# 800s ran straight through the 900s wall. Checking between batches with this
# much held back keeps the release and self-chain reachable.
BATCH_TIME_RESERVE_SECONDS = LLM_TIMEOUT_SECONDS + 30


def claim_jobs(supabase, count: int = 100) -> list[dict]:
    """Atomically flip up to `count` new jobs to 'scoring' and return them.

    Uses the claim_jobs_for_scoring RPC (migration 014) so overlapping
    invocations claim disjoint sets. Falls back to the legacy non-atomic
    select+update if the RPC isn't deployed yet.
    """
    try:
        resp = supabase.rpc("claim_jobs_for_scoring", {"claim_count": count}).execute()
        return resp.data or []
    except Exception as e:
        print(f"claim_jobs_for_scoring RPC unavailable, falling back to legacy claim: {e}")

    resp = (
        supabase.table("jobs")
        .select("id, title, company_name, location, description")
        .eq("status", "new")
        .not_.is_("description", "null")
        .order("first_seen_at", desc=True)
        .limit(count)
        .execute()
    )
    all_jobs = resp.data
    if all_jobs:
        claimed_ids = [job["id"] for job in all_jobs]
        supabase.table("jobs").update({"status": "scoring"}).eq("status", "new").in_("id", claimed_ids).execute()
    return all_jobs


def score_round(supabase, failed_ids: set, deadline: float | None = None) -> dict:
    claimed = claim_jobs(supabase, 100)

    # Skip jobs that already failed this invocation — retrying them in a tight
    # loop just re-bills the same failure. They're reset to 'new' at round end
    # and get another shot on the next scheduled/chained invocation.
    all_jobs = [j for j in claimed if str(j["id"]) not in failed_ids]

    claimed_ids = [job["id"] for job in claimed]

    null_desc_resp = (
        supabase.table("jobs")
        .select("id")
        .eq("status", "new")
        .is_("description", "null")
        .limit(500)
        .execute()
    )
    discarded = len(null_desc_resp.data)
    if null_desc_resp.data:
        null_ids = [job["id"] for job in null_desc_resp.data]
        supabase.table("jobs").update({"status": "scored"}).in_("id", null_ids).execute()

    stats = {"scored": 0, "matched": 0, "errors": [], "discarded": discarded, "ran_out_of_time": False}

    if not all_jobs:
        # Release anything claimed but skipped (all-failed claim). Scope to our
        # claim so we don't release jobs held by a concurrent invocation.
        if claimed_ids:
            supabase.table("jobs").update({"status": "new"}).eq("status", "scoring").in_("id", claimed_ids).execute()
        return stats

    for i in range(0, len(all_jobs), BATCH_SIZE):
        # Stop before a batch that can't finish inside the invocation. Whatever
        # is left stays 'scoring' only until the release below hands it back.
        if deadline is not None and time.monotonic() + BATCH_TIME_RESERVE_SECONDS > deadline:
            stats["ran_out_of_time"] = True
            remaining_jobs = len(all_jobs) - i
            print(f"Stopping round early: {remaining_jobs} claimed job(s) released for the next invocation")
            break

        batch = all_jobs[i : i + BATCH_SIZE]
        batch_ids = {str(j["id"]) for j in batch}
        try:
            results = score_batch(batch)

            try:
                embeddings = generate_embeddings(batch)
            except Exception as e:
                print(f"Embedding generation failed (non-fatal): {e}")
                embeddings = {}

            job_id_map = {str(j["id"]): j for j in batch}
            returned_ids = set()

            for result in results:
                job_id = result.get("job_id")
                if job_id not in job_id_map:
                    continue

                scored = final_score(result, job_id_map[job_id])
                if scored is None:
                    # Don't persist a fake 0 for a job the model didn't score —
                    # leave it unreturned so it's retried later with its description intact.
                    continue
                returned_ids.add(job_id)
                score, min_years, adjustment = scored

                new_status = "matched" if score >= MATCH_THRESHOLD else "scored"

                upsert_score(supabase, {
                    "job_id": job_id,
                    "model": SCORING_MODEL,
                    "score": score,
                    "min_years_experience": min_years,
                    "experience_adjustment": adjustment,
                    "role_fit_score": result.get("role_fit"),
                    "seniority_fit_score": result.get("seniority_fit"),
                    "stack_overlap_score": result.get("stack_overlap"),
                    "keyword_score": result.get("requirements_coverage"),
                    "matched_skills": result.get("matched_skills", []),
                    "rationale": result.get("rationale"),
                    "category": result.get("category"),
                    "level": result.get("level"),
                    "scored_at": datetime.now(timezone.utc).isoformat(),
                })

                job_update = {"status": new_status, "description": None}
                if job_id in embeddings:
                    job_update["embedding"] = embeddings[job_id]
                supabase.table("jobs").update(job_update).eq("id", job_id).execute()

                stats["scored"] += 1
                if score >= MATCH_THRESHOLD:
                    stats["matched"] += 1

            missing = batch_ids - returned_ids
            if missing:
                failed_ids.update(missing)
                stats["errors"].append(f"Batch {i//BATCH_SIZE}: model omitted {len(missing)} job(s)")
                print(f"Batch {i//BATCH_SIZE}: {len(missing)} claimed job(s) missing from model response, will retry next invocation")

        except Exception as e:
            failed_ids.update(batch_ids)
            stats["errors"].append(f"Batch {i//BATCH_SIZE}: {str(e)[:200]}")
            print(f"Scoring batch failed: {e}")
            traceback.print_exc()

    supabase.table("jobs").update({"status": "new"}).eq("status", "scoring").in_("id", claimed_ids).execute()

    return stats


def lambda_handler(event, context):
    start_time = time.monotonic()
    supabase = create_client(SUPABASE_URL, SUPABASE_SERVICE_KEY)

    # Prefer the runtime's own view of the deadline over a hardcoded budget, so
    # the guard tracks the configured timeout instead of drifting from it.
    budget = MAX_RUNTIME_SECONDS
    if context is not None and hasattr(context, "get_remaining_time_in_millis"):
        try:
            budget = min(budget, context.get_remaining_time_in_millis() / 1000.0 - 30)
        except Exception:
            pass
    deadline = start_time + budget

    chain_depth = (event or {}).get("chain_depth", 0)
    total_stats = {"scored": 0, "matched": 0, "errors": [], "discarded": 0, "rounds": 0}
    failed_ids: set = set()

    # Hand back claims leaked by an earlier invocation that was killed mid-round
    # before it could release them, otherwise those jobs are never scored again.
    try:
        reclaimed = supabase.rpc("reclaim_stalled_scoring_jobs", {"stale_minutes": 30}).execute().data
        if reclaimed:
            print(f"Reclaimed {reclaimed} job(s) stranded in 'scoring' by a previous run")
    except Exception as e:
        print(f"reclaim_stalled_scoring_jobs unavailable (non-fatal): {e}")

    while True:
        if time.monotonic() + BATCH_TIME_RESERVE_SECONDS > deadline:
            break

        round_stats = score_round(supabase, failed_ids, deadline)
        if round_stats["scored"] == 0 and round_stats["discarded"] == 0:
            break

        total_stats["scored"] += round_stats["scored"]
        total_stats["matched"] += round_stats["matched"]
        total_stats["discarded"] += round_stats["discarded"]
        total_stats["errors"].extend(round_stats["errors"])
        total_stats["rounds"] += 1

        # Elapsed is read after the round, not before it: the old ordering
        # printed the time the round started, which hid how long rounds ran.
        print(f"Round {total_stats['rounds']}: scored={round_stats['scored']} matched={round_stats['matched']} errors={len(round_stats['errors'])} elapsed={int(time.monotonic() - start_time)}s")

        if round_stats.get("ran_out_of_time"):
            break

    remaining = (
        supabase.table("jobs")
        .select("id", count="exact")
        .eq("status", "new")
        .not_.is_("description", "null")
        .limit(1)
        .execute()
    )
    remaining_count = remaining.count or 0
    elapsed = int(time.monotonic() - start_time)
    print(f"Scoring complete. rounds={total_stats['rounds']} scored={total_stats['scored']} matched={total_stats['matched']} discarded={total_stats['discarded']} remaining={remaining_count} elapsed={elapsed}s")

    made_progress = total_stats["scored"] > 0 or total_stats["discarded"] > 0
    if remaining_count > 0 and made_progress and chain_depth < MAX_CHAIN_DEPTH:
        print(f"Self-chaining (depth {chain_depth + 1}) for {remaining_count} remaining jobs")
        boto3.client("lambda", region_name="ca-central-1").invoke(
            FunctionName=os.environ.get("AWS_LAMBDA_FUNCTION_NAME", "jobhunter-scoring"),
            InvocationType="Event",
            Payload=json.dumps({"chain_depth": chain_depth + 1}),
        )
    elif remaining_count > 0:
        # Zero progress or depth cap hit: stop chaining so a poisoned batch or
        # persistent API failure can't loop forever. Next scheduled run retries.
        print(f"NOT self-chaining: remaining={remaining_count} progress={made_progress} depth={chain_depth} failed={len(failed_ids)}")

    return {
        "statusCode": 200,
        "body": json.dumps({"status": "complete", "stats": total_stats, "remaining": remaining_count}, default=str),
    }
