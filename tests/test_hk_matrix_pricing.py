"""The optional pricing experiment can be tested without private data or downloads."""
import numpy as np
import pandas as pd
import pytest

from quantit.research.hk_matrix import pricing


def test_split_guards_latest_possible_label_and_membership():
    calendar = pd.bdate_range("2026-06-01", "2026-07-31")
    idx = calendar.get_loc("2026-06-30")
    dates = [idx - 7, idx - 6, idx, idx + 1, len(calendar) - 8, len(calendar) - 7]
    rows = pd.DataFrame([dict(i=i, day=str(calendar[i].date()), symbol="0700.HK", side=1,
                              qualified=2, turnover=1000, contract=k)
                         for i in dates for k in ("a", "b")])
    members = pd.DataFrame({"0700.HK": [1, 1]}, index=["2026-06", "2026-07"])
    g = pricing._sample(rows, calendar, members)
    assert sorted(set(g[g.split == "train"].i)) == [idx - 7]
    assert sorted(set(g[g.split == "validation"].i)) == [idx + 1, len(calendar) - 8]
    members.iloc[1, 0] = 0
    assert set(pricing._sample(rows, calendar, members).split) == {"train"}


def fixture():
    calendar = pd.bdate_range("2026-01-05", periods=45)
    quotes = pd.DataFrame([
        dict(contract=name, i=i, close=.1 if i < 26 else .12, low=.07, high=.13,
             outside=False, traded=True, iv_pct=40 + i + k, delta_pct=.05 * k, ratio=200)
        for i in range(45) for k, name in enumerate(["a", "b", "c", "d"])
    ]).set_index(["contract", "i"])
    g = pd.DataFrame(dict(
        contract=["a", "b", "c", "d"], day=str(calendar[24].date()), i=24, symbol="0700.HK",
        side=1, qualified=4, close=.1, turnover=800_000, median5=700_000, volume=8_000_000,
        high=.12, low=.1, dte=100, listed="2025-12-01", strike=[200, 250, 300, 350],
        ratio=200, split="validation", lag_iv_pct=50.,
    ))
    close = pd.DataFrame({"0700.HK": 200 + np.arange(len(calendar))}, index=calendar)
    return g, quotes, calendar, close


def test_lagged_iv_and_normalized_stock_momentum_do_not_use_quotes_after_cut():
    g, quotes, calendar, close = fixture()
    x, scopes, iv = pricing._design(g, quotes, close)
    assert list(iv) == [63, 64, 65, 66]
    assert "iv" not in scopes["terms"] and "iv" in scopes["iv"]
    assert "strike_side_mom" in scopes["terms"] and "strike_side_mom" not in scopes["price"]
    assert x.strike_side_mom.iloc[0] < 0 < x.strike_side_mom.iloc[-1]
    quotes.loc[quotes.index.get_level_values("i") >= 24, ["iv_pct", "delta_pct"]] = 0
    close.loc[calendar[25]:] = 10
    later, _, _ = pricing._design(g, quotes, close * 2)
    pd.testing.assert_frame_equal(x, later)
    quotes.loc[("a", 23), "iv_pct"] = np.nan
    missing, _, raw_iv = pricing._design(g, quotes, close)
    assert np.isnan(raw_iv.iloc[0]) and missing.iv.iloc[0] == 0
    assert missing.missing_iv.iloc[0] > 0


def test_cash_delays_stress_and_zero_recovery():
    g, quotes, calendar, _ = fixture()
    quotes.loc[("a", 25), "traded"] = False
    quotes.loc[("b", 28), "traded"] = False
    quotes = quotes.drop([("c", i) for i in range(28, 32)])
    out = pricing._outcomes(g, quotes, calendar.strftime("%Y-%m-%d"))
    assert out.status.tolist() == ["cash", "delayed", "zero_recovery", "closed"]
    assert out.at[1, "exit_day"] == str(calendar[29].date())
    assert out.at[0, "net_150"] == 0 and out.at[2, "net_150"] == -1
    assert out.at[3, "net_150"] == pytest.approx(1.2 * .985 / 1.015 - 1)
    assert out.at[3, "extreme_150"] == pytest.approx(.07 / .13 * .985 / 1.015 - 1)
    assert (out.extreme_150 <= out.net_150).all()


def test_tie_breaking_validation_only_and_retention_of_baseline():
    g, quotes, calendar, close = fixture()
    x, _, _ = pricing._design(g, quotes, close)
    out = pricing._outcomes(g, quotes, calendar.strftime("%Y-%m-%d"))

    class Constant:
        @staticmethod
        def predict(inputs):
            return np.zeros(len(inputs))

    models = {name: (Constant(), ["iv"]) for name in ("z", "b")}
    picks = pricing._picks(g, x, models, out)
    assert set(picks.contract) == {"a"} and set(picks.model) == {"active", "z", "b"}
    summary = pricing._summary(picks)
    lookahead = summary[summary.model == "z"].assign(split="review", mean_delta=500)
    assert pricing._freeze(pd.concat([summary, lookahead])).model == "b"
    assert summary.without_best.isna().all()
