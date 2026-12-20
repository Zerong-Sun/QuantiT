"""Isolated, clock-driven tests. Never target a user's trading DB or live prices."""
from datetime import datetime
import json
import sqlite3
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pandas as pd
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from quantit.api import frontend, strategy_lab
from quantit.research.strategy_lab import paper


def book(**kwargs):
    return {"cash": 100000., "positions": [], "pending": [], "next": None, **kwargs}


def test_equity_open_close_income_and_full_switch():
    a = book(pending=[dict(symbol="A", weight=1.)], next="01")
    quote = dict(open=100., close=110., split=1., dividend=2.)
    a, fills = paper.equity_close(a, "01", {"A": quote})
    q = 100000 / (100 * 1.001)
    assert a["cash"] == 0
    assert fills[0]["fees"] == pytest.approx(q * .1)
    assert a["equity"] == pytest.approx(110 * q)  # No dividend earned on the opening buy.
    quote = dict(open=55., close=53., split=2., dividend=1.)
    b, fills = paper.equity_close(book(**a), "02", {"A": quote})
    assert not fills and b["equity"] == pytest.approx(108 * q)
    assert b["cash"] == pytest.approx(2 * q)
    target = book(**b, next="03", pending=[dict(symbol="B", weight=1.)])
    bars = {s: dict(open=n, close=n, split=1, dividend=0) for s, n in [("A", 53), ("B", 30)]}
    c, trades = paper.equity_close(target, "03", bars)
    assert sorted((t["side"], t["symbol"]) for t in trades) == [("buy","B"),("sell","A")]
    assert c["equity"] == pytest.approx(b["equity"] - sum(t["fees"] for t in trades))
    bars["B"]["close"] = float("nan")
    with pytest.raises(ValueError):
        paper.equity_close(target, "03", bars)
    with pytest.raises(ValueError):
        paper.equity_close(target, "04", {"A": bars["A"], "B": quote})


def test_vx_mark_and_roll_no_spread_credit():
    old = dict(symbol="VX A", price=17., quantity=-1)
    a = book(positions=[old], next="02", pending=[dict(symbol="VX B", quantity=-1)])
    row = SimpleNamespace(contract="B", settle=24., exit_settle=16.5)
    b, fills = paper.vx_close(a, "02", row, "A")
    assert b["equity"] == 100000 + 500 - 106 == b["cash"]
    assert [(f["symbol"], f["side"], f["price"]) for f in fills] == [
        ("VX A", "buy", 16.5), ("VX B", "sell", 24.)]
    a["pending"][0]["quantity"] = 0
    out, fills = paper.vx_close(a, "02", row, "A")
    assert out["positions"] == [] and len(fills) == 1
    assert out["equity"] == 100000 + 500 - 53
    with pytest.raises(ValueError):
        paper.vx_close(a, "02", row, "B")


def test_read_only_api_handles_missing_and_bad_snapshots(tmp_path, monkeypatch):
    monkeypatch.setattr(strategy_lab, "ROOT", tmp_path)
    app = FastAPI()
    frontend.mount_frontend(app)
    client = TestClient(app)
    assert client.get("/strategy-paper").status_code == 200
    endpoint = "/api/v1/strategy-paper"
    assert client.get(endpoint).status_code == 404 and list(tmp_path.iterdir()) == []
    path = tmp_path / "strategy-paper.json"
    path.write_text("{}")
    assert client.get(endpoint).status_code == 503
    path.write_text(json.dumps(dict(books=[], warnings=[], updated="2026-12-20")))
    response = client.get(endpoint)
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    assert client.post(endpoint).status_code == 405
    assert list(tmp_path.iterdir()) == [path]


@pytest.fixture
def sim(tmp_path):
    xc = pytest.importorskip("exchange_calendars")
    from quantit.research.strategy_lab import forward
    db = sqlite3.connect(tmp_path / "paper.db")
    paper.initialize(db)
    data = forward.Data(tmp_path, "2026-12-23", "pin")
    data.curve = pd.DataFrame({
        "contract": ["2027-01-20"]*4, "second_contract": ["2027-02-17"]*4,
        "settle": [20., 19., 18., 17.], "exit_settle": [20., 19., 18., 17.],
        "second": [21., 18., 19., 16.]},
        index=pd.to_datetime(["2026-12-18","2026-12-21","2026-12-22","2026-12-23"]))
    try:
        yield forward, db, xc, data
    finally:
        db.close()


def _clock(day, hour=20):
    return lambda: datetime.fromisoformat(f"{day}T{hour:02}:00").replace(tzinfo=ZoneInfo("America/New_York"))


