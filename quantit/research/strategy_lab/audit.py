"""Rebuild returns from opening marks, individual VX settlements and actual target weights."""
from __future__ import annotations

import numpy as np
import pandas as pd


def check(actual, expected):
    np.testing.assert_allclose(actual, expected, rtol=0., atol=1e-10, equal_nan=False)


def equity_returns(db, key, stage, ledger):
    rows = pd.read_sql("""
        SELECT a.date, a.symbol, a.weight, a.ret, p.entry_mark, p.exit_mark
        FROM equity_inputs a JOIN source.panel p USING(date, symbol)
        WHERE stage=? AND model=? AND a.ret IS NOT NULL
        ORDER BY a.date, a.symbol
        """, db, params=(stage, key))
    marks = rows.exit_mark / rows.entry_mark
    check(marks - 1, rows.ret)
    price = rows.assign(mark=marks).pivot(index="date", columns="symbol", values="mark")
    np.testing.assert_array_equal(price.index, ledger.date)
    check(price.count(axis=1), ledger.eligible)
    weight = rows.pivot(index="date", columns="symbol", values="weight").fillna(0)
    bench = price.notna().div(price.count(axis=1), axis=0)
    for w, base in [(weight, False), (bench, True)]:
        check(w.sum(axis=1), 1.)
        final = w * price.fillna(0)
        gross = final.sum(axis=1)
        previous = final.div(gross, axis=0).shift(fill_value=0)
        buys = (w - previous).clip(lower=0).sum(axis=1)
        sells = (previous - w).clip(lower=0).sum(axis=1)
        fee = (buys + sells) / 1000
        if not base:
            check(gross - 1, ledger.gross)
            check(buys + sells + (w.index == w.index[-1]), ledger.turnover)
        for mult, name in [(1, "base" if base else "net"), (2, "stressBase" if base else "stress")]:
            result = gross * (1 - fee * mult)
            result.iloc[-1] *= (1 - mult/1000)
            check(result - 1, ledger[name])


def futures_returns(db, key, stage, ledger):
    direct = pd.read_sql("""
        SELECT l.date, (b.settle-a.settle)*l.position*1000 AS gross
        FROM futures_ledger l
        JOIN source.quotes a ON a.contract=l.contract AND a.date=substr(l.entry,1,10)
        JOIN source.quotes b ON b.contract=l.contract AND b.date=substr(l.exit,1,10)
        WHERE l.stage=? AND l.model=? ORDER BY l.date
        """, db, params=(stage, key))
    np.testing.assert_array_equal(direct.date, ledger.date)
    check(direct.gross, ledger.grossUSD)
    lots = pd.get_dummies(ledger.contract, dtype=int).mul(ledger.position, axis=0)
    sides = lots.sub(lots.shift(fill_value=0)).abs().sum(axis=1)
    sides.iloc[-1] += lots.iloc[-1].abs().sum()
    check(sides, ledger.turnover)
    check(sides * 53, ledger.feesUSD)
    for mult, name in [(1, "net"), (2, "stress")]:
        nav = 1 + (direct.gross - sides * 53 * mult).cumsum() / 100000
        check(nav, (1 + ledger[name]).cumprod())
    check(ledger[["base", "stressBase"]], 0.)


def cross_check(db, kind, report):
    for key, model in report["models"].items():
        for stage in ["validation", "test"]:
            ledger = pd.read_sql(f"SELECT * FROM {kind}_ledger WHERE model=? AND stage=? ORDER BY date",
                                 db, params=(key, stage))
            audit = equity_returns if kind == "equity" else futures_returns
            audit(db, key, stage, ledger)
            nav = (1 + ledger.net).cumprod()
            stats = model["metrics" if stage == "test" else "validation"]
            check(nav.iloc[-1] - 1, stats["total"])
            if stage == "test":
                for src, dst in [("net", "nav"), ("stress", "stress"), ("base", "base")]:
                    check((1 + ledger[src]).cumprod(), [r[dst] for r in model["series"][1:]])
