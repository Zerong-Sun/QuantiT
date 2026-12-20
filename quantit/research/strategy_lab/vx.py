"""CFE VX. One standard contract, marked to market in dollars. Research only."""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import core, macro

TITLES = dict(carry="期限结构", price="期限结构 + 量价", macro="期限结构 + 量价与宏观")
LABELS = {"carry": "次月升水", "curve": "远月曲率", "level": "结算水平", "days": "剩余天数",
          "mom5": "近 5 期点差", "mom21": "近 21 期点差", "vol": "近 21 期波动",
          "volume": "成交量变化"}
CAPITAL = 100_000
MULTIPLIER = 1000
COST = 53


def prepare(x):
    if not x.index.is_monotonic_increasing or x.index.has_duplicates:
        raise ValueError("Invalid futures dates")
    dates = x.index.to_series()
    move = x.exit_settle - x.settle.shift()
    if not np.allclose(move.iloc[1:], (x.settle.shift() * x.ret).iloc[1:]):
        raise ValueError("Cross-contract price jump")
    f = pd.DataFrame(index=x.index)
    f["carry"] = x.second / x.settle - 1
    f["curve"] = x.third / x.second - 1 - f.carry
    f["level"] = x.settle
    f["days"] = x.days
    f["mom5"] = move.rolling(5).sum()
    f["mom21"] = move.rolling(21).sum()
    f["vol"] = x.ret.rolling(21).std()
    f["volume"] = np.log1p(x.volume) - np.log1p(x.volume.rolling(21).mean())
    f["date"] = dates
    # Signal t -> entry t+1 -> first mark t+2. Forecast covers t+2 through t+6.
    f["entry"] = dates.shift(-1)
    f["exit"] = dates.shift(-2)
    f["mature"] = dates.shift(-6)
    f["target"] = move.rolling(5).sum().shift(-6) / x.settle
    f["points"] = move.shift(-2)
    f["contract"] = x.contract.shift(-1)
    f["price"] = x.settle.shift(-1)
    f["close"] = x.exit_settle.shift(-2)
    f = f.iloc[21:].copy()
    if not np.isfinite(f[list(LABELS)].values).all():
        raise ValueError("Unusable curve")
    return f


def positions(features, predicted=None):
    tradable = features.carry.gt(.02)
    if predicted is not None:
        tradable &= predicted.lt(0)
    return -tradable.astype(int)


def replay(f, pos):
    """Transition at each entry, then mark old contract to next settlement. Last exit closes."""
    if (not pos.index.equals(f.index) or not pos.isin([-1, 0]).all() or f.contract.isna().any()
            or not f.entry.iloc[1:].reset_index(drop=True).equals(f.exit.iloc[:-1].reset_index(drop=True))):
        raise ValueError("Invalid or discontinuous futures positions")
    path = f[["date", "entry", "exit", "policy", "contract", "price", "close", "points", "carry"]].copy()
    path["position"] = pos
    prev = pos.shift(fill_value=0)
    path["turnover"] = np.where(f.contract.eq(f.contract.shift()), (pos-prev).abs(),
                                pos.abs() + prev.abs())
    path.iloc[-1, path.columns.get_loc("turnover")] += abs(int(pos.iloc[-1]))
    path["grossUSD"] = pos * f.points * MULTIPLIER
    path["feesUSD"] = COST * path.turnover
    for field, multiplier in [("net", 1), ("stress", 2)]:
        pnl = path.grossUSD - multiplier * path.feesUSD
        equity = CAPITAL + pnl.cumsum()
        if equity.min() <= 0:
            raise ValueError("Futures capital exhausted")
        path[field] = pnl / equity.shift(fill_value=CAPITAL)
    path["base"] = path["stressBase"] = 0.
    return path.reset_index(drop=True)


def fit_period(f, start, stop):
    train, test = core.split(f, start, stop)
    sample = f.loc[test]
    fits = {}
    paths = {"carry": replay(sample, positions(sample))}
    for key, cols in [("price", list(LABELS)), ("macro", list(LABELS) + list(macro.LABELS))]:
        model = core.Ridge.fit(f.loc[train, cols], f.target[train].clip(-.5, .5))
        fits[key] = model
        pred = model.predict(sample)
        paths[key] = replay(sample, positions(sample, pred))
        paths[key]["prediction"] = pred.values
    return paths, fits, train, test


