-- Run the location views with the caller's permissions, not the owner's.
--
-- Postgres views default to the privileges of the role that created them
-- (here, postgres), so a query through job_locations or place_job_counts
-- skipped row-level security on jobs, location_aliases, location_alias_places
-- and places. Every one of those tables already has a public-read policy
-- (migrations 003, 018, 019), so nothing visible changes today, but a future
-- policy that hides rows would have been bypassed silently through the views.
-- Supabase's security advisor flags this as "security_definer_view".
--
-- places_with_jobs() reads place_job_counts and is itself SECURITY INVOKER,
-- so the board's location autocomplete keeps working for the anon role.

ALTER VIEW job_locations SET (security_invoker = true);
ALTER VIEW place_job_counts SET (security_invoker = true);
