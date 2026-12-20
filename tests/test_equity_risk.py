"""Accounting and falsification checks for US equity exposure overlays."""
from __future__ import annotations

import sqlite3

import numpy as np
import pandas as pd
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from quantit.api import frontend, strategy_lab
from quantit.research.strategy_lab import equity_risk as study, exposure_replay as sim, exposure_review as review


def example():
    sessions = pd.bdate_range("2020-01-01", periods=8)
    days = sessions[2:]
    weights = pd.DataFrame(dict(date=sessions[[1, 1, 4]], entry=days[[0, 0, 3]], exit=days[[3, 3, 5]],
                                symbol=["A", "B", "B"], weight=[.5, .5, 1.]))
    opens = pd.DataFrame({"A": [10, 20, 20, 20, np.nan, np.nan], "B": [10]*6}, index=days)
    closes = opens.copy()
    closes.at[days[0], "A"] = 15
    reference = pd.Series([1.25, 1.5, 1.5, 1.5, 1.5, 1.5], index=days)
    data = pd.DataFrame(dict(vol20=.14, vix=20., forecast=.2, vol=[.3, 1., .5, .45, .8, .9, .7],
                             trend_vol=.5, learned=.7), index=sessions[:-1])
    info = {"cash_exits": [], "zero_volume": []}
    return weights, opens, closes, info, data, reference


def test_cost_funded_out_of_assets_and_exact_liquidation():
    t = sim.tape(*example())
    rows = sim.replay(t, [1, 1, 1, 1, 1, 0])
    assert rows.nav.iloc[0] == pytest.approx(1.25/1.001)
    assert rows.turnover.iloc[0] == pytest.approx(1/1.001)
    assert rows.turnover.iloc[1] == 0
    # At the second monthly open, sell 2/3 of assets in A and buy B with the proceeds net of fee.
    assert rows.turnover.iloc[3] == pytest.approx((4/3)/1.001)
    assert rows.turnover.iloc[-1] == pytest.approx(1)
    assert rows.nav.iloc[-1] == pytest.approx(1.5/1.001 * (1-.001*(4/3)/1.001)*.999)
    assert rows.cash.min() >= 0
    sim.audit(t, rows)
    for field in ["nav", "cash", "cost", "turnover", "exposure", "drawdown"]:
        bad = rows.copy()
        bad.loc[t.dates[2], field] += .0001
        with pytest.raises(AssertionError):
            sim.audit(t, bad)


def test_next_open_uses_prior_close_and_carries_gap_before_trading():
    inputs = example()
    t = sim.tape(*inputs)
    commands = sim.targets(t, inputs[-1])
    late = sim.targets(t, inputs[-1], delay=1)
    assert commands.vol.tolist() == [1, .5, .45, .8, .9, 0]
    assert late.vol.tolist() == [.3, 1, .5, .45, .8, 0]
    active = sim.replay(t, commands.vol, fee=0.)
    assert active.openNav.iloc[1] == pytest.approx(1.5)
    assert active.overnight.iloc[1] == pytest.approx(.2)
    assert active.exposure.tolist() == pytest.approx([1, .5, .5, .8, .9, 0])
    # At the monthly switch, sell A (1/3) and buy B up from 1/6 to .8.
    assert active.turnover.tolist() == pytest.approx([1, .5, 0, 1/3 + .8 - 1/6, .1, .9])
    altered = inputs[-1].copy()
    altered.iloc[2:] *= .50
    brake = sim.targets(t, altered).brake
    assert brake.iloc[:3].tolist() == [1, 1, 1]
    assert brake.iloc[3] == .25
    assert sim.targets(t, altered, delay=1).brake.iloc[3] == 1


def test_cash_acquisition_generates_no_trade_and_cannot_be_bought_back():
    inputs = example()
    inputs[3]["cash_exits"] = [dict(effective=str(inputs[1].index[1].date()), symbol="A", cash_mark=20.)]
    t = sim.tape(*inputs)
    rows = sim.replay(t, [1, 1, .75, .75, .75, 0], fee=0.)
    assert rows.cash.iloc[1] == pytest.approx(1)
    assert rows.turnover.iloc[1] == 0
    assert rows.exposure.iloc[1] == pytest.approx(1/3)
    assert rows.turnover.iloc[2] == pytest.approx(.75-1/3)
    assert rows.turnover.iloc[3] == pytest.approx(0)
    sim.audit(t, rows, fee=0.)


