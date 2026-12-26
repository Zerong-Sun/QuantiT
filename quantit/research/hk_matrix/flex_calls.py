"""Matched HKEX call exits on the frozen HK-Matrix-1 event set, without account access."""
from contextlib import closing
from hashlib import sha256
from math import isclose, isfinite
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


def _cohorts(models, dates, expected, events):
    """A missing contract is observable. A missing stock-day is not a no-fill."""
    keys = ["model", "day", "symbol"]
    counts = expected.groupby(["day", "model"]).size().unstack()
    if (not counts.index.equals(dates) or set(counts.columns) != set(models)
            or not counts.eq(pd.Series(models)).all().all()
            or expected.duplicated(keys).any() or not expected[keys].equals(events[keys])):
        raise ValueError("incomplete or duplicated call cohorts")
    matched = events.contract.notna()
    live = events.status != "tail"
    if (live & (matched == events.status.eq("no_contract"))).any():
        raise ValueError("inconsistent HKEX call match")
    return events[matched]


def _inputs(folder, dates):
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
        models = dict(con.execute("SELECT model, k FROM locked"))
        expected = pd.read_sql("""
            SELECT model, day, symbol FROM signals WHERE side = 1 ORDER BY model, day, symbol
        """, con)
        events = pd.read_sql("""
            SELECT model, day, symbol, contract, status, entry_day, entry_px,
                   exit_day, net_50, net_150, net_300
            FROM hkex_events WHERE side = 1 AND h = 3
            ORDER BY model, day, symbol
        """, con)
    signals = _cohorts(models, dates, expected, events)
    if len(models) != 4 or set(signals.model) != set(models):
        raise ValueError("incomplete call models")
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
            if not isfinite(r.close):
                raise ValueError(f"invalid HKEX close for {r.contract}")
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
            if s.status != "no_entry" or not pd.isna(s.entry_px) or not pd.isna(s.entry_day):
                raise ValueError("lost archived call entry")
            continue
        if s.entry_day != dates[s.entry] or pd.isna(s.entry_px) or not isclose(s.entry_px, buy, rel_tol=1e-12):
            raise ValueError("call entry mismatch")
        for policy in POLICIES:
            reason, due, filled, sell = _exit(prices, policy)
            if policy == "fixed3":
                status = "zero_recovery" if filled is None else "closed" if filled == due else "delayed"
                exit_day = None if filled is None else dates[s.entry + filled]
                if s.status != status or s.exit_day != exit_day:
                    raise ValueError("fixed-three exit date or status differs")
            for bps in hkex.COST_BPS:
                net = _net(buy, sell, bps)
                if policy == "fixed3":
                    reference = getattr(s, f"net_{bps}")
                    if pd.isna(reference) or not isclose(net, reference, rel_tol=1e-12, abs_tol=1e-12):
                        raise ValueError(f"fixed-three replay diverges at {bps} bps")
                rows.append(dict(
                    model=s.model, policy=policy, cost_bps=bps, net=net, win=net > 0,
                    zero=filled is None, delay=filled is not None and filled > due,
                    early=policy == "flex10" and due < call_exit.WINDOW, offset=filled,
                    stop=reason == "stop", trail=reason == "trail", limit=reason == "limit",
                ))
    if not rows or {r["model"] for r in rows} != set(signals.model):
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
    calendar = xc.get_calendar("XHKG").sessions_in_range(hkex.START, hkex.END)
    dates = calendar.strftime("%Y-%m-%d")
    signals, digests = _inputs(folder, dates)
    return _summary(signals, dates, _quotes(folder, signals, digests, dates))
