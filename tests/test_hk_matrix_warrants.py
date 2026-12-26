"""The transfer test reuses daily quotes only, with no paper account state."""
import sqlite3

import numpy as np
import pandas as pd
import pytest

from quantit.research.hk_matrix import warrants


@pytest.fixture
def market(tmp_path, monkeypatch):
    dates = pd.bdate_range("2026-05-26", "2026-06-10")
    assert dates[4] == warrants.START
    folder = tmp_path / "hk-wheel"
    folder.mkdir()
    roster = tmp_path / "contracts.csv"
    monkeypatch.setattr(warrants, "ROSTER", roster)
    rows = []

    def add(code, side=1, *, dte=90, volume=5e6, missing=None, zero=()):
        expiry = (dates[5] + pd.Timedelta(days=dte)).date()
        rows.append(dict(code=code, stock="00700", side=side, expiry=expiry))
        pd.DataFrame(rows).to_csv(roster, index=False)
        q = pd.DataFrame(dict(open=0.10, close=0.10, volume=volume), index=dates)
        q.iloc[6:, 0] = 0.12
        if zero:
            q.iloc[list(zero), 2] = 0
        if missing is not None:
            q = q.drop(dates[missing])
        q.to_csv(folder / f"daily{code}.csv", index_label="day")

    def run(signals=((4, "0700.HK", 1),), missing_stock=False):
        frame = pd.DataFrame([dict(model="m", day=str(dates[i].date()), symbol=s, side=v)
                              for i, s, v in signals])
        op = pd.DataFrame({"0700.HK": np.arange(len(dates)) + 100.}, index=dates)
        if missing_stock:
            op.iloc[5, 0] = np.nan
        out = warrants.run(tmp_path, frame, op, op.fillna(100))
        with sqlite3.connect(":memory:") as con:
            for key, data in out.items():
                data.to_sql(key, con, index=False)
        return out

    return add, run


def test_warrant_rank_expiry_bounds_suspensions_and_comparison(market):
    add, run = market
    add("10003", dte=89, volume=1e7)
    add("10004", dte=184, volume=1e7)
    add("10005", volume=1e7, missing=1)
    add("10006", volume=1e7, zero=[3])
    add("10002", dte=183)
    add("10001", dte=90, zero=[6])
    add("10007", side=-1, dte=183)
    out = run(((0, "0700.HK", 1), (4, "0700.HK", 1), (4, "0700.HK", -1)))
    assert len(out["wheel_contracts"]) == 7
    events = out["wheel_events"]
    assert len(events) == 2 * 3 * 3
    first = events[(events.hold == 1) & (events.cost == .015)].set_index("side")
    call, put = first.loc[1], first.loc[-1]
    assert (call.code, call.dte, call.entry, call.exit, call.delay) == (
        "10001", 90, "2026-06-02", "2026-06-04", 1)
    assert call.raw == pytest.approx(.2)
    assert call.net == pytest.approx(1.2 * .985 / 1.015 - 1)
    assert call.stock_ret == pytest.approx(107 / 105 - 1)
    assert (put.code, put.dte, put.delay) == ("10007", 183, 0)
    assert put.stock_ret == pytest.approx(1 - 106 / 105)
    assert run(missing_stock=True)["wheel_summary"].stock_n.sum() == 0


def test_warrant_no_lookahead_fallback_and_missing_pool(market):
    add, run = market
    add("10010", volume=8e6, zero=[5])
    add("10011", volume=6e6)
    out = run(((4, "0700.HK", 1), (4, "0005.HK", 1), (4, "0700.HK", -1)))
    events = out["wheel_events"]
    assert set(events.status) == {"outside_pool", "no_match", "no_entry"}
    assert set(events.code.dropna()) == {"10010"}
    assert events.net.isna().all()
    calls = out["wheel_summary"].query("side == 1")
    assert (calls.matched == 1).all() and (calls.entered == 0).all()
    assert calls.avg.isna().all() and calls.win.isna().all()


def test_warrant_zero_recovery_vs_censored_tail(market):
    add, run = market
    add("10001", zero=list(range(6, 12)))
    out = run(((4, "0700.HK", 1), (10, "0700.HK", 1)))
    events, summary = out["wheel_events"], out["wheel_summary"]
    assert events[events.status == "tail"].net.isna().all()
    assert (events[events.status == "unfilled"].net == -1).all()
    assert (summary.signals == 2).all()
    assert (summary.mature == 1).all() and (summary.unfilled == 1).all()
    assert (summary.n == 1).all() and (summary.stock_n == 0).all()
    assert (summary.avg == -1).all() and (summary.win == 0).all()