def test_forward_transitions_idempotent_and_no_retroactive_forecasts(sim):
    f, db, xc, data = sim
    meta = dict(kind="futures", key="carry", id="futures-v1-carry", version="pin", description="")
    cal = xc.get_calendar("CFE")
    def run(day, hour=20):
        clock = _clock(day, hour)
        return f.advance(db, meta, cal, f.last_session(cal, clock()), data, clock)
    state = run("2026-12-20")
    assert not state["positions"] and state["next"] == "2026-12-21"
    assert state["pending"] == [dict(symbol="VX 2027-01-20", quantity=-1)]
    assert run("2026-12-21", 18) == state
    first = run("2026-12-21")
    assert first["equity"] == 99947 and first["positions"][0]["price"] == 19.
    assert first["pending"][0]["quantity"] == 0
    assert run("2026-12-21") == first
    # Miss Tuesday evening. Only Monday's stored exit may be filled. No new Tuesday forecast.
    later = run("2026-12-23")
    assert later["equity"] == 100000 + 1000 - 106
    assert later["missed"] == 1 and not later["positions"]
    view = paper.display(db, meta)
    assert len(view["nav"]) == 4
    assert [t["date"] for t in view["trades"]] == ["2026-12-21", "2026-12-22"]
    with pytest.raises(ValueError):
        run("2026-12-21")
    with pytest.raises(ValueError):
        f.advance(db, dict(meta, version="changed"), cal, "2026-12-23", data, _clock("2026-12-23"))


def test_missing_vx_day_cannot_drop_a_mark(sim):
    f, db, xc, data = sim
    meta = dict(kind="futures", key="carry", id="test", version="pin")
    cal = xc.get_calendar("CFE")
    state = f.advance(db, meta, cal, "2026-12-18", data, _clock("2026-12-20"))
    data.curve = data.curve.drop(pd.Timestamp("2026-12-21"))
    with pytest.raises(ValueError):
        f.advance(db, meta, cal, "2026-12-22", data, _clock("2026-12-22"))
    assert paper.last(db, "test") == state


def test_equity_month_end_and_missed_open(sim, monkeypatch):
    f, db, xc, data = sim
    cal = xc.get_calendar("XNYS")
    meta = dict(kind="equity", key="blend", id="e", version="pin", description="")
    assert f.next_month(cal, "2026-12-18") == "2027-01-04"
    def run(day, hour=20):
        now = _clock(day, hour)
        return f.advance(db, meta, cal, f.last_session(cal, now()), data, now)
    assert not run("2026-12-20")["pending"]
    data.weights = lambda day: {"blend": {"A": 1.}}
    assert not run("2026-12-31", 17)["pending"]
    assert run("2026-12-31")["next"] == "2027-01-04"
    from quantit.research.strategy_lab import paper_equity
    def missing(*args):
        raise ValueError("not published")
    monkeypatch.setattr(paper_equity, "bars", missing)
    with pytest.raises(ValueError):
        run("2027-01-04")
    assert paper.last(db, "e")["cursor"] == "2026-12-31"
    monkeypatch.setattr(paper_equity, "bars", lambda *args: {"A": dict(open=95, close=100, split=1, dividend=0)})
    assert run("2027-01-04")["equity"] == pytest.approx(100000 / .95 / 1.001)
    assert len(paper.display(db, meta)["trades"]) == 1
    meta["id"] = "late"
    # A first visit after the scheduled opening cannot buy with hindsight.
    assert not run("2027-01-04", 10)["pending"]
    assert run("2027-01-04")["missed"] == 1
    assert not paper.display(db, meta)["trades"]


def test_vx_early_close_never_lodges_after_morning_cutoff(sim):
    f, db, xc, data = sim
    cal = xc.get_calendar("CFE")
    meta = dict(kind="futures", key="carry", id="early", version="pin")
    late = f.advance(db, meta, cal, "2026-12-23", data, _clock("2026-12-24", 14))
    assert not late["pending"]


def test_frozen_model_survives_retraining_and_rejects_damage(sim, tmp_path):
    f = sim[0]
    source = tmp_path / "equity-v2.sqlite3"
    version = "af" * 8
    db = sqlite3.connect(source)
    db.execute("CREATE TABLE fits(stage, version)")
    db.execute("INSERT INTO fits VALUES('test',?)", (version,))
    db.commit()
    db.close()
    model = f.checked_model(tmp_path, "equity", version)
    source.write_bytes(b"another run")
    assert f.checked_model(tmp_path, "equity", version) == model
    (model / source.name).write_bytes(b"corruption")
    with pytest.raises(ValueError):
        f.checked_model(tmp_path, "equity", version)


def test_yearly_check_keeps_year_boundary_and_purges_unsettled_labels():
    from quantit.research.strategy_lab.annual_check import folds
    dates = pd.bdate_range("2019-11-01", "2021-02-01").to_series()
    data = pd.DataFrame(dict(date=dates, entry=dates.shift(-1), exit=dates.shift(-2), mature=dates.shift(-11)))
    windows = list(folds(data))
    assert len(windows) == 2
    for rows, train, info in windows:
        assert train.mature.max() < rows.date.min()
        assert info["last"] < info["cutoff"]
    assert windows[0][0].exit.iloc[-1] == windows[1][0].entry.iloc[0]
