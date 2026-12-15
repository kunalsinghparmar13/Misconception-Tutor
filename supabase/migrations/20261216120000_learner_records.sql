-- Server-side copy of each signed-in learner's local data (backend/cloud_sync.py).
--
-- The web app keeps learner data in a SQLite file. Free hosts wipe that file on every restart, redeploy and
-- wake from sleep, so the server also writes each changed row here (with the secret key) and, after a restart,
-- reloads a learner's rows into SQLite on their first request.
--
-- One row per local row: kind = the SQLite table, record_key = that row's key, payload = the row as JSON.
-- Deleted local rows become tombstones (deleted = true).
--
-- This table is SERVER-ONLY. It holds answer keys for practice problems that were handed out, so learners must
-- never read it (grading stays on the server). Row Level Security is on with no policies, and anon /
-- authenticated have no privileges; only the service role (which bypasses RLS) reads and writes it.

create table if not exists public.learner_records (
  user_id     uuid not null references auth.users (id) on delete cascade,
  kind        text not null check (kind in (
                'attempts', 'practice_attempts', 'bkt_states', 'tutor_sessions', 'learner_notifications',
                'learner_xp', 'xp_log', 'xp_awards_seen', 'streak_data', 'streak_calendar', 'daily_challenges',
                'explain_back', 'answer_keys')),
  record_key  text not null check (length(record_key) between 1 and 300),
  payload     jsonb not null default '{}'::jsonb,
  deleted     boolean not null default false,
  updated_at  timestamptz not null default now(),
  primary key (user_id, kind, record_key)
);

create index if not exists learner_records_live on public.learner_records (user_id) where not deleted;

alter table public.learner_records enable row level security;
revoke all on public.learner_records from anon, authenticated;
