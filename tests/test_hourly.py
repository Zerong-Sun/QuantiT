import pandas as pd
import pytest

from quantit.data import hourly as h
from quantit.data.daily_store import DailyStore


def stamp(time, market):
    return int(pd.Timestamp(time, tz=h.ZONES[market]).timestamp())


def sample(market, times):
    return dict(meta=dict(symbol="PG" if market == "us" else "0700.HK", dataGranularity="1h"),
                timestamp=[stamp(x, market) for x in times],
                indicators=dict(quote=[{k:[value]*len(times) for k,value in
                                       zip(h.FIELDS,[10,12,9,11,100])}]))


def test_hong_kong_lunch_and_close():
    j = sample("hk", ["2026-12-15 "+t for t in ["11:30","12:30","13:30","15:30","16:00"]])
    rows = h.parse(j, "hk", "0700.HK", stamp("2026-12-15 16:00","hk"))
    assert len(rows) == 4
    for start, end in [("11:30","12:00"),("13:00","13:30"),("13:30","14:30"),("15:30","16:00")]:
        assert rows[stamp("2026-12-15 "+start,"hk")][0] == stamp("2026-12-15 "+end,"hk")


def test_us_dst_and_incomplete_bars():
    j = sample("us", ["2026-07-01 09:30","2026-12-15 09:30","2026-12-15 10:11:36"])
    now = stamp("2026-12-15 10:15","us")
    rows = h.parse(j,"us","PG",now)
    assert list(rows) == [int(pd.Timestamp("2026-07-01 13:30Z").timestamp())]
    assert len(h.parse(j,"us","PG",now+3600)) == 2
    j["meta"]["regularMarketTime"] = now
    assert len(h.parse(j,"us","PG",now+3600)) == 1
    with pytest.raises(ValueError):
        h.parse(j,"us","V",now)


def test_hourly_cache_fallback_and_date_bounds(tmp_path,monkeypatch):
    store = DailyStore(tmp_path/"daily.sqlite3")
    now = stamp("2026-12-15 12:00","us")
    monkeypatch.setattr(h.time,"time",lambda: now)
    calls = []
    def load(*args):
        calls.append(args)
        if len(calls)>1:
            raise ValueError("offline")
        return h.parse(sample("us",["2026-12-15 09:30","2026-12-15 10:30"]),"us","PG",now)
    monkeypatch.setattr(h,"download",load)
    def read():
        return h.hourly(store,"us","PG","2026-12-15","2026-12-15 11:00")
    assert len(read()) == 1 and not read().attrs["hourly_saved"]
    assert len(calls)==1
    now += 301
    assert read().attrs["hourly_saved"]
    assert store.read("us","PG") is None


def test_parallel_updates_and_reads(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    store = DailyStore(tmp_path/"daily.sqlite3")
    def load(venue, symbol, span):
        start = stamp("2026-07-01 09:30","us")
        return {start:(start+3600,10,12,9,11,100)}
    monkeypatch.setattr(h,"download",load)
    def read(symbol):
        return h.hourly(store,"us",symbol,"2026-07-01","2026-07-02").close.iloc[0]
    with ThreadPoolExecutor(8) as pool:
        assert list(pool.map(read, list("ABCDEFGH")*3)) == [11]*24
