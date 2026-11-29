-- BPI central database schema (PostgreSQL / Supabase)
-- Apply this file in the Supabase SQL Editor. Safe to re-run.

create extension if not exists pgcrypto;

create table if not exists public.bpi_predictions (
    id uuid primary key default gen_random_uuid(),
    prediction_key text not null unique,
    fixture_id bigint not null,
    source text not null check (source in ('live_monitor', 'streamlit', 'manual_import')),
    created_at_utc timestamptz not null default now(),
    match_start_time_utc timestamptz,
    competition text,
    home_team text not null,
    away_team text not null,
    halftime_home integer not null check (halftime_home >= 0),
    halftime_away integer not null check (halftime_away >= 0),
    stats_json jsonb not null,
    prediction_json jsonb not null,
    model_version text not null,
    created_by_workflow_run text,
    constraint bpi_prediction_fixture_key unique (fixture_id, prediction_key)
);

create index if not exists bpi_predictions_fixture_idx
    on public.bpi_predictions (fixture_id);
create index if not exists bpi_predictions_created_idx
    on public.bpi_predictions (created_at_utc desc);
create index if not exists bpi_predictions_competition_idx
    on public.bpi_predictions (competition);

-- One authoritative final result per provider fixture.
-- Raw provider payload is retained for audit; scores are not written into predictions.
create table if not exists public.bpi_match_results (
    fixture_id bigint primary key,
    final_home integer not null check (final_home >= 0),
    final_away integer not null check (final_away >= 0),
    provider_status text not null,
    provider_payload jsonb not null,
    fetched_at_utc timestamptz not null default now(),
    verified_at_utc timestamptz,
    verification_status text not null default 'pending'
        check (verification_status in ('pending', 'verified', 'rejected')),
    verification_note text
);

create index if not exists bpi_match_results_verification_idx
    on public.bpi_match_results (verification_status);

-- Read-only progress view: one completed fixture counts once, even if it has
-- multiple prediction records. Only verified final results qualify.
create or replace view public.bpi_learning_progress as
select
    count(distinct r.fixture_id)::integer as verified_matches,
    greatest(100 - count(distinct r.fixture_id)::integer, 0) as matches_remaining,
    (count(distinct r.fixture_id) >= 100) as learning_threshold_reached,
    case when count(distinct r.fixture_id) >= 100
         then 'READY_FOR_EVALUATION'
         else 'LOCKED' end as learning_status
from public.bpi_match_results r
where r.verification_status = 'verified'
  and exists (
      select 1 from public.bpi_predictions p
      where p.fixture_id = r.fixture_id
  );

-- Private by default. Access should be granted only to the server-side
-- service role; never expose the service-role key in browser/client code.
alter table public.bpi_predictions enable row level security;
alter table public.bpi_match_results enable row level security;

-- No anon/authenticated policies are created intentionally.
-- Server-side GitHub Actions / Streamlit backend uses DATABASE_URL or a
-- server-only service credential. Do not put secrets in the repository.
