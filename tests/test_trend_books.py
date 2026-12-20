import json

import numpy as np
import pandas as pd
import pytest

from quantit.paper import trend_books as tb


def test_three_fixed_positive_pools():
    pools = json.loads(tb.POOL.read_text())
    assert set(pools) == {"us", "cn", "hk"}
    for pool in pools.values():
        assert len(pool) == len({r["symbol"] for r in pool}) == 20
        assert all(r["lot"] > 0 and r["excess"] > 0 for r in pool)


def test_confirmation_does_not_see_replay_prices():
    index = pd.bdate_range("2024-01-01", "2026-12-01")
    x = 100 + 20*np.sin(np.arange(len(index))*.15)
    f = pd.DataFrame({"open": x, "close": x}, index=index)
    score = tb.confirm(f)
    assert score is not None
    f.loc[tb.START:] *= 20
    assert tb.confirm(f) == score


def test_next_open_fee_and_lot(monkeypatch):
    index = pd.bdate_range("2026-02-01","2026-07-03")
    frame = pd.DataFrame({"open":100., "close":101., "volume":200000}, index=index)
    frame.loc["2026-07-02","open"] = 102.
    signals = pd.Series(0.,index=index)
    signals.loc["2026-06-30"] = .015
    signals.loc["2026-07-01"] = -.05
    monkeypatch.setattr(tb, "gap", lambda close: signals)
    result = tb.simulate("us", [{"symbol":"A","lot":100}], {"A":frame})
    buy, sell = result["trades"]
    assert buy["signal_day"] < buy["day"] == "2026-07-01"
    assert sell["day"] == "2026-07-02" and sell["price"] == 102
    assert buy["quantity"] == sell["quantity"] == 900
    assert result["equity"] == pytest.approx(100000 + 900*2 - buy["fee"] - sell["fee"])
    assert not result["positions"] and min(d["cash"] for d in result["curve"]) >= 0


def test_missing_session_keeps_replay_from_using_mismatched_dates():
    index = pd.bdate_range("2026-02-01", "2026-07-03")
    f = pd.DataFrame({"open":100., "close":101., "volume":100000}, index=index)
    pool = [{"symbol":"A","lot":1}, {"symbol":"B","lot":1}]
    with pytest.raises(ValueError, match="交易日不一致"):
        tb.simulate("us", pool, {"A":f, "B":f.drop(pd.Timestamp("2026-07-02"))})


def test_unchanged_series_do_not_rebuild_book(tmp_path, monkeypatch):
    from quantit.data.daily_store import DailyStore
    store = DailyStore(tmp_path/"test.db")
    idx = pd.bdate_range("2026-01-01", "2026-07-03")
    frame = pd.DataFrame(100., index=idx, columns=["open","high","low","close","volume"])
    store.save("us","A","test","adjusted",frame)
    pool = [{"symbol":"A","source":"test","lot":1}]
    assert not tb.reports(store)
    tb.update_book(store, "us", pool, False)
    monkeypatch.setattr(tb, "simulate", lambda *args: pytest.fail("unexpected replay"))
    tb.update_book(store, "us", pool, False)
    assert tb.reports(store)[0]["equity"] == 100000
