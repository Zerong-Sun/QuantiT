"""Closed regular-session Yahoo bars, for chart research only."""
from contextlib import closing
import math
import sqlite3
import time
import threading

import pandas as pd
import requests

WRITE_LOCK = threading.Lock()
FETCH_LOCKS = [threading.Lock() for _ in range(128)]
ZONES = {"us": "America/New_York", "hk": "Asia/Hong_Kong"}
FIELDS = ("open", "high", "low", "close", "volume")


def parse(result, venue, symbol, now):
    if result["meta"]["symbol"].upper() != symbol or result["meta"]["dataGranularity"] not in ("1h", "60m"):
        raise ValueError("小时行情代码或周期不符")
    quote = result["indicators"]["quote"][0]
    rows = {}
    for i, epoch in enumerate(result["timestamp"]):
        t = pd.Timestamp(epoch, unit="s", tz="UTC").tz_convert(ZONES[venue])
        if t.weekday() >= 5 or t.second or t.minute != 30 or not 9 <= t.hour <= 15:
            continue
        # Yahoo labels the post-lunch 13:00–13:30 fragment at 12:30.
        if venue == "hk" and t.hour == 12:
            t += pd.Timedelta(minutes=30)
        minutes = 30 if t.hour == 15 or (venue == "hk" and (t.hour == 11 or t.minute == 0)) else 60
        end = int(t.timestamp()) + minutes * 60
        if end > now or end > result["meta"].get("regularMarketTime", now) + 1:
            continue
        vals = [quote[k][i] for k in FIELDS]
        if not all(isinstance(x, (int,float)) and math.isfinite(x) for x in vals):
            continue
        o,h,l,c,v = vals
        if l <= 0 or h < max(o,c) or l > min(o,c) or v < 0 or (v == 0 and l == h):
            continue
        rows[int(t.timestamp())] = (end, *vals)
    if not rows:
        raise ValueError("暂无完整小时线")
    return rows


def download(venue, symbol, span):
    for host in ("query1", "query2"):
        try:
            response = requests.get(f"https://{host}.finance.yahoo.com/v8/finance/chart/{symbol}",
                                    params={"interval":"60m", "range":span, "includePrePost":"false"},
                                    headers={"User-Agent":"Mozilla/5.0"}, timeout=(3, 7))
            response.raise_for_status()
            return parse(response.json()["chart"]["result"][0], venue, symbol, time.time())
        except (requests.RequestException, ValueError, TypeError, KeyError, IndexError):
            continue
    raise ValueError("Yahoo 小时行情暂不可用")


def hourly(store, venue, symbol, start, end):
    zone = ZONES[venue]
    def epoch(value):
        t = pd.Timestamp(value)
        return int((t if t.tzinfo else t.tz_localize(zone)).timestamp())
    begin, finish = epoch(start), min(epoch(end), int(time.time()))
    key = venue, symbol
    with FETCH_LOCKS[hash(key) % len(FETCH_LOCKS)], closing(sqlite3.connect(
            store.path.with_name("hourly.sqlite3"), timeout=10)) as db:
        if not db.execute("PRAGMA user_version").fetchone()[0]:
            with WRITE_LOCK:
                db.execute("PRAGMA journal_mode=WAL")
                db.execute("""CREATE TABLE IF NOT EXISTS hourly(
                    venue TEXT,symbol TEXT,t INTEGER,finished INTEGER,open REAL,high REAL,low REAL,
                    close REAL,volume REAL, PRIMARY KEY(venue,symbol,t)) WITHOUT ROWID""")
                db.execute("""CREATE TABLE IF NOT EXISTS checked(
                    venue TEXT,symbol TEXT,at INTEGER,failed INTEGER,PRIMARY KEY(venue,symbol))""")
                db.execute("PRAGMA user_version=1")
        last = db.execute("SELECT at,failed FROM checked WHERE venue=? AND symbol=?", key).fetchone()
        now = int(time.time())
        if not last or now-last[0] >= 300 or now//1800 != last[0]//1800:
            latest = db.execute("SELECT max(finished) FROM hourly WHERE venue=? AND symbol=?",key).fetchone()[0]
            try:
                rows = download(venue, symbol, "5d" if latest and now-latest < 3*86400 else "1y")
                failed = max(v[0] for v in rows.values()) < (latest or 0)
            except ValueError:
                rows, failed = {}, True
            try:
                with WRITE_LOCK, db:
                    db.execute("BEGIN IMMEDIATE")
                    if not failed:
                        db.executemany("INSERT OR REPLACE INTO hourly VALUES(?,?,?,?,?,?,?,?,?)",
                                       ((*key,t,*v) for t,v in rows.items()))
                    db.execute("INSERT OR REPLACE INTO checked VALUES(?,?,?,?)", (*key,now,failed))
            except sqlite3.OperationalError as exc:
                if "locked" not in str(exc):
                    raise
                failed = True
        else:
            failed = last[1]
        df = pd.read_sql_query("""SELECT t,open,high,low,close,volume,finished FROM hourly
            WHERE venue=? AND symbol=? AND t>=? AND finished<=? AND (volume>0 OR high>low) ORDER BY t""",
            db,params=(*key,begin,finish),index_col="t")
    if df.empty:
        raise ValueError("所选范围无完整小时行情，请稍后重试")
    df.index = pd.to_datetime(df.index, unit="s", utc=True).tz_convert(zone)
    until = pd.Timestamp(df.pop("finished").iloc[-1],unit="s",tz="UTC").tz_convert(zone)
    df.attrs.update(hourly_saved=bool(failed), through=until.isoformat(), source="Yahoo Finance")
    return df
