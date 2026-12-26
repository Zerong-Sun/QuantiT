"""Matched HKEX call exits on the frozen HK-Matrix-1 event set, without account access."""
from contextlib import closing
from hashlib import sha256
from math import isclose
from pathlib import Path
import sqlite3

import exchange_calendars as xc
import pandas as pd

from . import call_exit, hkex

PLAN = Path(__file__).resolve().parents[3] / "research/hk-wheel/CALL_FLEX10.md"
PLAN_SHA = "ede265093777f02ec197a68417ad01d78a0db8d20bacc9e0434305fe81fb85f2"
LOCK_SHA = "2227092a17a6b1c8d4fa4e2c9861fc4e052a1a2ee48c7712a5938bf4da0e79d1"
POLICIES = ("fixed3", "fixed10", "flex10")
LAST = call_exit.WINDOW + hkex.GRACE


def _inputs(folder):
    """One horizon suffices. Use its entry and fixed-three result as independent checks."""
    if sha256(PLAN.read_bytes()).hexdigest() != PLAN_SHA:
        raise ValueError("CALL_FLEX10.md digest changed")
    source = (folder / "20261226.sqlite3").resolve()
    with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as con:
        con.execute("BEGIN")
        release = con.execute("SELECT version, cutoff, currency, lock_sha FROM release").fetchall()
        if release != [("HK-Matrix-1", hkex.END, "HKD", LOCK_SHA)]:
            raise ValueError("unexpected HK-Matrix-1 release")
        sources = pd.read_sql("SELECT month, sha256, plan_sha256 FROM hkex_sources", con)
        models = {row[0] for row in con.execute("SELECT model FROM locked")}
        signals = pd.read_sql("""
            SELECT model, day, symbol, contract, entry_day, entry_px, net_150
            FROM hkex_events WHERE side = 1 AND h = 3 AND contract IS NOT NULL
            ORDER BY model, day, symbol
        """, con)
    if (len(models) != 4 or set(signals.model) != models
            or signals.duplicated(["model", "day", "symbol"]).any()):
        raise ValueError("incomplete or duplicated call cohorts")
    if len(sources) != 12 or not sources.plan_sha256.eq(hkex.PLAN_SHA).all():
        raise ValueError("unexpected HKEX source manifest")
    return signals, sources.set_index("month", verify_integrity=True).sha256


def _quotes(folder, signals, digests, dates):
    symbols = {s.split(".")[0].zfill(5): s for s in signals.symbol.unique()}
    wanted = set(signals.contract)
    quotes = {}
    for month in dates.str[:7].unique():
        path = folder / "hkex" / f"DW{month[-2:]}.zip"
        frame, info = hkex._month(path, month, dates, symbols)
        if info["sha256"] != digests[month] or info["missing_days"]:
            raise ValueError(f"changed or incomplete HKEX archive {month}")
        valid = frame.contract.isin(wanted) & (frame.side == 1) & frame.traded & (frame.close > 0)
        for r in frame.loc[valid, ["symbol", "contract", "i", "close"]].itertuples(index=False):
            quotes[r.symbol, r.contract, r.i] = r.close
    return quotes


def _exit(prices, policy):
    """prices[0] is T. Never inspect a future price to decide whether to sell."""
    if policy == "flex10":
        peak = prices[0]
        for age in range(1, call_exit.WINDOW + 1):
            peak, reason = call_exit.decide(prices[0], peak, prices[age - 1], age)
            if reason:
                due = age  # T + age, the session *after* the decision
                break
        else:
            raise ValueError("no decision by T+9")
    elif policy in ("fixed3", "fixed10"):
        due = 3 if policy == "fixed3" else call_exit.WINDOW
        reason = "limit"
    else:
        raise ValueError("unknown call policy")
    for offset in range(due, due + hkex.GRACE + 1):
        if prices[offset] is not None:
            return reason, due, offset, prices[offset]
    return reason, due, None, 0.


def _net(buy, sell, bps):
    fee = bps / 10_000
    return sell * (1 - fee) / (buy * (1 + fee)) - 1


def _summary(signals, dates, quotes):
    rows = []
    signals = signals.assign(entry=dates.get_indexer(signals.day) + 1)
    if (signals.entry == 0).any():
        raise ValueError("call signal outside the HKEX calendar")
    # Censor every policy at the same point before looking at any outcomes.
    sample = signals[signals.entry + LAST < len(dates)]
    for s in sample.itertuples(index=False):
        prices = [quotes.get((s.symbol, s.contract, i)) for i in range(s.entry, s.entry + LAST + 1)]
        buy = prices[0]
        if buy is None:
            if not pd.isna(s.entry_px):
                raise ValueError("lost archived call entry")
            continue
        if s.entry_day != dates[s.entry] or not isclose(s.entry_px, buy, rel_tol=1e-12):
            raise ValueError("call entry mismatch")
        for policy in POLICIES:
            reason, due, filled, sell = _exit(prices, policy)
            if policy == "fixed3" and not isclose(_net(buy, sell, 150), s.net_150, abs_tol=1e-12):
                raise ValueError("fixed-three replay diverges from HKEX archive")
            for bps in hkex.COST_BPS:
                net = _net(buy, sell, bps)
                rows.append(dict(
                    model=s.model, policy=policy, cost_bps=bps, net=net, win=net > 0,
                    zero=filled is None, delay=filled is not None and filled > due,
                    early=policy == "flex10" and due < call_exit.WINDOW, offset=filled,
                    stop=reason == "stop", trail=reason == "trail", limit=reason == "limit",
                ))
    if not rows:
        raise ValueError("no complete call windows")
    stats = pd.DataFrame(rows).groupby(["model", "policy", "cost_bps"]).agg(
        n=("net", "size"), mean_net=("net", "mean"), median_net=("net", "median"),
        win_rate=("win", "mean"), zero_recovery=("zero", "sum"), early=("early", "sum"),
        stop=("stop", "sum"), trail=("trail", "sum"), limit=("limit", "sum"),
        delay=("delay", "sum"), mean_exit_offset=("offset", "mean"),
    ).reset_index()
    stats["matched"] = stats.model.map(sample.groupby("model").size())
    stats["no_entry"] = stats.matched - stats.n
    return stats


def run(root):
    """Per-signal returns, including zero-recovery stress, never portfolio returns.

    'early' counts flex instructions due before T+10, 'delay' counts successful
    deferred fills. 'mean_exit_offset' excludes unrecovered positions.
    """
    folder = Path(root) / hkex.FOLDER
    signals, digests = _inputs(folder)
    calendar = xc.get_calendar("XHKG").sessions_in_range(hkex.START, hkex.END)
    dates = calendar.strftime("%Y-%m-%d")
    return _summary(signals, dates, _quotes(folder, signals, digests, dates))
