import sqlite3
import numpy as np
import pandas as pd
import pytest

pytest.importorskip("lightgbm")
pytest.importorskip("sklearn")
from scripts.shadow_factor_books import INITIAL, continuous, freeze, pick, previous


def test_rolling_book_never_charges_exit_at_end_of_sample():
    dates = pd.period_range("2026-01",periods=2,freq="M")
    score = pd.DataFrame([np.arange(30)]*2,index=dates)
    returns = score*0.
    perf,held = continuous(score,returns,score.notna(),.001)
    assert perf.turnover.tolist() == pytest.approx([1.,0.])
    assert perf.net.tolist() == pytest.approx([-.001,0.])
    assert perf.stress.tolist() == pytest.approx([-.002,0.])
    assert held.sum() == pytest.approx(1.)
    assert held.gt(0).sum()==6


def test_decisions_are_immutable_and_contiguous(tmp_path):
    path = tmp_path/"frozen.db"
    item = {"book":{"holdings":[{"symbol":"T","weight":1.}]}}
    date = freeze(path, INITIAL, item)
    assert freeze(path, INITIAL,item) == date
    with pytest.raises(ValueError,match="overwrite"):
        freeze(path,INITIAL,{"book":{}})
    with pytest.raises(ValueError,match="previous"):
        freeze(path,INITIAL+2,item)
    assert previous(path,INITIAL)==item
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT count(*) FROM decisions").fetchone()[0]==1


def test_missing_prior_holding_halts_new_target():
    scores = pd.Series(np.arange(25))
    old = pd.Series(0.,index=scores.index)
    old[0] = 1.
    with pytest.raises(ValueError,match="missing prior holding"):
        pick(scores,old,scores.gt(0))
