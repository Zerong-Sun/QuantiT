import numpy as np
import pandas as pd
import pytest

from dynamic_aa import Rule, assess, choose, grid, qualify, sensitivity, thresholds


def test_sensitivity_past_only_and_suspensions():
    dates = pd.bdate_range("2026-01-01", periods=23)
    x = pd.DataFrame(
        dict(close=np.exp(np.sin(np.arange(23)) * 0.02), volume=1000), index=dates
    )
    y = x.assign(close=x.close**5)
    day = dates[17]
    y.loc[dates[8], "volume"] = 0
    y.loc[dates[18] :, "close"] = 100
    assert sensitivity(x, y, day) == pytest.approx((13, 5, 1))
    y.loc[: dates[14], "volume"] = 0
    n, beta, corr = sensitivity(x, y, day)
    assert n == 2 and np.isnan(beta) and np.isnan(corr)


def test_percentiles_exclude_current_and_future():
    x = pd.DataFrame(dict(move=np.arange(62, dtype=float)))
    result = thresholds(x)
    assert result.iloc[:60].isna().all().all()
    assert result.at[60, "p60"] == pytest.approx(59 * 0.6)
    x.loc[60:, "move"] = 999
    pd.testing.assert_series_equal(thresholds(x).iloc[60], result.iloc[60])


def test_dynamic_and_strict_do_not_share_threshold():
    row = dict(
        move=0.035,
        ratio=1.1,
        p60=0.03,
        pairs=10,
        correlation=0.7,
        beta=5,
        coverage_1d=1.5,
    )
    frame = pd.DataFrame(
        [
            row,
            dict(row, beta=np.nan),
            dict(row, pairs=5),
            dict(row, ratio=0.99),
            dict(row, correlation=0.39),
        ]
    )
    assert qualify(frame, Rule("strict", 3)).empty
    assert qualify(frame, Rule("dynamic", 1, 60, 2)).empty
    assert list(qualify(frame, Rule("dynamic", 3, 60, 2)).index) == [0]
    assert len(set(grid())) == 16


def test_selection_cannot_use_validation_or_promote_fallback():
    train = pd.DataFrame(
        [
            dict(period="train", rule=r, cost=c, ex_best=p, n=n, pnl=p, dd=-0.01, h=3)
            for r, p, n in [
                ("p40_x2_3d", 110, 9),
                ("p60_x2_3d", 10, 10),
                ("strict_3d", 5, 12),
            ]
            for c in (0.015, 0.03)
        ]
    )
    assert choose(train) == ("p60_x2_3d", True)
    valid = train.assign(period="validation")
    with pytest.raises(ValueError):
        choose(pd.concat([train, valid]))
    assert assess(valid, "p60_x2_3d", True)["passed"]
    train.loc[train.cost == 0.03, "pnl"] = -1
    assert choose(train) == ("p40_x2_3d", False)
    assert not assess(valid, "p60_x2_3d", False)["passed"]


def test_pipeline_next_open_and_full_grid(tmp_path, monkeypatch):
    import dynamic_aa as dyn

    d = pd.bdate_range("2026-02-02", "2026-12-17")
    close = np.exp(np.sin(np.arange(len(d))) * 0.01)
    s = pd.DataFrame(
        dict(close=close * 100, volume=1e8, ok=True, turn=0, move=0.05, ratio=1.1),
        index=d,
    )
    s.loc["2026-11-06", "turn"] = 1
    bars = pd.DataFrame(dict(open=0.1, close=0.1 * close**6, volume=1e7), index=d)
    w = pd.DataFrame(
        [dict(stock="00700", side=1, lot=10000, expiry=pd.Timestamp("2027-03-15"))],
        index=["12345"],
    )
    monkeypatch.setattr(dyn, "OUT", tmp_path)
    monkeypatch.setattr(dyn, "dataset", lambda: {"00700": s})
    monkeypatch.setattr(dyn, "contracts", lambda: (w, {"12345": bars}))
    dyn.main()
    table = pd.read_csv(tmp_path / "summary.csv")
    assert len(table) == 144
    f = pd.read_csv(tmp_path / "fills.csv")
    r = f[(f.rule == "p60_x2_3d") & (f.period == "validation")].iloc[0]
    assert (r.signal, r.entry, r.exit) == ("2026-11-06", "2026-11-09", "2026-11-12")
    assert r.beta == pytest.approx(6)
    assert r.pnl == pytest.approx(-r.qty * 0.1 * 0.03)
