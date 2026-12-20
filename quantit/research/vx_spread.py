"""Exploratory second pass for one-lot, dollar-per-point neutral VX calendars."""
from __future__ import annotations

import json
import math
import sqlite3
from contextlib import closing
from pathlib import Path

import pandas as pd

from quantit.research.futures_data import DEFAULT_DB

CAPITAL = 100_000
FEE = 53
MULTIPLIER = 1_000
CANDIDATES = {
    "卖近买次": ("contract", "second_contract", False),
    "卖近买次 · 正价差": ("contract", "second_contract", True),
    "卖次买远": ("second_contract", "third_contract", False),
    "卖次买远 · 正价差": ("second_contract", "third_contract", True),
}


def _replay(
    curve: pd.DataFrame, prices: dict, candidate: str, fee: float = FEE
) -> dict:
    """Start flat. On the final date liquidate instead of opening a fresh pair."""
    short_key, long_key, contango = CANDIDATES[candidate]
    position = {}
    pending = None
    previous = None
    sides = entries = 0
    nav = [CAPITAL]
    dates = []
    for row in curve.itertuples(index=False):
        day = row.date
        dates.append(day)
        pnl = sum(
            qty * MULTIPLIER * (prices[day, expiry] - prices[previous, expiry])
            for expiry, qty in position.items()
        )
        # At a roll the old front may no longer be one of today's three maturities.
        # Value all old legs by expiry, and charge both sides of sign reversals.
        if day == curve.date.iloc[-1]:
            pending = {}
        if pending is not None:
            traded = sum(
                abs(pending.get(key, 0) - position.get(key, 0))
                for key in pending.keys() | position.keys()
            )
            pnl -= traded * fee
            sides += traded
            position = pending
            entries += int(bool(position))
            pending = None
        for expiry in position:
            if day >= expiry or not prices[day, expiry] > 0:
                raise ValueError(f"Invalid VX contract {expiry} at {day}")
        nav.append(nav[-1] + pnl)
        if nav[-1] <= 0:
            raise ValueError("VX spread exhausted initial capital")
        if row.roll:
            short = getattr(row, short_key)
            long = getattr(row, long_key)
            active = not contango or prices[day, long] > prices[day, short]
            pending = {short: -1, long: 1} if active else {}
        previous = day
    if len(dates) < 2:
        raise ValueError("Insufficient sessions in VX evaluation period")
    wealth = pd.Series(nav)
    returns = wealth.pct_change().dropna()
    elapsed = (pd.Timestamp(dates[-1]) - pd.Timestamp(dates[0])).days / 365.25
    dd = float((1 - wealth / wealth.cummax()).max())
    net = nav[-1] / CAPITAL - 1
    return {
        "start": dates[0], "end": dates[-1], "net": net, "cagr": (1 + net) ** (1 / elapsed) - 1,
        "drawdown": dd, "sharpe": float(returns.mean() / returns.std() * math.sqrt(252))
        if returns.std() else 0.0,
        "fees": sides * fee, "turnover": sides, "entries": entries,
        "worst_date": dates[int(returns.idxmin()) - 1], "worst_return": float(returns.min()),
    }


def study(path: Path = DEFAULT_DB) -> dict:
    """Pick on 2020–23 only. The 2024+ reuse of the first experiment is exploratory."""
    with closing(sqlite3.connect(Path(path).expanduser().resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        curve = pd.read_sql_query("SELECT * FROM curve ORDER BY date", db)
        prices = {(day, expiry): price for day, expiry, price in db.execute(
            "SELECT date, contract, settle FROM quotes WHERE settle > 0 AND volume > 0"
        )}
    validation = curve[curve.date.between("2020-01-01", "2023-12-31")]
    trials = []
    for candidate in CANDIDATES:
        result = _replay(validation, prices, candidate)
        score = result["net"] / result["drawdown"] if result["drawdown"] else 0.0
        trials.append({"name": candidate, "score": score, **result})
    best = max(trials, key=lambda r: r["score"])
    name = best["name"]
    check = curve[curve.date >= "2024-01-01"]
    metrics = _replay(check, prices, name)
    stress = _replay(check, prices, name, 2 * FEE)
    early = _replay(curve[curve.date < "2020-01-01"], prices, name)
    return {
        "summary": f"{name}在四组中验证期净收益与最大回撤之比最高。"
                   f"2024 年起复查净收益 {metrics['net']:+.2%}，双倍成本 {stress['net']:+.2%}。"
                   "本轮已知首轮结果，仍需独立前瞻验证。",
        "rules": "每期从 10 万美元空仓开始。到期前不超过 7 个自然日的首个结算日观察，"
                 "下一结算各持一张，正价差指远腿高于近腿。持有至下次换仓，"
                 "每张每边 53 美元，末日平仓。忽略保证金变动及利息。",
        "name": name, "metrics": metrics, "validation": best, "trials": trials,
        "stress": stress, "early": early,
    }


if __name__ == "__main__":
    print(json.dumps(study(), indent=2, ensure_ascii=False))
