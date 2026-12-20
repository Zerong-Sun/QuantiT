"""Monthly causal stock/sector budgets and daily next-open market exposure."""
from __future__ import annotations

from dataclasses import replace
from contextlib import closing
import sqlite3

import numpy as np
import pandas as pd

from . import exposure_data as data, exposure_replay as sim, exposure_review as review
from . import exposure_proxy, system_signals as signals

NAMES = {"full": "原始满仓", "vol": "第四轮波动预算", "alert": "市场预警",
         "restore": "加恢复模型", "single": "再加单股预算", "budget": "完整三层预算"}


def allocate(scores, upper, amount=1.):
    """Proportional water filling. Never exceed capacity to force full investment."""
    scores, upper = np.asarray(scores, float), np.asarray(upper, float)
    if (scores.shape != upper.shape or not np.isfinite(scores).all() or not np.isfinite(upper).all()
            or np.any(scores <= 0) or np.any(upper < 0) or not 0 <= amount <= 1):
        raise ValueError("Invalid risk limits")
    result = np.zeros_like(scores)
    active = upper > 0
    while active.any() and amount > 1e-13:
        prop = scores[active] * amount/scores[active].sum()
        result[active] = np.minimum(prop, upper[active])
        used = active & (result >= upper)
        if not used.any():
            break
        active[used] = False
        amount -= upper[used].sum()
    return result


def weights(vol, sector, stressed, grouped):
    stock_cap, sector_cap = (.014, .16) if stressed else (.016, .18)
    score = np.sqrt(1/np.maximum(vol, .05))
    stock_caps = np.full(len(score), stock_cap)
    if not grouped:
        return allocate(score, stock_caps)
    _, group = np.unique(sector, return_inverse=True)
    budgets = allocate(np.bincount(group, weights=score),
                       np.minimum(np.bincount(group)*stock_cap, sector_cap))
    output = np.zeros(len(score))
    for i, limit in enumerate(budgets):
        mask = group == i
        output[mask] = allocate(score[mask], stock_caps[mask], min(1., limit))
    return output


def classify(prices, close, group):
    """Contemporaneous price peers. Static sector names never enter allocation."""
    end = group.date.iloc[0]
    days = prices.index[prices.index <= end][-127:]
    stock = close.loc[days, group.symbol].pct_change(fill_method=None).iloc[1:].to_numpy()
    if len(days) != 127 or not np.isfinite(stock).all():
        raise ValueError(f"Missing past observations on {end}")
    market = prices.loc[days, ["SPY", *signals.SECTORS]].pct_change(fill_method=None).iloc[1:].to_numpy()
    def normalize(x):
        x = x-x.mean(axis=0)
        norm = np.linalg.norm(x, axis=0)
        if (norm <= 0).any():
            raise ValueError("Undefined industry correlation")
        return x/norm
    corr = normalize(stock-market[:, :1]).T @ normalize(market[:, 1:]-market[:, :1])
    sector = np.array(signals.SECTORS)[corr.argmax(axis=1)]
    return sector, stock[-63:].std(axis=0, ddof=1)*np.sqrt(252), corr.max(axis=1)


def allocation_table(cohorts, prices, closes, x):
    rows = []
    for day, cohort in cohorts.groupby("date", sort=True):
        sector, vol, corr = classify(prices, closes, cohort)
        stress = bool(x.at[day, "alarmP"] >= .15)
        g = cohort.assign(riskGroup=sector, stockVol=vol, correlation=corr, stressed=stress)
        for key in ("single", "budget"):
            g[key] = weights(vol, sector, stress, key == "budget")
        if (g.budget.max() > (.014 if stress else .016)+1e-10 or
                g.groupby("riskGroup").budget.sum().max() > (.16 if stress else .18)+1e-10
                or (g.budget <= 0).any() or g.budget.sum() > 1+1e-10):
            raise ValueError("Concentration check failed")
        rows.append(g)
    return pd.concat(rows, ignore_index=True)


def adapt(t, table, symbols, key):
    if key not in ("single", "budget"):
        return t, np.ones(len(t.dates))
    baskets = {}
    capacity = pd.Series(index=t.dates, dtype=float)
    for day, month in table.groupby("entry"):
        i = t.dates.get_loc(day)
        w = month.set_index("symbol")[key].reindex(symbols, fill_value=0.).to_numpy()
        if not np.array_equal(w>0, t.baskets[i]>0) or w.sum() > 1+1e-10:
            raise ValueError("Budget changed the frozen stock list")
        baskets[i] = w/w.sum()
        capacity.at[day] = min(1., w.sum())
    if set(baskets) != set(t.baskets):
        raise ValueError("Missing month")
    return replace(t, baskets=baskets), capacity.ffill().to_numpy()


def order(x, days, key, cap, lag=1):
    p = x.index.get_indexer(days) - lag
    if (p < 0).any() or not (x.index[p] < days).all():
        raise ValueError("Cannot trade an unavailable signal")
    obs = x.iloc[p]
    if key == "full":
        raw = np.ones(len(days))
    elif key == "vol":
        raw = (.14/obs.vol20).clip(.1, 1.).to_numpy()
    else:
        raw = obs["alert" if key == "alert" else "restore"].to_numpy()
    target = raw*cap
    target[-1] = 0
    return target


def peak_concentration(table, key):
    field = key if key in ("budget", "single") else "weight"
    def top(group):
        return table.groupby(["date", group])[field].sum().groupby(level=0).max()
    return dict(stock=float(table[field].max()), group=float(top("riskGroup").max()),
                avgGroup=float(top("riskGroup").mean()), static=float(top("sector").mean()),
                minFunding=float(table.groupby("date")[field].sum().min()))


