"""Row Level Security tests: apply every migration to a throwaway PostgreSQL and act as real learners.

Needs PostgreSQL's server binaries (initdb, pg_ctl, postgres). Skipped when they're missing.
Set PG_BIN to their folder if they aren't on PATH. When running as root, set PG_TEST_USER to an
unprivileged account, because PostgreSQL refuses to run as root.

A small stub stands in for Supabase's own schema: the auth.users table, auth.uid() (read from the
request.jwt.claim.sub setting, as Supabase does) and the anon / authenticated / service_role roles.
"""

from __future__ import annotations

import glob
import os
import shutil
import subprocess
import tempfile
import time
import uuid
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
MIGRATIONS = sorted(glob.glob(str(ROOT / "supabase" / "migrations" / "*.sql")))


def _pg_bin() -> str | None:
    candidates = [os.getenv("PG_BIN", "")] + sorted(glob.glob("/usr/lib/postgresql/*/bin"), reverse=True)
    for folder in candidates:
        if folder and os.path.exists(os.path.join(folder, "initdb")):
            return folder
    found = shutil.which("initdb")
    return os.path.dirname(found) if found else None


PG_BIN = _pg_bin()
RUN_AS = os.getenv("PG_TEST_USER") if hasattr(os, "geteuid") and os.geteuid() == 0 else None
pytestmark = pytest.mark.skipif(
    PG_BIN is None or (hasattr(os, "geteuid") and os.geteuid() == 0 and not RUN_AS),
    reason="PostgreSQL server binaries not available (or running as root without PG_TEST_USER)",
)

SUPABASE_STUB = """
create role anon nologin;
create role authenticated nologin;
create role service_role nologin bypassrls;
create schema auth;
create table auth.users (id uuid primary key, raw_user_meta_data jsonb default '{}'::jsonb);
create function auth.uid() returns uuid language sql stable as $$
  select nullif(current_setting('request.jwt.claim.sub', true), '')::uuid $$;
grant usage on schema auth to anon, authenticated, service_role;
grant execute on function auth.uid() to anon, authenticated, service_role;
grant usage on schema public to anon, authenticated, service_role;
alter default privileges in schema public grant all on tables to anon, authenticated, service_role;
create extension if not exists pgcrypto;
"""


def _cmd(args):
    return (["runuser", "-u", RUN_AS, "--"] + args) if RUN_AS else args


@pytest.fixture(scope="module")
def db():
    workdir = tempfile.mkdtemp(prefix="rls_")
    if RUN_AS:
        shutil.chown(workdir, user=RUN_AS)
    data, sock = os.path.join(workdir, "data"), workdir
    subprocess.run(_cmd([f"{PG_BIN}/initdb", "-D", data, "-U", "postgres", "--auth=trust", "-E", "UTF8"]),
                   check=True, capture_output=True)
    # -l sends the server's output to a file: with pipes, the server would keep them open and block us.
    subprocess.run(_cmd([f"{PG_BIN}/pg_ctl", "-D", data, "-l", os.path.join(workdir, "server.log"),
                         "-o", f"-k {sock} -c listen_addresses=''", "-w", "start"]),
                   check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60)

    def psql(sql: str, role: str | None = None, uid: str | None = None, check: bool = True):
        prefix = ""
        if role:
            prefix = f"set role {role}; select set_config('request.jwt.claim.sub', '{uid or ''}', false);\n"
        out = subprocess.run(_cmd(["psql", "-h", sock, "-U", "postgres", "-d", "postgres", "-v", "ON_ERROR_STOP=1",
                                   "-qAt", "-c", prefix + sql]), capture_output=True, text=True)
        if check and out.returncode != 0:
            raise AssertionError(out.stderr)
        return out

    try:
        psql(SUPABASE_STUB)
        for path in MIGRATIONS:
            sql = Path(path).read_text(encoding="utf-8")
            out = subprocess.run(_cmd(["psql", "-h", sock, "-U", "postgres", "-d", "postgres", "-v", "ON_ERROR_STOP=1",
                                       "-q", "-f", "-"]), input=sql, capture_output=True, text=True)
            assert out.returncode == 0, f"{os.path.basename(path)} failed: {out.stderr}"
        yield psql
    finally:
        subprocess.run(_cmd([f"{PG_BIN}/pg_ctl", "-D", data, "-m", "immediate", "stop"]), capture_output=True)
        time.sleep(0.2)
        shutil.rmtree(workdir, ignore_errors=True)


@pytest.fixture(scope="module")
def learners(db):
    alice, bob = str(uuid.uuid4()), str(uuid.uuid4())
    db(f"insert into auth.users (id) values ('{alice}'), ('{bob}');")
    # Server-side writes (service role bypasses RLS), as backend/supabase_db.py does after grading.
    db(f"""
        insert into public.tutor_sessions (id, user_id, learner_id, question) values
          (gen_random_uuid(), '{alice}', '{alice}', 'alice question');
        insert into public.learner_xp (learner_id, user_id, total_xp) values ('{alice}', '{alice}', 40);
        insert into public.bkt_states (learner_id, user_id, misc_id, p_mastery) values ('{alice}', '{alice}', 'M1_add_across', 0.4);
        insert into public.learner_notifications (id, learner_id, user_id, title, message) values ('n1', '{alice}', '{alice}', 't', 'm');
    """)
    return alice, bob


