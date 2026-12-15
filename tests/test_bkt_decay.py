"""Per-concept forgetting: mastery above the prior decays as p_floor + (p - p_floor) * exp(-dt / tau)."""
from __future__ import annotations

import math
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from backend import backend_code as bc

NOW = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)
FLOOR = bc.DEFAULT_BKT_PARAMS["p_init"]


def ago(days: float) -> str:
    return (NOW - timedelta(days=days)).isoformat()


@pytest.fixture(autouse=True)
def tau_30(monkeypatch):
    monkeypatch.setenv("BKT_DECAY_TAU_DAYS", "30")


def test_decay_follows_the_exponential_toward_the_prior():
    assert bc.decay_mastery(0.9, ago(30), NOW) == pytest.approx(FLOOR + 0.4 * math.exp(-1))
    assert bc.decay_mastery(0.9, ago(0), NOW) == pytest.approx(0.9)
    assert bc.decay_mastery(0.9, ago(3650), NOW) == pytest.approx(FLOOR, abs=1e-6)


@pytest.mark.parametrize("p,last,tau", [
    (0.3, ago(100), None),           # below the prior: forgetting never makes a weak concept look weaker
    (0.9, "not-a-date", None),       # unknown timestamp
    (0.9, None, None),
    (0.9, ago(-5), None),            # clock skew: a future timestamp does not grow mastery
    (0.9, ago(100), 0.0),            # decay switched off
])
def test_decay_leaves_mastery_alone_when_it_should(p, last, tau):
    assert bc.decay_mastery(p, last, NOW, tau_days=tau) == p


def test_naive_and_z_timestamps_are_read_as_utc():
    naive = (NOW - timedelta(days=30)).replace(tzinfo=None).isoformat()
    z = (NOW - timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
    assert bc.decay_mastery(0.9, naive, NOW) == pytest.approx(bc.decay_mastery(0.9, z, NOW))


def test_env_var_disables_decay(monkeypatch):
    monkeypatch.setenv("BKT_DECAY_TAU_DAYS", "0")
    assert bc.decay_mastery(0.9, ago(365), NOW) == 0.9
    monkeypatch.setenv("BKT_DECAY_TAU_DAYS", "junk")
    assert bc.decay_mastery(0.9, ago(30), NOW) < 0.9  # falls back to 30 days


def _answer(db, lid, correct, ts):
    bc.log_attempt_db(lid, "s1", "p1", "M1_add_across", "1/2", int(correct), None, 0.9, db_path=db, ts=ts)


def test_bkt_update_starts_from_the_decayed_prior(tmp_path):
    db = str(tmp_path / "t.db")
    fresh, stale = str(uuid.uuid4()), str(uuid.uuid4())
    for lid, gap in ((fresh, 0), (stale, 90)):
        for i in range(4):
            _answer(db, lid, True, ago(gap + 10 - i))
        _answer(db, lid, True, ago(0))  # one more correct answer, after a gap of `gap` days
    m_fresh = bc.get_bkt_masteries(fresh, db_path=db)["M1_add_across"]
    m_stale = bc.get_bkt_masteries(stale, db_path=db)["M1_add_across"]
    assert m_stale < m_fresh  # the 90-day gap cost something even though the answers were identical


def test_dashboard_reports_retention_and_a_review_queue_without_changing_mastery(tmp_path):
    db = str(tmp_path / "t.db")
    lid = str(uuid.uuid4())
    for i in range(6):
        _answer(db, lid, True, ago(120 - i))  # mastered four months ago, not practised since
    stored = bc.get_bkt_masteries(lid, db_path=db)["M1_add_across"]
    data = bc.get_learner_dashboard_data(lid, db_path=db)
    concept = next(c for c in data["concept_mastery"] if c["key"] == "M1_add_across")
    queue = data["review_queue"]
    assert [q["key"] for q in queue] == ["M1_add_across"]
    assert queue[0]["mastery_percent"] == int(round(stored * 100)) >= 80  # raw mastery unchanged
    assert queue[0]["retention_percent"] < 80
    assert concept["mastery_percent"] == queue[0]["mastery_percent"]
    assert concept["retention_percent"] == queue[0]["retention_percent"]
