# Backlog

Open findings from the December 2026 audit, ordered lowest priority first (the order they're being fixed in). Remove an item when its fix is merged, and remove the matching line under "Known limitations" in README.md.

## Pending manual steps

- [ ] Run `supabase/migrations/023_views_security_invoker.sql` and `024_search_jobs_default_minimax.sql` in the Supabase SQL editor.
- [ ] Optional: delete `OPENROUTER_MODEL` from both Vercel frontend projects (no longer read).
- [ ] Fill in `NEXT_PUBLIC_SUPABASE_ANON_KEY` in `.env`, `app/.env.local` and `board/.env.local` (blank locally, so the apps can't run locally).
- [ ] Check the first MiniMax-M4 scoring runs (from 2026-12-19): how many jobs it skips per batch, and daily cost.

## Medium

1. **Board sort buttons show the wrong choice.** With no `sort` in the URL the UI highlights "Posted" while the server sorts by relevance (search term) or distance (place). No button for either; the `order` parameter is parsed but unused. `board/components/search-filters.tsx`, `board/lib/queries.ts`
2. **Re-seen jobs are never updated; live jobs are purged.** Ingestion only bumps `last_seen_at`, so title/location edits are lost. The purge deletes jobs first seen more than 4 weeks ago even if still live, and `purged_jobs` then blocks them for 6 months. `lambdas/ingestion/handler.py`, migration 009
3. **Two location filters.** Discovery and the local scripts (`ingest.py`, `run_ingestion_local.py`, `discover_companies.py`) still use the old keyword `location_filter.py`; ingestion uses `location_resolver.py`. `location_filter.py` is still shipped in the ingestion zip.
4. **Architecture mismatch.** `deploy.sh` builds the layer for x86_64 but creates the discovery Lambda as arm64.
5. **Health banner** shows only Greenhouse, Lever and Ashby, from the last 30 runs across all platforms. `app/components/health-banner.tsx`
6. **Scrape runs stuck at `running`** (191 on 2026-12-18): workers killed by the timeout never update their row. Health and "last updated" only count `success`.
7. **Stats page.** Counts only one model's scores; loads only 500 scrape runs (under a day); "Matched (>=60)" actually means status `matched` (≥ 25); "Total Jobs" excludes expired/scoring; hard-coded Lambda cost estimate. `app/app/stats/page.tsx`

## High

8. **Revived jobs lose their match.** A matched job that expires and is seen again goes back to `new` with its description already nulled, so scoring sweeps it to `scored` without a score. 48 such jobs on 2026-12-18. `lambdas/ingestion/handler.py`, `lambdas/scoring/handler.py`
9. **Application ledger is mostly dead links and over the limits.** 667 of 802 `ready_to_apply` rows point to deleted jobs. `scripts/daily_application_candidates.py` skips the policy engine (5-per-company only within one run: `ubisoft2` has 38), and its citizenship/clearance check reads the nulled description.
10. **Discovery times out every week** and never reaches Rippling, iCIMS, Pinpoint, Teamtailor or Breezy. It also adds companies with no Canadian jobs. `lambdas/discovery/handler.py`
11. **Discovered companies are lost.** Ingestion and the orchestrator read the CSVs bundled in their zip before S3, and `deploy.sh`'s `aws s3 sync` overwrites the S3 additions.
12. **`/api/trigger-sync` does nothing.** No Lambda has a function URL, and the ingestion handler ignores an event without `ats_platform`. `app/app/api/trigger-sync/route.ts`
13. **Admin app has no login.** Anyone with the URL can block companies, queue applications and read the ledger. At minimum, enable Vercel Deployment Protection on `job-hunter`.
