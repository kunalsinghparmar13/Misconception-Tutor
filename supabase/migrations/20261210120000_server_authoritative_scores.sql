-- Scores are server-authoritative.
--
-- Before this migration a signed-in learner could use the public key and their own access token to
-- write their XP, streak, mastery, daily-challenge result, explain-back stars and graded practice attempts
-- directly through PostgREST. From here on learners can only READ those rows; the server writes them with
-- the secret key after grading the work itself (backend/supabase_db.py).
--
-- Learners keep: reading their own rows, creating and deleting their own tutor sessions and feedback, and
-- marking their own notifications as read (only the read_status column).

-- 1. Graded practice and mastery: read-only for learners --------------------------------------------------
drop policy if exists "practice_attempts: insert own" on public.practice_attempts;
drop policy if exists "practice_attempts: delete own" on public.practice_attempts;
drop policy if exists "bkt_states: insert own" on public.bkt_states;
drop policy if exists "bkt_states: update own" on public.bkt_states;
drop policy if exists "bkt_states: delete own" on public.bkt_states;

-- 2. Gamification: replace the "for all" policies with read-only ones --------------------------------------
drop policy if exists "learner_xp: upsert own" on public.learner_xp;
drop policy if exists "streak_data: manage own" on public.streak_data;
drop policy if exists "daily_challenges: manage own" on public.daily_challenges;
drop policy if exists "explain_back: manage own" on public.explain_back;

create policy "streak_data: read own" on public.streak_data
  for select to authenticated
  using ((select auth.uid())::text = learner_id or (user_id is not null and (select auth.uid()) = user_id));
create policy "daily_challenges: read own" on public.daily_challenges
  for select to authenticated
  using ((select auth.uid())::text = learner_id or (user_id is not null and (select auth.uid()) = user_id));
create policy "explain_back: read own" on public.explain_back
  for select to authenticated
  using ((select auth.uid())::text = learner_id or (user_id is not null and (select auth.uid()) = user_id));
-- learner_xp already has "learner_xp: read own".

-- Table privileges as a second lock, in case a permissive policy is added later by mistake.
revoke insert, update, delete on public.practice_attempts, public.bkt_states, public.learner_xp,
  public.streak_data, public.daily_challenges, public.explain_back from anon, authenticated;

-- 3. Notifications: learners may only mark their own as read --------------------------------------------
drop policy if exists "notifications: insert own" on public.learner_notifications;
revoke insert, update on public.learner_notifications from anon, authenticated;
grant update (read_status) on public.learner_notifications to authenticated;

-- 4. Tutor sessions: the row's learner_id must be the signed-in user (it is used for filtering) --------------
drop policy if exists "tutor_sessions: insert own" on public.tutor_sessions;
drop policy if exists "tutor_sessions: update own" on public.tutor_sessions;
create policy "tutor_sessions: insert own" on public.tutor_sessions
  for insert to authenticated
  with check ((select auth.uid()) = user_id and (learner_id is null or learner_id = (select auth.uid())::text));
create policy "tutor_sessions: update own" on public.tutor_sessions
  for update to authenticated
  using ((select auth.uid()) = user_id)
  with check ((select auth.uid()) = user_id and (learner_id is null or learner_id = (select auth.uid())::text));

-- 5. Anonymous visitors get nothing ---------------------------------------------------------------------
revoke all on public.tutor_sessions, public.practice_attempts, public.feedback, public.bkt_states,
  public.learner_notifications, public.learner_xp, public.streak_data, public.daily_challenges,
  public.explain_back from anon;
