"""Causality, calendar integrity, annual training cutoffs and risk target bounds."""
from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest

from quantit.research.strategy_lab import exposure_signals as risk


def _market(rows=300):
    dates = pd.bdate_range("2015-01-02", periods=rows)
    t = np.arange(rows)
    return pd.DataFrame(dict(SPY=150 + t / 20 + np.sin(t / 5), VIX=16 + np.sin(t),
                             VIX3M=19 + np.cos(t / 2)), index=dates)


def test_features_use_one_session_lag_and_target_starts_tomorrow():
    market = _market()
    features = risk._features(market)
    labels = risk._labels(features)
    t = market.index[-15]
    assert features.loc[t, "vix"] == market.VIX.iloc[-16]
    assert features.loc[t, "term_ratio"] == pytest.approx(market.VIX.iloc[-16] / market.VIX3M.iloc[-16])
    assert features.loc[t, "trend"] == pytest.approx(market.SPY.loc[t] / market.SPY.loc[:t].tail(200).mean() - 1)
    next_ten = market.SPY.loc[t:].iloc[:11].pct_change().dropna()
    assert labels.loc[t, "realized"] == pytest.approx(np.sqrt(252 * next_ten.pow(2).mean()))
    assert labels.loc[t, "mature"] == next_ten.index[-1]
    assert labels.tail(10).isna().all().all()
    market.loc[t:, ["VIX", "VIX3M"]] *= 3
    market.loc[market.index > t, "SPY"] *= 1.25
    altered = risk._features(market)
    pd.testing.assert_frame_equal(features.loc[:t], altered.loc[:t])
    assert risk._labels(altered).loc[t, "realized"] != labels.loc[t, "realized"]


def test_invalid_market_data_not_forward_filled():
    market = _market()
    with pytest.raises(ValueError, match="Invalid market"):
        risk._features(pd.concat([market, market.tail(1)]))
    market.iloc[20, 1] = np.nan
    with pytest.raises(ValueError, match="Invalid market"):
        risk._features(market)


def test_trend_caps_can_release_independently_and_no_leverage():
    x = pd.DataFrame(dict(spy=100., vix=18., vol20=0.1, vol5=0.2, trend=-0.1,
                          below20=[True, True, True, False, False, False],
                          below5=[True, True, False, False, True, False],
                          drawdown20=[-0.05, -0.08, -0.09, -0.07, -0.10, 0.]))
    x.loc[4, "trend"] = 0.02
    x.loc[5, "vol20"] = 2.
    pred = pd.Series([0.01, 0.14, 0.28, 0.56, 1.4, 2.])
    out = risk._size(x, pred)
    assert out.trend_vol.tolist() == pytest.approx([0.5, 0.25, 0.5, 1., 0.25, 0.14 / 1.28])
    assert out.vol.tolist() == pytest.approx([1., 1., 1., 1., 1., 0.1])
    assert out.learned.tolist() == pytest.approx([1., 1., 0.5, 0.25, 0.1, 0.1])
    with pytest.raises(ValueError, match="Misaligned"):
        risk._size(x, pred.iloc[::-1])


def test_annual_forest_purges_labels_crossing_year_and_ignores_future_prices(monkeypatch):
    pytest.importorskip("sklearn")
    monkeypatch.setitem(risk.FOREST, "n_estimators", 4)
    market = _market(1130)
    features = risk._features(market)
    labels = risk._labels(features)
    estimate, folds = risk._forecast(features, labels, "2018-01-01")
    assert [fold["year"] for fold in folds] == [2018, 2019]
    for fold in folds:
        cutoff = pd.Timestamp(f'{fold["year"]}-01-01')
        available = labels[labels.index < cutoff]
        assert fold["train_rows"] == len(available) - 10
        assert pd.Timestamp(fold["train_end"]) == available.index[-11]
        assert pd.Timestamp(fold["label_end"]) == available.index[-1]
        assert pd.Timestamp(fold["predict_start"]) >= cutoff
    market.loc["2018-05-01":, "SPY"] *= 0.75
    revised = risk._features(market)
    revised_forecast, _ = risk._forecast(revised, risk._labels(revised), "2018-01-01")
    pd.testing.assert_series_equal(estimate.loc[:"2018-04-30"], revised_forecast.loc[:"2018-04-30"])


def test_scores_exclude_every_target_crossing_stage_end():
    features = risk._features(_market())
    labels = risk._labels(features)
    index = features.index[:30]
    signals = features.loc[index].assign(forecast=labels.realized)
    labels.loc[index[-10:], "realized"] = 100
    quality = risk._quality(signals, labels, index[0], index[-1])
    assert quality["n"] == len(index) - 10
    assert quality["mae"] == 0 and quality["rmse"] == 0
    assert quality["vol20_mae"] > 0


def test_snapshot_replay_is_offline_and_detects_modified_bytes(tmp_path, monkeypatch):
    xc = pytest.importorskip("exchange_calendars")
    market = _market()

    class Calendar:
        def sessions_in_range(self, *args):
            return market.index

    monkeypatch.setattr(xc, "get_calendar", lambda *args, **kwargs: Calendar())
    monkeypatch.setattr(risk.equity_data, "_yahoo", lambda b, s: market.rename(columns={"SPY": "close"}))
    monkeypatch.setattr(risk.vx_v3, "parse_close", lambda s, b: market[s])
    cache = tmp_path / "round4" / "signals"
    cache.mkdir(parents=True)
    (cache / "SPY.json").write_bytes(b"initial")
    old = tmp_path / "round3" / "futures" / "raw"
    old.mkdir(parents=True)
    for code in ("VIX", "VIX3M"):
        (old / f"{code}.csv").write_bytes(code.encode())
    panel, sources = risk._load_market(tmp_path)
    pd.testing.assert_frame_equal(market, panel)
    assert json.loads((cache / "sources.json").read_bytes()) == sources
    (old / "VIX.csv").unlink()
    pd.testing.assert_frame_equal(risk._load_market(tmp_path)[0], market)
    (cache / "SPY.json").write_bytes(b"modified")
    with pytest.raises(ValueError, match="hashes"):
        risk._load_market(tmp_path)