def test_learner_reads_only_their_own_rows(db, learners):
    alice, bob = learners
    assert db("select count(*) from public.tutor_sessions", "authenticated", alice).stdout.strip().endswith("1")
    assert db("select count(*) from public.tutor_sessions", "authenticated", bob).stdout.strip().endswith("0")
    assert db("select count(*) from public.learner_xp", "authenticated", bob).stdout.strip().endswith("0")


def test_anonymous_role_reads_nothing(db, learners):
    out = db("select count(*) from public.tutor_sessions", "anon", "", check=False)
    assert out.returncode != 0 and "permission denied" in out.stderr


@pytest.mark.parametrize("sql", [
    "update public.learner_xp set total_xp = 999999",
    "insert into public.learner_xp (learner_id, user_id, total_xp) values ('{me}', '{me}', 999999)",
    "update public.bkt_states set p_mastery = 0.99",
    "insert into public.practice_attempts (user_id, learner_id, practice_id, correct) values ('{me}', '{me}', 'p', true)",
    "insert into public.daily_challenges (learner_id, user_id, challenge_date, completed, correct, xp_earned) values ('{me}', '{me}', current_date, true, true, 30)",
    "insert into public.explain_back (learner_id, user_id, learner_explanation, stars, xp_earned) values ('{me}', '{me}', 'x', 3, 70)",
    "insert into public.streak_data (learner_id, user_id, current_streak) values ('{me}', '{me}', 365)",
    "update public.learner_notifications set title = 'changed'",
])
def test_learner_cannot_write_scores(db, learners, sql):
    alice, _ = learners
    out = db(sql.format(me=alice), "authenticated", alice, check=False)
    assert out.returncode != 0, f"learner write was allowed: {sql}"
    assert db(f"select total_xp from public.learner_xp where learner_id = '{alice}'").stdout.strip() == "40"


def test_learner_can_mark_own_notification_read_only(db, learners):
    alice, bob = learners
    db("update public.learner_notifications set read_status = true", "authenticated", bob)  # matches no rows
    assert db("select read_status from public.learner_notifications where id = 'n1'").stdout.strip() == "f"
    db("update public.learner_notifications set read_status = true", "authenticated", alice)
    assert db("select read_status from public.learner_notifications where id = 'n1'").stdout.strip() == "t"


def test_session_insert_must_belong_to_the_signed_in_user(db, learners):
    alice, bob = learners
    ok = db(f"insert into public.tutor_sessions (learner_id, question) values ('{bob}', 'mine')", "authenticated", bob,
            check=False)
    assert ok.returncode == 0, ok.stderr
    spoof = db(f"insert into public.tutor_sessions (learner_id, question) values ('{alice}', 'spoof')",
               "authenticated", bob, check=False)
    assert spoof.returncode != 0
    other_user = db(f"insert into public.tutor_sessions (user_id, learner_id, question) values ('{alice}', '{alice}', 'x')",
                    "authenticated", bob, check=False)
    assert other_user.returncode != 0


def test_learner_cannot_delete_someone_elses_session(db, learners):
    alice, bob = learners
    db("delete from public.tutor_sessions", "authenticated", bob)
    assert db(f"select count(*) from public.tutor_sessions where user_id = '{alice}'").stdout.strip() == "1"


# ------------------------------------------------------------------------------- learner_records (server-only)

def test_learner_records_are_server_only(db, learners):
    """It holds handed-out answer keys, so no learner (or visitor) may read or write it, even their own rows."""
    alice, _ = learners
    db(f"""insert into public.learner_records (user_id, kind, record_key, payload)
           values ('{alice}', 'answer_keys', 'practice_1', '{{"answer": "5/6"}}')
           on conflict (user_id, kind, record_key) do update set payload = excluded.payload;""")
    for role, uid in (("authenticated", alice), ("anon", "")):
        for sql in ("select payload from public.learner_records",
                    f"insert into public.learner_records (user_id, kind, record_key) values ('{alice}', 'learner_xp', 'x')",
                    "update public.learner_records set deleted = true",
                    "delete from public.learner_records"):
            out = db(sql, role, uid, check=False)
            assert out.returncode != 0 and "permission denied" in out.stderr, (role, sql)
    assert db("select count(*) from public.learner_records where not deleted").stdout.strip() == "1"


def test_learner_records_reject_unknown_kinds_and_cascade_with_the_user(db):
    temp = "00000000-0000-4000-8000-00000000abcd"
    db(f"insert into auth.users (id) values ('{temp}') on conflict do nothing;")
    bad = db(f"insert into public.learner_records (user_id, kind, record_key) values ('{temp}', 'profiles', 'x')",
             check=False)
    assert bad.returncode != 0 and "check" in bad.stderr.lower()
    db(f"insert into public.learner_records (user_id, kind, record_key) values ('{temp}', 'xp_log', 'a:1')")
    db(f"delete from auth.users where id = '{temp}'")
    assert db(f"select count(*) from public.learner_records where user_id = '{temp}'").stdout.strip() == "0"
