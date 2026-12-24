# JobHunter

A personal job-discovery pipeline for the Canadian market. Every day it scrapes job postings straight from company applicant-tracking systems (ATS), keeps the ones open in Canada, scores each against a candidate profile with an LLM, and serves them through two Next.js apps: a public job board and a private admin dashboard. Infrastructure runs on free tiers; LLM and embedding calls are pay-as-you-go.

## Architecture

```
EventBridge 13:00 UTC daily                    EventBridge 15:00 UTC daily
        │                                                │
        v                                                v
┌──────────────────┐   async   ┌──────────────────┐   ┌──────────────────┐
│   Orchestrator   │──────────>│ Ingestion workers│   │  Scoring Lambda  │──┐ self-chains
│     (Lambda)     │  ~570/day │  (Lambda, 40     │   │ MiniMax-M3 (or   │<─┘ until done
└──────────────────┘           │  companies each) │   │ OpenRouter)      │
                               └────────┬─────────┘   └────────┬─────────┘
                                        │ upsert jobs          │ scores + embeddings
                                        v                      v
                               ┌─────────────────────────────────────────┐
                               │      Supabase (PostgreSQL + pgvector)   │
                               │      pg_cron: expire / purge nightly    │
                               └───────┬─────────────────────┬───────────┘
                                       │ anon key            │ service key
                                       v                     v
                               ┌───────────────┐     ┌────────────────────┐
                               │ board/ (public│     │ app/ (admin        │
                               │ job board)    │     │ dashboard)         │
                               └───────────────┘     └────────────────────┘

EventBridge Mondays 12:00 UTC → Discovery Lambda → appends new companies to the CSVs in S3
```

### Data flow

