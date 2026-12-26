"""Synthetic checks for the AA call exit comparison. No local cache is required."""
import exchange_calendars as xc
import pandas as pd
import pytest

import flex_replay as flex
import portfolio


def inputs():
    dates = xc.get_calendar("XHKG").sessions_in_range("2026-11-02", "2026-11-20").tz_localize(None)
    ds, bars, choices = {}, {}, {}
    for stock, code, side in [("00700", "11111", 1), ("09988", "22222", -1)]:
        df = pd.DataFrame(dict(turn=0, ok=True, move=.06, ratio=1.2), index=dates)
        df.at[dates[0], "turn"] = side
        ds[stock] = df
        bars[code] = pd.DataFrame(dict(open=.1, close=.1, volume=1e6), index=dates)
        choices[dates[0], stock, side] = pd.DataFrame([
            dict(code="12345", price=.1, lot=10000, days=90),  # 89 days at entry
            dict(code="12346", price=1., lot=10000, days=91),  # too expensive
            dict(code=code, price=.1, lot=10000, days=91)])
    return ds, bars, choices


def run(data, policy, cost=.015, end="2026-11-20"):
    return flex.replay(*data, policy, cost, "2026-11-02", end)


@pytest.mark.parametrize("cost", flex.COSTS)
def test_fixed_three_reproduces_original_portfolio(cost):
    data = inputs()
    actual = run(data, "fixed3", cost)
    original = portfolio.replay(*data, 3, start="2026-11-02", end="2026-11-20", cost=cost)
    for x, y in zip(actual[:2], original[:2]):
        pd.testing.assert_frame_equal(x, y)
    assert actual[2] == original[2] == []
    assert list(actual[1].qty) == [80000, 80000]


@pytest.mark.parametrize("policy", ["call_fixed10", "call_flex10"])
def test_ten_day_deadline_and_three_day_put(policy):
    nav, trades, holds = run(inputs(), policy)
    call, put = trades.set_index("side").loc[1], trades.set_index("side").loc[-1]
    assert call.entry == "2026-11-03"
    assert call.deadline == call.exit == "2026-11-17"
    assert put.exit == "2026-11-06" and pd.isna(put.exit_policy)
    stats = flex.summarize(nav, trades, holds, policy, .015)
    assert stats["call_days"] == "10x1" and stats["limit"] == 1
    assert stats["call_pnl"] == pytest.approx(-240)
    assert stats["pnl"] == pytest.approx(-480)


def test_signal_close_then_next_open_with_delay():
    data = inputs()
    f = data[1]["11111"]
    f.loc["2026-11-03", "close"] = .13
    f.loc["2026-11-04", "close"] = .11
    f.loc["2026-11-05", ["volume", "close"]] = [0, .15]
    f.loc["2026-11-06", "open"] = .12
    out = run(data, "call_flex10")
    stats = flex.summarize(*out, "call_flex10", .015)
    assert stats["trail"] == 1 and stats["call_days"] == "3x1"
    assert stats["call_realized"] == pytest.approx(80000*(.12*.985-.1*1.015))
    # Do not force-liquidate the fixed-ten comparison on the last visible day.
    short = run(data, "call_fixed10", end="2026-11-04")
    marks = flex.summarize(*short, "call_fixed10", .015)
    assert marks["call_open"] == 1 and not marks["call_closed"]
    assert marks["call_marked"] == pytest.approx(80000*(.11*.985-.1*1.015))


def test_entry_day_stop_and_future_quote_independence():
    data = inputs()
    f = data[1]["11111"]
    f.loc["2026-11-03", "close"] = .08
    f.loc["2026-11-04", "open"] = .075
    out = run(data, "call_flex10")
    f.loc["2026-11-05":, "close"] = .5
    again = run(data, "call_flex10")
    pd.testing.assert_frame_equal(out[0], again[0])
    stats = flex.summarize(*out, "call_flex10", .015)
    assert stats["stop"] == 1 and stats["call_mean_days"] == 1
    assert stats["call_realized"] == pytest.approx(80000*(.075*.985-.1*1.015))
