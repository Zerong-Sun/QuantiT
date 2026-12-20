"""Next-open equity sizing. All input baskets are frozen before this experiment."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

MODELS = {
    "full": ("原组合满仓", "月初按同行去偏组合满仓，月内保留持股数量。"),
    "fixed": ("固定 75%", "每月首个开盘将股票仓位调到 75%，其余留现金。"),
    "vol": ("波动预算", "用 14% 除以 SPY 近 20 日年化波动率。"),
    "trend_vol": ("趋势与波动", "按 5 日和 20 日波动分配仓位。跌破长短均线时上限 50%，急跌且弱于 5 日线时上限 25%。"),
    "learned": ("波动预测", "逐年训练极端随机树，用 SPY 价格和滞后的期权波动指标预测未来 10 日年化波动，再分配 14% 风险预算。"),
    "brake": ("组合回撤分级", "按满仓组合近 10 日波动分配 16% 风险预算。距 63 日高点回撤 5%、10%、15% 时逐档收仓，5 日涨幅达 3% 时放宽一档。"),
}
CANDIDATES = ("vol", "trend_vol", "learned", "brake")
FEE = .001
BAND = .10


@dataclass
class Tape:
    dates: pd.DatetimeIndex
    signals: pd.DatetimeIndex
    opens: np.ndarray
    closes: np.ndarray
    baskets: dict[int, np.ndarray]
    settled: dict[int, list[int]]
    blocked: set[int]
    values: pd.DataFrame


def tape(weights, opens, closes, info, signals, reference, *, positive_fields=None):
    """Construct a single stage. Missing marks are permitted only outside holdings."""
    dates = reference.index
    if not dates.is_unique or not dates.is_monotonic_increasing or not opens.loc[dates[0]:dates[-1]].index.equals(dates):
        raise ValueError("Broken session calendar")
    if not signals.index.is_unique or not signals.index.is_monotonic_increasing:
        raise ValueError("Broken signal sequence")
    window = signals.loc[:dates[-2]]
    if len(window) < len(dates)+1 or not window.index[-len(dates)+1:].equals(dates[:-1]):
        raise ValueError("Missing signal session")
    window = window.iloc[-len(dates)-1:]
    # Verify the two pre-stage closes against the independent price calendar when present.
    prior = opens.index[opens.index < dates[0]][-2:]
    if len(prior) and not prior.equals(window.index[:2][-len(prior):]):
        raise ValueError("Incorrect pre-stage signal")
    required = positive_fields or ["vol20", "vix", "forecast", "vol", "trend_vol", "learned"]
    if not np.isfinite(window[required]).all().all() or (window[required] <= 0).any().any():
        raise ValueError("Invalid risk signal")
    symbols = pd.Index(sorted(weights.symbol.unique()))
    op = opens.loc[dates, symbols].to_numpy(dtype=float, copy=True)
    cl = closes.loc[dates, symbols].to_numpy(dtype=float, copy=True)
    baskets = {}
    start = 0
    for entry, group in weights.groupby("entry", sort=True):
        end = dates.get_loc(group.exit.iloc[0])
        if (entry != dates[start] or end <= start or group.exit.nunique() != 1
                or group.date.nunique() != 1 or group.date.iloc[0] != window.index[start+1]
                or group.symbol.duplicated().any() or not (group.weight > 0).all()
                or abs(group.weight.sum()-1) > 1e-10):
            raise ValueError("Invalid rebalance or stock weights")
        w = group.set_index("symbol").weight.reindex(symbols, fill_value=0.).to_numpy()
        for a in (op[start:end+1, w > 0], cl[start:end, w > 0]):
            if not np.isfinite(a).all() or (a <= 0).any():
                raise ValueError("Missing held price")
        baskets[start] = w / w.sum()
        start = end
    if start != len(dates)-1:
        raise ValueError("Uncovered holding period")
    settled = {}
    for item in info["cash_exits"]:
        day = pd.Timestamp(item["effective"])
        if day in dates and item["symbol"] in symbols:
            i, j = dates.get_loc(day), symbols.get_loc(item["symbol"])
            if not np.isclose(op[i, j], item["cash_mark"], atol=1e-8, rtol=0):
                raise ValueError("Incorrect acquisition price")
            settled.setdefault(i, []).append(j)
    blocked = {dates.get_loc(pd.Timestamp(row["date"])) for row in info["zero_volume"]
               if pd.Timestamp(row["date"]) in dates and row["symbol"] in symbols}
    if blocked.intersection({*baskets, len(dates)-1}):
        raise ValueError("Frozen monthly trade has no volume")
    # Only unheld cells can have no quote. Never forward-fill a missing held mark.
    op[~np.isfinite(op)] = 0
    cl[~np.isfinite(cl)] = 0
    return Tape(dates, window.index, op, cl, baskets, settled, blocked, window)


def targets(t: Tape, reference, delay=0):
    """A close on day t can only affect the following session or later."""
    if delay not in (0, 1):
        raise ValueError("Unexpected lag")
    if not t.dates.equals(reference.index) or not np.isfinite(reference).all() or (reference <= 0).any():
        raise ValueError("Invalid shadow NAV")
    n = len(t.dates)
    # Align one initial cash observation and all historical closes to the next opens.
    shadow = pd.Series(np.r_[1., reference.to_numpy()[:-1]])
    vol = np.sqrt(252 * shadow.pct_change().pow(2).rolling(10).mean())
    base = (0.16 / vol).clip(.10, 1.).fillna(1.)
    loss = 1 - shadow / shadow.rolling(63, min_periods=1).max()
    tier = np.searchsorted([.05, .10, .15], loss, side="right")
    tier = np.maximum(0, tier - (shadow.pct_change(5) >= .03).astype(int))
    brake = np.minimum(base, 1. - .25*tier)
    result = t.values[["vol", "trend_vol", "learned"]].iloc[1-delay:n+1-delay].copy()
    result.index = t.dates
    result["brake"] = brake.shift(delay, fill_value=1.).to_numpy()
    result["fixed"] = .75
    result["full"] = 1.
    result.iloc[-1] = 0.
    return result


def fund(before, stock_values, desired, fee):
    """Solve NAV_after = NAV_before - fee * sum(abs(desired*NAV_after - old))."""
    after = before
    for _ in range(10):
        turnover = np.abs(desired*after - stock_values).sum()
        updated = before - fee*turnover
        if abs(updated-after) <= 2e-15 * before:
            return updated, turnover
        after = updated
    raise ArithmeticError("Trade funding failed to converge")


def replay(t: Tape, target, fee=FEE):
    """Hold shares through the overnight gap, cash-out acquisitions, then trade."""
    n = len(t.dates)
    x = np.asarray(target, dtype=float)
    if (x.shape != (n,) or not np.isfinite(x).all() or x[-1] != 0
            or (x[:-1] <= 0).any() or (x > 1.).any() or not 0 <= fee <= .01):
        raise ValueError("Invalid exposure or cost")
    shares = np.zeros(t.opens.shape[1])
    cash, previous, last_order = 1., 1., 0.
    records = []
    for i, command in enumerate(x):
        op = t.opens[i]
        values = shares * op
        for j in t.settled.get(i, ()):
            cash += values[j]
            shares[j] = values[j] = 0.
        before = cash + values.sum()
        after, amount = before, 0.
        final = i == n-1
        if final or i in t.baskets or abs(command-last_order) >= BAND-1e-12:
            # Daily volume is only known after the session. Reject an infeasible
            # simulated fill ex post. Never use volume to decide whether to trade.
            if i in t.blocked:
                raise ValueError("Rebalance coincides with zero reported volume")
            if final:
                desired = np.zeros_like(values)
            elif i in t.baskets:
                desired = command * t.baskets[i]
            else:
                desired = command * (values / values.sum())
            after, amount = fund(before, values, desired, fee)
            stocks = after * desired
            shares = np.divide(stocks, op, out=np.zeros_like(op), where=op > 0)
            cash = after*(1.-command)
            last_order = command
        nav = cash if final else cash + shares @ t.closes[i]
        if not np.isfinite(nav) or nav <= 0 or cash < 0:
            raise ArithmeticError("Invalid NAV")
        records.append((nav, command, 1-cash/after, amount/before, amount*fee, cash,
                        before, nav/previous-1, before/previous-1, i in t.blocked))
        previous = nav
    ledger = pd.DataFrame(records, index=t.dates, columns=[
        "nav", "target", "exposure", "turnover", "cost", "cash", "openNav", "ret", "overnight", "blocked"])
    ledger["drawdown"] = ledger.nav / ledger.nav.cummax().clip(lower=1.) - 1.
    return ledger


def audit(t: Tape, path, fee=FEE):
    """Independent dollar accounting via price relatives and a cash-flow identity.

    Derive post-trade capital from the claimed costs, then independently recover
    gross buys and sales. No share state, fee solver or NAV from replay is reused.
    """
    stock = np.zeros(t.opens.shape[1])
    balance, last, prior = 1., 0., 1.
    verified = []
    for i, row in enumerate(path.itertuples()):
        held = stock > 0
        if i:
            stock[held] *= t.opens[i, held] / t.closes[i-1, held]
        for j in t.settled.get(i, ()):
            balance += stock[j]
            stock[j] = 0.
        opening = balance + stock.sum()
        closing = i == len(t.dates)-1
        next_stock = stock
        if closing:
            next_stock = np.zeros_like(stock)
        elif i in t.baskets or abs(last-row.target) >= BAND-1e-12:
            composition = t.baskets[i] if i in t.baskets else stock/stock.sum()
            next_stock = composition * row.target * (opening-row.cost)
            last = row.target
        changes = next_stock-stock
        buys = changes[changes > 0].sum()
        sales = -changes[changes < 0].sum()
        cost = (buys+sales)*fee
        balance += sales-buys-cost
        ratio = next_stock.sum()/(opening-cost)
        stock = next_stock
        held = stock > 0
        if not closing:
            stock[held] *= t.closes[i, held] / t.opens[i, held]
        nav = balance + stock.sum()
        verified.append((nav, ratio, (buys+sales)/opening, cost, balance, opening, nav/prior-1, opening/prior-1))
        prior = nav
    if not path.index.equals(t.dates) or not np.array_equal(np.where(path.blocked)[0], sorted(t.blocked)):
        raise ValueError("Wrong execution calendar")
    cols = ["nav", "exposure", "turnover", "cost", "cash", "openNav", "ret", "overnight"]
    np.testing.assert_allclose(path[cols], verified, rtol=0, atol=1e-10)
    levels = np.r_[1., np.array(verified)[:, 0]]
    np.testing.assert_allclose(path.drawdown, (levels/np.maximum.accumulate(levels)-1)[1:], atol=1e-10, rtol=0)
