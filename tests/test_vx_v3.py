"""Validation of lagged option factors, purged fits, deterministic rules and frozen selection."""
from hashlib import sha256
import json

import numpy as np
import pandas as pd
import pytest

from quantit.research.strategy_lab import vx_v3 as v


def test_predeclared_plan_present_and_tamper_detection(tmp_path):
    assert sha256(v.PLAN.read_bytes()).hexdigest() == v.PLAN_HASH
    paths = {k: pd.DataFrame({"net":[0., .001]}) for k in v.CANDIDATES}
    paths["forest"] = pd.DataFrame({"net":[.2, .2]})
    first = v._lock(tmp_path, "demo", paths)
    assert first["winner"] == v.CANDIDATES[0]
    assert json.loads((tmp_path / "decision-demo.json").read_bytes()) == first
    assert v._lock(tmp_path, "demo", paths) == first
    paths["rapid"] = pd.DataFrame({"net":[.002, .002]})
    with pytest.raises(ValueError, match="checkpoint"):
        v._lock(tmp_path, "demo", paths)


def test_read_indices_strict_schema_and_date_order():
    assert v.parse_close("VVIX", b"DATE,VVIX\n12/01/2023,100").iloc[0] == 100
    for k, blob in [
        ("SKEW", b"DATE,VVIX\n12/01/2023,100"),
        ("VVIX", b"DATE,VVIX\n12/01/2023,100\n12/01/2023,101"),
        ("VVIX", b"DATE,VVIX\n12/02/2023,100\n12/01/2023,101"),
        ("VVIX", b"DATE,VVIX\n12/02/2023,0"),
        ("VIX", b"DATE,OPEN,HIGH,LOW,CLOSE\n12/01/2023,13,15,12,16"),
    ]:
        with pytest.raises(ValueError):
            v.parse_close(k, blob)


def test_strict_lag_handles_gaps_and_changes_after_signal():
    dates = pd.bdate_range("2020-01-02", periods=260)
    q = pd.DataFrame(dict(VIX=20., VIX3M=18., VVIX=100.+np.arange(260), SKEW=120.), index=dates)
    end = dates[-1]
    q = q.drop(dates[-2])
    check = v.lagged_options(q, dates[-1:])
    assert check.observed.iloc[0] == dates[-3]
    assert check.vvix.iloc[0] == 357
    assert check.inversion.iloc[0] == pytest.approx(20/18-1)
    assert check.vvix_rank.iloc[0] == 1
    assert check.vvix5.iloc[0] == pytest.approx(357/352-1)
    q.loc[end] = 5000
    pd.testing.assert_frame_equal(check, v.lagged_options(q, dates[-1:]))
    with pytest.raises(ValueError, match="stale"):
        v.lagged_options(q, dates[-1:] + pd.Timedelta(days=8))
    with pytest.raises(ValueError):
        v.lagged_options(q, dates[251:252])


def test_guard_and_quick_recovery_trigger_strictly_at_threshold():
    x = pd.DataFrame(dict(inversion=.1, vvix_rank=.90, mom3=1., ret=.03), index=range(9))
    x.loc[5, "ret"] = 0.
    x.loc[6, "inversion"] = 0.
    x.loc[7, "vvix_rank"] = .89
    x.loc[8, "mom3"] = 0.
    forecasts = {k: pd.DataFrame({"profit":.5}, index=x.index) for k in v.COLUMNS}
    forecasts["macro"]["profit"] = 0
    pos, score = v.decide(x, forecasts)
    assert pos.option.tolist() == [-1]*5
    assert pos.guard.tolist() == [0,0,-1,-1,-1]
    assert pos.rapid.tolist() == [0,-1,-1,-1,-1]
    assert pos.macro.tolist() == [0]*5
    assert score.option.tolist() == [.5]*5
    forecasts["forest"] = forecasts["forest"].iloc[:-1]
    with pytest.raises(ValueError):
        v.decide(x, forecasts)


def test_annual_fits_only_on_preceding_matured_labels_and_retains_positions(monkeypatch):
    dt = pd.Series(pd.bdate_range("2019-11-01", "2024-02-01"))
    x = pd.DataFrame(1., index=dt, columns=v.COLUMNS["option"])
    x = x.assign(date=dt.values, entry=dt.shift(-1).values, exit=dt.shift(-2).values,
                 mature=dt.shift(-11).values, observed=dt.shift().values, contract="A",
                 points=0., price=15., close=15., policy=0.)
    used = []

    def fit(train, columns):
        used.append((train.mature.max(), set(columns)))
        return None

    def evaluate(frame, model):
        assert not set(frame.columns).intersection({"entry", "exit", "mature", "profit", "adverse", "points"})
        return pd.DataFrame(dict(profit=.9), index=frame.index)

    monkeypatch.setattr(v.vx_v2, "forest_record", fit)
    monkeypatch.setattr(v.vx_v2, "evaluate", evaluate)
    paths, folds, models, base = v.stage(x, "validation")
    assert len(folds) == 4 and len(models) == 12
    assert len(used) == 12
    for j, info in enumerate(folds):
        assert all(used[i][0] < pd.Timestamp(info["cutoff"]) for i in range(j*3, j*3+3))
        assert used[j*3+1][1].isdisjoint(v.FACTORS)
        assert used[j*3+2][1].issuperset(v.FACTORS)
    assert paths["option"].feesUSD.sum() == 106 == base.feesUSD.sum()
    assert base.exit.max() < pd.Timestamp("2024-01-01")
    assert base.entry.min().year == 2020


def test_factor_ic_excludes_unmatured_outcomes():
    dt = pd.Series(pd.bdate_range("2023-10-01", "2024-02-01"))
    x = pd.DataFrame({k:np.arange(len(dt), dtype=float) for k in v.FACTORS})
    x = x.assign(entry=dt.shift(-1), mature=dt.shift(-11), profit=np.arange(len(dt)))
    x.loc[~x.mature.lt("2024-01-01"), "profit"] = -1000000
    ic, n = v.factor_ic(x, "validation")
    assert n == x.mature.lt("2024-01-01").sum()
    assert all(np.isclose(v, 1.) for v in ic.values())
