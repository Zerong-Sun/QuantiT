"""Isolated adjusted-price paper simulations. No broker access or real orders."""
from __future__ import annotations

import json
import logging
import math
import threading
from contextlib import closing
from pathlib import Path

import numpy as np
import pandas as pd

from quantit.analysis.trendlines import polynomial_regression, savitzky_golay
from quantit.data.daily_store import cutoff, sources

START = "2026-07-01"
CASH = {"us": (100000, "USD"), "hk": (1000000, "HKD"), "cn": (1000000, "CNY")}
COST = .002
POOL = Path(__file__).with_name("trend_pool.json")
LOCK = threading.Lock()


def gap(close):
    return (savitzky_golay(close, 41, 2, causal=True) - polynomial_regression(close, 60, 2)) / close


def confirm(frame):
    """Net long/flat return less buy-and-hold, before the first simulation day."""
    history = frame.loc[frame.index < START]
    sample = history.loc["2025-07-01":]
    if len(sample) < 220 or len(history) - len(sample) < 60 or sample.index[-1] != pd.Timestamp("2026-06-30"):
        return None
    signal = gap(history.close).shift().reindex(sample.index)
    position = pd.Series(np.where(signal >= .015, 1, np.where(signal <= -.05, 0, np.nan)),
                         index=sample.index).ffill().fillna(0)
    if not position.any():
        return None
    moves = sample.open.shift(-1).fillna(sample.close) / sample.open - 1
    turnover = position.diff().fillna(position).abs()
    return float(((1 + position * moves) * (1 - turnover * COST)).prod()
                 - sample.close.iloc[-1] / sample.open.iloc[0])


def select_pool(store):
    lots = json.loads(POOL.with_name("history_hk_lots.json").read_text())["lots"]
    pool = {}
    for venue in CASH:
        source = "腾讯" if venue == "hk" else "新浪"
        with closing(store.connect()) as db:
            symbols = db.execute("SELECT symbol FROM coverage WHERE venue=? AND source=?", (venue, source)).fetchall()
        eligible = []
        for (symbol,) in symbols:
            if symbol in {"SPY","QQQ","2800.HK","2828.HK","3033.HK","3067.HK"}:
                continue
            if venue == "cn" and not symbol.startswith(("00","30","60","68")):
                continue
            if venue == "hk" and symbol not in lots:
                continue
            frame = store.read(venue, symbol, source=source)
            score = confirm(frame)
            if score is not None and score > 0:
                lot = lots[symbol] if venue == "hk" else (1 if venue == "us" else 200 if symbol.startswith("688") else 100)
                eligible.append(dict(symbol=symbol, excess=round(score, 8), lot=lot, source=source))
        if len(eligible) < 20:
            raise ValueError(f"{venue} 仅 {len(eligible)} 只确认超额为正")
        pool[venue] = sorted(eligible, key=lambda r: (-r["excess"], r["symbol"]))[:20]
    return pool


def simulate(venue, pool, frames):
    initial, currency = CASH[venue]
    budget = initial / len(pool)
    end = min(f.index[-1] for f in frames.values())
    if end < pd.Timestamp(START):
        raise ValueError("缺少回放日线")
    calendar = None
    events = {}
    for item in pool:
        symbol = item["symbol"]
        f = frames[symbol].loc[:end]
        if len(f.loc[f.index < START]) < 60 or f.loc[START:].empty:
            raise ValueError(symbol + " 缺少预热或回放数据")
        days = f.loc[START:].index
        if calendar is not None and not calendar.equals(days):
            raise ValueError(symbol + " 回放交易日不一致，保留上次完整结果")
        calendar = days
        signals = gap(f.close)
        for day, row in f.assign(signal=signals.shift(), previous=f.index.to_series().shift()).loc[START:].iterrows():
            events.setdefault(str(day.date()), []).append((item, row))
    cash, held, trades, curve = initial, {}, [], []
    for day, batch in sorted(events.items()):
        for item, row in sorted(batch, key=lambda pair: pair[1].signal):
            sym, lot = item["symbol"], item["lot"]
            price = float(row.open)
            if sym in held:
                held[sym].update(last=float(row.close), asof=day)
            if row.volume <= 0:
                continue
            if sym in held and row.signal <= -.05:
                qty = held.pop(sym)["quantity"]
                side = "sell"
                cash += qty * price * (1-COST)
            elif sym not in held and row.signal >= .015:
                qty = math.floor(min(budget, cash) / (price * (1+COST)) / lot) * lot
                if qty <= 0:
                    continue
                held[sym] = dict(symbol=sym, quantity=qty, cost=price*(1+COST), last=float(row.close), asof=day)
                side = "buy"
                cash -= qty * price * (1+COST)
            else:
                continue
            trades.append(dict(day=day, signal_day=str(row.previous.date()), symbol=sym, side=side,
                               quantity=qty, price=price, fee=price*qty*COST, gap=float(row.signal)))
        equity = cash + sum(p["quantity"]*p["last"] for p in held.values())
        curve.append(dict(day=day, cash=cash, equity=equity))
    return dict(venue=venue, initial=initial, currency=currency, start=START, asof=curve[-1]["day"],
                cash=cash, equity=curve[-1]["equity"], positions=list(held.values()), trades=trades,
                curve=curve, pool=pool)


def reports(store):
    with closing(store.connect()) as db:
        db.execute("CREATE TABLE IF NOT EXISTS trend_books(venue TEXT PRIMARY KEY, version TEXT, report TEXT)")
        results = []
        for venue, raw in db.execute("SELECT venue,report FROM trend_books ORDER BY venue"):
            report = json.loads(raw)
            report["stale"] = report["asof"] < str(cutoff(venue).date())
            results.append(report)
        return results


def run(store, refresh=False):
    """Freeze membership. Only rebuild a venue when one of its source series changes."""
    with LOCK:
        reports(store)
        for venue, pool in json.loads(POOL.read_text()).items():
            try:
                update_book(store, venue, pool, refresh)
            except Exception:
                logging.getLogger(__name__).exception("Trend replay failed for %s", venue)


def update_book(store, venue, pool, refresh):
    target = str(cutoff(venue).date())
    versions = []
    with closing(store.connect()) as db:
        for item in pool:
            sym, src = item["symbol"], item["source"]
            key = (venue, sym, src)
            sql = "SELECT last_day,updated,n FROM coverage WHERE venue=? AND symbol=? AND source=?"
            stamp = db.execute(sql, key).fetchone()
            if refresh and (not stamp or stamp[0] < target):
                for name, basis, load in sources(venue, sym):
                    if name == src:
                        try:
                            store.save(venue, sym, name, basis, load())
                        except Exception:
                            logging.getLogger(__name__).warning("Trend source unavailable: %s", sym)
                        break
                stamp = db.execute(sql, key).fetchone()
            if not stamp:
                raise ValueError(sym + " 缺少行情")
            versions.append(stamp)
        version = json.dumps(["v1", pool, versions, START, COST, CASH[venue]])
        if db.execute("SELECT 1 FROM trend_books WHERE venue=? AND version=?", (venue, version)).fetchone():
            return
    frames = {i["symbol"]: store.read(venue, i["symbol"], source=i["source"]) for i in pool}
    report = simulate(venue, pool, frames)
    with closing(store.connect()) as db, db:
        db.execute("INSERT OR REPLACE INTO trend_books VALUES(?,?,?)",
                   (venue, version, json.dumps(report, allow_nan=False)))
