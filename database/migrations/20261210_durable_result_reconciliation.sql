-- BPI durable result reconciliation and score-correction audit.
-- Apply manually in Supabase SQL Editor before deploying the collector code.
-- Additive only: existing predictions and verified results are not modified.

create table if not exists public.bpi_unmatched_provider_results (
    provider_fixture_id bigint primary key,
    provider_payload jsonb not null,
    provider_status text,
    first_seen_at_utc timestamptz not null default now(),
    last_seen_at_utc timestamptz not null default now(),
    attempts integer not null default 1 check (attempts >= 1),
    resolution_status text not null default 'pending'
        check (resolution_status in ('pending', 'resolved', 'rejected')),
    resolution_method text,
    resolution_note text,
    canonical_fixture_id bigint,
    resolved_at_utc timestamptz
);

create index if not exists bpi_unmatched_provider_results_pending_idx
    on public.bpi_unmatched_provider_results (last_seen_at_utc)
    where resolution_status = 'pending';

create index if not exists bpi_unmatched_provider_results_canonical_idx
    on public.bpi_unmatched_provider_results (canonical_fixture_id)
    where canonical_fixture_id is not null;

create table if not exists public.bpi_result_correction_candidates (
    id uuid primary key default gen_random_uuid(),
    fixture_id bigint not null references public.bpi_match_results(fixture_id),
    current_home integer not null check (current_home >= 0),
    current_away integer not null check (current_away >= 0),
    proposed_home integer not null check (proposed_home >= 0),
    proposed_away integer not null check (proposed_away >= 0),
    provider_status text not null,
    provider_payload jsonb not null,
    first_seen_at_utc timestamptz not null default now(),
    last_seen_at_utc timestamptz not null default now(),
    occurrences integer not null default 1 check (occurrences >= 1),
    review_status text not null default 'pending'
        check (review_status in ('pending', 'accepted', 'rejected')),
    review_note text,
    reviewed_at_utc timestamptz,
    reviewed_by text,
    constraint bpi_result_correction_candidate_unique
        unique (fixture_id, proposed_home, proposed_away)
);

create index if not exists bpi_result_correction_candidates_pending_idx
    on public.bpi_result_correction_candidates (first_seen_at_utc)
    where review_status = 'pending';

alter table public.bpi_unmatched_provider_results enable row level security;
alter table public.bpi_result_correction_candidates enable row level security;
-- No anon/authenticated policies: server-side service access only.
