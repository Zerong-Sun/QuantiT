"""Local daily chart data. Never supplies broker fills or raw corporate actions."""
from __future__ import annotations

from contextlib import closing
from datetime import datetime, time, timedelta
from functools import lru_cache
from pathlib import Path
import re
import sqlite3
import threading
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from quantit.data.provider import DataProvider

COLUMNS = ["open", "high", "low", "close", "volume"]
ZONES = {"cn": "Asia/Shanghai", "hk": "Asia/Hong_Kong", "us": "America/New_York"}
LOCKS = [threading.Lock() for _ in range(64)]


def cutoff(venue, now=None):
    local = (now or datetime.now(ZoneInfo(ZONES[venue]))).astimezone(ZoneInfo(ZONES[venue]))
    day = local.date()
    if local.time() < time(15 if venue == "cn" else 16, 5):
        day -= timedelta(days=1)
    while day.weekday() >= 5:
        day -= timedelta(days=1)
    return pd.Timestamp(day)


@lru_cache(maxsize=32)
def _display_session(venue, day):
    """Do not flag the last HK/US close as missing on exchange holidays."""
    if venue not in ("hk", "us"):
        return day
    try:
        import exchange_calendars as xc
    except ImportError:  # Optional for a paper-only installation.
        return day
    calendar = xc.get_calendar("XHKG" if venue == "hk" else "XNYS")
    if not calendar.first_session <= day <= calendar.last_session:
        return day
    return calendar.date_to_session(day, direction="previous")


def display_cutoff(venue):
    """Adjust display freshness only. Do not alter ingestion or account cutoffs."""
    return _display_session(venue, cutoff(venue))


def clean(frame, venue):
    if "date" in frame:
        frame = frame.set_index("date")
    frame = frame[COLUMNS].astype(float).copy()
    frame.index = pd.DatetimeIndex(frame.index).tz_localize(None).normalize()
    frame = frame[~frame.index.duplicated(keep="last")].sort_index().loc[:cutoff(venue)]
    valid = np.isfinite(frame).all(axis=1) & (frame.volume >= 0)
    valid &= (frame[COLUMNS[:4]] > 0).all(axis=1)
    valid &= (frame.high >= frame.low) & (frame.high + 1e-6 >= frame[["open", "close"]].max(axis=1))
    valid &= frame.low - 1e-6 <= frame[["open", "close"]].min(axis=1)
    frame = frame[valid]
    if frame.empty:
        raise ValueError("没有已收盘的有效日线")
    return frame


