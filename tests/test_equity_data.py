import json

import numpy as np
import pandas as pd
import pytest

from quantit.research import equity_data as eq


def test_prices_use_the_same_daily_scale_and_reject_wrong_symbol():
    item = {
        "meta": {"symbol": "BRK-B", "currency": "USD"},
        "timestamp": [1609770600, 1609857000],
        "indicators": {
            "quote": [{"open": [10, 5], "close": [12, 6], "volume": [500, 1000]}],
            "adjclose": [{"adjclose": [6, 6]}],
        },
    }
    payload = json.dumps({"chart": {"result": [item]}}).encode()
    frame = eq._yahoo(payload, "BRK.B")
    assert frame.open.tolist() == [5, 5]
    assert frame.amount.tolist() == [6000, 6000]
    assert frame.index[0] == pd.Timestamp("2021-01-04")
    with pytest.raises(ValueError, match="ticker"):
        eq._yahoo(payload, "AAPL")


def test_membership_uses_actual_signal_day_not_calendar_end():
    history = [
        (pd.Timestamp("2014-02-01"), {"FB", "DELL", "ABC"}),
        (pd.Timestamp("2014-03-01"), {"OTHER"}),
    ]
    dates = pd.to_datetime(["2014-02-28", "2014-03-31"])
    eligible, audit = eq._membership(history, dates, ["DELL", "META", "OTHER"])
    assert eligible.values.tolist() == [[False, True, False], [False, False, True]]
    assert (audit.observed <= audit.date).all()
    assert audit.symbol.isna().sum() == 2
    with pytest.raises(ValueError, match="coverage"):
        eq._membership(history, pd.to_datetime(["2026-12-31"]), ["OTHER"])


def test_future_bars_and_unpublished_style_factors_do_not_change_signal():
    rng = np.random.default_rng(0)
    days = pd.bdate_range("2014-01-01", "2018-02-28")
    ends = days[~days.to_period("M").duplicated(keep="last")]
    prices = pd.DataFrame({"ABC": (1 + rng.normal(0.0003, 0.01, len(days))).cumprod()}, index=days)
    opened = prices * 0.998
    amount = prices * 100_000_000
    ff = pd.DataFrame(
        rng.normal(0, 0.01, (len(ends), 7)), columns=[*eq.FF, "RF"], index=ends.to_period("M")
    )
    factors, mask = eq._features(prices, opened, amount, ends, ff)
    day = ends[-5]
    assert mask.at[day, "ABC"]
    assert factors["mom12"].at[day, "ABC"] == pytest.approx(
        prices.at[ends[-6], "ABC"] / prices.at[ends[-17], "ABC"] - 1
    )
    prices.loc[prices.index > day] *= 5
    ff.loc[day.to_period("M") - 2 :] += 0.9
    changed, _ = eq._features(prices, opened, amount, ends, ff)
    assert list(factors) == eq.FEATURES
    for name in eq.FEATURES:
        pd.testing.assert_frame_equal(factors[name].loc[:day], changed[name].loc[:day])
    assert changed["beta_mom"].iloc[-1, 0] != factors["beta_mom"].iloc[-1, 0]


def test_cash_merger_pending_and_unpriced_exit():
    signals = pd.DataFrame(
        {"date": pd.to_datetime(["2022-09-30", "2022-10-31"]), "symbol": ["TWTR", "XYZ"]}
    )
    days = pd.to_datetime(["2022-10-03", "2022-11-01", "2022-12-01"])
    first = pd.Series(days, index=days.to_period("M"))
    prices = pd.DataFrame({"TWTR": [42, np.nan], "XYZ": [10, 11]}, index=days[:2])
    with pytest.raises(ValueError, match="Unpriced exit"):
        eq._labels(signals, prices, first, {})
    tagged = eq._labels(signals, prices, first, {"TWTR": 54.20})
    assert tagged.cash_exit.tolist() == [True, False]
    assert tagged.ret.iloc[0] == pytest.approx(54.20 / 42 - 1)
    assert pd.isna(tagged.ret.iloc[1])
    prices.iloc[1, 1] = np.nan
    with pytest.raises(ValueError, match="Unpriced entry"):
        eq._labels(signals, prices, first, {"TWTR": 54.20})


def test_sqlite_atomic_snapshot_keeps_failed_rebuild_out(tmp_path):
    import sqlite3

    dates = pd.to_datetime(["2022-09-30", "2022-10-31"])
    panel = pd.DataFrame(
        {
            "date": dates,
            "entry": pd.to_datetime(["2022-10-03", "2022-11-01"]),
            "exit": pd.to_datetime(["2022-11-01", "2022-12-01"]),
            "symbol": ["TWTR", "XYZ"],
            "sector": "A",
            "ret": [0.04, np.nan],
            "cash_exit": [True, False],
            **dict.fromkeys(eq.FEATURES, 0.0),
        }
    )
    membership = pd.DataFrame({"date": dates, "member": ["TWTR", "XYZ"]})
    path = tmp_path / "db.sqlite3"
    eq._save(path, {"panel": panel, "membership": membership})
    assert eq.summary(path)["coverage"] == 1
    assert eq.load_panel(path).symbol.tolist() == ["TWTR"]
    assert eq.load_latest(path).date.tolist() == [dates[1]]
    with pytest.raises(sqlite3.IntegrityError):
        eq._save(path, {"panel": pd.concat([panel, panel]), "membership": membership})
    assert eq.load_panel(path).ret.tolist() == [0.04]
