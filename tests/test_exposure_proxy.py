"""SPY diagnostic remains disjoint from the equity sleeve and trades after the close."""
import numpy as np
import pandas as pd
import pytest

from quantit.research.strategy_lab import exposure_proxy as proxy, exposure_replay as sim


def test_recovery_needs_two_strict_consecutive_closes_each_way():
    # At index 12, the previous nine prices sum to 927, so 103 is exactly the SMA.
    prices = pd.Series([100.] * 10 + [109., 118., 103., 90., 85., 115., 117.])
    raw = pd.Series(.20, index=prices.index)
    raw.iloc[13] = .85
    out = proxy.recovery_target(prices, raw)
    assert out.tolist() == [.20] * 11 + [.75, .75, .85, .20, .20, .75]
    # Equality breaks an incomplete confirmation. It cannot start activation on its own.
    prices = pd.Series([100.] * 10 + [109., 101., 104., 108.])
    raw = pd.Series(.20, index=prices.index)
    assert proxy.recovery_target(prices, raw).tail(4).tolist() == [.20, .20, .20, .75]


def test_recovery_requires_valid_aligned_series():
    prices = pd.Series(100., index=pd.bdate_range("2020-01-02", periods=20))
    raw = pd.Series(.1, index=prices.index)
    for bad in (raw.iloc[:-1], raw.iloc[::-1], raw * np.nan, raw * 20, raw * -1):
        with pytest.raises(ValueError, match="Invalid recovery"):
            proxy.recovery_target(prices, bad)


def _bars():
    idx = pd.bdate_range("2017-10-02", "2018-03-01")
    i = np.arange(len(idx))
    return pd.DataFrame(dict(open=90 + i / 10, close=90 + i / 10 + np.sin(i), amount=1.), index=idx)


def test_proxy_uses_prior_close_signals_and_rebalances_at_first_open():
    bars = _bars()
    tape, orders = proxy._inputs(bars, "2018-01-01", "2018-03-01")
    assert tape.dates[list(tape.baskets)].tolist() == [pd.Timestamp("2018-01-01"), pd.Timestamp("2018-02-01")]
    assert tape.signals[0] == pd.Timestamp("2017-12-29")
    assert orders.iloc[-1].eq(0).all()
    assert orders.fixed.iloc[:-1].eq(.75).all()
    revised = bars.copy()
    revised.loc["2018-01-17":, "close"] *= .6
    _, changed = proxy._inputs(revised, "2018-01-01", "2018-03-01")
    pd.testing.assert_frame_equal(orders.loc[:"2018-01-17"], changed.loc[:"2018-01-17"])
    assert changed.vol.loc["2018-01-18"] < orders.vol.loc["2018-01-18"]
    path = sim.replay(tape, orders.full)
    sim.audit(tape, path)
    expected = bars.open.iloc[-1] / bars.open.loc["2018-01-01"] * (1-sim.FEE) / (1+sim.FEE)
    assert path.nav.iloc[-1] == pytest.approx(expected)
    assert path.cash.iloc[-1] == path.nav.iloc[-1]
    assert proxy._metrics(path, 2)["trades"] == 2


def test_proxy_rejects_partial_pricing_or_nonmonthly_boundary():
    bars = _bars()
    with pytest.raises(ValueError, match="first trading"):
        proxy._inputs(bars, "2018-01-02", "2018-03-01")
    with pytest.raises(ValueError, match="warmup"):
        proxy._inputs(bars.loc["2017-12-29":], "2018-01-01", "2018-03-01")
    bars.loc["2018-02-15", "open"] = np.nan
    with pytest.raises(ValueError, match="Invalid SPY"):
        proxy._inputs(bars, "2018-01-01", "2018-03-01")


def test_maximum_drawdown_recovery_is_first_close_or_unknown():
    idx = pd.bdate_range("2016-01-01", periods=6)
    path = pd.DataFrame(dict(nav=[1.01, 1.1, .82, .90, 1.1, 1.11],
                             exposure=1., turnover=0., cost=0.), index=idx)
    path["ret"] = path.nav.pct_change().fillna(.01)
    path["drawdown"] = path.nav / path.nav.cummax() - 1.
    report = proxy._metrics(path, 1)
    assert report["peak"] == str(idx[1].date())
    assert report["trough"] == str(idx[2].date())
    assert report["recovery"] == str(idx[4].date())
    assert report["daysFromTrough"] == 2
    assert proxy._metrics(path.iloc[:4], 1)["recovery"] is None
