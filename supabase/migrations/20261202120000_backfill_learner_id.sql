-- Older rows were saved before tutor_sessions / practice_attempts had a learner_id column.
-- The app filters history by learner_id (= the signed-in user's id), so copy it from user_id.
update public.tutor_sessions set learner_id = user_id::text where learner_id is null and user_id is not null;
update public.practice_attempts set learner_id = user_id::text where learner_id is null and user_id is not null;