def stage_study(stage, t, table, x, labels, benchmark, old):
    months = len(t.baskets)
    symbols = sorted(table.symbol.unique())
    metrics, paths, rows = {}, {}, []
    for key in NAMES:
        tape, cap = adapt(t, table, symbols, key)
        normal = order(x, t.dates, key, cap)
        late = order(x, t.dates, key, cap, lag=2)
        path = paths[key] = sim.replay(tape, normal)
        stress = sim.replay(tape, normal, fee=2*sim.FEE)
        delay = sim.replay(tape, late)
        fixed = np.r_[np.full(len(normal)-1, path.exposure.iloc[:-1].mean()), 0.]
        # Use the original unmodified basket for the same-average market exposure control.
        matched = sim.replay(t, fixed)
        for sim_tape, result, fee in [(tape, path, sim.FEE), (tape, stress, sim.FEE*2),
                                       (tape, delay, sim.FEE), (t, matched, sim.FEE)]:
            sim.audit(sim_tape, result, fee)
        m = review.summarize(path, paths["full"], stress, delay, matched, months)
        m["concentration"] = peak_concentration(table, key)
        metrics[key] = m
        signal = x.index[x.index.get_indexer(t.dates)-1]
        if key in ("full", "vol"):
            prior = old[old.model == key]
            if prior.date.tolist() != list(t.dates.strftime("%Y-%m-%d")):
                raise ValueError("Old benchmark misaligned")
            # The 30y history is a separate download with small adjustment revisions.
            error = float(np.max(np.abs(path.nav.to_numpy()/prior.nav.to_numpy()-1)))
            if error > .0005:
                raise ValueError(f"Unexplained fourth-round deviation {key}: {error}")
            m["oldError"] = error
        log = path.assign(stage=stage, model=key, date=t.dates.strftime("%Y-%m-%d"),
                          signal=signal.strftime("%Y-%m-%d"), delayTarget=late, stressNav=stress.nav,
                          delayNav=delay.nav, matchedNav=matched.nav, capacity=cap)
        rows.append(log)
    daily = x.loc[t.signals[1:], ["alarmP", "reboundP", "pressure", *signals.EXTRA]].copy()
    daily["signal"] = daily.index.strftime("%Y-%m-%d")
    daily["date"] = t.dates.strftime("%Y-%m-%d")
    daily["cpDate"] = x.loc[daily.index, "cpDate"].dt.strftime("%Y-%m-%d")
    for k, path in paths.items():
        daily[k] = path.nav.to_numpy()
        daily[k+"Weight"] = path.exposure.to_numpy()
        daily[k+"DD"] = path.drawdown.to_numpy()
    events = [review.episode(paths, year) for year in ([2020, 2022] if stage == "validation" else [2025])]
    return dict(metrics=metrics, daily=daily.round(9).to_dict("records"), events=events,
                start=str(t.dates[0].date()), end=str(t.dates[-1].date()), months=months,
                scores=signals.scores(x, labels, t.signals[1], t.dates[-2]),
                equal=review.annual((1+benchmark.base).prod(), months),
                doubleEqual=review.annual((1+benchmark.stressBase).prod(), months)), pd.concat(rows)


def equities(root, prices, x, labels):
    w, monthly, daily, hashes = data._frozen(root)
    days = prices.loc["2019":].index
    op, cl, amount, cash, vendors = data._prices(root, days, sorted(w.symbol.unique()))
    cash_marks = data._cash_marks(w, op, cl, cash)
    coverage, zero = data._reconcile(w, monthly, daily, op, cl, amount, cash_marks)
    info = dict(cash_exits=cash_marks, zero_volume=zero, stages=coverage, sources=vendors)
    table = allocation_table(w, prices, cl, x)
    with closing(sqlite3.connect((root/"equity.sqlite3").as_uri()+"?mode=ro", uri=True)) as db:
        static = pd.read_sql("SELECT date,symbol,sector FROM panel", db, parse_dates=["date"])
    table = table.merge(static, on=["date", "symbol"], how="left", validate="one_to_one")
    if table.sector.isna().any():
        raise ValueError("Missing sector for static audit")
    with closing(sqlite3.connect((root/"round4/review.sqlite3").as_uri()+"?mode=ro", uri=True)) as db:
        old = pd.read_sql("SELECT stage,date,model,nav FROM ledger WHERE model IN ('full','vol') ORDER BY date", db)
    results, logs = {}, []
    for stage in ("validation", "test"):
        ref = daily[daily.stage == stage].set_index("date").peers
        subset = table[table.stage == stage]
        t = sim.tape(subset, op, cl, info, x, ref, positive_fields=["vol20", "alert", "restore"])
        results[stage], log = stage_study(stage, t, subset, x, labels, monthly[monthly.stage == stage],
                                          old[old.stage == stage])
        logs.append(log)
    return results, pd.concat(logs, ignore_index=True), table, info


def proxy(prices, x):
    bars = prices[["open", "SPY"]].rename(columns={"SPY": "close"})
    t, _ = exposure_proxy._inputs(bars, exposure_proxy.START, exposure_proxy.END)
    if len(t.dates) != 3128 or len(t.baskets) != 149:
        raise ValueError("Broken crisis proxy")
    result, paths = {}, {}
    for key in ("full", "vol", "alert", "restore"):
        target = order(x, t.dates, key, np.ones(len(t.dates)))
        path = sim.replay(t, target)
        sim.audit(t, path)
        result[key] = exposure_proxy._metrics(path, 149)
        paths[key] = path.assign(date=t.dates.strftime("%Y-%m-%d"),
                                 signal=t.signals.strftime("%Y-%m-%d"), model=key)
    return result, pd.concat(paths.values(), ignore_index=True)
