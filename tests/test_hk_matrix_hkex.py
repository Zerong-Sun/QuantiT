"""Offline tests for the exchange's UTF-16 monthly files and trade-date rules."""
import sqlite3
from zipfile import ZipFile

import numpy as np
import pandas as pd
import pytest

from quantit.research.hk_matrix import hkex


@pytest.fixture
def market():
    calendar = pd.bdate_range("2026-01-26", periods=16)
    close = pd.DataFrame({"0700.HK": np.arange(100., 116.)}, index=calendar)
    signals = pd.DataFrame([dict(model="m", day="2026-01-30", symbol="0700.HK", side=1)])
    records = []

    def add(code, *, side=1, tenor=90, missing=(), zero=(), amount=500_000,
            positions=range(16), listed="2026-01-05"):
        for i in positions:
            if i in missing:
                continue
            records.append(dict(
                day=calendar[i].strftime("%Y-%m-%d"), symbol="0700.HK", side=side, i=i,
                expiry=(calendar[5] + pd.Timedelta(days=tenor)).strftime("%Y-%m-%d"),
                code=code, contract=code + "/" + listed, issuer="x", strike=123., ratio=10.,
                close=.10 if i < 6 else .12, turnover=amount, iv_pct=42., delta_pct=.07,
                traded=i not in zero, outside=i == 5, delisted="2026-05-18",
            ))

    def events():
        return hkex._events(signals, pd.DataFrame(records), close)

    return add, events, signals, close


def test_consecutive_sessions_by_issue_and_no_replacement(market):
    add, events, *_ = market
    add("10001", amount=2e6, missing=[3])
    add("10002", amount=2e6, zero=[1])
    add("10003", tenor=89, amount=2e6)
    add("10004", tenor=184, amount=2e6)
    add("10005", amount=2e6, positions=range(4))
    add("10005", amount=2e6, positions=range(4, 16), listed="2026-01-30")
    add("10007", tenor=183)
    add("10006", tenor=90, zero=[5])
    e = events()
    assert len(e) == 3
    assert set(e.status) == {"no_entry"}
    assert set(e.qualified) == {2}
    assert e.contract.str.startswith("10006/").all()
    assert e.net_150.isna().all()
    summary = hkex._summaries(e)
    assert summary.win_rate.isna().all() and summary.mean_net.isna().all()
    assert (summary.no_entry == 1).all()


def test_same_warrant_delay_offset_cost_and_pairing(market):
    add, events, signals, close = market
    signals.loc[0, "side"] = -1
    add("10010", side=-1, missing=[6, 7])
    add("10011", amount=5e6)
    e = events().set_index("h")
    assert (e.at[1, "entry_day"], e.at[1, "exit_day"], e.at[1, "delay"]) == (
        "2026-02-02", "2026-02-05", 2)
    assert e.at[1, "status"] == "delayed" and e.at[3, "status"] == "closed"
    assert e.at[1, "stock_gross"] == pytest.approx(1 - 108 / 105)
    assert e.at[1, "net_150"] == pytest.approx(1.2 * .985 / 1.015 - 1)
    assert e.at[1, "net_50"] > e.at[1, "net_150"] > e.at[1, "net_300"]
    close.iloc[5, 0] = np.nan
    later = events()
    assert later.stock_gross.isna().all() and later.net_150.notna().all()
    summary = hkex._summaries(later)
    assert (summary.entry_outside == 1).all()
    assert summary.without_best.isna().all()
    assert (summary.stock_pairs == 0).all()
    assert (summary.iv_observed == 1).all()


def test_tail_is_distinct_from_zero_recovery(market):
    add, events, signals, _ = market
    add("10020", zero=[6, 7, 8, 9])
    signals.loc[1] = ["m", "2026-02-11", "0700.HK", 1]
    signals.loc[2] = ["m", "2026-01-30", "0700.HK", -1]
    e = events()
    assert set(e.status) == {"tail", "zero_recovery", "no_contract", "delayed", "closed"}
    assert (e.loc[e.status == "zero_recovery", "net_150"] == -1).all()
    s = hkex._summaries(e, monthly=True)
    assert (s[s.month == "2026-02"].eligible == 0).all()
    assert (s[s.side == -1].no_contract == 1).all()
    with sqlite3.connect(":memory:") as db:
        s.to_sql("hkex_monthly", db, index=False)
        e.to_sql("hkex_events", db, index=False)
        assert db.execute("SELECT COUNT(*) FROM hkex_events").fetchone()[0] == 9


def test_month_archive_footer_cutoff_and_code_reuse(tmp_path):
    path = tmp_path / "DW12.zip"
    calendar = pd.Index(["2026-12-01", "2026-12-02", "2026-12-10", "2026-12-11"])
    rows = []
    for i, day in enumerate(["2026-12-01", "2026-12-10", "2026-12-11", "2026-12-24"]):
        rows.append(dict(code="15647", day=day, stock="00700", currency="HKD",
                         strike_ccy="HKD" if i != 2 else "USD", kind="Standard   ",
                         direction="Call   ", listed="2026-01-04" if not i else "2026-12-10",
                         expiry="2026-12-01" if not i else "2027-06-15", issuer="XX",
                         delisted="2026-12-02" if not i else "-", strike=100, ratio=50,
                         volume=10000, turnover=1000, close=.10, low=.08, high=.09,
                         iv_pct="-" if not i else 25, delta_pct=.7))

    def write():
        data = pd.DataFrame(rows).rename(columns={v: k for k, v in hkex.FIELDS.items()})
        text = data.to_csv(index=False, sep="\t") + "Notes follow\n"
        with ZipFile(path, "w") as archive:
            archive.writestr("DW12.csv", text.encode("utf-16"))

    write()
    pool = {"00700": "0700.HK"}
    f, info = hkex._month(path, "2026-12", calendar, pool)
    assert (info["raw_rows"], info["rows_to_cutoff"], info["pool_rows"]) == (4, 3, 2)
    assert info["missing_days"] == "2026-12-02"
    c = hkex._coverage(f, list(pool.values())).iloc[0]
    assert (c.contracts, c.reused_codes, c.delisted, c.outside_hlc, c.iv_observed) == (2, 1, 1, 2, 1)
    with pytest.raises(ValueError, match="unexpected HKEX month"):
        hkex._month(path, "2027-12", calendar, pool)
    rows.append(rows[0])
    write()
    with pytest.raises(ValueError, match="invalid HKEX code/day"):
        hkex._month(path, "2026-12", calendar, pool)