1. **Orchestrator** (`lambdas/ingestion/orchestrator.py`) splits each platform's company CSV into batches of 40, adds one job per board scraper, rotates the list by day so no platform always goes first, and invokes the ingestion workers asynchronously in waves of up to 600.
2. **Ingestion workers** (`lambdas/ingestion/handler.py`) scrape each company with [`jobhive`](https://github.com/kalil0321/ats-scrapers), fetch descriptions, and keep a job only if one of its locations resolves to Canada (`location_resolver.py`, backed by the `places` gazetteer). New jobs are inserted as `new`; already-known jobs get `last_seen_at` bumped. Companies are recorded in `dead_companies`: after 3 not-found errors a company is skipped for good, and a 5xx error skips it for 24 hours.
3. **Scoring Lambda** (`lambdas/scoring/handler.py`) atomically claims 100 `new` jobs at a time (`claim_jobs_for_scoring` RPC), scores them in batches of 5, writes a row to `scores`, sets the job to `matched` (score ≥ 25) or `scored`, stores a 256-dimension OpenAI embedding, and nulls the description to save storage. It self-chains (up to 130 links) until no work is left, and hands back jobs stranded by a killed run (`reclaim_stalled_scoring_jobs`).
4. **pg_cron** marks jobs not seen for 3 days `expired`, hard-deletes jobs not seen for 7 days or first seen more than 4 weeks ago, and deletes scrape runs older than 14 days.
5. **board/** and **app/** read Supabase directly on each request.

## Features

- **12 sources:** 10 ATS platforms (Greenhouse, Lever, Ashby, SmartRecruiters, Workable, Rippling, iCIMS, Pinpoint, Teamtailor, Breezy) and 2 job boards (YC Work at a Startup, WeWorkRemotely).
- **22,604 companies** in `lambdas/ingestion/data/*.csv`, grown weekly by the discovery Lambda (Common Crawl, falling back to the Wayback Machine CDX API).
- **Canadian location resolution:** each raw location string is resolved once against a GeoNames gazetteer and cached in `location_aliases`, so "Waterloo, ON" and "Vancouver, BC" pass while "Waterloo, IA" and "Vancouver, WA" don't. Multi-office postings are kept if any office is in Canada.
- **LLM scoring** (0–100) with category and seniority level, plus deterministic adjustments for years of experience and US-only roles (see below).
- **Public job board** (`board/`): keyword or semantic search, place + radius search (10–100 km), and filters for category, level, platform, company and posting date.
- **Admin dashboard** (`app/`): jobs scoring above 60, company blacklist, pipeline stats, and an application ledger with a policy engine.

## Tech stack

| Layer | Technology |
|---|---|
| Scraping | Python 3.12, [jobhive](https://github.com/kalil0321/ats-scrapers) (pinned commit), httpx |
| Scoring | MiniMax-M3 via the MiniMax API, or any OpenRouter model. M4 scored 2026-12-19 to 12-23 and was dropped: it used up the MiniMax Token Plan about an hour into each daily run |
| Embeddings | OpenAI `text-embedding-3-small`, 256 dimensions |
| Compute | AWS Lambda (`ca-central-1`), EventBridge |
| Database | Supabase PostgreSQL, pgvector, pg_cron |
| Frontends | Next.js 16, React 19, TypeScript, Tailwind CSS 4 (admin also uses shadcn/ui) |
| Hosting | Vercel (both apps), AWS Lambda (pipeline), S3 (`jobhunter-deploy-ca`: layer zip + company CSVs) |

## Project structure

```
JobHunter/
├── app/                     # Admin dashboard (Vercel project "job-hunter")
│   ├── app/
│   │   ├── page.tsx         # Jobs scoring > 60, sortable, with Block and Queue buttons
│   │   ├── stats/           # Pipeline statistics
│   │   ├── blacklist/       # Blocked companies
│   │   ├── application/     # "Ready to apply" packages
│   │   ├── applications/    # Full application ledger
│   │   └── api/             # health, trigger-sync
│   ├── components/          # job-table, health-banner, block/unblock/queue buttons, ui/
│   ├── lib/                 # supabase clients, server actions, application policy engine
│   └── tests/               # node:test suite for the policy engine
├── board/                   # Public job board (Vercel project "job-hunter-98lx")
│   ├── app/                 # Landing page, /jobs, Open Graph image
│   ├── components/          # Search filters, location combobox, table, pagination
│   └── lib/                 # search_jobs RPC call, query embedding, types
├── lambdas/
│   ├── ingestion/           # orchestrator.py, handler.py, location_resolver.py,
│   │   └── data/            #   ashby_graphql.py, company CSVs (name,slug,url)
│   ├── scoring/handler.py   # Prompt, rubric, claim/score/self-chain loop
│   └── discovery/handler.py # Weekly company discovery into S3
├── supabase/migrations/     # 001–024, apply in order
├── scripts/                 # Local tools (see below)
├── tests/                   # pytest: location resolver, multi-location, scoring resilience
├── data/places_ca.csv       # Gazetteer source for the places table
└── deploy.sh                # Builds the layer and deploys all four Lambdas
```

## Database

Main tables (all have row-level security; anon can read the job data, never the ledger):

| Table | Purpose |
|---|---|
| `jobs` | Scraped postings. Unique on `(ats_platform, external_id)`. Status: `new` → `scoring` → `scored` / `matched`, or `expired`. Holds the embedding. |
| `scores` | One row per `(job_id, model)`: score, 4 sub-scores, matched skills, rationale, category, level, min years, experience adjustment. |
| `blacklisted_companies` | Companies hidden from the dashboard and skipped by ingestion. Writes go through the admin app's server key only. |
| `scrape_runs` | One row per ingestion worker run (status, counts, errors). Kept 14 days. |
| `dead_companies` | Companies returning 404s or 5xx errors, with retry back-off. |
| `purged_jobs` | Keys of hard-deleted jobs, so they aren't re-ingested for 6 months. |
| `places`, `location_aliases`, `location_alias_places` | Gazetteer and the per-string location resolution cache. |
| `application_ledger`, `application_events` | Application tracking. Service key only. |

Key functions: `search_jobs` (board search, keyword/semantic/radius), `places_with_jobs` (autocomplete), `claim_jobs_for_scoring`, `reclaim_stalled_scoring_jobs`, `km_between`.

## Setup

### Prerequisites

Node.js 22+, Python 3.12+, the AWS CLI with access to `ca-central-1`, a Supabase project, an OpenAI API key, and a MiniMax or OpenRouter API key. Copy `.env.example` to `.env` and fill it in.

### 1. Database

Run every file in `supabase/migrations/` in numeric order (Supabase SQL editor or `psql`). Then seed the gazetteer:

```bash
python scripts/seed_places.py          # loads data/places_ca.csv into places
python scripts/resolve_locations.py    # fills the location cache for existing jobs
```

### 2. Lambda functions

`deploy.sh` updates code and layers but expects the orchestrator, ingestion and scoring functions to already exist (it creates discovery itself). Current live configuration:

| Function | Handler | Arch | Memory | Timeout | Environment |
|---|---|---|---|---|---|
| `jobhunter-orchestrator` | `orchestrator.lambda_handler` | x86_64 | 128 MB | 900 s | none |
| `jobhunter-ingestion` | `handler.lambda_handler` | x86_64 | 256 MB | 900 s | `SUPABASE_URL`, `SUPABASE_SERVICE_KEY`, `SYNC_SECRET` |
| `jobhunter-scoring` | `handler.lambda_handler` | x86_64 | 256 MB | 900 s | `SUPABASE_URL`, `SUPABASE_SERVICE_KEY`, `SCORING_PROVIDER`, `MINIMAX_API_KEY`, `MINIMAX_MODEL`, `OPENROUTER_API_KEY`, `OPENROUTER_MODEL`, `OPENAI_API_KEY` |
| `jobhunter-discovery` | `handler.lambda_handler` | arm64 | 512 MB | 900 s | `DEPLOY_BUCKET` |

Scoring needs only the active provider's key: `MINIMAX_API_KEY` when `SCORING_PROVIDER=minimax`, otherwise `OPENROUTER_API_KEY` (the default provider is `openrouter`). Without `OPENAI_API_KEY`, jobs are still scored but get no embedding, so they never appear in the board's semantic search.

```bash
./deploy.sh
```

This builds the dependency layer, uploads it via S3, syncs the company CSVs to `s3://jobhunter-deploy-ca/data/`, deploys all four functions and sets up the weekly discovery schedule.

### 3. Schedules

| EventBridge rule | Schedule (UTC) | Target |
|---|---|---|
| `jobhunter-daily-ingestion` | `cron(0 13 * * ? *)` (9 am Toronto in winter) | orchestrator |
| `jobhunter-daily-scoring` | `cron(0 15 * * ? *)` | scoring |
| `jobhunter-discovery-weekly` | `cron(0 12 ? * MON *)` | discovery (created by `deploy.sh`) |

pg_cron jobs (created by the migrations): `purge-stale-jobs` at 02:00 UTC and `purge-scrape-runs` at 02:30 UTC.

### 4. Frontends

Both are separate Next.js apps deployed to Vercel from their own directories.

```bash
cd board && npm install && npm run dev   # http://localhost:3001
cd app   && npm install && npm run dev   # http://localhost:3000
```

| Variable | board | app | Notes |
|---|---|---|---|
| `NEXT_PUBLIC_SUPABASE_URL` | ✓ | ✓ | app also accepts `SUPABASE_URL` |
| `NEXT_PUBLIC_SUPABASE_ANON_KEY` | ✓ | ✓ | app also accepts `SUPABASE_PUBLISHABLE_KEY` |
| `SUPABASE_SERVICE_KEY` | | ✓ | Server only. Also accepted as `SUPABASE_SECRET_KEY`. |
| `OPENAI_API_KEY` | ✓ | | Embeds search terms; without it the board falls back to keyword search |
| `SCORING_MODEL` | ✓ | ✓ | Model whose scores to prefer. Defaults to `MiniMax-M3`. |
| `SYNC_SECRET`, `LAMBDA_FUNCTION_URL` | | ✓ | Only for `/api/trigger-sync` (see known limitations) |

## How scoring works

Each batch of 5 jobs (title, company, location, first 6,000 characters of the description) goes to the model with the candidate profile in `SYSTEM_PROMPT`. The model returns, per job:

```json
{
  "job_id": "uuid",
  "score": 82,
  "role_fit": 30,
  "seniority_fit": 28,
  "stack_overlap": 14,
  "keyword_match": 10,
  "matched_skills": ["TypeScript", "React", "Next.js", "AWS"],
  "rationale": "Strong full-stack match with AI features, junior-friendly",
  "category": "Software & Engineering",
  "level": "entry",
  "min_years_experience": 1
}
```

Rubric: **role type fit** /35, **seniority fit** /30, **tech stack overlap** /20, **opportunity quality** /15 (stored in `keyword_score`). The model deducts 30 for US-only roles. The Lambda then applies a deterministic experience adjustment from `min_years_experience`: +6 for 0–1 years, +4 for 2, 0 for 3, −10 for 4, −20 for 5, −28 for 6, −35 for 7+. The final score is clamped to 0–100.

Jobs scoring 25 or more are `matched`. The admin dashboard shows only scores above 60, posted in the last 2 months, excluding internship/co-op titles and blacklisted companies. MiniMax models return their reasoning in `<think>` blocks, which are stripped; a truncated response still saves the jobs that came back complete.

To use your own profile, edit `SYSTEM_PROMPT` in `lambdas/scoring/handler.py` and redeploy scoring.

## Application workflow

See [APPLICATION_SETUP.md](APPLICATION_SETUP.md). In short: **Queue** on the admin dashboard runs `app/lib/application-policy.mjs` (score ≥ 70, no senior titles, at most 25 applications a day and 5 per company) and writes the decision to `application_ledger`. `scripts/daily_application_candidates.py` adds daily candidates directly. Nothing submits applications automatically yet.

## Scripts

| Script | Purpose |
|---|---|
| `discover_companies.py` | Local version of company discovery; appends to the bundled CSVs |
| `run_ingestion_local.py`, `ingest.py` | Run ingestion locally (these still use the older keyword location filter) |
| `run_scoring_local.py`, `score.py` | Run scoring locally |
| `backfill_embeddings.py`, `backfill_descriptions.py` | One-off backfills |
| `build_gazetteer.py`, `seed_places.py`, `resolve_locations.py` | Build and load the gazetteer; re-resolve the location cache |
| `daily_application_candidates.py`, `list_ready_jobs.py`, `record_application_event.py`, `list_application_ledger.py`, `check_application_ledger.py` | Application ledger tooling (read `app/.env.local`) |
| `test_openrouter.py`, `test_jobhive_description.py` | Manual API checks |

Tests: `python -m pytest tests` and `cd app && npm test`.

## Known limitations

These are open findings from the December 2026 audit:

- `/api/trigger-sync` doesn't work: no Lambda has a function URL, and the ingestion handler ignores a request without `ats_platform`.
- The admin app has no login of its own. Protect it with Vercel Deployment Protection.
- Companies the discovery Lambda adds to S3 aren't scraped, because ingestion reads the CSVs bundled in its zip first. The next `deploy.sh` run overwrites them with the local copies.
- The discovery Lambda times out before reaching the last five platforms.

## Cost

| Service | Tier | Monthly cost |
|---|---|---|
| AWS Lambda, EventBridge, S3 | Free tier | $0 |
| Supabase | Free tier (500 MB) | $0 |
| Vercel | Hobby | $0 |
| MiniMax / OpenRouter, OpenAI embeddings | Pay-as-you-go | Varies with volume |

## License

MIT