class DailyStore:
    def __init__(self, path=None):
        self.path = path or Path.home() / ".quantit" / "market" / "daily.sqlite3"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self.connect()) as db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS daily (
                  venue TEXT, symbol TEXT, source TEXT, day TEXT, open REAL, high REAL,
                  low REAL, close REAL, volume REAL, PRIMARY KEY(venue,symbol,source,day)
                ) WITHOUT ROWID;
                CREATE TABLE IF NOT EXISTS coverage (
                  venue TEXT, symbol TEXT, source TEXT, basis TEXT, first_day TEXT,
                  last_day TEXT, n INTEGER, updated TEXT, PRIMARY KEY(venue,symbol,source)
                ) WITHOUT ROWID;
            """)

            self._isolate_invalid(db)

    @staticmethod
    def _isolate_invalid(db):
        """One-time migration of legacy display data. Preserve the original rows."""
        db.execute("BEGIN IMMEDIATE")
        if db.execute("PRAGMA user_version").fetchone()[0] >= 1:
            db.commit()
            return
        invalid = """high < low OR max(open,close)>high+0.000001
                     OR min(open,close)<low-0.000001 OR low<=0 OR volume<0"""
        db.execute(f"CREATE TABLE IF NOT EXISTS daily_quarantine AS SELECT * FROM daily WHERE {invalid}")
        db.execute(f"DELETE FROM daily WHERE {invalid}")
        for key in db.execute("SELECT DISTINCT venue,symbol,source FROM daily_quarantine").fetchall():
            where = "WHERE venue=? AND symbol=? AND source=?"
            stats = db.execute("SELECT min(day),max(day),count(*) FROM daily "+where, key).fetchone()
            if stats[2]:
                db.execute("UPDATE coverage SET first_day=?,last_day=?,n=? "+where, (*stats,*key))
            else:
                db.execute("DELETE FROM coverage "+where, key)
        db.execute("PRAGMA user_version=1")
        db.commit()

    def connect(self):
        return sqlite3.connect(self.path, timeout=15)

    def save(self, venue, symbol, source, basis, frame):
        frame = clean(frame, venue)
        keys = venue, symbol, source
        days = frame.index.strftime("%Y-%m-%d")
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            # Replace one source atomically. Never splice differently adjusted series.
            prior = db.execute("SELECT last_day,n FROM coverage WHERE venue=? AND symbol=? AND source=?", keys).fetchone()
            # Do not silently replace a mature series with a truncated response.
            if prior and prior[1] >= 60 and len(days) < 60:
                return
            if prior and (prior[0] > days[-1] or (prior[0] == days[-1] and prior[1] > len(days))):
                return
            db.execute("DELETE FROM daily WHERE venue=? AND symbol=? AND source=?", keys)
            db.executemany("INSERT INTO daily VALUES(?,?,?,?,?,?,?,?,?)",
                           ((*keys, day, *values) for day, values in zip(days, frame.itertuples(index=False, name=None))))
            db.execute("INSERT OR REPLACE INTO coverage VALUES(?,?,?,?,?,?,?,strftime('%Y-%m-%d %H:%M:%f','now'))",
                       (*keys, basis, days[0], days[-1], len(days)))

    def read(self, venue, symbol, minimum=1, *, limit=-1, source=None):
        with closing(self.connect()) as db:
            db.execute("BEGIN")
            row = db.execute("""SELECT source,basis,updated FROM coverage WHERE venue=? AND symbol=? AND n>=? AND (? IS NULL OR source=?)
                              ORDER BY last_day DESC,n DESC LIMIT 1""", (venue,symbol,minimum,source,source)).fetchone()
            if not row:
                return None
            frame = pd.read_sql_query("""SELECT day,open,high,low,close,volume FROM daily
                WHERE venue=? AND symbol=? AND source=? ORDER BY day DESC LIMIT ?""", db, params=(venue,symbol,row[0],limit),
                index_col="day", parse_dates=["day"]).iloc[::-1]
            frame.attrs.update(source=row[0], basis=row[1], updated=row[2])
            return frame

    def summary(self):
        with closing(self.connect()) as db:
            db.row_factory = sqlite3.Row
            return [dict(r) for r in db.execute("""SELECT venue,source,basis,count(*) AS symbols,
                    sum(n) AS bars,min(last_day) AS oldest,max(last_day) AS latest,max(updated) AS updated
                    FROM coverage GROUP BY venue,source,basis ORDER BY venue,source""")]


def sina(venue, symbol):
    import akshare as ak
    if venue == "us":
        return ak.stock_us_daily(symbol=symbol, adjust="qfq")
    if venue == "hk":
        return ak.stock_hk_daily(symbol=symbol.split(".")[0].zfill(5), adjust="qfq")
    code, suffix = symbol.split(".")
    return ak.stock_zh_a_daily(symbol=("sh" if suffix == "SS" else "sz")+code, adjust="qfq")


def sources(venue, symbol):
    from quantit.data.hk_structured import TencentHKProvider
    from quantit.markets.cn import TencentCNProvider
    end = cutoff(venue)
    start = end - pd.Timedelta(days=920)
    if venue == "hk":
        yield "腾讯", "前复权优先", lambda: TencentHKProvider().fetch(symbol,start,end)
    yield "新浪", "前复权", lambda: sina(venue,symbol)
    if venue == "cn":
        yield "腾讯", "前复权", lambda: TencentCNProvider().fetch(symbol,start,end)


class DailyReader(DataProvider):
    """Coalesce simultaneous UI requests. Keep execution providers separate."""
    def __init__(self, venue, original, store):
        self.venue, self.original, self.store = venue, original, store
        self.checked = {}

    def fetch(self, symbol, start, end, interval="1d"):
        import time as clock
        venue = self.venue
        pattern = {"cn": r"\d{6}\.(SS|SZ)", "hk": r"\d{4}\.HK", "us": r"[A-Z][A-Z.-]{0,9}"}[venue]
        if interval == "1h" and venue in ("us", "hk") and re.fullmatch(pattern, symbol):
            from quantit.data.hourly import hourly
            return hourly(self.store, venue, symbol, start, end)
        if interval != "1d" or not re.fullmatch(pattern, symbol):
            return self.original.fetch(symbol, start, end, interval)
        begin, finish = (pd.Timestamp(d).tz_localize(None).normalize() for d in (start,end))
        with LOCKS[hash((venue,symbol)) % len(LOCKS)]:
            frame = self.store.read(venue, symbol)
            target = min(display_cutoff(venue),finish)
            if (frame is None or frame.index[-1] < target) and self.checked.get(symbol,0) < clock.monotonic():
                for name,basis,load in sources(venue,symbol):
                    try:
                        fresh = clean(load(), venue)
                        if len(fresh) < 60 and frame is not None and len(frame) >= 60:
                            continue
                        if frame is None or fresh.index[-1] >= frame.index[-1]:
                            self.store.save(venue,symbol,name,basis,fresh)
                            frame = self.store.read(venue,symbol)
                        if frame is not None and frame.index[-1] >= target:
                            break
                    except Exception:
                        continue
                self.checked[symbol] = clock.monotonic() + 900
        if frame is not None and frame.index[-1] >= target and not frame.loc[begin:finish].empty:
            return frame.loc[begin:finish]
        return self.original.fetch(symbol, start, end, interval)


def display_registry(registry, store):
    from copy import copy
    from quantit.markets.registry import MarketRegistry
    result = MarketRegistry()
    for original in registry.all():
        adapter = copy(original)
        if adapter.market_id in ZONES:
            adapter.provider = DailyReader(adapter.market_id, original.provider, store)
        result.register(adapter)
    return result
