"""Use a synthetic clock and disposable journal. Production exposes no date override."""
from datetime import datetime
from pathlib import Path
import sqlite3

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from quantit.api.hk_matrix import attach_hk_matrix_routes
from quantit.research.hk_matrix import shadow
from scripts import hk_forward as job, project_status, install_hk_forward


def hk(value):
    return datetime.fromisoformat(value).replace(tzinfo=shadow.HK)


def test_closed_sessions_half_day_and_cutoff():
    assert job.first_session(hk("2026-12-26 16:00")) == "2026-12-28"
    assert job.latest(hk("2026-12-28 16:29")) == "2026-12-24"
    assert job.latest(hk("2026-12-28 16:30")) == "2026-12-28"
    assert job.first_session(hk("2026-12-28 16:30")) == "2026-12-29"
    assert job.latest(hk("2026-12-31 15:29")) == "2026-12-30"
    assert job.latest(hk("2026-12-31 15:30")) == "2026-12-31"
    assert job.cutoff("2026-12-31") == hk("2027-01-04 09:00")


class Feed:
    def __init__(self):
        self.stock_days, self.put_days, self.marks = [], [], []
        self.available = True
        self.suspended = set()

    def load(self, root, day, symbols=None):
        if symbols is None:
            self.stock_days.append(day)
            return dict(day=day, scores={f"{n:04}.HK":dict(ic=n,rule=-n) for n in range(20)})
        self.put_days.append(day)
        if not self.available:
            raise ValueError("not ready")
        assert symbols == [f"{n:04}.HK" for n in range(19,14,-1)]
        return dict(day=day, meta=dict(entry=job.shift(day, 1)),
                    picks={s:dict(contract=f"1{s[:4]}/2026-10-01") for s in symbols[:2]})

    def window_prices(self, root, asof, day, symbols, field):
        return {s:(10., 11.) for s in symbols}

    def settlements(self, root, day, contracts):
        self.marks.append(day)
        if not self.available:
            raise ValueError("missing day")
        return {c: (None if day in self.suspended or c.startswith("10018") else .2 if day=="2026-12-29" else .3)
                for c in contracts}


@pytest.fixture
def env(tmp_path):
    path = tmp_path / shadow.JOURNAL
    path.parent.mkdir(parents=True)
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    shadow.initialize(db, hk("2026-12-26 15:00"), "2026-12-28", job.LOCK_SHA)
    feed = Feed()

    def tick(value):
        return job.advance(tmp_path, db, lambda:hk(value), feed, feed)
    yield db, feed, tick
    db.close()


def test_no_historical_signal_or_reselection(env, tmp_path):
    db, feed, tick = env
    for d in ("2026-12-26 16:00", "2026-12-28 12:00"):
        assert not tick(d)
        assert not feed.stock_days
    feed.available = False
    assert list(tick("2026-12-28 17:00")) == ["put"]
    assert db.execute("SELECT count(*) FROM samples").fetchone()[0] == 2
    feed.available = True
    assert not tick("2026-12-29 06:00")
    assert not tick("2026-12-29 08:45")
    assert feed.stock_days == ["2026-12-28"] and len(feed.put_days) == 2
    view = shadow.summary(db,hk("2026-12-29 08:46"))
    ic, rule, put = view["tracks"]
    assert ic["recent"][0]["symbols"][0] == "0019.HK"
    assert rule["recent"][0]["symbols"][0] == "0000.HK"
    assert ic["pending"] == 1 and ic["meanNet"] is None
    assert (put["pending"], put["skipped"]) == (2, 3)
    assert put["recent"][0]["entry"] == "2026-12-29"
    assert put["recent"][0]["due"] == "2027-01-06"
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("DELETE FROM samples")
    info = project_status.inspect(tmp_path, str(shadow.JOURNAL), "registration", "registered_at")
    assert len(info["tracks"]) == 3


def test_missed_session_and_late_network_response(env, tmp_path):
    db, feed, tick = env
    times = iter(map(hk, ["2026-12-29 08:59", "2026-12-29 09:01"]))
    assert job.advance(tmp_path,db,lambda:next(times),feed,feed)
    assert not db.execute("SELECT * FROM samples").fetchall()
    tick("2026-12-29 09:02")
    tick("2026-12-29 16:30")
    assert list(map(tuple, db.execute("SELECT DISTINCT track,day FROM samples"))) == [("put","2026-12-29")]
    assert db.execute("SELECT count(*) FROM gaps").fetchone()[0] == 3


def test_settlement_exact_days_costs_and_missing_archive(env):
    db, feed, tick = env
    tick("2026-12-28 17:00")
    feed.available = False
    tick("2027-01-07 10:00")
    assert feed.marks == ["2026-12-29"] and db.execute("SELECT count(*) FROM outcomes").fetchone()[0] == 0
    feed.available = True
    feed.suspended = {"2027-01-06"}
    tick("2027-01-08 10:00")
    results = db.execute("SELECT status,exit,net,benchmark FROM outcomes ORDER BY sample").fetchall()
    assert results[0]["exit"] == "2027-01-07"
    assert results[0]["net"] == pytest.approx(1.5*.985/1.015-1)
    assert results[0]["benchmark"] == pytest.approx(-.1)
    assert results[1]["status"] == "no_entry"
    tick("2027-01-28 10:00")
    rows = db.execute("SELECT * FROM outcomes WHERE exit='2027-01-27'").fetchall()
    assert len(rows) == 2
    assert rows[0]["net"] == pytest.approx(1.1*.9975/1.0025-1)
    assert rows[1]["net"] == rows[0]["benchmark"]
    assert feed.stock_days == ["2026-12-28"]


def test_mature_missing_put_pressure_only_after_grace(env):
    db, feed, tick = env
    tick("2026-12-28 17:00")
    feed.suspended = {job.shift("2027-01-06", n) for n in range(4)}
    tick("2027-01-11 10:00")
    assert not db.execute("SELECT net FROM outcomes WHERE status='zero_recovery'").fetchall()
    tick("2027-01-12 10:00")
    assert db.execute("SELECT net FROM outcomes WHERE status='zero_recovery'").fetchone()[0] == -1


def test_api_no_writes_or_upstream(tmp_path):
    app = FastAPI()
    attach_hk_matrix_routes(app,tmp_path)
    client = TestClient(app)
    assert client.get("/api/v1/hk-matrix/forward").json()["tracks"] == []
    assert client.get("/api/v1/hk-matrix/report").status_code == 404
    assert not any(tmp_path.iterdir())
    file = tmp_path/shadow.REPORT
    file.parent.mkdir(parents=True)
    file.write_text("<h1>研究</h1>")
    r = client.get("/api/v1/hk-matrix/report")
    assert "研究" in r.text and "sandbox" in r.headers["content-security-policy"]
    cfg = install_hk_forward.config(tmp_path, tmp_path, Path("/usr/bin/python"))
    assert cfg["ProgramArguments"][-2:] == ["-m", "scripts.hk_forward"]
    assert cfg["StartInterval"] == 900
