"""Independent third-round accounting from opening marks and exchange settlements."""
from __future__ import annotations

from contextlib import closing
import sqlite3

import numpy as np
import pandas as pd

from .audit import check

DATES = ["date", "entry", "exit"]
RETURNS = ["net", "base", "stress", "stressBase"]
STAGES = ("validation", "test")


def stage_rows(frame, stage):
    if stage == "validation":
        return frame[frame.entry.ge("2020-01-01") & frame.exit.lt("2024-01-01")]
    if stage == "test":
        return frame[frame.entry.ge("2024-01-01") & frame.exit.notna()]
    raise ValueError(f"Unknown stage {stage}")


def check_calendar(path, sample):
    dates = sample[DATES].drop_duplicates().sort_values("date").reset_index(drop=True)
    if (dates.empty or dates.date.duplicated().any() or not dates.equals(path[DATES])
            or not (dates.date.lt(dates.entry) & dates.entry.lt(dates.exit)).all()
            or not np.array_equal(dates.exit.to_numpy()[:-1], dates.entry.to_numpy()[1:])):
        raise ValueError("Incomplete or inconsistent trading calendar")


def stock_returns(weights, marks):
    """Account for drift, buys, sales, and final liquidation independently of replay."""
    check(weights.sum(axis=1), 1.)
    if weights.lt(0).any().any() or (weights.gt(0) & marks.isna()).any().any():
        raise ValueError("Invalid or ineligible position")
    end = weights * marks.fillna(0)
    value = end.sum(axis=1)
    old = end.div(value, axis=0).shift(fill_value=0.)
    flows = weights.sub(old)
    sides = flows.clip(lower=0).sum(axis=1) - flows.clip(upper=0).sum(axis=1)
    net = value * (1. - .001 * sides)
    double = value * (1. - .002 * sides)
    net.iloc[-1] *= .999
    double.iloc[-1] *= .998
    sides.iloc[-1] += 1.
    return net - 1, double - 1, sides


class StockAudit:
    def __init__(self, root, folder, keys):
        weights = folder / "weights.csv.gz"
        if not weights.exists():
            weights = folder / "weights.csv"
        self.weights = pd.read_csv(weights, parse_dates=["date"], keep_default_na=False)
        w = self.weights
        if (w.duplicated(["model", "stage", "date", "symbol"]).any() or not np.isfinite(w.weight).all()
                or set(w.model) != keys or set(w.stage) != set(STAGES) or (w.weight < 0).any()):
            raise ValueError("Invalid weights file")
        with closing(sqlite3.connect((root / "equity.sqlite3").as_uri() + "?mode=ro", uri=True)) as db:
            self.sample = pd.read_sql_query("""
                SELECT date,entry,exit,symbol,entry_mark,exit_mark,ret,mom12
                FROM panel WHERE ret IS NOT NULL AND entry >= '2020-01-01'
                ORDER BY date, symbol""", db, parse_dates=DATES)
        s = self.sample
        if not (s[["entry_mark", "exit_mark"]] > 0).all().all():
            raise ValueError("Missing original opening price")
        s["mark"] = s.exit_mark / s.entry_mark
        check(s.mark - 1, s.ret)

    def verify(self, path, stage, model, role):
        sample = stage_rows(self.sample, stage)
        check_calendar(path, sample)
        marks = sample.pivot(index="date", columns="symbol", values="mark")
        w = self.weights
        w = w[w.stage.eq(stage) & w.model.eq(model)]
        matrix = w.pivot(index="date", columns="symbol", values="weight")
        if not matrix.index.equals(marks.index) or not matrix.columns.isin(marks.columns).all():
            raise ValueError("Weights outside the source dates or symbols")
        matrix = matrix.reindex_like(marks).fillna(0)
        count = np.ceil(marks.count(axis=1) / 5)
        check(matrix.gt(0).sum(axis=1), count)
        check(matrix.max(axis=1), 1 / count)
        if role == "control":
            mom = sample.pivot(index="date", columns="symbol", values="mom12")
            selected = mom.rank(axis=1, method="first", ascending=False).le(count, axis=0)
            check(matrix, selected.div(count, axis=0))
        base = marks.notna().div(marks.count(axis=1), axis=0)
        net, stress, turnover = stock_returns(matrix, marks)
        bench, charged, _ = stock_returns(base, marks)
        for col, expected in zip(RETURNS + ["turnover"], [net, bench, stress, charged, turnover]):
            check(path[col], expected)


def vx_returns(position, contract, points):
    lots = pd.get_dummies(contract, dtype=float).mul(position, axis=0)
    sides = lots.diff().abs().sum(axis=1)
    sides.iloc[0] += abs(position.iloc[0])
    sides.iloc[-1] += abs(position.iloc[-1])
    gross = position * points * 1000
    fee = sides * 53
    result = []
    for cost in (fee, 2*fee):
        cash = 100000 + (gross - cost).cumsum()
        if (cash <= 0).any():
            raise ValueError("Insolvent VX book")
        result.append(cash / cash.shift(fill_value=100000) - 1)
    return *result, sides, gross, fee


class FuturesAudit:
    def __init__(self, root):
        with closing(sqlite3.connect((root / "futures.sqlite3").as_uri() + "?mode=ro", uri=True)) as db:
            self.sample = pd.read_sql_query("""
                WITH aligned AS (
                  SELECT date, lead(date,1) OVER w AS entry, lead(date,2) OVER w AS exit,
                         lead(contract,1) OVER w AS contract
                  FROM curve WINDOW w AS (ORDER BY date)
                )
                SELECT x.*, b.settle - a.settle AS points, a.volume AS volume
                FROM aligned x
                LEFT JOIN quotes a ON x.entry=a.date AND x.contract=a.contract
                LEFT JOIN quotes b ON x.exit=b.date AND x.contract=b.contract
                WHERE x.entry >= '2020-01-01' AND x.exit IS NOT NULL ORDER BY x.date
                """, db, parse_dates=DATES)
        if self.sample.isna().any().any() or (self.sample.volume <= 0).any():
            raise ValueError("Missing contract settlement or volume")

    def verify(self, path, stage, model, role):
        sample = stage_rows(self.sample, stage).reset_index(drop=True)
        check_calendar(path, sample)
        if not path.position.isin([-1, 0]).all() or not sample.contract.equals(path.contract):
            raise ValueError("Wrong contract or position")
        net, stress, sides, gross, fee = vx_returns(path.position, sample.contract, sample.points)
        bench, charged, *_ = vx_returns(pd.Series(-1, index=path.index), sample.contract, sample.points)
        for col, expected in zip(RETURNS + ["turnover", "grossUSD", "feesUSD"],
                                 [net, bench, stress, charged, sides, gross, fee]):
            check(path[col], expected)