def study(x, root):
    f = prepare(x)
    f = f.join(macro.features(f.index, root))
    validation, early, _, _ = fit_period(f, "2020-01-01", "2024-01-01")
    winner = core.select(validation, 252)
    paths, models, train, test = fit_period(f, "2024-01-01", "2100-01-01")
    out = core.result(winner, TITLES, validation, paths, 252)
    passive = replay(f[test], pd.Series(-1, index=f.index[test]))
    out["passive"] = core.stats(passive.net, 252)
    out["train"] = dict(start=str(f.index[train].min().date()), through=str(f.mature[train].max().date()),
                        samples=int(train.sum()), periods=int(train.sum()))
    labels = {**LABELS, **macro.LABELS}
    # Restrict post-period diagnostics to mature labels within the test window.
    evaluated = test & f.mature.notna()
    out["factors"] = [dict(name=label, key=k, train=ic(f[train], k), test=ic(f[evaluated], k),
                            coef=float(models["macro"].coef[k])) for k, label in labels.items()]
    for name, row in out["models"].items():
        p = paths[name]
        model = models.get(name)
        last = f.tail(1)
        pred = model.predict(last) if model else None
        row["signal"] = dict(date=str(x.index[-1].date()), position=int(positions(last, pred).iloc[0]),
                             prediction=float(pred.iloc[0]) if model else None,
                             terms=core.top_terms(model.contributions(last).iloc[0], labels) if model else [])
        row["exposure"] = float((p.position != 0).mean())
        row["cost"] = float(p.feesUSD.sum())
        row["trades"] = p.loc[(p.turnover > 0) | (p.net == p.net.min()),
                              ["entry", "exit", "contract", "price", "close", "position",
                               "grossUSD", "feesUSD", "turnover"]].to_dict("records")
    out["curve"] = dict(date=x.index[-1], carry=float(f.carry.iloc[-1]), days=int(x.days.iloc[-1]),
                        legs=[dict(contract=x[k].iloc[-1], settle=float(x[v].iloc[-1]))
                              for k, v in [("contract", "settle"), ("second_contract", "second"),
                                           ("third_contract", "third")]])
    out["context"] = f.iloc[-1][list(macro.LABELS)].to_dict()
    # Fixed-rule stress across the pre-test history includes 2018 and 2020.
    early_path = f[f.entry.lt("2024-01-01") & f.exit.lt("2024-01-01")]
    fixed = replay(early_path, positions(early_path))
    out["history"] = core.describe(fixed, 252)
    return out, validation, paths, dict(early=early, frozen=models), f.reset_index(drop=True)


def ic(f, name):
    return float(f[name].rank().corr(f.target.rank()))


def cooling_positions(trigger):
    """Wait for a lower mark while elevated. Five intervals, no stacking or same-close reentry."""
    result = np.zeros(len(trigger), dtype=int)
    next_signal = 0
    for i in np.flatnonzero(trigger):
        if i >= next_signal:
            result[i:i+5] = -1
            next_signal = i + 6
    return pd.Series(result, index=trigger.index)


def cooling(x, early=False):
    """A post hoc hypothesis. Do not include it in the original selection."""
    f = prepare(x)
    f["policy"] = np.nan  # not a conditioning variable here
    threshold = x.settle.shift().rolling(126).quantile(.75)
    trigger = (x.settle > threshold) & x.ret.lt(0)
    windows = [("2009", "2013")] if early else [("2013", "2020"), ("2020", "2024"), ("2024", "2100")]
    rows = []
    logs = []
    for start, end in windows:
        part = f[f.entry.ge(start) & f.exit.lt(end) & threshold.reindex(f.index).notna()]
        if len(part) <= 3:
            raise ValueError("Insufficient holdout history")
        pos = cooling_positions(trigger.reindex(part.index))
        ledger = replay(part, pos)
        logs.append(ledger.assign(stage=start))
        summary = core.describe(ledger, 252)
        passive = replay(part, pd.Series(-1, index=part.index))
        summary["unfiltered"] = core.stats(passive.net, 252)
        summary["entries"] = int((pos.diff().fillna(pos) < 0).sum())
        summary["exposure"] = float((pos<0).mean())
        summary["early"] = early
        rows.append(summary)
    return rows, pd.concat(logs, ignore_index=True)