def test_zero_volume_is_an_ex_post_failure_not_a_signal():
    inputs = example()
    inputs[3]["zero_volume"] = [dict(date=str(inputs[1].index[1].date()), symbol="A")]
    t = sim.tape(*inputs)
    with pytest.raises(ValueError, match="zero reported volume"):
        sim.replay(t, [1., .5, .5, .5, .5, 0])
    np.testing.assert_array_equal(sim.replay(t, [1]*5+[0]).nav, sim.replay(sim.tape(*example()), [1]*5+[0]).nav)


def test_missing_prices_future_signal_or_invalid_target_block_replay():
    inputs = example()
    inputs[2].iloc[1, 1] = np.nan
    with pytest.raises(ValueError, match="held price"):
        sim.tape(*inputs)
    inputs = example()
    inputs[0].loc[0, "date"] = inputs[1].index[0]
    with pytest.raises(ValueError, match="rebalance"):
        sim.tape(*inputs)
    inputs = example()
    inputs[4].drop(inputs[4].index[2], inplace=True)
    with pytest.raises(ValueError, match="signal session"):
        sim.tape(*inputs)
    for bad in [.0, -.2, 1.001, np.nan]:
        with pytest.raises(ValueError, match="Invalid exposure"):
            sim.replay(sim.tape(*example()), [1, 1, bad, 1, 1, 0])


def test_validation_locked_before_review_and_by_declared_tie_order(tmp_path):
    m = {key: dict(annual=.14, drawdown=-.25) for key in reversed(list(sim.MODELS))}
    m["full"]["annual"] = .80
    m["learned"].update(annual=.30, drawdown=-.250001)
    choice = review.select(m)
    assert choice["winner"] == "vol" and "learned" not in choice["eligible"]
    study.lock_selection(tmp_path, choice)
    study.lock_selection(tmp_path, choice)
    with pytest.raises(ValueError, match="Validation decision"):
        study.lock_selection(tmp_path, dict(choice, winner="brake"))


def test_seven_independent_gates_and_doubled_benchmark():
    m = dict(annual=.16, drawdown=-.20, matchedAnnual=.15, matchedDrawdown=-.21,
             stressAnnual=.14, delayAnnual=.12, delayDrawdown=-.24)
    stage = dict(equalAnnual=.13, equalStressAnnual=.12, metrics=dict(
        vol=m, full=dict(annual=.19, drawdown=-.35), fixed=dict(annual=.13)))
    checks = lambda: review.checks({"validation": stage, "test": stage}, "vol")
    assert [c["pass"] for c in checks()] == [True]*7
    for field, value, failed in [("matchedAnnual", .16, 4), ("matchedDrawdown", -.19, 4),
                                 ("stressAnnual", .12, 5), ("delayDrawdown", -.26, 6)]:
        old = m[field]
        m[field] = value
        assert [i for i, g in enumerate(checks()) if not g["pass"]] == [failed]
        m[field] = old


def test_research_api_requires_valid_snapshot_and_never_trains(tmp_path, monkeypatch):
    monkeypatch.setattr(strategy_lab, "ROOT", tmp_path)
    app = FastAPI()
    frontend.mount_frontend(app)
    client = TestClient(app)
    url = "/api/v1/equity-risk"
    assert client.get("/equity-risk").status_code == 200
    for suffix in ["", "/ledger.csv", "/proxy", "/recovery", "/recovery/ledger.csv"]:
        assert client.get(url+suffix).status_code == 404
    assert not list(tmp_path.iterdir())
    folder = tmp_path/"round4"
    folder.mkdir()
    ledger = pd.DataFrame([dict(stage="test", model="full", date="2024-01-02", signal="2023-12-29")])
    doc = {"version": "v1"}
    study.publish(folder, doc, ledger, ledger)
    study.publish(folder, doc, ledger, ledger)
    assert client.get(url).json() == doc
    assert client.get(url+"/ledger.csv").content == ledger.to_csv(index=False).encode()
    assert client.post(url).status_code == 405
    with pytest.raises(ValueError, match="collision"):
        study.publish(folder, dict(doc, winner="vol"), ledger, ledger)
    with sqlite3.connect(folder/"review.sqlite3") as db:
        db.execute("UPDATE artifacts SET content=?", (b"bad",))
    db.close()
    assert client.get(url).status_code == 503
    assert client.get(url+"/ledger.csv").status_code == 503
