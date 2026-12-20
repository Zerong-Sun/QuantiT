"""Synthetic tests for frozen nonlinear stock selection. No live feeds."""
import json
import sqlite3

import numpy as np
import pandas as pd
import pytest

from quantit.research.strategy_lab import equity_v2 as v2


def _data(n=201):
    frame = pd.DataFrame(dict(date=pd.Timestamp("2025-01-31"),
                              symbol=[f"STK{i:03}" for i in range(n)]))
    frame[v2.FIELDS] = np.random.default_rng(9).normal(size=(n, len(v2.FIELDS)))
    return frame


def _constant():
    tree = [[-1], [-1], [-2], [-2.], [0.]]
    return dict(inputs=v2.INPUTS, extra=[tree], boost=[tree], intercept=0., rate=.05,
                fit=dict(cutoff="2023-12-29"))


def _macro(dates, root):
    return pd.DataFrame(0., index=dates, columns=v2.macro.LABELS)


def test_frozen_inference_is_independent_of_label_and_input_order(tmp_path, monkeypatch):
    monkeypatch.setattr(v2.macro, "features", _macro)
    with sqlite3.connect(tmp_path / "equity-v2.sqlite3") as db:
        db.execute("CREATE TABLE fits(stage,version,winner,body)")
        db.execute("INSERT INTO fits VALUES('test','v','blend',?)", (json.dumps(_constant()),))
    frame = _data()
    w = v2.target_weights(frame, tmp_path)
    assert w.gt(0).sum() == 41
    assert w.sum() == pytest.approx(1.)
    shuffled = frame.sample(frac=1, random_state=9).assign(ret=np.linspace(-.9, 5, len(frame)))
    pd.testing.assert_series_equal(w, v2.target_weights(shuffled, tmp_path, "v"))
    with pytest.raises(ValueError):
        v2.target_weights(frame, tmp_path, "wrong")
    with pytest.raises(ValueError):
        v2.target_weights(frame.assign(date=pd.Timestamp("2023-11-30")), tmp_path)
    with pytest.raises(ValueError):
        v2.target_weights(frame.iloc[:199], tmp_path)
    with pytest.raises(ValueError):
        v2.target_weights(frame.assign(high52=np.nan), tmp_path)
    with pytest.raises(ValueError):
        v2.target_weights(pd.concat([frame, frame.iloc[:1]]), tmp_path)


def test_defensive_filter_only_switches_under_macro_stress(tmp_path, monkeypatch):
    monkeypatch.setattr(v2.macro, "features", _macro)
    _, x = v2.prepare(_data(), tmp_path)
    for vix, policy, stress in [(25,0.,False), (24,-.5,False), (26,0.,True), (18,.25,True)]:
        scores = v2.scores(_constant(), x.assign(vix=vix, policy=policy))
        expected = .75*scores["blend"] - .25*x.downside if stress else scores["blend"]
        np.testing.assert_allclose(scores["defensive"], expected)


def test_turnover_counts_dropped_symbols_drift_and_terminal_sale():
    rows = pd.DataFrame({
        "entry": [1,1,2,2], "exit": [2,2,3,3], "weight": [.5,.5,.6,.4],
        "symbol": ["A","B","B","C"], "ret": [1.,0.,0.,0.],
    })
    tape = v2.orders(rows).set_index(["trade_date","symbol"]).signed_weight
    assert tape.loc[2,"A"] == pytest.approx(-2/3)
    assert tape.loc[2,"B"] == pytest.approx(.6-1/3)
    assert tape.loc[2,"C"] == pytest.approx(.4)
    assert tape.loc[3].sum() == pytest.approx(-1)
    assert tape.abs().sum() == pytest.approx(1+4/3+1)


def test_validation_choice_excludes_control():
    paths = {name:pd.DataFrame(dict(net=[a,a])) for name,a in
             zip(v2.TITLES,[.1,.2,.3,.9])}
    assert v2.select(paths) == "defensive"


def test_training_purges_labels_maturing_on_or_after_first_signal():
    pytest.importorskip("sklearn")
    dates = pd.date_range("2015-01-01", periods=38, freq="MS")
    n = len(dates) * 15
    rng = np.random.default_rng(61)
    df = pd.DataFrame(dict(date=dates.repeat(15), symbol=[str(i) for i in range(15)]*len(dates),
                           ret=rng.normal(size=n)))
    df["exit"] = df.date + pd.Timedelta(20, "D")
    x = pd.DataFrame(rng.normal(size=(n,len(v2.INPUTS))), columns=v2.INPUTS)
    cutoff = df.exit.iloc[-16]
    first = v2.train(df,x,cutoff)
    assert first["fit"]["samples"] == 36*15
    df.loc[df.exit>=cutoff,"ret"] = 1000
    x.loc[df.exit>=cutoff] = -500
    second = v2.train(df,x,cutoff)
    assert first == second
