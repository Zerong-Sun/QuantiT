"""Offline regressions for timing, self-financing, frozen selection and study inventory."""
import json
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from quantit.research.hk_matrix import data, engine, evaluation, models
from scripts import hk_matrix, project_status


def test_lag_stale_and_rank_missing():
    dates = pd.date_range("2026-01-01", periods=9)
    delayed = data.lagged(pd.DataFrame({"date": ["2026-01-01"], "x": [4.]}), "date", 2, dates, 3)
    assert delayed.x.dropna().index.tolist() == list(dates[2:6])
    scores = data.rank(pd.DataFrame([[1., 99., 1., 4.]]), pd.DataFrame([[True, False, True, True]]))
    np.testing.assert_allclose(scores, [[-1/6, np.nan, -1/6, 1/3]])


def test_independent_valuations_and_disclosure_expiry(tmp_path):
    for d in ["pb", "reports", "fundamentals"]:
        (tmp_path/d).mkdir()
    (tmp_path/"pb/0001.HK.json").write_text('[["2023-01-01",4]]')
    (tmp_path/"reports/0002.HK.json").write_text(json.dumps([
        dict(title="2022 Annual Report", time="20/03/2023 19:00"),
        dict(title="2022 Annual Report (printed)", time="20/04/2023 19:00"),
    ]))
    (tmp_path/"fundamentals/hk_0002.HK.json").write_text(json.dumps(dict(
        rows=[dict(REPORT_DATE="2022-12-31", ROA=9)])))
    days = pd.to_datetime(["2023-02-01", "2023-03-20", "2023-03-21", "2024-12-30", "2024-12-31"])
    f = data.financials(tmp_path, days, ["0001.HK", "0002.HK"])
    assert f["cheap"].iloc[0, 0] == .25
    assert f["roa"]["0002.HK"].dropna().index.tolist() == list(days[2:4])


def test_horizon_next_open_maturity_and_future_perturbation():
    dates = pd.bdate_range("2024-12-02", periods=34)
    prices = pd.DataFrame(np.arange(34)[:, None] * np.arange(16)[None, :]+100., index=dates)
    ok = prices > 0
    y = models.labels(prices, ok, 5, dates[18])
    assert y.dropna().index[-1] == dates[12]
    changed = prices.copy()
    changed.iloc[19:] *= .01
    pd.testing.assert_frame_equal(y, models.labels(changed, ok, 5, dates[18]))
    assert y.iloc[0, -1] == pytest.approx(7.5/16)
    v = np.array([[[4, 2], [2, 5], [3, 3], [99, -1]]])
    np.testing.assert_allclose(models.mean_ic(v, np.array([[2., -2., 0., np.nan]])), [1., -1.])


def test_rebalance_fees_unavailable_stock_and_no_churn():
    rate = np.array([.0025])
    px = np.array([10., 20.])
    target = np.array([[1., 0.]])
    shares, cash, turn, _ = engine.rebalance(np.zeros((1, 2)), np.ones(1), px, [1, 1], target, rate)
    assert shares[0, 0] * 10 == pytest.approx(1/1.0025)
    assert cash[0] == pytest.approx(0.)
    assert turn[0] == pytest.approx(1/1.0025)
    for good, goal in [([1, 1], target), ([0, 1], target[:, ::-1])]:
        held, _, churn, _ = engine.rebalance(shares, cash, px, good, goal, rate)
        assert churn[0] == pytest.approx(0.)
        np.testing.assert_allclose(held, shares)
    _, cash, _, _ = engine.rebalance(shares, cash, px, [1, 1], target*0, rate)
    assert cash[0] == pytest.approx(.9975/1.0025)


def test_replay_uses_prior_day_and_exit_cost():
    dates = pd.bdate_range("2024-01-01", periods=5)
    op = pd.DataFrame(1., index=dates, columns=range(18))
    op.iloc[0] = 5
    close = op.copy()
    close.iloc[-1, :5] *= 2
    panel = SimpleNamespace(op=op, close=close, eligible=op.gt(0),
                            env=pd.DataFrame(1., index=dates, columns=engine.GATES),
                            index=pd.DataFrame(dict(open=1., close=1.), index=dates))
    fc = SimpleNamespace(p=panel, names=lambda h: ["x"],
                         scores=lambda h, i: np.arange(18)[None, :] * (1 if i else -1))
    rows, _, _ = engine.replay(fc, 5, "validation")
    assert rows.iloc[0].net == pytest.approx(2*.9975/1.0025-1)
    assert rows.iloc[0].dd == pytest.approx(1/1.0025-1)


def test_block_inference_and_lock_guard():
    boot = evaluation.block_weights(43)
    assert boot.shape == (2000, 43)
    np.testing.assert_allclose(boot.sum(axis=1), 1.)
    np.testing.assert_allclose(evaluation.holm([.04, .01, .02, .50]), [.08, .04, .06, .5])
    with pytest.raises(ValueError):
        engine.choose(pd.DataFrame({"split": ["validation", "review"]}))
    assert data.digest(hk_matrix.PLAN) == hk_matrix.PLAN_SHA
    assert data.digest(hk_matrix.PLAN.parent / "results/locked.csv") == hk_matrix.LOCK_SHA


def test_publish_never_overwrites(tmp_path):
    path = tmp_path/"existing.sqlite3"
    path.write_bytes(b"existing")
    with pytest.raises(FileExistsError):
        hk_matrix.publish(tmp_path, path)
    assert path.read_bytes() == b"existing"
    assert project_status.STORES[f"{data.FOLDER}/{hk_matrix.DATABASE}"] == ("release", "cutoff")


def test_status_rejects_unfinished_hk_study(tmp_path):
    import sqlite3
    path = tmp_path/data.FOLDER/hk_matrix.DATABASE
    path.parent.mkdir(parents=True)
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE release(version,currency,cutoff,plan)")
        db.execute("INSERT INTO release VALUES(?,?,?,?)", ("HK-Matrix-1", "HKD", data.END, hk_matrix.PLAN_SHA))
        db.execute("CREATE TABLE matrix(split,cost,model)")
    with pytest.raises(ValueError, match="incomplete HK matrix"):
        project_status.inspect(tmp_path, str(path.relative_to(tmp_path)), "release", "cutoff")


def test_zero_recovery_stops_overlapping_signal():
    from quantit.research.hk_matrix.diagnostics import concentration
    both = pd.DataFrame([dict(model="a", side=1, h=3, day=f"2026-01-0{i}", symbol="0001.HK",
                              contract="abc", net_150=ret, net_300=ret, entry_outside=0, exit_outside=0,
                              entry_day=f"2026-01-0{i+1}", exit_day=exit_day)
                         for i, ret, exit_day in [(1, -1, None), (2, .3, "2026-01-06")]])
    obs = concentration(both).iloc[0]
    assert obs.disjoint_n == 1 and obs.disjoint_mean == -1
