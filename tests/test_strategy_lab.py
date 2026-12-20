"""Research invariants. These tests require neither local archives nor network access."""
import json
import sqlite3

import numpy as np
import pandas as pd
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from quantit.api import strategy_lab as api
from quantit.research.strategy_lab import core, equity, macro, vx


def test_macro_uses_availability_and_stale_data_blocks():
    obs = pd.DataFrame({"policy": [0., .25]}, index=pd.to_datetime(["2024-01-05", "2024-01-11"]))
    assert macro.asof(obs, pd.to_datetime(["2024-01-10", "2024-01-11"]), 7).policy.tolist() == [0., .25]
    for d in ["2024-01-01", "2024-01-19"]:
        with pytest.raises(ValueError):
            macro.asof(obs, pd.to_datetime([d]), 7)
    with pytest.raises(ValueError):
        macro.parse("vix", b"DATE,CLOSE\n2024-01-01,15\n2024-01-01,16")


def test_overlapping_labels_and_unrealised_outcomes_do_not_train():
    days = pd.Series(pd.bdate_range("2023-10-01", periods=110))
    frame = pd.DataFrame(dict(date=days, entry=days.shift(-1), exit=days.shift(-2), mature=days.shift(-6)))
    train, test = core.split(frame, "2024", "2025")
    first = frame.loc[test, "date"].min()
    assert (frame.mature[train] < first).all()
    assert not train[frame.mature == first].any()
    assert not test.tail(2).any()
    x = pd.DataFrame({"risk": np.arange(len(frame)), "constant": 1.})
    y = x.risk.copy()
    model = core.Ridge.fit(x[train], y[train])
    y[~train] = -10000
    assert core.Ridge.fit(x[train], y[train]).record() == model.record()
    assert np.isfinite(model.predict(x[test])).all()


def test_equity_selection_and_drift_both_sides():
    d = pd.to_datetime(["2024-01-31", "2024-02-29"])
    f = pd.DataFrame(dict(date=d.repeat(2), symbol=["A", "B"]*2, ret=[1.,0.,0.,0.], policy=0.,
                          entry=pd.to_datetime(["2024-02-01","2024-03-01"]).repeat(2),
                          exit=pd.to_datetime(["2024-03-01","2024-04-01"]).repeat(2)))
    assert equity.target_weights(f, pd.Series([1.,1.,2.,3.])).tolist() == [1.,0.,0.,1.]
    w = pd.Series(.5, index=f.index)
    p = equity.replay(f, w)
    np.testing.assert_allclose(p.turnover, [1, 1/3+1])
    np.testing.assert_allclose(p.net, [1.5*.999-1, (1-.001/3)*.999-1])
    f.loc[2,"ret"] = np.nan
    with pytest.raises(ValueError):
        equity.replay(f, w)


def test_feature_interactions_fit_on_historical_dates_only():
    dates = pd.Series(pd.date_range("2022-01-01", periods=3).repeat(2))
    x = pd.DataFrame({"m": [-1.,1.]*3})
    c = pd.DataFrame({"slope": [0.,0.,1.,1.,20.,20.]})
    train = dates < dates.iloc[-1]
    early, params = equity.interactions(x, c, train, dates)
    c.loc[~train] = -500
    mutated, after = equity.interactions(x, c, train, dates)
    assert params == after
    pd.testing.assert_frame_equal(early[train], mutated[train])


def test_roll_charges_two_sides_and_does_not_book_the_term_spread():
    dates = pd.bdate_range("2023-01-01", periods=48)
    prices = np.r_[np.full(25, 18.), np.full(23, 23.)]
    exits = np.r_[18., prices[:-1]]
    x = pd.DataFrame(dict(settle=prices, second=prices+1, third=prices+2, days=18,
                          exit_settle=exits, ret=0., volume=300,
                          contract=np.where(prices==18,"A","B")),index=dates)
    f = vx.prepare(x).iloc[:7].copy()
    f["policy"] = 0.
    assert f.entry.iloc[0] == dates[22] and f.exit.iloc[0] == dates[23]
    assert f.mature.iloc[0] == dates[27]
    assert f.target.iloc[0] == 0
    p = vx.replay(f, vx.positions(f))
    assert p.grossUSD.sum() == 0
    assert p.turnover.tolist() == [1,0,0,2,0,0,1]
    assert p.feesUSD.sum() == 4 * 53
    assert (1+p.stress).prod() == pytest.approx(1-8*53/100000)
    x.iloc[26, x.columns.get_loc("ret")] = .1
    with pytest.raises(ValueError):
        vx.prepare(x)


def test_cooling_ignores_overlaps():
    assert vx.cooling_positions(pd.Series(True,index=range(13))).tolist() == ([-1]*5+[0])*2+[-1]


def test_initial_loss_in_drawdown_and_paired_trimming():
    assert core.stats([-.1,.2], 12)["drawdown"] == pytest.approx(-.1)
    with pytest.raises(ValueError):
        core.stats([], 12)
    with pytest.raises(ValueError):
        core.describe(pd.DataFrame({"date": [1,2,3]}), 12)


def test_snapshot_read_only_and_failure_modes(tmp_path, monkeypatch):
    monkeypatch.setattr(api, "ROOT", tmp_path)
    app = FastAPI()
    api.attach_strategy_lab(app)
    c = TestClient(app)
    url = "/api/v1/strategy-lab/"
    assert c.get(url+"other").status_code == 422
    assert c.get(url+"equity").status_code == 404
    assert not list(tmp_path.iterdir())
    assert c.post(url+"equity").status_code == 405
    path = tmp_path/"equity-study.sqlite3"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE snapshot(body)")
        db.execute("INSERT INTO snapshot VALUES ('invalid')")
    assert c.get(url+"equity").status_code == 503
    live = {"kind": "equity", "winner": "micro", "models": {"micro": {}}}
    with sqlite3.connect(path) as db:
        db.execute("UPDATE snapshot SET body=?", (json.dumps(live),))
        db.execute("CREATE TABLE equity_ledger(stage,model,date)")
        db.execute("INSERT INTO equity_ledger VALUES('test','micro','2026-01-01')")
    assert c.get(url+"equity").json() == live
    assert "test,micro,2026-01-01" in c.get(url+"equity?format=csv").text
