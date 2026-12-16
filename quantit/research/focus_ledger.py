"""Append-only research decisions. Returns require verified, dated open-to-open prices."""

from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
import math
import sqlite3

import pandas as pd

from quantit.research.factor_lab import COST

FIRST = pd.Period("2026-12", freq="M")
MODELS = {"mine_frozen_us": "us", "mine_frozen_hk": "hk", "master_hk": "hk"}


def previous(path, month):
    if month == FIRST:
        return {}
    with closing(sqlite3.connect(path)) as db:
        row = db.execute(
            "SELECT books FROM cohort WHERE month=?", (str(month - 1),)
        ).fetchone()
    if not row:
        raise ValueError("Prior month missing")
    return json.loads(row[0])


def record(path, month, books, now=None):
    now = now or datetime.now(timezone.utc)
    local = now.astimezone(timezone(timedelta(hours=8))).date()
    if month < FIRST or month > pd.Period(local, freq="M") or set(books) != set(MODELS):
        raise ValueError("Unexpected cohort or future month")
    for book in books.values():
        for side in ("holdings", "baseline"):
            w = book[side]
            if not math.isclose(sum(w.values()), 1.0, abs_tol=1e-9) or not all(
                x > 0 for x in w.values()
            ):
                raise ValueError("Invalid portfolio weights")
    payload = json.dumps(books, sort_keys=True, allow_nan=False)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS cohort(month TEXT PRIMARY KEY, stamp TEXT, earliest TEXT, books TEXT)"
        )
        db.execute(
            "CREATE TABLE IF NOT EXISTS settlements(month TEXT,model TEXT,raw TEXT,PRIMARY KEY(month,model))"
        )
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT stamp,earliest,books FROM cohort WHERE month=?", (str(month),)
        ).fetchone()
        if row is None:
            if month != pd.Period(local, freq="M"):
                raise ValueError("No retroactive registration")
            if (
                month != FIRST
                and not db.execute(
                    "SELECT 1 FROM cohort WHERE month=?", (str(month - 1),)
                ).fetchone()
            ):
                raise ValueError("Missing prior cohort")
            row = (now.isoformat(), str(local + timedelta(days=1)), payload)
            db.execute("INSERT INTO cohort VALUES(?,?,?,?)", (str(month), *row))
        if row[2] != payload:
            raise ValueError("Frozen decisions cannot be revised")
        counts = dict(
            db.execute("SELECT model,count(*) FROM settlements GROUP BY model")
        )
    return row[0], row[1], counts


def settle(path, month, model, prices, asof):
    """Price independent one-period portfolios using reviewed adjusted opening prices."""
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        rows = db.execute(
            "SELECT earliest,books FROM cohort WHERE month IN (?,?) ORDER BY month",
            (str(month), str(month + 1)),
        ).fetchall()
        if len(rows) != 2:
            raise ValueError("Two prospective decisions required")
        book = json.loads(rows[0][1])[model]
        if not prices.index.is_unique or not prices.index.is_monotonic_increasing:
            raise ValueError("Opening dates must be unique and ordered")
        marks = []
        for earliest, _ in rows:
            dates = prices.index[prices.index >= pd.Timestamp(earliest)]
            if (
                not len(dates)
                or dates[0] > pd.Timestamp(asof)
                or (dates[0] - pd.Timestamp(earliest)).days > 7
            ):
                raise ValueError("Missing timely verified open")
            marks.append(dates[0])
        if marks[0] >= marks[1]:
            raise ValueError("Overlapping price dates")
        result = {"dates": [str(t.date()) for t in marks]}
        if month != FIRST:
            prior = db.execute("SELECT raw FROM settlements WHERE month=? AND model=?",
                               (str(month-1),model)).fetchone()
            if not prior or json.loads(prior[0])["dates"][1] != result["dates"][0]:
                raise ValueError("Missing prior settlement or inconsistent opening mark")
        rate = COST[MODELS[model]]
        for key, w in book.items():
            pair = prices.loc[marks, list(w)]
            if (
                not all(map(math.isfinite, pair.values.ravel()))
                or (pair <= 0).any().any()
            ):
                raise ValueError("Review missing or invalid prices")
            gross = (pair.iloc[1] / pair.iloc[0]) @ pd.Series(w)
            result[key] = gross * (1 - rate) ** 2 - 1
        db.execute(
            "INSERT INTO settlements VALUES(?,?,?)",
            (str(month), model, json.dumps(result, allow_nan=False)),
        )
        return result


def progress(months, history):
    """Only adjacent, verified decision pairs count toward review eligibility."""
    ordered = [pd.Period(m, freq="M") for m in months]
    if not ordered or ordered[0] != FIRST or any(b != a+1 for a,b in zip(ordered,ordered[1:])):
        raise ValueError("Decision history has a gap")
    expected = [str(m) for m in ordered[:-1]]
    actual = [row["month"] for row in history]
    if actual != expected[:len(actual)]:
        raise ValueError("Settlements must follow consecutive decisions")
    for left, right in zip(history,history[1:]):
        if left["dates"][1] != right["dates"][0]:
            raise ValueError("Non-contiguous opening marks")
    return dict(decisions=len(ordered), completed=len(actual), required=12,
                pending=expected[len(actual):], ready=len(actual)>=12)
